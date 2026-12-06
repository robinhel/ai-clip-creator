"""Ögonblicken från läget "Visa ögonblicken": Claudes valda klipp, sparade i klipp.db i stället för att klippas.
Robin väljer själv vilka som blir klipp (moments_api.py). Picken sparas hel, så att klippet blir exakt det
Claude valde.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from clipsmith.llm.base import ClipPick, subscores
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.selection.selector import PickResult

TABLE = """CREATE TABLE IF NOT EXISTS moments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, vod_id TEXT, start_s REAL, end_s REAL, score INTEGER,
    signals TEXT, subscores TEXT, title TEXT, reason TEXT, quote TEXT, source TEXT, status TEXT,
    clip_id INTEGER, problem TEXT, pick TEXT, updated TEXT, why TEXT)"""
QUOTE_CHARS = 160
PUBLIC = (
    "id",
    "run_id",
    "vod_id",
    "start_s",
    "end_s",
    "score",
    "title",
    "reason",
    "quote",
    "source",
    "status",
    "clip_id",
    "problem",
)
INTERRUPTED = "Interrupted. Try again."


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def shares(candidate: CandidateMoment) -> dict[str, float]:
    """Andel per signal, 0-1: värdet delat med summan. Utan värden (före fas 0): lika över källorna."""
    total = sum(candidate.signal_scores.values())
    if total > 0:
        return {name: value / total for name, value in candidate.signal_scores.items()}
    sources = list(dict.fromkeys(candidate.sources))
    return {name: 1 / len(sources) for name in sources}


def quote(transcript: Transcript | None, start: float, end: float) -> str:
    """Det som sägs mellan start och slut, kort."""
    if transcript is None:
        return ""
    text = " ".join(
        " ".join(s.text.split()) for s in transcript.segments if s.start < end and s.end > start
    )
    return text if len(text) <= QUOTE_CHARS else text[: QUOTE_CHARS - 1] + "…"


def pick_result(row: dict) -> PickResult:
    """Den sparade picken, som clipsmith gav den."""
    saved = json.loads(row["pick"])
    return PickResult(
        candidate=CandidateMoment(**saved["candidate"]),
        pick=ClipPick.from_dict(saved["pick"]),
        webcam_rect=saved["pick"].get("webcam_rect"),
    )


def public(row: dict, has_video: bool, clip_status: str | None = None) -> dict:
    """Ett ögonblick som webben läser det (kontraktet i planen för fas 1). clip_status: klippets status i
    klipploggen, så att webben kan länka till rätt flik i kön."""
    return {
        **{key: row[key] for key in PUBLIC},
        "clip_status": clip_status,
        "signals": json.loads(row["signals"] or "{}"),
        "subscores": json.loads(row["subscores"]) if row["subscores"] else None,
        "has_video": has_video,
        "why": json.loads(
            row["why"] or "[]"
        ),  # kort text per signal (explain.py), tom för äldre ögonblick
    }


def _insert(
    db: sqlite3.Connection,
    run_id: int | None,
    vod_id: str,
    picks: list[PickResult],
    transcript: Transcript | None,
    source: str,
    whys: list[list[str]] | None,
) -> list[int]:
    ids = []
    for n, result in enumerate(picks):
        pick = result.pick
        grades = subscores(pick.to_dict())
        row = (
            run_id,
            vod_id,
            pick.start_offset_s,
            pick.end_offset_s,
            pick.score,
            json.dumps(shares(result.candidate)),
            json.dumps(grades) if grades else None,
            pick.title,
            pick.reason,
            quote(transcript, pick.start_offset_s, pick.end_offset_s),
            source,
            json.dumps(result.to_dict(), ensure_ascii=False),
            _now(),
            json.dumps(whys[n]) if whys else None,
        )
        cursor = db.execute(
            """INSERT INTO moments (run_id, vod_id, start_s, end_s, score, signals, subscores, title, reason,
                          quote, source, status, pick, updated, why)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ny', ?, ?, ?)""",
            row,
        )
        ids.append(cursor.lastrowid or 0)  # aldrig None efter INSERT
    return ids


