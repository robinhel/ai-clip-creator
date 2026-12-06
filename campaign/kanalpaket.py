"""Kanalpaket: en YouTube-kanal med valfritt ett TikTok- och ett Instagram-konto, som postar samma klipp.

Paketen sparas i tabellen channel_packs i klipp.db. Ett nytt konto värms upp: det blir redo ett antal dagar
efter sitt startdatum (READY_DAYS). Inget statusfält, redo räknas fram ur datumet.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta

from . import schedule
from .config import Settings
from .instagram import Instagram
from .profile import load_profile
from .schedule import NAMES, Schedule, ScheduleError
from .scout import STOCKHOLM
from .tiktok import TikTok
from .youtube import YouTube

PACK_PLATFORMS = ("youtube", "tiktok", "instagram")  # i paketets ordning
READY_DAYS = {
    "youtube": 0,
    "tiktok": 1,
    "instagram": 5,
}  # dag 1, dag 2 och dag 6 räknat från startdatumet
DEFAULT_TIMES = ("11:00", "14:00", "17:00", "20:00")  # efter paketens ordning i kampanjen
SOURCES: dict[str, type[YouTube] | type[TikTok] | type[Instagram]] = {
    "youtube": YouTube,
    "tiktok": TikTok,
    "instagram": Instagram,
}
TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
NAME_MAX = 80
START_MAX_DAYS = 365  # längre fram ger datum som inte går att räkna med (9999-12-28 gav 500)


class PackMissing(Exception):
    """Paketet finns inte. Vägarna svarar 404."""


def check_profile(settings: Settings, name: str) -> None:
    """Bara namn bland kampanjernas filer, så att namnet aldrig blir en sökväg."""
    from .api import _profile_names  # här inne: api importerar mycket, annars en cirkulär import

    if name not in _profile_names(settings):
        raise ValueError("The campaign does not exist.")


def today() -> date:
    """Den svenska dagen just nu. schedule._now går att byta i tester."""
    return schedule._now().astimezone(STOCKHOLM).date()


def parse_date(value: str, field: str = "date") -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a date like 2026-12-24.") from None


class Packs:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.schedule = Schedule(settings)  # skapar klipp.db och scheduled_posts
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS channel_packs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT NOT NULL, name TEXT NOT NULL, post_time TEXT,
                youtube TEXT, tiktok TEXT, instagram TEXT, youtube_start TEXT, tiktok_start TEXT,
                instagram_start TEXT, created TEXT)""")

    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with contextlib.closing(sqlite3.connect(self.schedule.db_path)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def _view(self, row: sqlite3.Row) -> dict:
        pack = dict(row)
        pack.pop("created")
        now = today()
        pack["accounts"] = []
        for platform in PACK_PLATFORMS:
            if pack[platform]:
                start = date.fromisoformat(pack[f"{platform}_start"])
                ready_on = start + timedelta(days=READY_DAYS[platform])
                pack["accounts"].append(
                    {
                        "platform": platform,
                        "account": pack[platform],
                        "label": self.schedule.label(platform, pack[platform]),
                        "start": start.isoformat(),
                        "ready_on": ready_on.isoformat(),
                        "ready": ready_on <= now,
                    }
                )
        return pack

    def list(self, profile: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM channel_packs WHERE profile = ? ORDER BY id", (profile,)
            ).fetchall()
        return [self._view(row) for row in rows]

    def get(self, pack_id: int) -> dict:
        with self._db() as db:
            row = db.execute("SELECT * FROM channel_packs WHERE id = ?", (pack_id,)).fetchone()
        if row is None:
            raise PackMissing("The channel pack does not exist.")
        return self._view(row)

    def create(self, profile: str, data: dict) -> dict:
        check_profile(self.settings, profile)
        try:
            load_profile(profile, self.settings.profiles_dir)
        except SystemExit:
            raise ValueError("The campaign does not exist.") from None
        pack = {
            "name": None,
            "post_time": DEFAULT_TIMES[len(self.list(profile)) % len(DEFAULT_TIMES)],
            **{key: None for p in PACK_PLATFORMS for key in (p, f"{p}_start")},
        }
        pack = self._checked(profile, pack, data)
        with self._db() as db:
            pack_id = db.execute(
                f"INSERT INTO channel_packs (profile, {', '.join(pack)}, created) "
                f"VALUES (?, {', '.join('?' * len(pack))}, ?)",
                (profile, *pack.values(), schedule._iso(schedule._now())),
            ).lastrowid
        assert pack_id is not None
        return self.get(pack_id)

    def update(self, pack_id: int, data: dict) -> dict:
        old = self.get(pack_id)
        pack = {
            key: old[key]
            for key in (
                "name",
                "post_time",
                *(k for p in PACK_PLATFORMS for k in (p, f"{p}_start")),
            )
        }
        for (
            platform
        ) in PACK_PLATFORMS:  # ett nytt konto börjar värmas upp i dag, om inget startdatum anges
            changed = data.get(platform, old[platform]) != old[platform]
            if changed and f"{platform}_start" not in data:
                pack[f"{platform}_start"] = None
        pack = self._checked(old["profile"], pack, data, old)
        with self._db() as db:
            db.execute(
                f"UPDATE channel_packs SET {', '.join(f'{k} = ?' for k in pack)} WHERE id = ?",
                (*pack.values(), pack_id),
            )
        return self.get(pack_id)

    def delete(self, pack_id: int) -> None:
        """Schemalagda inlägg ligger kvar."""
        with self._db() as db:
            if not db.execute("DELETE FROM channel_packs WHERE id = ?", (pack_id,)).rowcount:
                raise PackMissing("The channel pack does not exist.")

    def _checked(self, profile: str, pack: dict, data: dict, old: dict | None = None) -> dict:
        """Paketet med ändringarna i data, kontrollerat. Fel ger ValueError med text för webben. Vid en ändring
        (old) kontrolleras bara de konton som byttes."""
        pack = {**pack, **{key: data[key] for key in pack if key in data}}
        pack["name"] = (pack["name"] or "").strip()
        if not pack["name"]:
            raise ValueError("Give the channel pack a name.")
        if len(pack["name"]) > NAME_MAX:
            raise ValueError(f"The name can be at most {NAME_MAX} characters.")
        if not TIME.fullmatch(pack["post_time"] or ""):
            raise ValueError("post_time must be a time like 11:00 (HH:MM).")
        if not pack["youtube"]:
            raise ValueError("A channel pack needs a YouTube channel.")
        for platform in PACK_PLATFORMS:
            start = f"{platform}_start"
            if not pack[platform]:
                pack[start] = None
                continue
            pack[start] = (
                parse_date(pack[start], start).isoformat() if pack[start] else today().isoformat()
            )
            if date.fromisoformat(pack[start]) > today() + timedelta(days=START_MAX_DAYS):
                raise ValueError("The start date can be at most a year ahead.")
            if old is None or pack[platform] != old[platform]:
                self._check_account(profile, platform, pack[platform])
        with self._db() as db:  # en YouTube-kanal finns i ett paket, i alla kampanjer
            other = db.execute(
                "SELECT name FROM channel_packs WHERE youtube = ? AND id IS NOT ?",
                (pack["youtube"], old and old["id"]),
            ).fetchone()
        if other:
            raise ValueError(f"This YouTube channel is already in the pack {other['name']}.")
        return pack

    def _check_account(self, profile: str, platform: str, account: str) -> None:
        """Kontot måste vara kopplat och gå att använda, och finnas i kampanjens kontolista om den har en."""
        source = SOURCES[platform]
        accounts = source(self.settings).accounts()
        if account not in accounts:
            raise ValueError(
                f"The {NAMES[platform][1]} account is not connected. Connect it under Settings first."
            )
        if not source.connected(accounts[account]):
            raise ValueError(
                f"The {NAMES[platform][1]} account needs a new login. Log in again under Settings."
            )
        try:  # samma regel som schemat
            self.schedule.check_account(
                {"profile": profile}, platform, account, schedule._now(), counts=False
            )
        except ScheduleError as error:
            raise ValueError(str(error)) from None
