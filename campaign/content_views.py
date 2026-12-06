"""Hur många visningar kampanjens innehåll brukar få, för delen Visningar i kampanjbetyget (campaign/scout_score.py).

Två källor: kanalens bästa Twitch-klipp de senaste 30 dagarna (Helix, en sida) och kampanjens bästa klipp på
Content Rewards (den publika kampanjsidan, via examples.fetch). Twitch-kanalen kommer ur ClippingAlphas get_assets,
eller ur Helix via en VOD i get_assets när kanalposten saknas. Content Rewards-sidan kommer ur omdirigeringen bakom
ClippingAlphas /go/-länk.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TypeVar
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from clipsmith.config.loaders import load_secrets
from clipsmith.twitch.client import TwitchClient

from . import examples

log = logging.getLogger(__name__)

LOGIN = re.compile(r"[a-zA-Z0-9_]{3,25}")
TWITCH_HOSTS = {"twitch.tv", "www.twitch.tv"}
GO_PATH = re.compile(r"/go/\d+")
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
CR_CAMPAIGN = re.compile(rf"https://contentrewards\.com/c/campaigns/{UUID}")
VOD_PATH = re.compile(r"/videos/(\d+)")
TWITCH_DAYS = 30
TOP_CLIPS = 10  # betyget räknar de tio bästa klippen; Helix sorterar efter visningar, så en sida räcker
USER_AGENT = "klipp-bevakning/0.1 (low rate, read only)"
T = TypeVar("T")


def _login(value: object) -> str | None:
    return value.lower() if isinstance(value, str) and LOGIN.fullmatch(value) else None


def _twitch_path(url: object) -> str | None:
    """Sökvägen i en https-länk till Twitch, annars None."""
    if not isinstance(url, str):
        return None
    parsed = urlparse(url)
    return parsed.path if parsed.scheme == "https" and parsed.hostname in TWITCH_HOSTS else None


def _login_in_url(url: object) -> str | None:
    """Inloggningen ur https://www.twitch.tv/<login>/videos?filter=archives&sort=time."""
    path = _twitch_path(url)
    return None if path is None else _login(path.strip("/").split("/")[0])


def _vod_in_url(url: object) -> str | None:
    """Video-id ur https://www.twitch.tv/videos/<siffror>."""
    match = VOD_PATH.fullmatch(_twitch_path(url) or "")
    return match[1] if match else None


def _twitch_videos(assets: dict) -> list[dict]:
    return [v for v in assets.get("videos") or [] if isinstance(v, dict) and v.get("platform") == "twitch"]


def channel_from_assets(assets: dict) -> str | None:
    """Kampanjens Twitch-kanal ur get_assets: först kanalposten, annars kanalen på en video."""
    videos = _twitch_videos(assets)
    channels = [_login_in_url(v.get("url")) for v in videos if v.get("kind") == "channel"]
    return next((login for login in channels + [_login(v.get("channel")) for v in videos] if login), None)


def vod_from_assets(assets: dict) -> str | None:
    """Video-id för den första Twitch-VOD:en i get_assets, så att kanalen kan slås upp när kanalposten saknas."""
    return next((vod for vod in (_vod_in_url(v.get("url")) for v in _twitch_videos(assets)) if vod), None)


YOUTUBE_PREFIXES = ("https://www.youtube.com/", "https://youtu.be/")
TWITCH_VOD_URL = re.compile(r"https://www\.twitch\.tv/videos/\d+")
MOMENT_MAX_S = 90  # ett moment laddas ner som ett avsnitt på högst så många sekunder (B25)
MOMENTS_MAX = 5
VIDEOS_FOR_SPREAD = 3  # från så många videor med moment tas bara det bästa momentet per video


