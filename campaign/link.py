"""En lång video från en länk var som helst (YouTube, Kick, en mp4), inte bara ett Twitch-VOD-nummer.

Fakta och hämtning via yt-dlp. Körningens VOD-id är link_<12 tecken av sha1 av länken>, och filen hamnar i
work/<id>/<id>.mp4 som en egen fil. Därefter går körningen samma väg som python -m campaign local.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from urllib.parse import urlparse

CACHE_S = 600  # som vodinfo.py: en video som sänds blir längre
_cache: dict[str, tuple[float, dict]] = {}  # länk -> (när fakta hämtades, fakta)
TWITCH_VOD = re.compile(
    r"^(?:https?://)?(?:www\.|m\.)?twitch\.tv/(?:videos/|[^/?#]+/v/)(\d+)(?:[/?#]|$)", re.IGNORECASE
)
# Högst 1080p. Helst mp4 och m4a, så att inget behöver göras om; en ensam fil (en mp4-länk) sist.
FORMAT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
TMP = ".hamtar"  # mappen i work/<id>/ medan videon hämtas; tas bort när den är klar eller stoppas


class LinkError(Exception):
    """Länken går inte att använda. Texten visas i appen."""


def _ydl(options: dict):
    import yt_dlp

    return yt_dlp.YoutubeDL(options)


def link_id(url: str) -> str:
    return "link_" + hashlib.sha1(url.strip().encode()).hexdigest()[:12]


def twitch_vod(url: str) -> str | None:
    """VOD-numret i en länk till en Twitch-VOD, annars None."""
    match = TWITCH_VOD.match(url.strip())
    return match.group(1) if match else None


def _check_url(url: str) -> str:
    url = url.strip()
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise LinkError("The link must start with http:// or https://.")
    return url


def link_facts(url: str, fresh: bool = False) -> dict:
    """Titel, kanal, sida, längd, bild och om videon sänds just nu. Nätverksfel går vidare till den som anropar."""
    from yt_dlp.utils import DownloadError

    url = _check_url(url)
    hit = _cache.get(url)
    if hit and not fresh and monotonic() - hit[0] < CACHE_S:
        return hit[1]
    try:
        with _ydl(
            {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": True,
                "extract_flat": "in_playlist",
            }
        ) as ydl:  # en spellista nekas utan att varje video läses
            info = ydl.extract_info(url, download=False)
    except DownloadError as error:
        if "Unsupported URL" in str(error):
            raise LinkError("No video found at the link. The site is not supported.") from error
        raise
    if info and info.get("_type") in ("playlist", "multi_video"):
        raise LinkError("The link is a playlist. Paste the link to one video.")
    if not info:
        raise LinkError("No video found at the link.")
    live = bool(info.get("is_live")) or info.get("live_status") == "is_live"
    if not info.get("duration") and not live:
        raise LinkError("The video has no length. Paste the link to a whole video.")
    facts = {
        "vod_id": link_id(url),
        "url": url,
        "title": info.get("title") or "",
        "channel_name": info.get("uploader")
        or info.get("channel")
        or info.get("uploader_id")
        or "",
        "site": info.get("extractor_key") or "",
        "duration_s": int(info.get("duration") or 0),
        "thumbnail_url": info.get("thumbnail"),
        "live": live,
    }
    _cache[url] = (monotonic(), facts)
    return facts


def download_link(
    url: str, work_dir: Path, vod_id: str, on_progress: Callable[[int, int], None] | None = None
) -> Path:
    """Hämta videon till work/<id>/<id>.mp4. Finns filen redan hämtas inget. Videon hämtas i en egen mapp
    och flyttas först när den är klar, så att en halv video aldrig får det riktiga namnet. Kastar
    on_progress (Avbryt kastar RunCancelled) stoppar hämtningen, och det som hann hämtas tas bort."""
    from clipsmith.models.chat import ChatLog

    url = _check_url(url)
    folder = Path(work_dir) / vod_id
    mp4 = folder / f"{vod_id}.mp4"
    if mp4.exists():
        return mp4
    tmp = folder / TMP
    shutil.rmtree(tmp, ignore_errors=True)  # en hämtning som stoppades förra gången
    tmp.mkdir(parents=True)
    stopped: list[BaseException] = []

    def hook(status: dict) -> None:
        if on_progress is None or status.get("status") != "downloading":
            return
        try:
            on_progress(
                int(status.get("downloaded_bytes") or 0),
                int(status.get("total_bytes") or status.get("total_bytes_estimate") or 0),
            )
        except BaseException as error:  # yt-dlp kan svepa in felet; Avbryt ska gå vidare som det är
            stopped.append(error)
            raise

    options = {
        "format": FORMAT,
        "merge_output_format": "mp4",
        "outtmpl": str(tmp / f"{vod_id}.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [hook],
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
    }  # en webm blir mp4
    try:
        with _ydl(options) as ydl:
            ydl.extract_info(url, download=True)
        done = tmp / f"{vod_id}.mp4"
        if not done.exists():
            raise LinkError("The download did not give an mp4 file.")
        done.replace(mp4)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        if stopped:
            raise stopped[0] from None
        raise
    shutil.rmtree(tmp, ignore_errors=True)
    chat = folder / "chat.json"
    if not chat.exists():  # en länk har ingen chatt; annars frågar clipsmith Twitch efter den
        chat.write_text(ChatLog(video_id=vod_id, messages=[]).to_json(), encoding="utf-8")
    return mp4
