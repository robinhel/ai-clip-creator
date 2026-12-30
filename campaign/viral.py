"""Virala klipp: andras klipp som gick bättre än vanligt, så att appen lär sig vad som fungerar, och var i
streamerns VOD ett viralt klipp kommer ifrån jämfört med appens egna klipp.

Andras klipp analyseras bara. Inget här postar eller renderar något från dem.

Smaken (collect, add_link): två källor hämtas av collect(profil): kanalens Twitch-klipp (Helix) och kampanjens
bästa klipp på Content Rewards (via examples.fetch). Robin kan också lägga till en egen länk med add_link; bara då
hämtas något från TikTok eller Instagram, med yt-dlp, och videon raderas direkt efter mätningen.
Avvikare: visningar per dag delat med medianen av visningar per dag i samma källa. Bara klipp med datum räknas,
och bara klipp med minst MIN_VIEWS visningar får ett avvikartal.
Listan sparas i klippdata/viral/<profil>.json.

Platsen i VOD:en (run, `viral vod`): källor är en mp4-fil, en mapp med mp4-filer, en .txt-lista, en Content
Rewards-kampanjlänk (kampanjens toppklipp) eller en annan länk (TikTok, Instagram, YouTube via yt-dlp). Varje klipp
sparas i work/<VOD>/viral/<id>/ med video, meta.json (källa, länk, visningar, datum) och transcript.json, så att en
ny körning inte hämtar eller transkriberar igen.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import statistics
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

from clipsmith.config.loaders import load_secrets
from clipsmith.models.transcript import Transcript, Word
from clipsmith.twitch.client import TwitchClient

from . import examples, locate
from .budget import BudgetExceeded
from .config import load_settings
from .facit import compare
from .media import probe
from .profile import Profile, load_profile
from .workflow import load_picks

log = logging.getLogger(__name__)

TIKTOK_ID = re.compile(r"tiktok\.com/.*/video/(\d+)")
DAY_S = 86400
TWITCH_DAYS = 60  # VOD:er försvinner efter 7–60 dagar; äldre klipp går inte att hitta i strömmen
MIN_VIEWS = 1000  # färre visningar än så räknas inte som avvikare (Robins val), men ingår i medianen
# fält som en ny hämtning inte vet något om och som ska följa med från den sparade listan
KEEP = ("measured", "taste", "measure_failed_at")
# fält som följer med från den sparade listan när den nya hämtningen saknar värde (CR-klippens plats)
KEEP_IF_MISSING = ("location",)
LINK_HOSTS = ("tiktok.com", "instagram.com", "youtube.com", "youtu.be")
MAX_BYTES = 200 * 1024 * 1024  # yt-dlp hämtar inte större filer
# en läs-ändra-skriv av listan i taget (collect, add_link och taste.analyse). Låset gäller bara inom
# serverns process; CLI:t i en annan process skyddas inte av det.
LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(UTC)


def _profile(profile: Profile | str) -> Profile:
    if isinstance(profile, Profile):
        return profile
    return load_profile(profile, load_settings().profiles_dir)


def _path(profile: Profile | str) -> Path:
    name = profile.name if isinstance(profile, Profile) else str(profile)
    return load_settings().data_dir / "viral" / f"{name}.json"


def load(profile: Profile | str) -> list[dict]:
    path = _path(profile)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def save(profile: Profile | str, clips: list[dict]) -> None:
    _write(_path(profile), clips)


def _write(path: Path, clips: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")  # ingen läser en halvskriven lista
    tmp.write_text(json.dumps(clips, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _clip(url: str, views: int, posted: datetime | None, **fields) -> dict:
    """Ett klipp i listans form. fields har source och det källan vet utöver url, visningar och datum."""
    age_days = max((_now() - posted).total_seconds() / DAY_S, 1.0) if posted else None
    return {
        "id": url,
        "url": url,
        "video_url": url,  # mp4 när källan har en, annars sidans länk
        "title": "",
        "creator": None,
        "views": views,
        "posted_at": posted.isoformat() if posted else None,
        "views_per_day": views / age_days if age_days else None,
        "outlier": None,
        "duration": None,
        "location": None,
        "measured": False,
        **fields,
    }


def _twitch(profile: Profile) -> list[dict]:
    """Kanalens klipp ur Helix. Tom lista utan nycklar och vid fel."""
    secrets = load_secrets()
    if not (secrets.twitch_client_id and secrets.twitch_client_secret):
        log.warning(
            "TWITCH_CLIENT_ID or TWITCH_CLIENT_SECRET is missing: no Twitch clips for %s",
            profile.name,
        )
        return []
    try:
        with TwitchClient(secrets.twitch_client_id, secrets.twitch_client_secret) as client:
            raw = client.get_clips(
                client.get_user_id(profile.streamer.lower()),
                started_at=_now() - timedelta(days=TWITCH_DAYS),
                ended_at=_now(),  # utan ended_at ger Helix bara en vecka
            )
    except (
        Exception
    ) as error:  # nätverk, nycklar, kanalen finns inte: insamlingen går vidare utan Twitch
        log.warning(
            "Twitch Helix did not answer (%s): no Twitch clips for %s",
            type(error).__name__,
            profile.name,
        )
        return []
    return [
        _clip(
            c.url,
            c.view_count,
            datetime.fromisoformat(c.created_at.replace("Z", "+00:00")),
            source="twitch",
            id=c.id,
            title=c.title,
            creator=c.creator_name,
            duration=c.duration,
            location=locate.from_twitch(asdict(c)),
        )
        for c in raw
    ]


def _tiktok_posted(url: str | None) -> datetime | None:
    """Postdatumet ur ett TikTok-id: de övre bitarna är unix-sekunder."""
    match = TIKTOK_ID.search(url or "")
    return datetime.fromtimestamp(int(match[1]) >> 32, UTC) if match else None


def _content_rewards(profile: Profile) -> list[dict]:
    """Kampanjens bästa klipp på Content Rewards. Tom lista utan länk och när sidan inte går att läsa."""
    url = profile.content_rewards_url
    if not url:
        return []
    try:
        data = examples.fetch(url)
    except RuntimeError as error:
        log.warning("Content Rewards: no clips for %s: %s", profile.name, error)
        return []
    return _from_content_rewards(data["clips"], genre=profile.genre)


def _from_content_rewards(found: list[dict], **fields) -> list[dict]:
    """Toppklipp från Content Rewards (examples.fetch eller scoutens top_clips) i listans form. Klipp utan
    länk hoppas över. fields läggs till varje klipp, till exempel campaign i den allmänna listan."""
    return [
        _clip(
            c.get("post_url") or c["video_url"],
            int(c.get("views") or 0),
            _tiktok_posted(c.get("post_url")),
            source="content_rewards",
            video_url=c.get("video_url") or c.get("post_url"),
            title=c.get("title") or "",
            creator=c.get("name"),
            platform=c.get("platform") or "",
            **fields,
        )
        for c in found
        if c.get("post_url") or c.get("video_url")
    ]


def _general_path(data_dir: Path) -> Path:
    return data_dir / "viral" / "_general.json"


def load_general(data_dir: Path) -> list[dict]:
    """Den allmänna listan: toppklipp från alla streamer- och spelkampanjer som scouten har läst. Varje klipp har
    samma fält som i profilens lista plus campaign (scoutens ref). Tom lista när filen saknas."""
    path = _general_path(data_dir)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def save_general(data_dir: Path, campaigns: dict[str, list[dict]]) -> list[dict]:
    """Spara den allmänna listan ur {kampanjens ref: top_clips}, med avvikare och de största först."""
    clips = [
        c for ref, found in campaigns.items() for c in _from_content_rewards(found, campaign=ref)
    ]
    clips = _with_outliers(list({(c["campaign"], c["id"]): c for c in clips}.values()))
    path = _general_path(data_dir)
    if not path.exists() or _general_changed(data_dir, clips):
        _write(path, clips)
    return clips


def _general_changed(data_dir: Path, clips: list[dict]) -> bool:
    """Skiljer sig clips från den sparade listan? En trasig fil räknas som ändrad, så att den skrivs om."""
    try:
        return _content(load_general(data_dir)) != _content(clips)
    except (ValueError, TypeError, AttributeError):
        return True


def _content(clips: list[dict]) -> list[str]:
    """Klippen utan det som följer klockan (visningar per dag och avvikartal), i fast ordning."""
    return sorted(
        json.dumps({k: v for k, v in c.items() if k not in ("views_per_day", "outlier")}, sort_keys=True)
        for c in clips
    )


def _set_outliers(clips: list[dict], compared: list[dict]) -> None:
    """Avvikartalet: visningar per dag delat med medianen i compared. None utan datum och under MIN_VIEWS
    visningar; de klippen räknas ändå in i medianen, som ska visa det vanliga."""
    rates = [c["views_per_day"] for c in compared if c.get("views_per_day") is not None]
    median = statistics.median(rates) if rates else 0
    for c in clips:
        rate = c.get("views_per_day")
        counts = median and (c.get("views") or 0) >= MIN_VIEWS
        c["outlier"] = rate / median if rate is not None and counts else None


def _with_outliers(clips: list[dict]) -> list[dict]:
    """Räkna avvikare och sortera med de största först, klipp utan avvikartal sist.

    Twitch och Content Rewards jämförs inom sin källa, egna länkar med alla klipp i listan."""
    for source in {c["source"] for c in clips}:
        group = [c for c in clips if c["source"] == source]
        _set_outliers(group, clips if source == "link" else group)
    return sorted(
        clips, key=lambda c: c["outlier"] if c["outlier"] is not None else -1, reverse=True
    )


def collect(profile: Profile | str, viral_dir: Path | None = None) -> list[dict]:
    """Hämta Twitch- och Content Rewards-klippen, räkna avvikare och spara. Länkar och mätningar behålls.

    Med viral_dir är första argumentet en källa till viral vod (fil, mapp, .txt-lista eller länk), och klippen
    hämtas dit i stället (_collect_source)."""
    if viral_dir is not None:
        return _collect_source(str(profile), viral_dir)
    profile = _profile(profile)
    fresh = _twitch(profile) + _content_rewards(profile)
    with LOCK:
        old = {c["id"]: c for c in load(profile)}
        for clip in fresh:
            _keep(clip, old.get(clip["id"], {}))
        links = [c for c in old.values() if c.get("source") == "link"]
        clips = _with_outliers(fresh + links)
        save(profile, clips)
    return clips


def _keep(clip: dict, saved: dict) -> None:
    """Ta med det som bara den sparade listan vet: mätningen, och platsen när den nya saknar plats."""
    clip.update({key: saved[key] for key in KEEP if key in saved})
    clip.update({key: saved[key] for key in KEEP_IF_MISSING if clip.get(key) is None and saved.get(key)})


def _posted(info: dict) -> datetime | None:
    if info.get("timestamp"):
        return datetime.fromtimestamp(info["timestamp"], UTC)
    if info.get("upload_date"):
        return datetime.strptime(info["upload_date"], "%Y%m%d").replace(tzinfo=UTC)
    return None


def add_link(
    profile: Profile | str, url: str, views: int | None = None, genre: str | None = None
) -> dict:
    """Lägg till ett klipp från en länk som Robin ger: hämta fakta och video med yt-dlp, mät klippet, leta
    stället i strömmen och radera videon. views ersätter visningarna från sidan. genre märker klippet för
    viral-grunden; None ger kampanjens genre och "" ingen genre."""
    check_link(url)
    genre = (_profile(profile).genre if genre is None else genre) or None
    from .taste import measure

    with (
        tempfile.TemporaryDirectory() as tmp
    ):  # videon raderas med mappen, även när mätningen misslyckas
        info, video = _download(url, tmp)
        taste = measure(video)
        try:
            place = locate.try_locate({"id": url, "path": video, "duration": info.get("duration")})
        except BudgetExceeded as error:  # platsen är en bonus: lägg till länken igen för att få den
            log.warning("Did not look for %s in the stream: %s", url, error)
            place = None
    count = views if views is not None else int(info.get("view_count") or 0)
    clip = _clip(
        url,
        count,
        _posted(info),
        source="link",
        title=info.get("title") or "",
        creator=info.get("uploader"),
        duration=info.get("duration"),
        location=place,
        measured=True,
        taste=taste,
        genre=genre,
    )
    with LOCK:
        clips = _with_outliers([c for c in load(profile) if c["id"] != url] + [clip])
        save(profile, clips)
    return clip


def check_link(url: str) -> None:
    """Bara https-länkar till TikTok, Instagram och YouTube, med underdomäner. Annars ValueError."""
    if not _allowed_link(urlparse(url)):
        raise ValueError("The link must be an https link to TikTok, Instagram or YouTube.")


def _allowed_link(parts) -> bool:
    if parts.scheme != "https":
        return False
    host = (parts.hostname or "").lower()
    return host in LINK_HOSTS or host.endswith(tuple(f".{allowed}" for allowed in LINK_HOSTS))


def _download(url: str, folder: str) -> tuple[dict, str]:
    """Fakta och video med yt-dlp: fakta först, så att en spellista nekas innan något hämtas."""
    import yt_dlp
    from yt_dlp.utils import DownloadError

    opts = {
        "outtmpl": f"{folder}/%(id)s.%(ext)s",
        "quiet": True,
        "noplaylist": True,
        "extract_flat": "in_playlist",  # kanaler och spellistor nekas utan att varje video hämtas
        "max_filesize": MAX_BYTES,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("_type") in ("playlist", "multi_video"):
                raise ValueError("The link is a playlist. Add one video at a time.")
            info = ydl.process_ie_result(info, download=True)
            video = ydl.prepare_filename(info)
    except DownloadError as error:
        raise RuntimeError(f"Could not download the video from the link: {error}") from error
    if not Path(video).exists():
        raise RuntimeError("The video was not downloaded. It may be larger than 200 MB.")
    return info, video


# Platsen i VOD:en: `python -m campaign viral vod <VOD> <källor>` (run)

MIN_WORDS = 6  # så många ord i rad krävs för en bit; fyra-fem ord i rad finns i varje lång stream
GAP = 2  # så många felhörda eller extra ord i rad hoppas över utan att biten delas
MIN_SHARE = 0.4  # minst så stor del av klippets ord ska stämma; annars är det en annan stream med en vanlig fras
MAX_S = 600  # längre klipp än 10 minuter är inga korta klipp och transkriberas inte
VOD_MAX_BYTES = 300_000_000  # största fil som viral vod hämtar
Transcribe = Callable[[Path, Path], Transcript]


class DownloadFailed(Exception):
    """Ett klipp eller en källa gick inte att hämta. Körningen fortsätter med nästa."""


def _clean(text: object) -> str:
    """Text utan styrtecken, så att en titel inte kan ändra terminalen."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(text or ""))


