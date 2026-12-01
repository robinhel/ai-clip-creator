"""Visningar för Robins postade klipp, en gång per dygn, så att lärandet ser hur klippen gick.

TikTok läses offentligt med yt-dlp. YouTube Shorts läses med YouTube Data API och den inloggning som
youtube.py har, och med yt-dlp om ingen kanal är kopplad eller API:t inte svarar. Instagram hoppas över.
Inga Claude-anrop, inget kostar.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta

from .cliplog import ClipLog
from .config import Settings
from .scout import STOCKHOLM
from .youtube import YouTube

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=30)
TIMEOUT_S = 60
LAST_FILE = "visningar_senast.txt"  # dygnets hämtning (JSON): datumet i Stockholm, försök, senaste start, läge
MAX_TRIES = 3  # försök per dygn när inget gick att läsa, till exempel vid ett nätavbrott
RETRY_GAP = timedelta(minutes=10)
STALE_RUN = timedelta(minutes=15)  # running så länge: appen startades om mitt i hämtningen
YTDLP_KEYS = {
    "views": "view_count",
    "likes": "like_count",
    "comments": "comment_count",
    "shares": "repost_count",
}
_VIDEO_ID = re.compile(r"(?:shorts/|youtu\.be/|[?&]v=)([\w-]{11})")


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


def _read(settings: Settings, post: dict) -> dict:
    if post["platform"] == "youtube_shorts":
        vid = video_id(post["url"])
        if vid:
            try:
                return YouTube(settings).statistics(vid, post["account"])
            except Exception as error:  # API:t kan fela på många sätt; yt-dlp är reserven
                log.info(
                    "YouTube-API:t gav inga siffror för inlägg %s (%s), provar yt-dlp",
                    post["id"],
                    error,
                )
    return _ytdlp(post["url"])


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


def fetch(settings: Settings, now: datetime | None = None) -> tuple[int, int]:
    """Hämta siffror för TikTok- och YouTube-inlägg yngre än 30 dagar. Ett fel för ett inlägg loggas och hoppas
    över. Svarar med (försökta, lästa) och sparar dem för claim_today."""
    now = now or datetime.now(UTC)
    clips = ClipLog(settings.data_dir / "klipp.db")
    tried = read = saved = 0
    for post in clips.posts():
        created = _created(post)
        if (
            post["platform"] not in ("tiktok", "youtube_shorts")
            or not post["url"]
            or created is None
            or now - created > MAX_AGE
        ):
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
    path.write_text(json.dumps(state), encoding="utf-8")


def _finish(settings: Settings, failed: bool) -> None:
    state = _state(settings)
    if state:
        _save_state(settings, {**state, "state": "failed" if failed else "done"})


def claim_today(settings: Settings, now: datetime | None = None) -> bool:
    """Sant när en hämtning ska starta: första gången ett nytt dygn (Stockholm), eller igen när inget gick att
    läsa förra gången (state failed), högst MAX_TRIES gånger per dygn och tidigast RETRY_GAP efter förra
    starten. Försöket sparas före hämtningen, så att en omstart eller ett fel inte ger en ny hämtning var
    30:e sekund. Pågår hämtningen (state running) startar ingen ny, men running äldre än STALE_RUN räknas
    som failed: appen startades om mitt i hämtningen."""
    now = now or datetime.now(UTC)
    today = now.astimezone(STOCKHOLM).date().isoformat()
    state = _state(settings)
    if state.get("day") == today:
        try:
            last = datetime.fromisoformat(state["last"])
            tries = int(state["tries"])
        except (KeyError, TypeError, ValueError):
            return False
        stale = state.get("state") == "running" and now - last >= STALE_RUN
        failed = state.get("state") == "failed" or stale
        if not failed or tries >= MAX_TRIES or now - last < RETRY_GAP:
            return False
        state = {"day": today, "tries": tries + 1}
    else:
        state = {"day": today, "tries": 1}
    _save_state(settings, {**state, "last": now.isoformat(), "state": "running"})
    return True
