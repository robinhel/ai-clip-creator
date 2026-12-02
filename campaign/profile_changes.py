"""Loggen över appens egna ändringar i kampanjerna: tabellen profile_changes i klipp.db. Värden sparas som JSON.

Bara profiles_api.save_change och undo_change skriver här (beslut 18: allt går samma väg).
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

STATUSES = (
    "active",
    "undone",
    "changed_by_you",
    "replaced",
)  # replaced: en nyare ändring av samma nyckel


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ProfileChanges:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:  # inte PRAGMA user_version: den hör till cliplog
            db.execute("""CREATE TABLE IF NOT EXISTS profile_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT, key TEXT, old_value TEXT, new_value TEXT,
                why TEXT, at TEXT, undone_at TEXT, status TEXT NOT NULL DEFAULT 'active')""")

    @contextlib.contextmanager
    def _db(self):
        with contextlib.closing(sqlite3.connect(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    @staticmethod
    def _view(row: sqlite3.Row) -> dict:
        change = {k: row[k] for k in ("id", "key", "why", "at", "undone_at", "status")}
        change["old_value"] = json.loads(row["old_value"])
        change["new_value"] = json.loads(row["new_value"])
        return change

    def add(self, profile: str, key: str, old: object, new: object, why: str) -> int:
        """Ny rad. Äldre aktiva rader för samma nyckel och kampanj får status replaced."""
        with self._db() as db:
            db.execute(
                "UPDATE profile_changes SET status = 'replaced' WHERE profile = ? AND key = ? AND status = 'active'",
                (profile, key),
            )
            cursor = db.execute(
                "INSERT INTO profile_changes (profile, key, old_value, new_value, why, at) VALUES (?, ?, ?, ?, ?, ?)",
                (profile, key, json.dumps(old), json.dumps(new), why, now_iso()),
            )
            return int(cursor.lastrowid or 0)

    def get(self, profile: str, change_id: int) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT * FROM profile_changes WHERE id = ? AND profile = ?", (change_id, profile)
            ).fetchone()
        return self._view(row) if row else None

    def list(self, profile: str) -> list[dict]:
        """Kampanjens ändringar, nyast först."""
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM profile_changes WHERE profile = ? ORDER BY id DESC", (profile,)
            )
            return [self._view(row) for row in rows]

    def mark(self, change_id: int, status: str) -> None:
        """Ny status efter Ångra. undone får tiden i undone_at."""
        if status not in STATUSES:
            raise ValueError(f"Unknown status {status!r}.")
        with self._db() as db:
            db.execute(
                "UPDATE profile_changes SET status = ?, undone_at = ? WHERE id = ?",
                (status, now_iso() if status == "undone" else None, change_id),
            )