def _norm(word: str) -> str:
    return re.sub(r"[^\w]", "", word.lower())


def _words(words: list[Word]) -> list[Word]:
    return [w for w in words if _norm(w.word)]


def _anchors(
    clip: list[str], vod: list[str], matcher: SequenceMatcher, lo: int, hi: int
) -> list[list[int]]:
    """Längsta gemensamma ordföljd i clip[lo:hi], sedan samma sak till vänster och höger om den."""
    if hi - lo < MIN_WORDS:
        return []
    i, j, size = matcher.find_longest_match(0, len(vod), lo, hi)
    if size < MIN_WORDS:
        return []
    left = _anchors(clip, vod, matcher, lo, j)
    right = _anchors(clip, vod, matcher, j + size, hi)
    return [
        *left,
        [j, j + size, i, i + size, size],
        *right,
    ]  # klipp från-till, VOD från-till, antal ord som stämmer


def _step(
    clip: list[str], vod: list[str], c: int, v: int, d: int, c_stop: int
) -> tuple[int, int] | None:
    """Hoppa över högst GAP ord i klippet och i VOD:en, åt hållet d. Ger nästa ställe där två ord i rad stämmer."""
    tries = sorted(((dc, dv) for dc in range(GAP + 1) for dv in range(GAP + 1)), key=sum)
    for dc, dv in tries:
        ci, vi = c + d * dc, v + d * dv
        pairs = [(ci, vi), (ci + d, vi + d)]
        if all(
            min(c_stop, c) <= a <= max(c_stop, c) and 0 <= b < len(vod) and clip[a] == vod[b]
            for a, b in pairs
        ):
            return ci, vi
    return None