class Moments:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        with self._db() as db:
            db.execute(TABLE)
            if "why" not in {row[1] for row in db.execute("PRAGMA table_info(moments)")}:
                db.execute("ALTER TABLE moments ADD COLUMN why TEXT")  # fas 1:s tabell

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return db

    def add(
        self,
        run_id: int | None,
        vod_id: str,
        picks: list[PickResult],
        transcript: Transcript | None,
        source: str = "auto",
        whys: list[list[str]] | None = None,
    ) -> list[int]:
        """Spara picks som ögonblick med status ny. Tiderna är picks egna: sekunder i hela VOD:en. source: auto
        (urvalet), sok (sökningen) eller manuell (Robins eget). whys: förklaringen per pick (explain.why). Ger de
        nya id:na."""
        with self._db() as db:
            return _insert(db, run_id, vod_id, picks, transcript, source, whys)

    def replace_auto(
        self,
        run_id: int | None,
        vod_id: str,
        picks: list[PickResult],
        transcript: Transcript | None,
        whys: list[list[str]] | None = None,
    ) -> list[int]:
        """Urvalets slutliga ögonblick i stället för de som sparades under valet (kalibreringen ändrar poäng och
        tider). Raderna från sökningen och Robins egna rörs inte. En transaktion: listan blir aldrig halv."""
        with self._db() as db:
            db.execute(
                "DELETE FROM moments WHERE run_id IS ? AND vod_id = ? AND source = 'auto'", (run_id, vod_id)
            )
            return _insert(db, run_id, vod_id, picks, transcript, "auto", whys)

    def of_run(self, run_id: int) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM moments WHERE run_id = ? ORDER BY start_s, id", (run_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, moment_id: int) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM moments WHERE id = ?", (moment_id,)).fetchone()
        return dict(row) if row else None

    def count(self, run_id: int) -> int:
        with self._db() as db:
            return db.execute(
                "SELECT COUNT(*) FROM moments WHERE run_id = ?", (run_id,)
            ).fetchone()[0]

    def update(self, moment_ids: list[int], **fields: object) -> None:
        names = ", ".join(f"{key} = ?" for key in fields)
        with self._db() as db:
            db.executemany(
                f"UPDATE moments SET {names}, updated = ? WHERE id = ?",
                [(*fields.values(), _now(), moment_id) for moment_id in moment_ids],
            )

    def fail_interrupted(self) -> None:
        """Vid serverstart: en klippning som dog med servern lämnar ögonblicken som vald. De blir ny igen."""
        with self._db() as db:
            db.execute(
                "UPDATE moments SET status = 'ny', problem = ?, updated = ? WHERE status = 'vald'",
                (INTERRUPTED, _now()),
            )

    def clip_statuses(self, clip_ids: list[int]) -> dict[int, str]:
        """Klippens status i klipploggen. Klipploggens tabell clips finns (ClipLog skapar den)."""
        marks = ", ".join("?" * len(clip_ids))
        with self._db() as db:
            rows = db.execute(f"SELECT id, status FROM clips WHERE id IN ({marks})", clip_ids)
            return {row["id"]: row["status"] for row in rows}

    def for_profile(self, profile: str, statuses: tuple[str, ...]) -> list[dict]:
        """Kampanjens ögonblick med någon av statusarna, senast ändrade först. Kampanjen står på körningen."""
        marks = ", ".join("?" * len(statuses))
        with self._db() as db:
            rows = db.execute(
                f"""SELECT m.* FROM moments m JOIN runs r ON r.run_id = m.run_id
                                  WHERE r.profile = ? AND m.status IN ({marks})
                                  ORDER BY m.updated DESC, m.id DESC""",
                (profile, *statuses),
            ).fetchall()
        return [dict(row) for row in rows]
