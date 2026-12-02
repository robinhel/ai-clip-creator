"""Återskapa vinnare: en gång per dygn blir aktiva kampanjers toppklipp i Content Rewards egna klipp.

Ett toppklipp med minst MIN_VIEWS visningar, en plats (location) i en lokal VOD och inget klipp med
"Förebild: <länk>" görs om ur vår egen VOD med efterlikna.run_one. Högst MAX_PER_DAY klipp per dygn för alla
kampanjer tillsammans. Klippen hamnar i To review; inget postas. Schemat (schedule._loop) startar daily i en
egen tråd när due säger att dygnets körning inte är gjord.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from collections.abc import Iterator
from datetime import UTC, datetime

from .budget import budget_from_settings
from .cliplog import ClipLog
from .config import Settings
from .profile import Profile, load_profile
from .scout import STOCKHOLM

log = logging.getLogger(__name__)

MIN_VIEWS = 10_000
MAX_PER_DAY = 3
STATE_FILE = "aterskapa_senast.json"  # dygnet (Stockholm) då daily senast startade


def _today(now: datetime | None) -> str:
    return (now or datetime.now(UTC)).astimezone(STOCKHOLM).date().isoformat()


def _state(settings: Settings) -> dict:
    try:
        state = json.loads((settings.data_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def due(settings: Settings, now: datetime | None = None) -> bool:
    """Sant när dygnets körning inte har startat än."""
    return _state(settings).get("day") != _today(now)


def _profiles(settings: Settings) -> list[Profile]:
    """Aktiva kampanjer med en Content Rewards-länk. Trasiga filer och filer som börjar med _ hoppas över."""
    profiles = []
    for path in sorted(settings.profiles_dir.glob("*.yaml")):
        if path.stem.startswith("_"):
            continue
        try:
            profile = load_profile(path.stem, settings.profiles_dir)
        except (SystemExit, Exception):  # en trasig kampanj stoppar inte de andra
            continue
        if profile.active and profile.content_rewards_url:
            profiles.append(profile)
    return profiles


def _same_page(a: str | None, b: str | None) -> bool:
    def norm(url: str | None) -> str:
        return (url or "").split("?")[0].split("#")[0].rstrip("/")

    return bool(norm(a)) and norm(a) == norm(b)


def _scout_views(settings: Settings, cr_url: str | None) -> dict[str, int]:
    """Visningarna per länk ur scoutens top_clips för kampanjen (färskare än listan). Tom utan scout."""
    try:
        with sqlite3.connect(settings.data_dir / "klipp.db") as db:
            rows = db.execute("SELECT data FROM scout_campaigns").fetchall()
    except sqlite3.Error:  # ingen scout än
        return {}
    clips = [clip for (raw,) in rows for clip in _scout_top_clips(raw, cr_url)]
    return {
        c["post_url"]: int(c["views"])
        for c in clips
        if c.get("post_url") and c.get("views") is not None
    }


def _scout_top_clips(raw: str, cr_url: str | None) -> list[dict]:
    """top_clips i en scoutrad när raden är kampanjen cr_url, annars en tom lista."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, dict) or not _same_page(data.get("cr_url"), cr_url):
        return []
    return [clip for clip in data.get("top_clips") or [] if isinstance(clip, dict)]


def _top(clips: list[dict], views: dict[str, int], clip_log: ClipLog) -> list[dict]:
    """Kampanjens toppklipp i Content Rewards över gränsen som inte är återskapade, flest visningar först."""
    from . import efterlikna

    found = [
        {**c, "views": views.get(str(c.get("url")), int(c.get("views") or 0))}
        for c in clips
        if c.get("source") == "content_rewards"
    ]
    done = efterlikna.models(clip_log)
    found = [c for c in found if c["views"] >= MIN_VIEWS and c["url"] not in done]
    return sorted(found, key=lambda c: -c["views"])


def _campaign_top(settings: Settings, profile: Profile, clip_log: ClipLog) -> list[dict]:
    """Kampanjens toppklipp att återskapa. Saknar ett av dem plats hämtas listan först med viral.collect."""
    from . import viral

    views = _scout_views(settings, profile.content_rewards_url)
    top = _top(viral.load(profile), views, clip_log)
    if any(not c.get("location") for c in top):
        top = _top(viral.collect(profile), views, clip_log)
    return [c for c in top if c.get("location")]


def _candidates(settings: Settings, clip_log: ClipLog) -> Iterator[tuple[Profile, dict]]:
    """Toppklippen att återskapa, kampanj för kampanj. En generator: listan för nästa kampanj läses först när
    den behövs. En kampanj vars lista inte går att läsa hoppas över."""
    for profile in _profiles(settings):
        try:
            top = _campaign_top(settings, profile, clip_log)
        except Exception:  # noqa: BLE001  nätet eller en trasig lista: nästa kampanj
            log.exception("Återskapa: listan för %s gick inte att läsa", profile.name)
            continue
        yield from ((profile, clip) for clip in top)


def _busy() -> bool:
    """Ett projekt körs (appens active_run_id, som versions_api kollar) eller en redigering har editor.lock.
    Appen läses ur sys.modules: daily körs i schemats tråd, utan request, och utan app (CLI) körs inget."""
    from . import editor

    app = getattr(sys.modules.get("clipsmith.api.app"), "app", None)
    running = getattr(getattr(app, "state", None), "active_run_id", None) is not None
    return running or editor.lock.locked()


def daily(settings: Settings, now: datetime | None = None) -> str:
    """Dygnets återskapande. Körs högst en gång per dygn: dygnet sparas före arbetet, så att ett fel eller en
    omstart inte ger en ny körning samma dygn. Saknar ett toppklipp över gränsen plats, hämtas kampanjens lista
    först med viral.collect (en gång per kampanj, eftersom daily körs en gång per dygn). Ett fel i en kampanj
    eller ett klipp stoppar inte de andra. Körs ett projekt eller en redigering väntar daily till nästa varv.
    Svarar med ett kort besked."""
    from . import efterlikna
    from .brain import Brain

    if not due(settings, now):
        return "Already done today."
    if _busy():  # dygnet räknas inte som gjort: schemat försöker igen nästa varv
        return "Waiting: a project or an edit is running."
    path = settings.data_dir / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"day": _today(now)}), encoding="utf-8")
    clip_log = ClipLog(settings.data_dir / "klipp.db")
    # utan nyckel blir en replik ur transkriptet titeln
    brain = Brain(settings, budget_from_settings(settings))
    made: list[str] = []
    for profile, clip in _candidates(settings, clip_log):
        if len(made) >= MAX_PER_DAY:
            break
        try:
            clip_id = efterlikna.run_one(settings, clip_log, profile, clip, brain=brain)
        except (Exception, SystemExit):  # SystemExit: så stannar efterlikna, med en text
            log.exception("Återskapa: %s gick inte att göra om", clip.get("url"))
            clip_id = None
        if clip_id is not None:
            made.append(f"#{clip_id} ({profile.name})")
    return f"Recreated {len(made)} top clips" + (f": {', '.join(made)}." if made else ".")