def _moment_source(video: dict) -> tuple[str, str] | None:
    """("youtube" eller "twitch_vod", url) för en av kreatörens egna videor med en url som går att ladda ner, annars
    None. Url:en blir utan tid och spellista: en YouTube watch-url behåller bara v=, youtu.be och Twitch-VOD blir
    utan query."""
    url = video.get("url")
    if video.get("kind") != "video" or not isinstance(url, str):
        return None
    if video.get("platform") == "youtube" and url.startswith(YOUTUBE_PREFIXES):
        parsed = urlparse(url)
        if parsed.path != "/watch":
            return "youtube", parsed._replace(query="", fragment="").geturl()
        v = parse_qs(parsed.query).get("v")
        return ("youtube", parsed._replace(query=urlencode({"v": v[0]}), fragment="").geturl()) if v else None
    bare = url.split("?")[0].split("#")[0]
    return ("twitch_vod", bare) if video.get("platform") == "twitch" and TWITCH_VOD_URL.fullmatch(bare) else None


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _moment(video: dict, moment: object) -> dict | None:
    """Ett moment i kontraktets form, kapat till MOMENT_MAX_S. None när tiderna eller score saknas eller är fel."""
    if not isinstance(moment, dict):
        return None
    start, end, score = (_seconds(moment.get(key)) for key in ("startSec", "endSec", "score"))
    if start is None or end is None or score is None or end <= start:
        return None
    title = video.get("title") if isinstance(video.get("title"), str) else ""
    label = moment.get("label")
    views = video.get("views")
    language = video.get("language")
    return {"url": video["url"], "start": start, "end": min(end, start + MOMENT_MAX_S),
            "title": label if isinstance(label, str) and label else title, "video_title": title,
            "views": views if isinstance(views, int) and not isinstance(views, bool) else None, "score": score,
            "language": language if isinstance(language, str) and language else None}


def creator_moments(assets: dict) -> dict[str, list[dict]]:
    """Moment ur kreatörens egna videor i get_assets, för delen Kreatören (B25): {"youtube": [...],
    "twitch_vod": [...]}. Högst MOMENTS_MAX per nyckel, högst score först, och bara det bästa per video när minst
    VIDEOS_FOR_SPREAD videor har moment. Tomma listor när inget finns."""
    by_video: dict[str, dict[str, list[dict]]] = {"youtube": {}, "twitch_vod": {}}
    videos = assets.get("videos")
    for video in videos if isinstance(videos, list) else []:
        found_source = _moment_source(video) if isinstance(video, dict) else None
        moments = video.get("moments") if found_source else None
        if not (found_source and isinstance(moments, list)):
            continue
        source, url = found_source
        for found in filter(None, (_moment({**video, "url": url}, moment) for moment in moments)):
            by_video[source].setdefault(found["url"], []).append(found)
    picked = {}
    for source, videos_found in by_video.items():
        best = [sorted(found, key=lambda m: -m["score"]) for found in videos_found.values()]
        pool = [found[0] for found in best] if len(best) >= VIDEOS_FOR_SPREAD else [m for found in best for m in found]
        picked[source] = sorted(pool, key=lambda m: -m["score"])[:MOMENTS_MAX]
    return picked


def go_link(url: object) -> str | None:
    """https://clippingalpha.com/go/<siffror> utan query, annars None."""
    parsed = urlparse(url if isinstance(url, str) else "")
    if parsed.scheme != "https" or parsed.hostname != "clippingalpha.com":
        return None
    return f"https://clippingalpha.com{parsed.path}" if GO_PATH.fullmatch(parsed.path) else None


def resolve_join(http: httpx.Client, join_url: str | None) -> str | None:
    """Content Rewards-sidan som /go/-länken leder till, utan query. Ett anrop, och omdirigeringen följs inte.
    None för andra länkar och svar, till exempel 404. Nätverksfel och tillfälliga fel (429 och 5xx) går vidare som
    httpx.HTTPError, så att länken provas igen. Cookies som /go/ sätter sparas inte i klienten."""
    link = go_link(join_url)
    if link is None:
        return None
    response = http.get(link, headers={"User-Agent": USER_AGENT}, follow_redirects=False)
    http.cookies.clear()  # spårningscookies (ca_vid, _fbp, _ttp) ska inte följa med till MCP-anropen
    if response.status_code == 429 or response.is_server_error:
        response.raise_for_status()
    if not response.is_redirect:
        return None
    target = response.headers["location"].split("?")[0].split("#")[0]
    return target if CR_CAMPAIGN.fullmatch(target) else None


TOP_CLIP_FIELDS = ("post_url", "title", "platform", "views", "video_url", "name")