def _extend(clip: list[str], vod: list[str], piece: list[int], lo: int, hi: int) -> None:
    """Väx biten framåt och bakåt förbi enstaka felhörda ord, inom klippets ord lo till hi."""
    while piece[1] < hi and (nxt := _step(clip, vod, piece[1], piece[3], 1, hi - 1)):
        c, v = nxt
        while c < hi and v < len(vod) and clip[c] == vod[v]:
            c, v, piece[4] = c + 1, v + 1, piece[4] + 1
        piece[1], piece[3] = c, v
    while piece[0] > lo and (prev := _step(clip, vod, piece[0] - 1, piece[2] - 1, -1, lo)):
        c, v = prev
        while c >= lo and v >= 0 and clip[c] == vod[v]:
            c, v, piece[4] = c - 1, v - 1, piece[4] + 1
        piece[0], piece[2] = c + 1, v + 1


def find(clip_words: list[Word], vod_words: list[Word]) -> list[dict]:
    """Bitarna i VOD:en som klippet består av, i klippets ordning: start, slut (sekunder i VOD:en) och hits (ord som
    stämmer). Tom lista när inget stämmer i minst MIN_WORDS ord i rad, eller när färre än MIN_SHARE av klippets ord
    stämmer: då gissas inget."""
    cw, vw = _words(clip_words), _words(vod_words)
    clip, vod = [_norm(w.word) for w in cw], [_norm(w.word) for w in vw]
    matcher = SequenceMatcher(None, vod, clip, autojunk=False)
    pieces = _anchors(clip, vod, matcher, 0, len(clip))
    for n, piece in enumerate(pieces):
        lo = pieces[n - 1][1] if n else 0
        hi = pieces[n + 1][0] if n + 1 < len(pieces) else len(clip)
        _extend(clip, vod, piece, lo, hi)
    merged: list[list[int]] = []
    for piece in pieces:  # två bitar som följer på varandra i både klippet och VOD:en är en bit
        last = merged[-1] if merged else None
        if last and piece[0] - last[1] <= GAP and 0 <= piece[2] - last[3] <= GAP:
            last[1], last[3], last[4] = piece[1], piece[3], last[4] + piece[4]
        else:
            merged.append(piece)
    if sum(p[4] for p in merged) < MIN_SHARE * len(clip):
        return []
    return [{"start": vw[p[2]].start, "end": vw[p[3] - 1].end, "hits": p[4]} for p in merged]


