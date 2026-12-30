"""Kampanjsessioner: minnet och låset för en Claude Code-session som sköter en kampanj och ett konto.

Tabellerna campaign_sessions, campaign_session_notes och campaign_session_owners ligger i klipp.db. En öppen session äger sin kampanj
(ref), sin profil och sina konton: databasen har unika index på dem så länge closed_at är tomt. Ägaren är
Claude-sessionens id. En session som har varit tyst i SILENT_HOURS timmar får tas över av en annan.

Sessionen föreslår sin kostnadsram (budget_wanted_usd). Ramen budget_usd höjs bara när Robin godkänner förslaget i
webben (approve_budget).
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

from .budget import budget_from_settings
from .cliplog import STOCKHOLM, ClipLog
from .config import Settings

STEPS = ("choose", "join", "make", "review", "post", "measure")
NOTE_KINDS = ("choice", "rule", "result", "lesson", "app_idea")
ACCOUNTS = ("tiktok", "youtube", "instagram")
LOCKED = ("ref", "profile", *ACCOUNTS)  # finns i högst en öppen session
SILENT_HOURS = 12
BUDGET_MAX_USD = 50
LESSONS = 30
SHORT_MAX, TEXT_MAX, NOTE_MAX = 200, 1000, 4000  # tecken: namn och konton, nästa steg, anteckning
POST_KEYS = ("clip_id", "platform", "account", "url", "status", "views", "likes", "created")


class SessionMissing(Exception):
    """Sessionen finns inte. Vägarna svarar 404."""


class SessionTaken(Exception):
    """En annan session har kampanjen, profilen eller kontot, sessionen är stängd eller den föreslagna ramen är en
    annan. Vägarna svarar 409."""


def _text(value: str | None, field: str, limit: int, required: bool = False) -> str | None:
    value = (value or "").strip()
    if required and not value:
        raise ValueError(f"{field} is missing.")
    if len(value) > limit:
        raise ValueError(f"{field} can be at most {limit} characters.")
    return value or None


def _one_of(value: str | None, field: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ValueError(f"{field} must be one of {', '.join(allowed)}.")
    return value


def _budget_usd(value: float | None) -> float:
    if value is None or not 0 <= value <= BUDGET_MAX_USD:  # nan faller också här
        raise ValueError(f"budget_usd must be between 0 and {BUDGET_MAX_USD} dollars.")
    return round(value, 2)  # hela cent, så att Robin godkänner exakt summan han ser


def _frame(usd: float, approved: float) -> dict:
    """En högre ram är bara ett förslag till Robin. Samma eller lägre gäller direkt."""
    if usd > approved:
        return {"budget_wanted_usd": usd}
    return {"budget_usd": usd, "budget_wanted_usd": None}


def _checked_note(note: dict | None) -> tuple[str, str | None] | None:
    if note is None:
        return None
    kind = _one_of(note["kind"], "note.kind", NOTE_KINDS)
    return kind, _text(note["text"], "note.text", NOTE_MAX, required=True)


class Sessions:
    def __init__(self, settings: Settings, now: Callable[[], datetime] | None = None):
        self.settings = settings
        self._now = now or (lambda: datetime.now(UTC))
        self.db_path = settings.data_dir / "klipp.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            # NOCASE: stora bokstäver spelar ingen roll i jämförelser och index, men värdet sparas orört.
            db.execute("""CREATE TABLE IF NOT EXISTS campaign_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL COLLATE NOCASE, title TEXT NOT NULL,
                name TEXT NOT NULL, owner TEXT NOT NULL, profile TEXT COLLATE NOCASE,
                tiktok TEXT COLLATE NOCASE, youtube TEXT COLLATE NOCASE, instagram TEXT COLLATE NOCASE,
                step TEXT NOT NULL, next_step TEXT, waiting TEXT, budget_usd REAL NOT NULL DEFAULT 0,
                budget_wanted_usd REAL, created TEXT NOT NULL, seen_at TEXT NOT NULL, closed_at TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS campaign_session_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, at TEXT NOT NULL,
                kind TEXT NOT NULL, text TEXT NOT NULL)""")
            # Alla som har öppnat en session. Ett övertagande byter ägare på raden, så den räcker inte.
            db.execute(
                "CREATE TABLE IF NOT EXISTS campaign_session_owners (owner TEXT PRIMARY KEY)"
            )
            for column in LOCKED:
                db.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS campaign_sessions_{column} "
                    f"ON campaign_sessions ({column}) WHERE closed_at IS NULL"
                )

    @contextlib.contextmanager
    def _db(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        """write tar skrivlåset före första läsningen, så att två försök samtidigt ger en vinnare."""
        with contextlib.closing(sqlite3.connect(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db

    def _stamp(self) -> str:
        return self._now().astimezone(UTC).isoformat(timespec="seconds")

    def _silent(self, row: sqlite3.Row) -> bool:
        return self._now() - datetime.fromisoformat(row["seen_at"]) >= timedelta(hours=SILENT_HOURS)

    def _free_for(self, row: sqlite3.Row, owner: str) -> bool:
        return row["owner"] == owner or self._silent(row)

    @staticmethod
    def _holder(row: sqlite3.Row) -> str:
        seen = datetime.fromisoformat(row["seen_at"]).astimezone(STOCKHOLM)
        return (
            f"{row['name']} ({row['title']}), last heard from {seen:%Y-%m-%d %H:%M} (Swedish time)"
        )

    # ---------- läsa ----------

    def list(self) -> dict:
        """Alla sessioner, de öppna först, och de senaste lärdomarna. free: kampanjen går att öppna eller ta
        över nu."""
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM campaign_sessions ORDER BY closed_at IS NOT NULL, id DESC"
            ).fetchall()
            lessons = db.execute(
                "SELECT n.id, n.session_id, n.at, n.kind, n.text, s.ref, s.title "
                "FROM campaign_session_notes n JOIN campaign_sessions s ON s.id = n.session_id "
                "WHERE n.kind = 'lesson' ORDER BY n.id DESC LIMIT ?",
                (LESSONS,),
            ).fetchall()
        taken = {
            r["ref"].casefold() for r in rows if r["closed_at"] is None and not self._silent(r)
        }
        return {
            "sessions": [dict(r) | {"free": r["ref"].casefold() not in taken} for r in rows],
            "lessons": [dict(r) for r in lessons],
        }

    def get(self, session_id: int) -> dict:
        """Allt en ny session behöver för att fortsätta: minnet, kostnaden, klippen och inläggen."""
        with self._db() as db:
            row = self._row(db, session_id)
            notes = db.execute(
                "SELECT id, at, kind, text FROM campaign_session_notes WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        usd, cap = budget_from_settings(self.settings).session_cost(session_id), row["budget_usd"]
        clips, posts = self._results(row["profile"])
        return dict(row) | {
            "notes": [dict(n) for n in notes],
            "cost": {"usd": usd, "budget_usd": cap, "left_usd": max(cap - usd, 0.0)},
            "clips": clips,
            "posts": posts,
        }

    def _results(self, profile: str | None) -> tuple[dict[str, int], list[dict]]:
        """Antal klipp per status och inläggen för profilens klipp."""
        if profile is None:
            return {}, []
        log = ClipLog(self.db_path)
        mine = {clip["id"]: clip["status"] for clip in log.list() if clip["profile"] == profile}
        clips: dict[str, int] = {}
        for status in mine.values():
            clips[status] = clips.get(status, 0) + 1
        posts = [{k: p[k] for k in POST_KEYS} for p in log.posts() if p["clip_id"] in mine]
        return clips, posts

    @staticmethod
    def _row(db: sqlite3.Connection, session_id: int) -> sqlite3.Row:
        row = db.execute("SELECT * FROM campaign_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise SessionMissing("The campaign session does not exist.")
        return row

    # ---------- skriva ----------

    def open(self, ref: str, title: str, name: str, owner: str, take_over: bool = False) -> dict:
        """En ny session, eller den öppna för samma kampanj när ägaren är samma, den är tyst eller take_over."""
        ref = ref.strip().strip("/")  # "a/b/" är samma kampanj som "a/b"
        texts = {"ref": ref, "title": title, "name": name, "owner": owner}
        new = {key: _text(value, key, SHORT_MAX, required=True) for key, value in texts.items()}
        with self._db(write=True) as db:
            row = db.execute(
                "SELECT * FROM campaign_sessions WHERE ref = ? AND closed_at IS NULL", (new["ref"],)
            ).fetchone()
            now = self._stamp()
            if row is None:
                new |= {"step": STEPS[0], "created": now, "seen_at": now}
                session_id = db.execute(
                    f"INSERT INTO campaign_sessions ({', '.join(new)}) "
                    f"VALUES ({', '.join('?' * len(new))})",
                    tuple(new.values()),
                ).lastrowid
            elif take_over or self._free_for(row, owner.strip()):
                session_id = row["id"]
                self._save(
                    db, session_id, {"owner": new["owner"], "name": new["name"], "seen_at": now}
                )
            else:
                raise SessionTaken(f"The campaign is taken by {self._holder(row)}.")
            db.execute("INSERT OR IGNORE INTO campaign_session_owners VALUES (?)", (new["owner"],))
        assert session_id is not None
        return self.get(session_id)

    def update(self, session_id: int, owner: str, data: dict) -> dict:
        """Ändra fälten i data. Bara ägaren till en öppen session får skriva."""
        fields, note = self._checked(data), _checked_note(data.get("note"))
        connected = self._connected()
        for platform in ACCOUNTS:
            if fields.get(platform):
                fields[platform] = self._account(platform, fields[platform], connected)
        now = self._stamp()
        fields["seen_at"] = now
        if data.get("closed"):
            fields["closed_at"] = now
        with self._db(write=True) as db:
            row = self._row(db, session_id)
            self._check_owner(row, owner)
            self._check_locks(db, session_id, fields, connected)
            if "budget_usd" in fields:
                fields |= _frame(fields.pop("budget_usd"), row["budget_usd"])
            self._save(db, session_id, fields)
            if note:
                db.execute(
                    "INSERT INTO campaign_session_notes (session_id, at, kind, text) VALUES (?, ?, ?, ?)",
                    (session_id, now, *note),
                )
        return self.get(session_id)

    def approve_budget(self, session_id: int, usd: float) -> dict:
        """Robin godkänner ramen som sessionen har föreslagit. usd är summan han såg: har förslaget ändrats sedan
        dess godkänns inget."""
        with self._db(write=True) as db:
            row = self._row(db, session_id)
            self._check_open(row)
            wanted = row["budget_wanted_usd"]
            if wanted is None:
                raise SessionTaken(
                    "The campaign session has no cost frame that waits for approval."
                )
            if usd != wanted:
                raise SessionTaken(
                    f"The session now asks for {wanted:.2f} dollars. Nothing was approved."
                )
            self._save(db, session_id, {"budget_usd": wanted, "budget_wanted_usd": None})
        return self.get(session_id)

    def open_id(self, owner: str) -> int | None:
        """Ägarens öppna session, för ett anrop utan nummer. None när ägaren aldrig har öppnat någon. Är ägarens
        session stängd eller övertagen nekas anropet: annars skulle det gå utan ram."""
        with self._db() as db:
            rows = db.execute(
                "SELECT id FROM campaign_sessions WHERE owner = ? AND closed_at IS NULL", (owner,)
            ).fetchall()
            known = db.execute(
                "SELECT 1 FROM campaign_session_owners WHERE owner = ?", (owner,)
            ).fetchone()
        if len(rows) > 1:
            raise SessionTaken(
                "You have several open campaign sessions. Open the one you work with first "
                "(open_campaign_session)."
            )
        if known and not rows:
            raise SessionTaken(
                "Your campaign session is closed or taken over. Open your campaign again first "
                "(open_campaign_session). To do something other than the campaign, start a new Claude session."
            )
        return rows[0]["id"] if rows else None

    def enter(self, session_id: int, owner: str) -> None:
        """Ett skrivande anrop från sessionen: kontrollera ägaren och håll sessionen vid liv."""
        with self._db(write=True) as db:
            self._check_owner(self._row(db, session_id), owner)
            self._save(db, session_id, {"seen_at": self._stamp()})

    @staticmethod
    def _save(db: sqlite3.Connection, session_id: int, fields: dict) -> None:
        db.execute(
            f"UPDATE campaign_sessions SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
            (*fields.values(), session_id),
        )

    @staticmethod
    def _check_open(row: sqlite3.Row) -> None:
        if row["closed_at"] is not None:
            raise SessionTaken("The campaign session is closed.")

    def _check_owner(self, row: sqlite3.Row, owner: str) -> None:
        self._check_open(row)
        if row["owner"] != owner:
            raise SessionTaken(
                f"This session no longer has the campaign. It is taken by {self._holder(row)}."
            )

    def _checked(self, data: dict) -> dict:
        """Fälten i data som sparas på sessionen, kontrollerade. Fel ger ValueError."""
        fields: dict = {
            key: _text(data[key], key, limit)
            for key, limit in (
                ("profile", SHORT_MAX),
                *((platform, SHORT_MAX) for platform in ACCOUNTS),
                ("next_step", TEXT_MAX),
                ("waiting", TEXT_MAX),
            )
            if key in data
        }
        if fields.get("profile"):
            from .kanalpaket import check_profile  # här inne: den importerar mycket

            check_profile(self.settings, fields["profile"])
        if "step" in data:
            fields["step"] = _one_of(data["step"], "step", STEPS)
        if "budget_usd" in data:
            fields["budget_usd"] = _budget_usd(data["budget_usd"])
        return fields

    # ---------- konton ----------

    def _connected(self) -> dict[str, list[dict]]:
        """De kopplade kontona per plattform, som GET /campaign/accounts, och Instagram på samma form."""
        from .instagram import Instagram  # här inne: vägarna importerar mycket
        from .profiles_api import _connected

        known = _connected(self.settings)
        instagram = [
            {"id": key, "name": a.get("username"), "names": {key.lower(), str(a.get("username") or key).lower()}}
            for key, a in Instagram(self.settings).accounts().items()
        ]  # fmt: skip
        return {
            "tiktok": known["tiktok"],
            "youtube": known["youtube_shorts"],
            "instagram": instagram,
        }

    @staticmethod
    def _account(platform: str, value: str, connected: dict[str, list[dict]]) -> str:
        """Det kopplade kontots id. Ett konto som inte är kopplat än behåller sitt namn, utan @."""
        from .profiles_api import _resolve

        return _resolve(value.lstrip("@").strip(), connected[platform])["id"]

    def _check_locks(
        self, db: sqlite3.Connection, session_id: int, fields: dict, connected: dict
    ) -> None:
        """Profilen och kontona får inte finnas i en annan öppen session. Dess konton slås upp på nytt: ett namn
        som sparades innan kontot kopplades är samma konto som id:t."""
        others = db.execute(
            "SELECT * FROM campaign_sessions WHERE closed_at IS NULL AND id != ?", (session_id,)
        ).fetchall()
        for column in LOCKED:
            for other in others if fields.get(column) else ():
                theirs = other[column]
                if theirs and column in ACCOUNTS:
                    theirs = self._account(column, theirs, connected)
                if theirs and theirs.casefold() == fields[column].casefold():
                    raise SessionTaken(
                        f"The {column} {fields[column]} is taken by {self._holder(other)}."
                    )
