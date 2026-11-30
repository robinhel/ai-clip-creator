"""En lång video från en länk var som helst (YouTube, Kick, en mp4), inte bara ett Twitch-VOD-nummer.

Fakta och hämtning via yt-dlp. Körningens VOD-id är link_<12 tecken av sha1 av länken>, och filen hamnar i
work/<id>/<id>.mp4 som en egen fil. Därefter går körningen samma väg som python -m campaign local.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import shutil
import socket
import subprocess
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from urllib.parse import urlparse

from .media import need

CACHE_S = 600  # som vodinfo.py: en video som sänds blir längre
_cache: dict[str, tuple[float, dict]] = {}  # länk -> (när fakta hämtades, fakta)
TWITCH_VODS = (  # twitch.tv/videos/N, twitch.tv/<kanal>/v/N eller /video/N, och spelaren med ?video=vN
    re.compile(
        r"^(?:https?://)?(?:www\.|m\.|go\.)?twitch\.tv/(?:videos/|[^/?#]+/v(?:ideo)?/)(\d+)(?:[/?#]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:https?://)?player\.twitch\.tv/\?(?:[^#]*&)?video=v?(\d+)(?:[&#]|$)", re.IGNORECASE
    ),
)
# Högst 1080p. Helst mp4 och m4a, så att inget behöver göras om; en ensam fil (en mp4-länk) sist.
FORMAT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
NOT_PUBLIC = "The link points to a local or private address. Paste a link to a public site."
FFPROBE_S = 60  # längsta tid för ffprobe att läsa längden från en direktlänk
DISK_MARGIN = 1024**3  # en hämtning lämnar minst 1 GB ledigt
TMP = ".hamtar"  # mappen i work/<id>/ medan videon hämtas; tas bort när den är klar eller stoppas
DISK_FULL = "The video is larger than the free disk. Free up space and try again."


class LinkError(Exception):
    """Länken går inte att använda. Texten visas i appen."""


def _ydl(options: dict):
    import yt_dlp

    return yt_dlp.YoutubeDL(options)


def link_id(url: str) -> str:
    return "link_" + hashlib.sha1(url.strip().encode()).hexdigest()[:12]


def twitch_vod(url: str) -> str | None:
    """VOD-numret i en länk till en Twitch-VOD, annars None."""
    for pattern in TWITCH_VODS:
        match = pattern.match(url.strip())
        if match:
            return match.group(1)
    return None


def _public(ip: str) -> bool:
    address = ipaddress.ip_address(ip.split("%")[0])  # fe80::1%eth0: zonen bort
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def _check_url(url: str) -> str:
    """http eller https till en offentlig adress. Servern hämtar aldrig från datorn själv eller det egna nätet
    (SSRF). Ett namn som inte går att slå upp är ett nätverksfel (OSError) och går vidare.

    Kollas på länken, och efter yt-dlp:s läsning på videons adresser (_check_media), innan något hämtas.
    Känd rest: under läsningen följer yt-dlp omdirigeringar (302) och läser sidor som sidan pekar ut, utan
    kontroll. Det är blinda GET: svaret visas aldrig, men anropet når adressen. Namnet slås också upp igen
    när yt-dlp ansluter, så ett namn som byter till en privat adress mellan kollen och hämtningen (DNS
    rebinding) slinker igenom. Delar i en spellista (m3u8, mpd) kollas inte heller var för sig."""
    url = url.strip()
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise LinkError("The link must start with http:// or https://.")
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise LinkError(NOT_PUBLIC)
    if not all(_public(info[4][0]) for info in socket.getaddrinfo(host, None)):
        raise LinkError(NOT_PUBLIC)
    return url


def _check_media(formats: list[dict]) -> None:
    """Adresserna som yt-dlp hittade på sidan (videon själv, efter omdirigeringar) är också offentliga.
    Varje värdnamn slås upp en gång."""
    seen: set[tuple[str, str | None]] = set()
    for media in formats:
        url = str(media.get("url") or "")
        parts = urlparse(url.strip())
        if url and (parts.scheme, parts.hostname) not in seen:
            seen.add((parts.scheme, parts.hostname))
            _check_url(url)


def _direct_length(url: str) -> float:
    """Längden på en direktlänk (en mp4 utan sida), som yt-dlp inte vet, med ffprobe. 0 om den inte går att läsa."""
    url = _check_url(url)
    try:
        out = subprocess.run(
            [
                need("ffprobe"),
                "-v",
                "error",
                "-protocol_whitelist",
                "http,https,tcp,tls",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=FFPROBE_S,
        )
        return float(out.stdout.strip() or 0) if out.returncode == 0 else 0.0
    except (subprocess.TimeoutExpired, ValueError):
        return 0.0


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
    _check_media([info, *(info.get("requested_formats") or []), *(info.get("formats") or [])])
    live = bool(info.get("is_live")) or info.get("live_status") == "is_live"
    if not info.get("duration") and not live and info.get("direct"):
        info = {**info, "duration": _direct_length(info.get("url") or "")}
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
    url = _check_url(url)
    folder = Path(work_dir) / vod_id
    mp4 = folder / f"{vod_id}.mp4"
    chat = folder / "chat.json"
    if mp4.exists():
        _empty_chat(chat, vod_id)
        return mp4
    tmp = folder / TMP
    shutil.rmtree(tmp, ignore_errors=True)  # en hämtning som stoppades förra gången
    tmp.mkdir(parents=True)
    stopped: list[BaseException] = []
    limit = max(shutil.disk_usage(tmp).free - DISK_MARGIN, 0)

    def hook(status: dict) -> None:
        if status.get("status") != "downloading":
            return
        try:
            done = int(status.get("downloaded_bytes") or 0)
            if done > limit:  # utan Content-Length vet yt-dlp inte storleken i förväg
                raise LinkError(DISK_FULL)
            if on_progress is not None:
                on_progress(
                    done, int(status.get("total_bytes") or status.get("total_bytes_estimate") or 0)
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
        # en video med hög bitrate fyller inte disken; yt-dlp hoppar över en fil som är större
        "max_filesize": limit,
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
    }  # en webm blir mp4
    try:
        with _ydl(options) as ydl:
            # Läs först, kolla videons adresser och hämta sedan just det som kollades.
            info = ydl.extract_info(url, download=False)
            chosen = (info or {}).get("requested_formats") or [info or {}]
            if not all(media.get("url") for media in chosen):
                raise LinkError("No video found at the link.")
            _check_media(chosen)
            ydl.process_ie_result(info, download=True)
        done = tmp / f"{vod_id}.mp4"
        if not done.exists():
            raise LinkError(
                "The download did not give an mp4 file. The video may be larger than the free disk."
            )
        done.replace(mp4)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        if stopped:
            raise stopped[0] from None
        raise
    shutil.rmtree(tmp, ignore_errors=True)
    _empty_chat(chat, vod_id)
    return mp4


def _empty_chat(chat: Path, vod_id: str) -> None:
    """En länk har ingen chatt; utan chat.json frågar clipsmith Twitch efter den."""
    from clipsmith.models.chat import ChatLog

    if not chat.exists():
        chat.write_text(ChatLog(video_id=vod_id, messages=[]).to_json(), encoding="utf-8")