def cold_open(pieces: list[dict]) -> bool:
    """Klippet visar något senare i VOD:en före något tidigare, oftast slutet först."""
    return any(b["start"] < a["start"] for a, b in zip(pieces, pieces[1:], strict=False))


def clock(seconds: float) -> str:
    minutes, s = divmod(int(seconds), 60)
    return f"{minutes // 60}:{minutes % 60:02d}:{s:02d}"


def _moment(result: dict) -> dict:
    """Hela spannet i VOD:en, och huvudbiten (den med flest ord som stämmer). time är mitten av huvudbiten."""
    main = max(result["pieces"], key=lambda p: p["hits"])
    start = min(p["start"] for p in result["pieces"])
    end = max(p["end"] for p in result["pieces"])
    return {
        "time": (main["start"] + main["end"]) / 2,
        "start": start,
        "end": end,
        "main_start": main["start"],
        "main_end": main["end"],
    }


def _diff(seconds: float, verb: str) -> str:
    if seconds == 0:
        return f"{verb} samtidigt"
    when = "tidigare" if seconds < 0 else "senare"
    return f"{verb} {abs(seconds):.1f} s {when}".replace(".", ",")


def report(results: list[dict], picks: list[dict] | None) -> list[str]:
    """Rader att skriva ut per viralt klipp. Med picks: hittat eller inte och skillnaden i start och slut."""
    lines: list[str] = []
    clips = [(p["start"], p["end"]) for p in picks or [] if p.get("start") is not None]
    found = total = elsewhere = 0
    for n, result in enumerate(results, 1):
        views = (
            ", " + f"{result['views']:,}".replace(",", " ") + " visningar"
            if result.get("views")
            else ""
        )
        title = _clean(result.get("title")).strip() or "Utan titel"
        lines.append(f"{n}. {title}{views}  {_clean(result.get('url'))}".rstrip())
        if not result["pieces"]:
            elsewhere += 1
            lines.append(
                "   Ingen träff i VOD:en. Klippet kommer nog från en annan stream, eller är för kort."
            )
            continue
        where = " + ".join(f"{clock(p['start'])}–{clock(p['end'])}" for p in result["pieces"])
        lines.append(
            f"   I VOD:en: {where}"
            + ("  (cold open: slutet visas först)" if cold_open(result["pieces"]) else "")
        )
        if picks is None:
            continue
        total += 1
        hit = compare([_moment(result)], clips)[0]
        if hit["found"]:
            found += 1
            start, end = hit["clip"]
            lines.append(
                f"   Hittat: appens klipp {clock(start)}–{clock(end)} "
                f"{_diff(hit['start_diff'], 'börjar')} och {_diff(hit['end_diff'], 'slutar')}."
            )
        else:
            lines.append("   Appen missade det.")
    if picks is not None:
        tail = f" från den här VOD:en ({elsewhere} fanns inte i den)" if elsewhere else ""
        lines.append(f"Appen hittade {found} av {total} virala klipp{tail}.")
    return lines


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:30] or "klipp"


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def _save(folder: Path, meta: dict) -> dict:
    """meta.json skrivs sist: finns den är klippet helt hämtat."""
    (folder / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {**meta, "dir": folder}


def _cached(folder: Path) -> dict | None:
    meta = folder / "meta.json"
    return (
        {**json.loads(meta.read_text(encoding="utf-8")), "dir": folder} if meta.exists() else None
    )


def _local(path: Path, viral_dir: Path) -> list[dict]:
    files = sorted(path.glob("*.mp4")) if path.is_dir() else [path]
    if not files:
        raise SystemExit(f"Inga mp4-filer i {path}.")
    clips = []
    for file in files:
        folder = viral_dir / f"fil-{_slug(file.stem)}-{_hash(str(file.resolve()))}"
        if not (meta := _cached(folder)):
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, folder / "video.mp4")
            meta = _save(
                folder,
                {
                    "source": "fil",
                    "url": str(file.resolve()),
                    "title": file.stem,
                    "views": None,
                    "date": None,
                    "file": "video.mp4",
                },
            )
        clips.append(meta)
    return clips