def campaign_page(cr_url: str) -> dict | None:
    """Kampanjens klipp på Content Rewards och priset per land, högst en hämtning i timmen:
    {"clip_views": [...], "top_clips": [...], "geo": {...}}. top_clips har länk, titel, plattform, visningar,
    mp4-länk och klippare, för lärandet (viral.py). En ny kampanj utan klipp ger tomma listor. None när sidan inte
    går att läsa."""
    try:
        data = examples.fetch(cr_url)
    except RuntimeError as error:
        log.warning("Content Rewards: the views for %s could not be read: %s", cr_url, error)
        return None
    return {"clip_views": [clip["views"] for clip in data["clips"]],
            "top_clips": [{key: clip.get(key) for key in TOP_CLIP_FIELDS} for clip in data["clips"]],
            "geo": data.get("geo")}


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _helix(request: Callable[[TwitchClient], T], what: str) -> T | None:
    """Ett svar från Twitch Helix med appens nycklar, tolkat av request. None utan nycklar, vid fel och när svaret
    har en oväntad form; what säger vad som då uteblir."""
    secrets = load_secrets()
    if not (secrets.twitch_client_id and secrets.twitch_client_secret):
        log.warning("TWITCH_CLIENT_ID or TWITCH_CLIENT_SECRET is missing: %s", what)
        return None
    try:
        with TwitchClient(secrets.twitch_client_id, secrets.twitch_client_secret) as client:
            return request(client)
    except Exception as error:  # nätverk, nycklar, kanalen finns inte, oväntat svar: betyget räknas ändå
        log.warning("Twitch Helix did not answer as expected (%s): %s", type(error).__name__, what)
        return None


def _top_clips_page(client: TwitchClient, login: str, now: datetime) -> list[dict]:
    """En sida med kanalens högst tio bästa klipp de senaste 30 dagarna, som Helix ger dem. get_clips bläddrar upp
    till tio sidor, och de bästa klippen ligger redan på den första."""
    window = {"started_at": _rfc3339(now - timedelta(days=TWITCH_DAYS)), "ended_at": _rfc3339(now)}
    user_id = client.get_user_id(login)
    return client._get("/clips", {"broadcaster_id": user_id, "first": TOP_CLIPS, **window}).get("data") or []


def twitch_clip_views(login: str, now: datetime) -> list[int] | None:
    """Visningarna för kanalens högst tio bästa klipp de senaste 30 dagarna. En tom lista när kanalen inte har några.
    None utan nycklar, när kanalen inte finns och vid fel."""

    def clips(client: TwitchClient) -> list[int]:
        return [int(clip.get("view_count") or 0) for clip in _top_clips_page(client, login, now)]

    return _helix(clips, f"the Twitch views are not counted for {login}")


TOP_CLIP_KEYS = ("id", "url", "title", "view_count", "duration")


def twitch_top_clips(login: str, now: datetime) -> list[dict] | None:
    """Kanalens högst tio bästa klipp de senaste 30 dagarna, med id, url, title, view_count och duration, för
    delen Kreatören (campaign/creator.py). En tom lista när kanalen inte har några och när Twitch säger att kanalen
    inte finns (B33: då provar Kreatören nästa källa direkt). None utan nycklar och vid fel, som avbrott."""

    def clips(client: TwitchClient) -> list[dict]:
        try:
            page = _top_clips_page(client, login, now)
        except LookupError as error:  # get_user_id: Helix gav tom data för login, så kanalen finns inte
            if type(error) is not LookupError:  # KeyError och IndexError är ett trasigt svar: None via _helix
                raise
            return []
        return [{key: clip[key] for key in TOP_CLIP_KEYS} for clip in page]

    return _helix(clips, f"the Twitch clips are not read for {login}")


def twitch_login_from_vod(video_id: str) -> str | None:
    """Kanalen som har VOD:en, ur Helix GET /videos?id=<id>. None utan nycklar, när videon inte finns, vid fel och
    när user_login inte är en giltig inloggning (samma regel som för kanalen i get_assets)."""

    def login(client: TwitchClient) -> str | None:
        data = client._get("/videos", {"id": video_id}).get("data") or []
        return _login(data[0].get("user_login")) if data else None

    return _helix(login, f"the channel for VOD {video_id} is not looked up")
