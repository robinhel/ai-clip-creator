"""Visningar för Robins postade klipp, en gång per dygn, så att lärandet ser hur klippen gick.

TikTok läses offentligt med yt-dlp. YouTube Shorts läses med YouTube Data API och den inloggning som
youtube.py har, och med yt-dlp om ingen kanal är kopplad eller API:t inte svarar. Instagram hoppas över.
Blockerar TikTok yt-dlp läses visningarna med Apify, inom Apify-spärren och appens budget. Inga Claude-anrop.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .cliplog import ClipLog
from .config import Settings
from .scout import STOCKHOLM
from .youtube import YouTube

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=30)
TIMEOUT_S = 60
LAST_FILE = "visningar_senast.txt"  # dygnets hämtning (JSON): datumet i Stockholm, försök, senaste start, puls, läge
MAX_TRIES = 3  # försök per dygn när inget gick att läsa, till exempel vid ett nätavbrott
RETRY_GAP = timedelta(minutes=10)
STALE_RUN = timedelta(minutes=15)  # running så länge: appen startades om mitt i hämtningen
EARLY_FILE = "visningar_tidigt.txt"  # senaste starten av den tidiga mätningen (UTC)
EARLY_GAP = timedelta(minutes=10)
EARLY_MARKS = (
    timedelta(hours=1),
    timedelta(hours=3),
)  # en mätning när inlägget är minst så gammalt
EARLY_MAX = timedelta(hours=4)
YTDLP_KEYS = {
    "views": "view_count",
    "likes": "like_count",
    "comments": "comment_count",
    "shares": "repost_count",
}
_VIDEO_ID = re.compile(r"(?:shorts/|youtu\.be/|[?&]v=)([\w-]{11})")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def video_id(url: str) -> str | None:
    match = _VIDEO_ID.search(url or "")
    return match.group(1) if match else None


def _ytdlp(url: str) -> dict:
    """Siffrorna som yt-dlp läser på den offentliga sidan. JSON står på sista raden, varningar före."""
    # "--": en länk som börjar med - blir aldrig en flagga
    cmd = ["--skip-download", "--dump-json", "--no-warnings", "--no-playlist", "--", url]
    done = subprocess.run(
        [sys.executable, "-m", "yt_dlp", *cmd],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
    )
    if done.returncode != 0:
        raise RuntimeError(
            done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "yt-dlp failed"
        )
    lines = done.stdout.strip().splitlines()
    info = json.loads(lines[-1]) if lines else {}
    return {key: info.get(name) for key, name in YTDLP_KEYS.items()}


def _read(settings: Settings, post: dict, apify: bool = True) -> dict:
    """apify=False: aldrig Apify-reserven, som kostar pengar (den tidiga mätningen)."""
    if post["platform"] == "youtube_shorts":
        vid = video_id(post["url"])
        if vid:
            try:
                return YouTube(settings).statistics(vid, post["account"])
            except Exception as error:  # API:t kan fela på många sätt; yt-dlp är reserven
                log.info(
                    "YouTube-API:t gav inga siffror för inlägg %s (%s), provar yt-dlp",
                    post["id"],
                    _one_line(error),
                )
    try:
        return _ytdlp(post["url"])
    except RuntimeError as blocked:
        if not apify or post["platform"] != "tiktok" or "blocked" not in str(blocked).lower():
            raise
        from . import samling  # samling leder via viral tillbaka till schedule

        try:
            return {"views": samling.apify_views(settings, post["url"])}
        except Exception as error:  # Stopped, BudgetExceeded, nätfel: båda felen loggas
            raise RuntimeError(f"{_one_line(blocked)} Apify: {_one_line(error)}") from error


def _better(post: dict, new: dict) -> dict:
    """Bara siffror som är större än de sparade: ett fel ska aldrig sudda ut en siffra, och ett lika värde ger
    ingen ny rad i post_views. Ett flyttal blir ett heltal."""
    numbers = {key: int(value) for key, value in new.items() if isinstance(value, int | float)}
    return {key: value for key, value in numbers.items() if post[key] is None or value > post[key]}


def _created(post: dict) -> datetime | None:
    try:
        moment = datetime.fromisoformat(post["created"])
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _wanted(post: dict, now: datetime) -> bool:
    """TikTok och YouTube med en länk, yngre än MAX_AGE."""
    created = _created(post)
    return (
        post["platform"] in ("tiktok", "youtube_shorts")
        and bool(post["url"])
        and created is not None
        and now - created <= MAX_AGE
    )


def fetch(settings: Settings, now: datetime | None = None) -> tuple[int, int]:
    """Hämta siffror för TikTok- och YouTube-inlägg yngre än 30 dagar. Ett fel för ett inlägg loggas och hoppas
    över. Svarar med (försökta, lästa) och sparar dem för claim_today."""
    began = _utcnow()
    now = now or began
    clips = ClipLog(settings.data_dir / "klipp.db")
    tried = read = saved = 0
    for post in clips.posts():
        if not _wanted(post, now):
            continue
        if not post["url"].startswith("https://"):
            log.warning("Inlägg %s har ingen https-länk och hoppas över", post["id"])
            continue
        tried += 1
        try:
            new = _read(settings, post)
            read += 1
            # läs om inlägget: Robin kan ha skrivit in en högre siffra medan yt-dlp läste
            fields = _better(clips.get_post(post["id"]), new)
            if fields:
                clips.update_post(post["id"], **fields)
                saved += 1
        # blockerat, borttaget (get_post och update_post ger SystemExit), nätfel eller trasig JSON
        except (Exception, SystemExit) as error:
            log.warning(
                "Visningarna för inlägg %s gick inte att hämta: %s", post["id"], _one_line(error)
            )
        _pulse(settings, now + (_utcnow() - began))
    log.info("Visningar: %s försökta, %s lästa, %s uppdaterade", tried, read, saved)
    _finish(settings, failed=tried > 0 and read == 0)
    return tried, read


def _one_line(error: BaseException) -> str:
    return " ".join(str(error).split()) or type(error).__name__


def _state(settings: Settings) -> dict:
    try:
        state = json.loads((settings.data_dir / LAST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save_state(settings: Settings, state: dict) -> None:
    path = settings.data_dir / LAST_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{LAST_FILE}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(json.dumps(state))
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _pulse(settings: Settings, moment: datetime) -> None:
    """Hämtningen lever: en lång hämtning ska inte räknas som död efter STALE_RUN."""
    state = _state(settings)
    if state.get("state") == "running":
        _save_state(settings, {**state, "alive": moment.isoformat()})


def _finish(settings: Settings, failed: bool) -> None:
    state = _state(settings)
    if state:
        _save_state(settings, {**state, "state": "failed" if failed else "done"})


def _retry(state: dict, now: datetime) -> int | None:
    """Försökets nummer när dygnets hämtning ska göras om, annars None."""
    try:
        last = datetime.fromisoformat(state["last"])
        tries = int(state["tries"])
        alive = datetime.fromisoformat(state.get("alive") or state["last"])
    except (KeyError, TypeError, ValueError):
        return None
    stale = state.get("state") == "running" and now - alive >= STALE_RUN
    failed = state.get("state") == "failed" or stale
    if not failed or tries >= MAX_TRIES or now - last < RETRY_GAP:
        return None
    return tries + 1


def claim_today(settings: Settings, now: datetime | None = None) -> bool:
    """Sant när en hämtning ska starta: första gången ett nytt dygn (Stockholm), eller igen när inget gick att
    läsa förra gången (state failed), högst MAX_TRIES gånger per dygn och tidigast RETRY_GAP efter förra
    starten. Försöket sparas före hämtningen, så att en omstart eller ett fel inte ger en ny hämtning var
    30:e sekund. Pågår hämtningen (state running) startar ingen ny, men running äldre än STALE_RUN räknas
    som failed: appen startades om mitt i hämtningen."""
    now = now or _utcnow()
    today = now.astimezone(STOCKHOLM).date().isoformat()
    state = _state(settings)
    if state.get("day") == today:
        tries = _retry(state, now)
        if tries is None:
            return False
        state = {"day": today, "tries": tries}
    else:
        state = {"day": today, "tries": 1}
    _save_state(settings, {**state, "last": now.isoformat(), "state": "running"})
    return True


# ---------- tät mätning de första timmarna (vinnare.check läser den) ----------


def claim_early(settings: Settings, now: datetime | None = None) -> bool:
    """Sant högst var EARLY_GAP. Starten sparas före mätningen, så att en omstart inte ger en ny var 30:e sekund."""
    now = now or _utcnow()
    path = settings.data_dir / EARLY_FILE
    try:
        last = datetime.fromisoformat(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        last = None
    if last is not None and timedelta(0) <= now - last < EARLY_GAP:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(now.isoformat(), encoding="utf-8")
    return True


def _early_due(post: dict, history: list, now: datetime) -> bool:
    """YouTube eller TikTok, mellan 1 och 4 timmar gammalt, och ingen sparad mätning efter dess senaste gräns."""
    created = _created(post)
    if not _wanted(post, now) or not post["url"].startswith("https://") or created is None:
        return False
    age = now - created
    if not EARLY_MARKS[0] <= age <= EARLY_MAX:
        return False
    mark = created + max(m for m in EARLY_MARKS if m <= age)
    return not any(datetime.fromisoformat(at).astimezone(UTC) >= mark for _, at in history)


def fetch_early(settings: Settings, now: datetime | None = None) -> str:
    """Mät YouTube- och TikTok-inlägg en gång när de är minst 1 timme och en gång när de är minst 3 timmar
    gamla, högst 4 timmar. Bara gratis vägar: YouTube-API:t och yt-dlp, aldrig Apify. En lika siffra sparas som
    en ny rad i post_views, så att farten får sin punkt. En lägre sparas inte. Ett fel loggas och hoppas över."""
    now = now or _utcnow()
    clips = ClipLog(settings.data_dir / "klipp.db")
    tried = saved = 0
    for post in clips.posts():
        if not _early_due(post, clips.views_history(post["id"]), now):
            continue
        tried += 1
        try:
            new = _read(settings, post, apify=False)
            current = clips.get_post(post["id"])
            fields = _better(current, new)
            views = new.get("views")
            if isinstance(views, int | float) and int(views) == current["views"]:
                fields["views"] = int(views)
            if fields:
                clips.update_post(post["id"], **fields)
                saved += 1
        except (Exception, SystemExit) as error:  # som i fetch: blockerat, borttaget, nätfel
            log.warning("Tidig mätning av inlägg %s gick inte: %s", post["id"], _one_line(error))
    return f"Tidig mätning: {tried} försökta, {saved} sparade"