def _download_cdn(url: str, file: Path) -> None:
    """Hämta en mp4 från Content Rewards CDN. Avbryter över VOD_MAX_BYTES."""
    size = 0
    try:
        with examples.http_client() as http, http.stream("GET", url) as response:
            if response.status_code != 200:
                raise DownloadFailed(f"Content Rewards svarade {response.status_code}.")
            with file.open("wb") as out:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > VOD_MAX_BYTES:
                        raise DownloadFailed("filen är större än 300 MB.")
                    out.write(chunk)
    except (httpx.HTTPError, DownloadFailed) as error:
        file.unlink(missing_ok=True)
        if isinstance(error, DownloadFailed):
            raise
        raise DownloadFailed(f"nätverksfel ({type(error).__name__}).") from error


def _content_rewards_vod(url: str, viral_dir: Path) -> list[dict]:
    try:
        found = examples.fetch(url)["clips"]
    except RuntimeError as error:
        raise DownloadFailed(str(error)) from error
    clips = []
    for clip in found:
        if not clip["video_url"]:
            continue
        # post_url är stabil; CDN-länken kan vara signerad och ändras
        folder = viral_dir / f"cr-{_hash(clip['post_url'] or clip['video_url'])}"
        meta = {
            "source": "contentrewards",
            "campaign": url,
            "url": clip["post_url"],
            "video_url": clip["video_url"],
            "platform": clip["platform"],
            "title": clip["title"],
            "views": clip["views"],
            "date": None,
            "file": "video.mp4",
        }
        if not _cached(folder):
            folder.mkdir(parents=True, exist_ok=True)
            print(f"  hämtar {_clean(clip['post_url'] or clip['video_url'])}", flush=True)
            try:
                _download_cdn(clip["video_url"], folder / "video.mp4")
            except DownloadFailed as error:
                print(f"  Kunde inte hämta klippet, hoppar över det: {error}", flush=True)
                continue
        clips.append(_save(folder, meta))  # visningarna uppdateras vid varje körning
    return clips


