"""Robins egen erfarenhet av en arrangör: betalda, nekade och obetalda inlägg, och om han är avstängd.

Betalda och obetalda räknas ur posts för klipp i profiler med scout_ref för arrangören (B17).
Nekade och avstängd skriver Robin själv i scoutens lista, i tabellen scout_organizers.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import yaml

from .config import Settings

BRAND = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
UNPAID_AFTER = timedelta(days=30)
TABLE = """CREATE TABLE IF NOT EXISTS scout_organizers (
    brand TEXT PRIMARY KEY, banned INTEGER NOT NULL DEFAULT 0, rejected INTEGER NOT NULL DEFAULT 0, updated TEXT)"""


@contextlib.contextmanager
def _db(settings: Settings) -> Iterator[sqlite3.Connection]:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(settings.data_dir / "klipp.db")) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute(TABLE)
            yield db


def profile_refs(settings: Settings) -> dict[str, str]:
    """Profilens namn till dess scout_ref, för profiler som har en."""
    refs = {}
    for path in sorted(settings.profiles_dir.glob("[!_]*.yaml")):
        try:
            ref = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("scout_ref")
        except (OSError, yaml.YAMLError, AttributeError):  # en trasig profil hoppas över
            continue
        if isinstance(ref, str):
            refs[path.stem] = ref
    return refs


def _profile_brands(settings: Settings) -> dict[str, str]:
    """Profilens namn till arrangören, för profiler med scout_ref."""
    return {
        name: ref.split("/", 1)[0] for name, ref in profile_refs(settings).items() if "/" in ref
    }


def own_brands(settings: Settings) -> set[str]:
    """Arrangörer som Robin har en profil för."""
    return set(_profile_brands(settings).values())


def _empty() -> dict:
    return {"paid": 0, "rejected": 0, "unpaid": 0, "banned": False}


def experience(settings: Settings) -> dict[str, dict]:
    """Per arrangör: betalda, nekade, obetalda och avstängd. Bara arrangörer där något finns."""
    brands = _profile_brands(settings)
    cutoff = (datetime.now(UTC) - UNPAID_AFTER).isoformat(timespec="seconds")
    found: dict[str, dict] = {}
    with _db(settings) as db:
        try:
            rows = db.execute(
                "SELECT c.profile, p.status, p.created FROM posts p "
                "JOIN clips c ON c.id = p.clip_id WHERE p.status IN ('betald', 'inskickad', 'analytics_inskickad')"
            ).fetchall()
        except sqlite3.OperationalError:  # en tom databas har inga clips eller posts än
            rows = []
        for row in rows:
            brand = brands.get(row["profile"])
            if not brand:
                continue
            if row["status"] == "betald":
                found.setdefault(brand, _empty())["paid"] += 1
            elif row["created"] and row["created"] < cutoff:  # updated ändras när visningar sparas
                found.setdefault(brand, _empty())["unpaid"] += 1
        for row in db.execute("SELECT brand, banned, rejected FROM scout_organizers"):
            entry = found.setdefault(row["brand"], _empty())
            entry["rejected"], entry["banned"] = row["rejected"], bool(row["banned"])
    return {
        brand: e
        for brand, e in found.items()
        if e["banned"] or e["paid"] or e["rejected"] or e["unpaid"]
    }


def save(
    settings: Settings, brand: str, *, banned: bool | None = None, rejected: int | None = None
) -> dict:
    """Spara det Robin skriver om en arrangör. Det som är None ändras inte."""
    if not BRAND.fullmatch(brand or ""):
        raise ValueError("Unknown organizer.")
    if rejected is not None and rejected < 0:
        raise ValueError("Rejected cannot be below 0.")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with _db(settings) as db:
        db.execute(
            "INSERT OR IGNORE INTO scout_organizers (brand, updated) VALUES (?, ?)", (brand, now)
        )
        if banned is not None:
            db.execute(
                "UPDATE scout_organizers SET banned = ?, updated = ? WHERE brand = ?",
                (int(banned), now, brand),
            )
        if rejected is not None:
            db.execute(
                "UPDATE scout_organizers SET rejected = ?, updated = ? WHERE brand = ?",
                (rejected, now, brand),
            )
    return experience(settings).get(brand, _empty())
