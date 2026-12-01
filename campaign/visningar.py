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
from .youtube import YouTube, YouTubeError

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=30)
TIMEOUT_S = 60
LAST_FILE = "visningar_senast.txt"  # datumet (Stockholm) för senaste hämtningen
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
    done = subprocess.run(
        [sys.executable, "-m", "yt_dlp", "--skip-download", "--dump-json", "--no-warnings", url],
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
            except YouTubeError as error:
                log.info(
                    "YouTube-API:t gav inga siffror för inlägg %s (%s), provar yt-dlp",
                    post["id"],
                    error,
                )
    return _ytdlp(post["url"])


def _better(post: dict, new: dict) -> dict:
    """Bara siffror som finns och inte är lägre än de sparade: ett fel ska aldrig sudda ut en siffra."""
    return {
        key: value
        for key, value in new.items()
        if isinstance(value, int) and (post[key] is None or value >= post[key])
    }


def _created(post: dict) -> datetime | None:
    try:
        moment = datetime.fromisoformat(post["created"])
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def fetch(settings: Settings, now: datetime | None = None) -> int:
    """Hämta siffror för TikTok- och YouTube-inlägg yngre än 30 dagar. Ett fel för ett inlägg loggas och hoppas
    över. Svarar med antalet uppdaterade inlägg."""
    now = now or datetime.now(UTC)
    clips = ClipLog(settings.data_dir / "klipp.db")
    saved = 0
    for post in clips.posts():
        created = _created(post)
        if (
            post["platform"] not in ("tiktok", "youtube_shorts")
            or not post["url"]
            or created is None
            or now - created > MAX_AGE
        ):
            continue
        try:
            fields = _better(post, _read(settings, post))
            if fields:
                clips.update_post(post["id"], **fields)
                saved += 1
        except Exception:  # blockerat, borttaget, nätfel eller trasig JSON: nästa inlägg ändå
            log.warning("Visningarna för inlägg %s gick inte att hämta", post["id"], exc_info=True)
    log.info("Visningar hämtade för %s inlägg", saved)
    return saved


def claim_today(settings: Settings, now: datetime | None = None) -> bool:
    """Sant första gången ett nytt dygn (Stockholm), och dygnet sparas direkt. Filen gör att en omstart samma
    dygn inte hämtar igen. Sparas före hämtningen, så att ett fel inte ger en ny hämtning var 30:e sekund."""
    today = (now or datetime.now(UTC)).astimezone(STOCKHOLM).date().isoformat()
    path = settings.data_dir / LAST_FILE
    try:
        if path.read_text(encoding="utf-8").strip() == today:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(today, encoding="utf-8")
    return True