def _date(info: dict) -> str | None:
    if info.get("timestamp"):
        return datetime.fromtimestamp(info["timestamp"], UTC).date().isoformat()
    raw = info.get("upload_date")
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}" if raw else None


class _Silent:
    def debug(self, msg: str) -> None:
        pass

    warning = error = debug


def _ytdlp(url: str, viral_dir: Path) -> list[dict]:
    folder = viral_dir / f"{_slug(urlparse(url).hostname or 'lank')}-{_hash(url)}"
    if meta := _cached(folder):
        return [meta]
    try:
        import yt_dlp
    except ImportError:
        raise SystemExit('yt-dlp saknas. Installera det med: pip install -e ".[viral]"') from None
    folder.mkdir(parents=True, exist_ok=True)
    options = {
        "outtmpl": str(folder / "video.%(ext)s"),
        "format": "b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        "logger": _Silent(),  # felet blir en kort rad från oss i stället
        "max_filesize": VOD_MAX_BYTES,
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <? {MAX_S}"),
    }
    print(f"  hämtar {_clean(url)}", flush=True)
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            if ydl.extract_info(url, download=False, process=False).get("_type") == "playlist":
                raise DownloadFailed(
                    "länken är en spellista eller kanal. Ange länken till ett enda klipp."
                )
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as error:
        raise DownloadFailed(
            _clean(error).replace("ERROR: ", "").split(" (caused by")[0][:200]
        ) from error
    downloads = info.get("requested_downloads") or []
    if (
        info.get("_type") == "playlist"
        or not downloads
        or not Path(downloads[0]["filepath"]).exists()
    ):
        raise DownloadFailed(
            "klippet hämtades inte. Det är längre än 10 minuter, större än 300 MB eller en spellista."
        )
    file = Path(downloads[0]["filepath"])
    return [
        _save(
            folder,
            {
                "source": info.get("extractor_key") or "länk",
                "url": info.get("webpage_url") or url,
                "title": info.get("title") or "",
                "views": info.get("view_count"),
                "date": _date(info),
                "file": file.name,
            },
        )
    ]


def _collect_source(source: str, viral_dir: Path) -> list[dict]:
    """Klippen från en källa, hämtade till viral_dir. Redan hämtade klipp hämtas inte igen."""
    if source.startswith(("http://", "https://")):
        if urlparse(source).hostname in examples.HOSTS:
            return _content_rewards_vod(source, viral_dir)
        return _ytdlp(source, viral_dir)
    path = Path(source)
    if not path.exists():
        raise SystemExit(f"Hittar inte {source}. Ange en mp4-fil, en mapp eller en länk.")
    if path.suffix == ".txt":  # en lista med källor, till exempel utvalda.txt från samla lista
        clips = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not (line := line.strip()) or line.startswith("#"):
                continue
            if not line.startswith(("http://", "https://")) and Path(line).suffix == ".txt":
                print(f"  Hoppar över {_clean(line)}: en .txt-lista i en .txt-lista läses inte.", flush=True)
                continue
            try:
                clips += _collect_source(line, viral_dir)
            except (DownloadFailed, SystemExit) as error:  # SystemExit: sökvägen finns inte
                print(f"  Kunde inte hämta {_clean(line)}, hoppar över den: {error}", flush=True)
        return clips
    return _local(path, viral_dir)


def _all_words(transcript: Transcript) -> list[Word]:
    return [w for s in transcript.segments for w in s.words]


def run(vod_id: str, sources: list[str], work_dir: Path, transcribe: Transcribe) -> int:
    vod_dir = work_dir / vod_id
    path = vod_dir / "transcript.json"
    if not path.exists():
        raise SystemExit(
            f"{path} saknas. Hämta och transkribera VOD:en först, till exempel med:\n"
            f"  clipsmith run-vod {vod_id} --config config.timmy.yaml"
        )
    vod = _all_words(Transcript.from_json(path.read_text(encoding="utf-8")))
    viral_dir = vod_dir / "viral"
    viral_dir.mkdir(parents=True, exist_ok=True)

    for source in sources:
        try:
            clips = _collect_source(source, viral_dir)
        except DownloadFailed as error:
            print(f"  Kunde inte hämta {_clean(source)}, hoppar över den: {error}", flush=True)
            continue
        for clip in clips:
            out = clip["dir"] / "transcript.json"
            if out.exists():
                continue
            mp4 = clip["dir"] / clip["file"]
            try:
                seconds = probe(mp4)["duration"]
            except RuntimeError as error:  # TikTok-bildspel kommer som mp3 eller m4a
                if "no video stream" not in str(error):  # campaign/media.py:s text
                    raise
                print(
                    f"  {clip['dir'].name}: hoppar över, filen har ingen video (bildspel eller bara ljud).",
                    flush=True,
                )
                continue
            if seconds > MAX_S:
                print(
                    f"  Hoppar över {clip['dir'].name}: {seconds / 60:.0f} minuter är längre än 10 minuter.",
                    flush=True,
                )
                continue
            print(f"  transkriberar {clip['dir'].name}", flush=True)
            transcribe(mp4, out)

    results = []  # alla klipp som någon körning har hämtat och transkriberat för den här VOD:en
    for meta in sorted(viral_dir.glob("*/meta.json")):
        out = meta.parent / "transcript.json"
        if out.exists():
            transcript = Transcript.from_json(out.read_text(encoding="utf-8"))
            results.append({**_cached(meta.parent), "pieces": find(_all_words(transcript), vod)})

    moments = [
        {
            "time": clock(m["time"]),
            "start": round(m["start"], 1),
            "end": round(m["end"], 1),
            # förebildens bitar i tidsordning (ett cold open också), så att efterlikna klipper som förebilden
            "pieces": sorted([round(p["start"], 1), round(p["end"], 1)] for p in r["pieces"]),
            "note": " ".join(
                str(x)
                for x in (
                    _clean(r.get("title")).strip(),
                    r.get("views") and f"({r['views']} visningar)",
                    r.get("url"),
                )
                if x
            ),
        }
        for r in results
        if r["pieces"]
        for m in [_moment(r)]
    ]
    facit = viral_dir / "facit.yaml"
    facit.write_text(
        yaml.safe_dump({"vod": vod_id, "moments": moments}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    picks_path = vod_dir / "picks.json"
    picks = load_picks(picks_path) if picks_path.exists() else None
    if picks is None:
        print(
            f"{picks_path} saknas, så det finns inga klipp från appen att jämföra med. Här kommer klippen ifrån:"
        )
    for line in report(results, picks):
        print(line)
    print(f"Facit sparat i {facit}")
    return 0
