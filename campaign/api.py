"""Kampanjlagrets vägar i clipsmiths server. Webbappen använder dem via /api/campaign/..."""

from __future__ import annotations

import filecmp
import itertools
import json
import logging
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from clipsmith.api.deps import get_db, verify_api_key
from clipsmith.db.models import Run, RunStatus
from clipsmith.models.chat import ChatLog

from . import bakgrunder, cleanup, editor, estimate, link, montage, overview, pipeline, preferences, runinfo, streams, viralpoang, vodfiles
from .budget import BudgetExceeded, SessionFrameExceeded, budget_from_settings, current_session
from .caption import PROBLEM_STARTS, check_caption
from .cliplog import (OLD_OWN_FILES_TITLE, OWN_FILES_TITLE, POST_STATUSES, STAT_KEYS, STATUSES, UPLOADS, ClipLog,
                      UploadRunning, card_runs, check_reject_reason, own_file)
from .config import OPPER_MISSING, Settings, load_settings
from .media import need, probe, run
from .metrics import clip_length, format_stats, reached_min_7d
from .moments import Moments
from .montage import run_job as short_clips_job
from .pipeline import finish_run, run_campaign_vod
from .profile import PLATFORMS, Profile, load_profile
from .rules import NO_FORMAT, OLD_NO_FORMAT, approval_problems, current_problems, is_general
from .vodinfo import VodNotFound, vod_facts

router = APIRouter(prefix="/campaign", tags=["campaign"])
logger = logging.getLogger(__name__)
_start_lock = threading.Lock()  # bara en körning i taget, också när två anrop kommer samtidigt
_copy_lock = threading.Lock()  # en egen fil kopieras i taget; _start_lock hålls inte under en lång kopia


# Vilka steg ett klipp får ta. Från underkand kommer man bara vidare genom att rätta problemen.
# Efter postningen går det att ta ett steg bakåt, så att ett felklick går att ångra.
NEXT_STATUS: dict[str, set[str]] = {
    "renderad": {"godkand", "nekad"},
    "underkand": {"nekad"},
    "godkand": {"postad", "postad_utan_lank", "nekad", "renderad"},
    "postad_utan_lank": {"godkand"},  # Ångra på Att posta
    "nekad": {"renderad", "godkand"},  # godkand: Ångra på Att posta; samma kontroller som ett nytt ja
    "postad": {"inskickad", "godkand"},
    "inskickad": {"analytics_inskickad", "betald", "postad"},
    "analytics_inskickad": {"betald", "inskickad"},
    "betald": {"inskickad", "analytics_inskickad"},
    "redigeras": set(),  # i Editing: bara editorns vägar flyttar klippet
}

# Postlänkens domän per plattform.
PLATFORM_HOSTS = {"tiktok": ("tiktok.com",), "youtube_shorts": ("youtube.com", "youtu.be"),
                  "instagram_reels": ("instagram.com",)}
PLATFORM_NAMES = {"tiktok": "TikTok", "youtube_shorts": "YouTube Shorts", "instagram_reels": "Instagram Reels"}


def _link_problem(link: str, platform: str | None) -> str | None:
    """Felet i postlänken, eller None. En riktig https-adress, på plattformens domän om den är vald."""
    parts = urlparse(link)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or "." not in host:
        return "The link must be a full address starting with https://, for example https://www.tiktok.com/@you/video/123."
    hosts = PLATFORM_HOSTS.get(platform or "", ())
    if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
        name = PLATFORM_NAMES.get(platform or "", platform)
        return f"The link goes to {host}, but the platform is {name}. Check the link and the platform."
    return None


def get_settings() -> Settings:
    return load_settings()


def needs_frame(settings: Settings = Depends(get_settings)) -> None:
    """För vägar som MCP-verktygen märkta "Costs money" använder: en kampanjsession utan godkänd ram, eller med slut
    ram, nekas direkt i stället för att jobbet dör i bakgrunden. Gäller också när Claude går på abonnemanget (K13).
    Webben och vanliga Claude-sessioner har ingen ram."""
    session = current_session.get()
    if session is None:
        return
    try:
        budget_from_settings(settings).check_frame(session)
    except SessionFrameExceeded as error:
        raise HTTPException(400, f"{error} {error.advice}") from error


PAID = [Depends(verify_api_key), Depends(needs_frame)]


def _log(settings: Settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def _profile(name: str, settings: Settings) -> Profile:
    try:
        return load_profile(name, settings.profiles_dir)
    except (SystemExit, Exception) as error:
        raise HTTPException(400, f"The campaign {name} cannot be read.") from error


def _profile_names(settings: Settings) -> list[str]:
    return sorted(p.stem for p in settings.profiles_dir.glob("*.yaml") if not p.stem.startswith("_"))


def _turned_off(settings: Settings) -> set[str]:
    """Kampanjer med active: false. Deras streams, projekt, klipp och siffror döljs i appen."""
    off = set()
    for name in _profile_names(settings):
        try:
            active = load_profile(name, settings.profiles_dir).active
        except (SystemExit, Exception):  # en trasig fil räknas som på, så att den syns och kan rättas
            active = True
        if not active:
            off.add(name)
    return off


# ---------- kampanjer ----------

# Nycklarna gäller hela appen. De står i problems, så att en körning stoppas, och i key_problems, så att
# webben kan visa dem en gång i stället för på varje kampanj.
# Opper-nyckeln behövs bara när Opper är valt för transkriberingen (Settings > Transcription).
KEY_PROBLEMS = (("opper_api_key", OPPER_MISSING),
                # med abonnemanget och claude -p behövs ingen nyckel (Settings.claude_ready)
                ("claude_ready", "Claude key (ANTHROPIC_API_KEY) is missing. Add it under Settings."))
# Profilens problem som gör varje klipp underkänt i regelkontrollen (campaign/rules.py).
FAILS_CLIPS = ("The overlay image is missing", "on_screen_text.text is empty")


def campaign_state(blocking: list[str], problems: list[str]) -> str:
    """Kampanjens läge i ord, utan nycklarna. Kampanjer, kampanjsidan och Kontroll visar samma text."""
    if blocking:
        return "Not ready"
    if not problems:
        return "Ready"
    if any(problem.startswith(FAILS_CLIPS) for problem in problems):
        return "Can run, but the clips fail the check until the warnings are fixed"
    return "Can run, but fix the warnings in the campaign settings first"


def _whole(seconds: float) -> float | int:
    return int(seconds) if float(seconds).is_integer() else seconds


def _layout_problems(mode: str, rects_set: bool, root: Path) -> list[str]:
    """Det som saknas för kampanjens bildläge: rutorna i stacked, en bakgrundsvideo i split."""
    if mode == "stacked" and not rects_set:
        return ["Facecam and game boxes are not set up. Drag them under Facecam."]
    if mode == "split":
        try:
            bakgrunder.resolve(root, None)
        except ValueError as error:
            return [str(error)]
    return []


def _describe_profile(name: str, settings: Settings, path: Path | None = None) -> dict:
    """Kampanjen som den visas i appen. `path` läser profilen från en annan fil, till exempel en tmp-fil
    som ska kontrolleras innan den ersätter profilen."""
    from .profile_edit import config_file, read_config

    profile = load_profile(path or name, settings.profiles_dir)
    problems = profile.problems(settings.root)
    blocking: list[str] = []
    channel = profile.streamer.lower()
    clip_min_s = clip_max_s = None
    mode, rects_set = None, False
    if not profile.clipsmith_config:
        blocking.append("The campaign has no clipsmith_config, the settings file. Add it under Advanced (YAML).")
    else:
        try:  # bara en .yaml-fil i projektmappen, och felets text citerar aldrig filen
            cfg = read_config(config_file(settings.root, profile.clipsmith_config))
        except ValueError as error:
            blocking.append(str(error))
        else:
            # Ingen kanal i config-filen: kampanjen använder bara egna videor, och Twitch frågas aldrig.
            channel = cfg.channels[0] if cfg.channels else ""
            clip_min_s, clip_max_s = cfg.clip.min_seconds, cfg.clip.max_seconds
            mode = cfg.reframe.mode
            rects_set = bool(cfg.reframe.webcam_rect and cfg.reframe.gameplay_rect)
            blocking += _layout_problems(mode, rects_set, settings.root)
    keys = [text for field, text in KEY_PROBLEMS
            if not getattr(settings, field) and (field != "opper_api_key" or settings.engine == "opper")]
    return {
        "name": name,
        "streamer": profile.streamer,
        "campaign": profile.raw.get("campaign") or profile.raw.get("name") or name,
        "language": profile.language,
        "channel": channel,
        "source": "twitch" if channel else "local",
        "clip_min_s": clip_min_s,
        "clip_max_s": clip_max_s,
        # Det kampanjen tillåter. Regelkontrollen använder det; clip_min_s och clip_max_s är det appen klipper.
        "allowed_min_s": _whole(profile.min_seconds),
        "allowed_max_s": _whole(profile.max_seconds),
        "formats": [{"id": f["id"], "name": f.get("name", f["id"]),
                     "description": f.get("description", "")} for f in profile.formats],
        "problems": blocking + keys + problems,
        "key_problems": keys,
        "state": campaign_state(blocking, problems),
        "ready": not (blocking or keys),
        "active": profile.active,
        "archived": profile.archived,
        "facecam": {"required": profile.facecam_required, "camera": profile.facecam_required or mode == "stacked",
                    "rects_set": rects_set},
        "scout_ref": profile.raw.get("scout_ref") if isinstance(profile.raw.get("scout_ref"), str) else None,
    }


@router.get("/profiles", summary="Campaigns that can run")
def list_profiles(settings: Settings = Depends(get_settings)) -> list[dict]:
    result = []
    for name in _profile_names(settings):
        try:
            result.append(_describe_profile(name, settings))
        except (SystemExit, Exception) as error:  # en trasig fil ska inte dölja de andra kampanjerna
            result.append({"name": name, "streamer": "", "campaign": name, "language": "",
                           "channel": "", "clip_min_s": None, "clip_max_s": None,
                           "formats": [], "ready": False, "active": True, "archived": False, "source": "twitch",
                           "problems": [f"The campaign file cannot be read: {error}"], "key_problems": [],
                           "state": "Not ready"})
    return result


# ---------- VOD ----------


LIVE = "The stream is live. Wait until it ends."
SSD_MISSING = "The SSD is not connected."


def _mp4(vod_id: str, settings: Settings) -> Path:
    return settings.work_dir / vod_id / f"{vod_id}.mp4"


def _facts(vod_id: str, fresh: bool = False) -> dict:
    try:
        return vod_facts(vod_id, fresh)
    except VodNotFound as error:
        raise HTTPException(404, f"No VOD with ID {vod_id} found on Twitch.") from error
    except Exception as error:  # twitch-dl kastar olika fel när Twitch inte svarar
        raise HTTPException(502, "Twitch is not responding. Try again in a while.") from error


def storage(settings: Settings) -> dict:
    """Ledigt utrymme där work/ ligger. work/ och out/ kan vara länkar till SSD:n. En trasig länk betyder
    att SSD:n inte sitter i: då visar appen det, och ingen körning startar."""
    if any(path.is_symlink() and not path.exists() for path in (settings.work_dir, settings.out_dir)):
        return {"free_gb": 0.0, "total_gb": 0.0, "connected": False, "problem": SSD_MISSING}
    free_gb, total_gb = estimate.disk_gb(settings.work_dir)  # disk_gb följer länken till SSD:n
    return {"free_gb": free_gb, "total_gb": total_gb, "connected": True, "problem": None}


def _downloaded(facts: dict, settings: Settings) -> bool:
    """Hela VOD:en finns på disken. En fil som hämtades medan streamen pågick är kortare och räknas inte."""
    mp4 = _mp4(facts["vod_id"], settings)
    if not mp4.exists():
        return False
    try:
        return probe(mp4)["duration"] >= facts["duration_s"] - 60
    except RuntimeError:  # ffprobe kan inte läsa filen: den är trasig eller halv
        return False


def _remove_half_download(vod_id: str, settings: Settings) -> None:
    """En halv video och det som gjordes av den. Körningen hämtar och gör om allt."""
    folder = settings.work_dir / vod_id
    for name in (f"{vod_id}.mp4", "transcript.json", "chat.json"):
        (folder / name).unlink(missing_ok=True)
    shutil.rmtree(folder / "delar", ignore_errors=True)


def _opper_price(settings: Settings) -> float | None:
    """Oppers pris per minut ljud för modellen i .env, från priser.yaml. None om det inte står där.
    0 när den lokala modellen transkriberar: den kostar inget."""
    if settings.engine == "local":
        return 0.0
    return budget_from_settings(settings).audio_price(settings.transcribe_model)


def _estimate(facts: dict, settings: Settings, disk: dict) -> dict:
    downloaded = _downloaded(facts, settings)
    transcribed = (settings.work_dir / facts["vod_id"] / "transcript.json").exists()
    return {"downloaded": downloaded,
            "estimate": estimate.estimate(facts["duration_s"], disk["free_gb"], downloaded,
                                          _opper_price(settings), transcribed,
                                          estimate.transcribe_rate(settings.engine, settings.local_whisper_model))}


@router.get("/vod/{vod_id}", summary="Facts about a Twitch VOD before the project starts")
def vod_info(vod_id: str = PathParam(pattern=r"^\d{6,15}$"),
             settings: Settings = Depends(get_settings)) -> dict:
    facts = _facts(vod_id)
    disk = storage(settings)
    problems = [text for text, hit in ((LIVE, facts["live"]), (SSD_MISSING, not disk["connected"])) if hit]
    campaigns = [p["name"] for p in list_profiles(settings)
                 if p["active"] and p["channel"] and p["channel"].lower() == facts["channel"]]
    return {**facts, **_estimate(facts, settings, disk), "campaigns": campaigns, "problems": problems,
            "fast_campaigns": [name for name in campaigns if runinfo.fast(name, settings)]}


# ---------- länk till en video var som helst ----------

TWITCH_LINK = "This is a Twitch link. Use the VOD."


def _link_facts(url: str, fresh: bool = False) -> dict:
    from yt_dlp.utils import DownloadError, ExtractorError

    try:
        return link.link_facts(url, fresh)
    except link.LinkError as error:
        raise HTTPException(400, str(error)) from error
    except (DownloadError, ExtractorError, OSError) as error:  # sidan svarar inte; andra fel är buggar
        # Bara sidans namn i loggen: en länks query kan ha en nyckel eller en token.
        logger.warning("Link facts failed with %s for %s", type(error).__name__, urlparse(url.strip()).hostname)
        raise HTTPException(502, "The site is not responding or the video cannot be read. "
                                 "Try again in a while.") from error


def _takes_links(profile: Profile) -> bool:
    """Kampanjen får ta videor från länkar var som helst: source.links: true i profilen."""
    source = profile.raw.get("source")
    return isinstance(source, dict) and source.get("links") is True


def _link_campaigns(settings: Settings) -> list[str]:
    """Aktiva kampanjer som tar länkar."""
    names = []
    for name in _profile_names(settings):
        try:
            profile = load_profile(name, settings.profiles_dir)
        except (SystemExit, Exception):  # en trasig profil syns redan i list_profiles
            continue
        if profile.active and _takes_links(profile):
            names.append(name)
    return names


def _fits(names: list[str]) -> str:
    """Kampanjerna som passar, eller att Robin kan skapa en ny. Svansen på felet när den valda inte passar."""
    if names:
        return f"Campaigns that fit: {', '.join(names)}. Choose one of them, or create a new campaign."
    return "No campaign fits. Create a new campaign under Campaigns."


@router.get("/link", summary="Facts about a video from a link before the project starts")
def link_info(request: Request, url: str = Query(max_length=2000),
              settings: Settings = Depends(get_settings)) -> dict:
    # Servern hämtar från länken: en annan webbsida får inte be den om det (läsningar har inget Origin-skydd).
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Forbidden: another site may not ask the app to read links.")
    if link.twitch_vod(url):  # webben skickar Twitch-länkar till /vod
        raise HTTPException(400, TWITCH_LINK)
    facts = _link_facts(url)
    disk = storage(settings)
    problems = [text for text, hit in ((LIVE, facts["live"]), (SSD_MISSING, not disk["connected"])) if hit]
    campaigns = _link_campaigns(settings)
    return {**facts, **_estimate(facts, settings, disk), "campaigns": campaigns, "problems": problems,
            "fast_campaigns": [name for name in campaigns if runinfo.fast(name, settings)]}


@router.get("/streams", summary="The latest streams for the campaigns' channels")
def list_streams(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> list[dict]:
    campaigns: dict[str, list[str]] = {}
    games: dict[str, set[str]] = {}  # kanal -> kampanjernas preferred_games, små bokstäver
    for profile in list_profiles(settings):
        if profile["active"] and profile["channel"]:
            channel = profile["channel"].lower()
            campaigns.setdefault(channel, []).append(profile["name"])
            try:
                preferred = load_profile(profile["name"], settings.profiles_dir).preferred_games
            except (SystemExit, Exception):  # en trasig profil syns redan i list_profiles; den ger inga spel
                preferred = []
            games.setdefault(channel, set()).update(g.lower() for g in preferred if g)
    found, failed = [], 0
    for channel, names in campaigns.items():
        try:
            found += [{**s, "campaigns": names} for s in streams.score(streams.channel_streams(channel), games[channel])]
        except Exception as error:  # twitch-dl kastar olika fel när Twitch inte svarar
            logger.warning("Twitch svarade inte för kanalen %s: %s", channel, error)
            failed += 1
    if campaigns and failed == len(campaigns):
        raise HTTPException(502, "Twitch is not responding. Try again in a while.")
    log = _log(settings)
    clips = log.list()
    latest = card_runs(log.runs(), lambda m: m["vod_id"])  # den senaste, men inte chattens om det finns en annan
    for stream in found:
        stream.update(runinfo.stream_run(latest.get(stream["vod_id"]), db, clips))
    streams.recommend(found)
    return sorted(found, key=lambda s: s["created_at"] or "", reverse=True)


# ---------- körningar ----------


class CampaignRunCreate(BaseModel):
    profile: str
    vod_id: str | None = Field(default=None, pattern=r"^\d{6,15}$")
    url: str | None = Field(default=None, max_length=2000)  # en länk till en video var som helst
    game: str | None = None
    start_s: float = 0.0
    end_s: float = 0.0
    focus: str = Field(default="", max_length=300)
    min_s: int | None = None
    max_s: int | None = None
    mode: Literal["klipp", "ogonblick", "sok"] = "klipp"  # ogonblick: stannar efter urvalet, Robin väljer själv
    query: str | None = Field(default=None, max_length=200)  # det läget sok söker efter

    @model_validator(mode="after")
    def _query_for_sok(self) -> CampaignRunCreate:
        self.query = ((self.query or "").strip() or None) if self.mode == "sok" else None
        if self.mode == "sok" and not self.query:
            raise ValueError("Write what to search for.")
        return self

    @model_validator(mode="after")
    def _vod_or_url(self) -> CampaignRunCreate:
        self.url = (self.url or "").strip() or None  # en tom länk är ingen länk
        if (self.vod_id is None) == (self.url is None):
            raise ValueError("Give either vod_id or url.")
        return self


@router.post("/runs", status_code=201, summary="Start a project for a campaign",
             dependencies=PAID)
def create_run(
    body: CampaignRunCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    url = body.url or ""  # redan utan mellanslag (_vod_or_url)
    vod_id = link.twitch_vod(url) if url else None
    if vod_id:  # en Twitch-länk går den vanliga vägen, med kanalkollen
        try:  # samma kontroll som ett VOD-id (6-15 siffror); model_copy kör den inte
            body = CampaignRunCreate(**{**body.model_dump(), "vod_id": vod_id, "url": None})
        except ValidationError as error:
            raise HTTPException(400, "The Twitch link has no valid VOD number. "
                                     "Paste the link to the whole VOD.") from error
        url = ""
    # Dolda kampanjer finns inte här, utom General (_ingen), som tar alla kanaler och länkar.
    if body.profile.startswith("_") and not is_general(body.profile):
        raise HTTPException(404, f"The campaign {body.profile} does not exist.")
    return _create_run(body, request, background_tasks, db, settings, source_url=url or None)


def _own_file_missing(vod_id: str, settings: Settings, source_url: str | None = None) -> str | None:
    """En körning från en egen fil (python -m campaign local) har filens namn som VOD-id. Den körs om
    från work/<id>/<id>.mp4. Finns filen inte kvar, kan appen inte köra den igen. En körning från en länk
    (source_url) hämtar videon igen."""
    if vod_id.isdigit() or source_url or _mp4(vod_id, settings).exists():
        return None
    return (f"The project's source file no longer exists ({vod_id}.mp4 in work/), for example because it was deleted "
            "to free up space. Run again does not work. Run the file again with python -m campaign local.")


def _start_checks(body: CampaignRunCreate, settings: Settings,
                  source_url: str | None = None) -> tuple[Profile, dict, int, int, dict]:
    """Det som ska stämma innan något hämtas eller kopieras: kampanjen, klippens längd, SSD:n och budgeten.
    Ger kampanjen, dess läge, kortaste och längsta längd, och disken."""
    profile = _profile(body.profile, settings)
    if source_url and not (is_general(profile.name) or _takes_links(profile)):
        raise HTTPException(400, f"The campaign {profile.name} only takes videos from its own source, "
                                 "not from a link. Turn on source.links in the campaign to allow links. "
                                 + _fits(_link_campaigns(settings)))
    ready = _describe_profile(profile.name, settings)
    if not ready["ready"]:
        raise HTTPException(400, " ".join(ready["problems"]))

    low, high = ready["clip_min_s"], ready["clip_max_s"]
    min_s, max_s = body.min_s or low, body.max_s or high
    if not low <= min_s <= max_s <= high:
        raise HTTPException(400, f"The clip length must be between {low} and {high} seconds, "
                                 "and the shortest length cannot be longer than the longest.")
    disk = storage(settings)
    if not disk["connected"]:
        raise HTTPException(400, SSD_MISSING)
    try:
        budget_from_settings(settings).check()  # dags- och månadstaket, innan 15 GB hämtas
    except BudgetExceeded as error:
        raise HTTPException(400, f"{error} The project does not start. {error.advice}") from error
    return profile, ready, min_s, max_s, disk


def _create_run(body: CampaignRunCreate, request: Request, background_tasks: BackgroundTasks, db: Session,
                settings: Settings, own_file: dict | None = None, source_url: str | None = None) -> dict:
    """own_file: titel, kanal, bild och längd för en körning från en egen fil. Den körs från filen i work/, utan Twitch.
    source_url: en länk till en video var som helst. Utan own_file hämtas videon från länken."""
    vod_id = body.vod_id or link.link_id(source_url or "")
    profile, ready, min_s, max_s, disk = _start_checks(body, settings, source_url)
    general = is_general(profile.name)
    if own_file is not None:
        problem = _own_file_missing(vod_id, settings)
        if problem:
            raise HTTPException(409, problem)
        facts = {key: own_file[key] for key in ("title", "channel_name", "thumbnail_url", "duration_s")}
    elif source_url:
        facts = _link_facts(source_url, fresh=True)  # färska fakta, så att diskkollen har rätt längd
        if facts["live"]:
            raise HTTPException(400, LIVE)
        _check_space(facts, settings, disk, "video")
    else:
        facts = _facts(vod_id, fresh=True)  # färska fakta, så att diskkollen har rätt längd
        if facts["live"]:
            raise HTTPException(400, LIVE)
        if not general and (not facts["channel"] or facts["channel"] != ready["channel"].lower()):
            raise HTTPException(400, f"The VOD is from {facts['channel_name'] or 'an unknown channel'}, not from "
                                     f"the campaign's channel {ready['channel']}. The campaign may only use "
                                     "the streamer's own streams. "
                                     + _fits([p["name"] for p in list_profiles(settings)
                                              if p["active"] and p["channel"].lower() == facts["channel"]]))
        _check_space(facts, settings, disk)

    focus = body.focus.strip()
    game = (body.game or "").strip() or None
    with _start_lock:
        if request.app.state.active_run_id is not None:
            raise HTTPException(429, "A project is already getting clips. Wait until it is done.")
        if editor.lock.locked():  # redigeraren kollar active_run_id under samma lås
            raise HTTPException(409, "A clip is being edited right now. Wait until the edit is done.")
        # Kollas igen här, där ingen annan körning kan skriva filen: en halv video används aldrig.
        if own_file is None and _mp4(vod_id, settings).exists() and not _downloaded(facts, settings):
            _remove_half_download(vod_id, settings)
        # General har ingen egen kanal: körningen får videons.
        channel = (facts.get("channel") or "") if general else ready["channel"]
        run = Run(vod_id=vod_id, channel=channel, status=RunStatus.pending)
        db.add(run)
        db.commit()
        db.refresh(run)
        request.app.state.active_run_id = run.id
    try:
        _log(settings).add_run(run.id, vod_id, profile.name, game, focus=focus or None,
                               min_s=min_s, max_s=max_s, title=facts["title"],
                               channel_name=facts["channel_name"], thumbnail_url=facts["thumbnail_url"],
                               duration_s=facts["duration_s"], start_s=body.start_s, end_s=body.end_s,
                               source_url=source_url, mode=body.mode, query=body.query)
    except Exception:  # annars står körningen som pågående, och appen säger 429 tills servern startas om
        run.status, run.error = RunStatus.failed, "The project could not be saved in the clip log. Try again."
        db.commit()
        request.app.state.active_run_id = None
        raise
    background_tasks.add_task(run_campaign_vod, run.id, vod_id, profile.name, game, settings,
                              start_s=body.start_s, end_s=body.end_s, focus=focus, min_s=min_s,
                              max_s=max_s, local=own_file is not None,
                              url="" if own_file is not None else (source_url or ""), mode=body.mode,
                              query=body.query or "",
                              app=request.app)
    return run.to_dict()


def _check_space(facts: dict, settings: Settings, disk: dict, what: str = "VOD") -> None:
    """what: "VOD" för Twitch, "video" för en länk."""
    space = _estimate(facts, settings, disk)
    if not space["estimate"]["fits"]:
        need = space["estimate"]["download_gb"] * 1.1 + 1
        raise HTTPException(400, f"Not enough disk. The {what} needs about {need:.1f} GB with margin, "
                                 f"and {space['estimate']['disk_free_gb']} GB is free.")


# ---------- en egen fil på datorn ----------

SIZE_FILE = "source-size"  # byte i filen som kopierades; ligger kvar när videon tas bort


def _same_source(vod_id: str, src: Path, settings: Settings) -> bool:
    """Id:t är ledigt, eller hör redan till samma fil. Annars skulle en annan fil med samma namn få den gamla
    videon, transkriptet eller klippen."""
    mp4 = _mp4(vod_id, settings)
    if mp4.exists():
        return filecmp.cmp(src, mp4)  # storlek och tid, och innehållet när bara tiden skiljer
    if not mp4.parent.exists():
        return not (settings.out_dir / vod_id).exists()
    size = mp4.with_name(SIZE_FILE)
    return size.exists() and size.read_text() == str(src.stat().st_size)


def own_file_id(src: Path, settings: Settings) -> str:
    """Projektets VOD-id och mapp i work/ för en egen fil: filens namn med säkra tecken, och _2, _3 och så vidare
    när en annan fil redan har namnet."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", src.stem).strip("_-")[:80] or "file"
    if name.lower() == UPLOADS or not own_file(name):  # Egna videor, en Twitch-VOD eller en del av en stream
        name = f"file_{name}"
    ids = itertools.chain([name], (f"{name}_{n}" for n in itertools.count(2)))
    return next(vod_id for vod_id in ids if _same_source(vod_id, src, settings))


def copy_own_file(src: Path, vod_id: str, settings: Settings) -> None:
    """Lägg filen som work/<id>/<id>.mp4, om den inte redan finns där, och en tom chatt."""
    mp4 = _mp4(vod_id, settings)
    mp4.parent.mkdir(parents=True, exist_ok=True)
    if not mp4.exists():
        mp4.with_name(SIZE_FILE).write_text(str(src.stat().st_size))
        half = mp4.with_name(f"{vod_id}.del.mp4")  # vodfiles tar bort den om servern dör mitt i kopian
        try:
            shutil.copy2(src, half)
            half.replace(mp4)
        finally:
            half.unlink(missing_ok=True)
    chat = mp4.with_name("chat.json")
    if not chat.exists():  # en egen fil har ingen chatt; annars frågar clipsmith Twitch efter den
        chat.write_text(ChatLog(video_id=vod_id, messages=[]).to_json(), encoding="utf-8")


def own_file_facts(src: Path, profile: Profile) -> dict:
    """Det klipploggen sparar i stället för fakta från Twitch."""
    return {"title": src.stem.replace("_", " ").strip(), "channel_name": profile.streamer, "thumbnail_url": None,
            "duration_s": round(probe(src)["duration"])}


class LocalRunCreate(BaseModel):
    profile: str
    path: str = Field(max_length=2000)  # hela sökvägen till en mp4 på datorn där servern kör
    game: str | None = Field(default=None, max_length=300)
    focus: str = Field(default="", max_length=300)
    min_s: int | None = None
    max_s: int | None = None


def _copy_with_room(src: Path, settings: Settings, free_gb: float) -> str:
    """Kopiera filen till work/ och ge projektets VOD-id. En kopia i taget."""
    if not _copy_lock.acquire(blocking=False):
        raise HTTPException(429, "Another file is being copied right now. Wait until it is done.")
    try:
        vod_id = own_file_id(src, settings)
        need_gb = src.stat().st_size / estimate.GB * 1.1 + 1  # samma marginal som _check_space
        if not _mp4(vod_id, settings).exists() and need_gb > free_gb:
            raise HTTPException(400, f"Not enough disk. The file needs about {need_gb:.1f} GB with margin, "
                                     f"and {free_gb} GB is free.")
        copy_own_file(src, vod_id, settings)
        return vod_id
    except OSError as error:
        raise HTTPException(500, f"The file could not be copied to work/: {error.strerror or error}") from error
    finally:
        _copy_lock.release()


@router.post("/runs/local", status_code=201, summary="Start a project from an mp4 file on this computer",
             dependencies=PAID)
def create_local_run(
    body: LocalRunCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Samma sak som python -m campaign local. Alla kampanjer får ta egna filer, som i terminalen."""
    if body.profile not in _profile_names(settings) and not is_general(body.profile):
        raise HTTPException(404, f"The campaign {body.profile} does not exist.")
    src = Path(os.path.expanduser(body.path))
    if not src.is_absolute() or src.suffix.lower() != ".mp4" or not src.is_file():
        raise HTTPException(400, f"No .mp4 file found: {body.path}. Give the full path to an .mp4 file.")
    values = body.model_dump(exclude={"path"})
    profile, *_, disk = _start_checks(CampaignRunCreate.model_construct(**values), settings)
    if request.app.state.active_run_id is not None:  # _create_run kollar igen under _start_lock
        raise HTTPException(429, "A project is already getting clips. Wait until it is done.")
    try:
        facts = own_file_facts(src, profile)
    except RuntimeError as error:
        raise HTTPException(400, "The file cannot be read as a video.") from error
    vod_id = _copy_with_room(src, settings, disk["free_gb"])
    return _create_run(CampaignRunCreate.model_construct(**values, vod_id=vod_id), request, background_tasks, db,
                       settings, own_file=facts)


@router.post("/runs/{run_id}/retry", status_code=201, summary="Run a failed project again",
             dependencies=PAID)
def retry_run(
    run_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """En ny körning med samma kampanj, VOD och val. Samma kontroller som en ny körning."""
    meta = _log(settings).run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not exist.")
    run = db.get(Run, run_id)
    if run is not None and run.status != RunStatus.failed:  # saknas den i clipsmiths databas visas den som failed
        raise HTTPException(400, "Only a project that failed or was cancelled can run again.")
    values = dict(profile=meta["profile"], vod_id=meta["vod_id"], game=meta["game"],
                  start_s=meta.get("start_s") or 0.0, end_s=meta.get("end_s") or 0.0,
                  focus=meta["focus"] or "", min_s=meta["min_s"], max_s=meta["max_s"], mode=meta["mode"] or "klipp",
                  query=meta.get("query"))
    if meta["vod_id"].isdigit():
        return _create_run(CampaignRunCreate(**values), request, background_tasks, db, settings)
    # En egen fil: VOD-id är filens namn och klarar inte kontrollen för Twitch-id. En länk körs från filen
    # när den finns kvar, annars hämtas den igen från länken.
    source_url = meta.get("source_url")
    own_file = None if source_url and not _mp4(meta["vod_id"], settings).exists() else meta
    return _create_run(CampaignRunCreate.model_construct(**values), request, background_tasks, db, settings,
                       own_file=own_file, source_url=source_url)


def _with_facts(meta: dict, log: ClipLog) -> dict:
    """Körningar från före VOD-fakta: hämta och spara dem. Svarar inte Twitch visas körningen som förut."""
    if meta["title"] is not None:
        return meta
    try:
        facts = vod_facts(meta["vod_id"])
    except Exception:  # twitch-dl kastar olika fel; utan fakta visar webben VOD-numret
        return meta
    fields = {key: facts[key] for key in ("title", "channel_name", "thumbnail_url", "duration_s")}
    log.set_run_facts(meta["run_id"], **fields)
    return {**meta, **fields}


@router.get("/runs", summary="The projects, one per stream and campaign, newest first")
def list_runs(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> list[dict]:
    log = _log(settings)
    clips = log.list()
    off = _turned_off(settings)
    # Ett projekt per stream och kampanj: Kör igen och en ny körning på samma VOD visas som samma projekt,
    # med den senaste körningen. Klippen delas redan per VOD och kampanj (runinfo.run_clips). En körning från
    # chatten tar inte över kortet. Egna filer har också project_id: webben visar dem i kampanjens projekt,
    # men Klippen, Att posta och MCP-servern letar upp körningen här med vod_id och kampanj.
    latest = card_runs([meta for meta in log.runs() if meta["profile"] not in off],
                       lambda m: (m["vod_id"], m["profile"]))
    return [runinfo.describe(_with_facts(meta, log), db, clips, settings)[0]
            for meta in sorted(latest.values(), key=lambda m: m["run_id"], reverse=True)]


# ---------- projekt för egna filer ----------


def _describe_project(project: dict, log: ClipLog, db: Session, settings: Settings) -> dict:
    runs, clips = log.runs(), log.list()
    files = runinfo.project_files([m for m in runs if m["project_id"] == project["id"]], db, clips, settings)
    streamer = project["title"].removeprefix(OWN_FILES_TITLE).removeprefix(OLD_OWN_FILES_TITLE)  # streamerns namn
    if project["title"].startswith(OLD_OWN_FILES_TITLE):  # gamla projekt har svensk titel i klipp.db
        project = {**project, "title": f"{OWN_FILES_TITLE}{streamer}"}
    return runinfo.describe_project(project, streamer, files, runinfo.project_clips(project, runs, clips))


@router.get("/projects", summary="The campaigns' projects for own files and uploads, latest first")
def list_projects(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> list[dict]:
    log = _log(settings)
    off = _turned_off(settings)
    found = [_describe_project(project, log, db, settings) for project in log.projects()
             if project["profile"] not in off]
    return sorted(found, key=lambda p: (p["updated"] or "", p["id"]), reverse=True)


@router.get("/projects/{project_id}", summary="A project for own files, with the files and clips")
def get_project(project_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    project = log.get_project(project_id)
    if project is None:
        raise HTTPException(404, "The project does not exist.")
    return _describe_project(project, log, db, settings)


@router.get("/runs/{run_id}", summary="A project with progress per step")
def get_run(run_id: int, db: Session = Depends(get_db),
            settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    meta = log.run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not exist.")
    meta = _with_facts(meta, log)
    out, progress = runinfo.describe(meta, db, log.list(), settings)
    out.update(runinfo.steps_and_cost(progress, meta["duration_s"], _opper_price(settings),
                                      runinfo.fast(meta["profile"], settings)))
    out["retry_problem"] = _own_file_missing(meta["vod_id"], settings, meta.get("source_url"))  # varför Kör igen inte går
    out["moments"] = Moments(log.db_path).count(run_id) if meta["mode"] in ("ogonblick", "sok") else 0
    return out


@router.get("/runs/{run_id}/cost", summary="What a project cost: dollars and calls per AI engine")
def get_run_cost(run_id: int, settings: Settings = Depends(get_settings)) -> dict:
    if _log(settings).run(run_id) is None:
        raise HTTPException(404, "The project does not exist.")
    return budget_from_settings(settings).run_cost(run_id)


@router.post("/runs/{run_id}/cancel", status_code=202, summary="Cancel a running project",
             dependencies=[Depends(verify_api_key)])
def cancel_run(run_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    """Körningen stoppar vid nästa steg: före nästa anrop till Claude, före nästa klipp, och hämtningen direkt.
    Klara filer behålls, en halv nedladdning tas bort. Den markeras som misslyckad med texten CANCELLED."""
    if _log(settings).run(run_id) is None:
        raise HTTPException(404, "The project does not exist.")
    run = db.get(Run, run_id)
    in_progress = run is not None and run.status in (RunStatus.pending, RunStatus.running)
    in_progress = in_progress or run_id in montage.JOBS  # korta klipp: videon står som done under jobbet
    if not (in_progress and pipeline.cancel(run_id)):
        raise HTTPException(409, "The project is not getting clips right now, so there is nothing to cancel.")
    return {"cancelling": True}


def _vod_in_use(vod_id: str, run_id: int, request: Request, db: Session) -> bool:
    """Projektet pågår, eller körningen som pågår i appen använder samma VOD: en annan kampanj eller chatten."""
    own = db.get(Run, run_id)
    if own is not None and own.status in (RunStatus.pending, RunStatus.running):
        return True
    active_id = request.app.state.active_run_id
    active = db.get(Run, active_id) if active_id is not None else None
    return active is not None and active.vod_id == vod_id


@router.delete("/runs/{run_id}/vod", summary="Delete the project's VOD file and parts to free up space",
               dependencies=[Depends(verify_api_key)])
def delete_run_vod(run_id: int, request: Request, db: Session = Depends(get_db),
                   settings: Settings = Depends(get_settings)) -> dict:
    """Bara work/<id>/<id>.mp4 och delarna. Klippen, transkriptet, chatten och klipploggen finns kvar.
    Kör igen hämtar VOD:en från Twitch igen. En egen fil går inte att köra igen efteråt."""
    meta = _log(settings).run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not exist.")
    with _start_lock:  # ingen körning startar medan filerna tas bort
        if _vod_in_use(meta["vod_id"], run_id, request, db):
            raise HTTPException(409, "The project is using the VOD file right now. Wait until it is done.")
        if cleanup._in_editing(meta["vod_id"], settings):
            raise HTTPException(409, cleanup.EDITING)
        try:
            freed = vodfiles.remove(meta["vod_id"], settings)
        except vodfiles.UnsafeVod as error:
            raise HTTPException(400, str(error)) from error
    return {"freed_bytes": freed, "freed_gb": round(freed / estimate.GB, 2)}


@router.post("/runs/{run_id}/finish", status_code=202, summary="Make the clips campaign-ready again",
             dependencies=PAID)
def refinish_run(
    run_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    meta = _log(settings).run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not belong to any campaign.")
    run = db.get(Run, run_id)
    if run is not None and run.status == RunStatus.failed:
        raise HTTPException(400, "The project failed. Press Run again.")
    if meta["mode"] in ("ogonblick", "sok"):  # finish skulle läsa work/<vod>/picks.json, som är en annan körnings
        raise HTTPException(400, "This project shows moments and has no clips to finish. Choose moments to clip.")
    with _start_lock:
        if request.app.state.active_run_id is not None:
            raise HTTPException(429, "A project is already getting clips. Wait until it is done.")
        if editor.lock.locked():  # redigeraren kollar active_run_id under samma lås
            raise HTTPException(409, "A clip is being edited right now. Wait until the edit is done.")
        request.app.state.active_run_id = run_id
    background_tasks.add_task(finish_run, run_id, meta["vod_id"], meta["profile"], meta["game"],
                              settings, app=request.app)
    return {"started": True}


@router.post("/runs/{run_id}/short-clips", status_code=202, summary="Make short point clips with a montage",
             dependencies=PAID)
def make_short_clips(
    run_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Korta poängklipp (campaign.montage) i bakgrunden, under körningslåset som Make clips campaign-ready."""
    meta = _log(settings).run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not belong to any campaign.")
    run = db.get(Run, run_id)
    if run is not None and run.status == RunStatus.failed:
        raise HTTPException(400, "The project failed. Press Run again.")
    with _start_lock:
        if request.app.state.active_run_id is not None:
            raise HTTPException(409, "A project is running. Wait until it is done.")
        if editor.lock.locked():
            raise HTTPException(409, "A clip is being edited right now. Wait until the edit is done.")
        request.app.state.active_run_id = run_id
    background_tasks.add_task(short_clips_job, run_id, meta["vod_id"], meta["profile"], meta["game"],
                              settings, app=request.app)
    return {"started": True}


# ---------- klipp ----------


REVIEW_PREFIX = "Bildgranskning: "


def _split_warnings(clip: dict) -> tuple[list[str], list[str]]:
    """Varningarna som visas, och äldre klipps bildgranskning som låg bland varningarna."""
    warnings = clip["warnings"] or []
    # Äldre klipp har bildgranskningens beskrivningar som varningar. De visas med bildgranskningen i stället.
    old_notes = [w.removeprefix(REVIEW_PREFIX) for w in warnings if w.startswith(REVIEW_PREFIX)]
    # Varningen om format sparades när klippet gjordes. Den gäller inte längre när formatet är valt.
    hidden = {NO_FORMAT, OLD_NO_FORMAT} if clip["format"] else set()
    shown = [w for w in warnings if not w.startswith(REVIEW_PREFIX) and w not in hidden]
    return shown, old_notes


def _fresh(clip: dict) -> dict:
    """Klippet utan de gamla texterna om saknad kampanj (rules.OLD_NO_CAMPAIGN). Ett klipp som bara hade dem
    är grönt: det står som renderad och kan godkännas."""
    problems = current_problems(clip["problems"])
    if problems == (clip["problems"] or []):
        return clip
    status = "renderad" if clip["status"] == "underkand" and not problems else clip["status"]
    return {**clip, "problems": problems, "status": status}


def _public(clip: dict, settings: Settings) -> dict:
    clip = _fresh(clip)
    out = {k: v for k, v in clip.items() if k != "file"}
    out["filename"] = Path(clip["file"] or "").name
    out["problems"] = clip["problems"] or []
    out["warnings"], old_notes = _split_warnings(clip)
    if old_notes:
        review = dict(clip["review"] or {})
        review["notes"] = [*(review.get("notes") or []), *old_notes]
        out["review"] = review
    out["signals"] = clip["signals"] or []
    out["reason"] = clip["reason"] or ""
    out["engagement"] = ClipLog.engagement(clip)
    out["content_rewards_url"], out["platforms"], out["audience_countries"] = None, list(PLATFORMS), None
    log = _log(settings)
    out["length_s"] = clip_length(log, clip)
    # Meningen om viralpoängen räknas varje gång ur delpoängen, rubriken och längden, så att den aldrig blir gammal.
    out["score_why"] = viralpoang.why({**clip, "length_s": out["length_s"]}) or None
    if viralpoang.needs_grade(clip):  # 0 utan delpoäng är inget betyg: appen visar "–" och sorterar klippet sist
        out["score"] = None
    try:
        profile = load_profile(clip["profile"], settings.profiles_dir)
        out["engagement_min"] = profile.engagement_min(clip["views"] or 0)
        out["min_views"] = profile.min_views
        out["platforms"] = profile.platforms
        out["content_rewards_url"] = profile.content_rewards_url
        out["audience_countries"] = profile.audience_countries
        # Statistik visar märket Avstängd. Alla svar med klippet har fältet, så att märket står kvar efter en sparning.
        out["campaign_off"] = not profile.active and not is_general(clip["profile"])  # General av: bara Working in
    except SystemExit:
        out["engagement_min"] = None
        out["min_views"] = None
        out["campaign_off"] = False  # en trasig profil räknas som påslagen, som i _turned_off
    # ?v= följer filen: en ny fil efter en redigering ger ny adress, men en sparad caption eller ett format gör det inte,
    # så att videon inte börjar om. Saknas filen blir versionen 0.
    try:
        version = Path(clip["file"]).stat().st_mtime_ns if clip["file"] else 0
    except OSError:
        version = 0
    out["posts"] = _public_posts(clip, settings, log)
    out["video_url"] = f"/campaign/clips/{clip['id']}/file?v={version}"
    out["poster_url"] = f"/campaign/clips/{clip['id']}/poster?v={version}"
    return out


def _public_posts(clip: dict, settings: Settings, log: ClipLog) -> list[dict]:
    """Klippets inlägg med engagemang, uppskattad intäkt och om kampanjens gräns nåddes inom 7 dagar."""
    try:
        profile = load_profile(clip["profile"], settings.profiles_dir)
        payment, min_views = profile.payment, profile.min_views
    except (SystemExit, Exception):  # kampanjen finns inte längre: ingen uppskattning och ingen gräns
        payment, min_views = {}, 0
    return [{**post, "engagement": ClipLog.engagement(post),
             "estimate_usd": _payout(post["views"] or 0, payment) if post["views"] else None,
             "reached_min_7d": reached_min_7d(post["created"], log.views_history(post["id"]), min_views)}
            for post in log.posts(clip["id"])]


def _get(log: ClipLog, clip_id: int) -> dict:
    try:
        return log.get(clip_id)
    except SystemExit as error:
        raise HTTPException(404, "The clip does not exist.") from error


def _scoped(log: ClipLog, clips: list[dict], run_id: int | None, project_id: int | None) -> list[dict] | None:
    """Klippen i ett projekt för egna filer (filernas klipp och kampanjens uppladdningar) eller i en körning.
    None när inget av dem är valt."""
    if project_id is not None:
        project = log.get_project(project_id)
        return runinfo.project_clips(project, log.runs(), clips) if project else []
    if run_id is not None:
        meta = log.run(run_id)
        return runinfo.run_clips(meta, clips) if meta else []
    return None


@router.get("/clips", summary="Clips in the clip log")
def list_clips(status: str | None = None, vod_id: str | None = None, run_id: int | None = None,
               profile: str | None = None, project_id: int | None = None, posted_off: bool = False,
               settings: Settings = Depends(get_settings)) -> list[dict]:
    """posted_off: Statistik visar också postade klipp från avstängda kampanjer, med campaign_off true."""
    log = _log(settings)
    clips = log.list(status or None)
    if vod_id:
        clips = [c for c in clips if c["vod_id"] == vod_id]
    if profile:  # kampanjsidan visar sina klipp även när kampanjen är avstängd
        clips = [c for c in clips if c["profile"] == profile]
    scoped = _scoped(log, clips, run_id, project_id)
    if scoped is not None:
        clips = scoped
    elif not profile:  # en direktlänk till ett projekt visar dess klipp även när kampanjen är avstängd
        clips = _without_off(clips, settings, posted_off)
    return [_public(c, settings) for c in clips]


def _without_off(clips: list[dict], settings: Settings, posted_off: bool) -> list[dict]:
    """Klippen utan avstängda kampanjers klipp. posted_off: de postade klippen från avstängda kampanjer är kvar."""
    off = _turned_off(settings)
    shown_off = set(POST_STATUSES) if posted_off else set()
    return [c for c in clips if c["profile"] not in off or c["status"] in shown_off]


@router.get("/clips/{clip_id}/transcript", summary="What is said in the clip")
def clip_transcript(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    clip = _get(_log(settings), clip_id)
    path = settings.work_dir / clip["vod_id"] / "transcript.json"
    start, end = clip["start_s"], clip["end_s"]
    if start is None or end is None or not path.exists():
        return {"text": "", "segments": []}
    try:
        segments = [{"start": s["start"], "end": s["end"], "text": s["text"].strip()}
                    for s in json.loads(path.read_text(encoding="utf-8")).get("segments", [])
                    if s["end"] > start and s["start"] < end]
    except (ValueError, KeyError, TypeError, AttributeError):  # trasig fil: visa inget i stället för 500
        return {"text": "", "segments": []}
    return {"text": " ".join(s["text"] for s in segments), "segments": segments}


def _clip_path(clip_id: int, settings: Settings) -> Path:
    """Klippets fil. Bara en .mp4 under out/, så att ingen annan fil kan hämtas via klipploggen."""
    clip = _get(_log(settings), clip_id)
    path = Path(clip["file"] or "").resolve()
    if not path.is_relative_to(settings.out_dir.resolve()) or path.suffix != ".mp4" or not path.exists():
        raise HTTPException(404, "The file does not exist.")
    return path


@router.get("/clips/{clip_id}/poster", summary="A frame from the clip, 360 wide")
def clip_poster(clip_id: int, settings: Settings = Depends(get_settings)) -> FileResponse:
    path = _clip_path(clip_id, settings)
    poster = path.with_name(f".{path.stem}.poster.jpg")
    if not poster.exists() or poster.stat().st_mtime_ns < path.stat().st_mtime_ns:
        tmp = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.tmp.jpg")  # två anrop samtidigt krockar inte
        try:
            run([need("ffmpeg"), "-y", "-v", "error", "-ss", "1", "-i", str(path), "-frames:v", "1",
                 "-vf", "scale=360:-2", "-q:v", "4", str(tmp)])
            os.replace(tmp, poster)
        except (RuntimeError, OSError, SystemExit) as error:  # SystemExit från need() när ffmpeg saknas
            raise HTTPException(500, "Could not make a frame of the clip.") from error
        finally:
            tmp.unlink(missing_ok=True)
    return FileResponse(poster, media_type="image/jpeg")


@router.get("/clips/{clip_id}/file", summary="Play or download a clip")
def clip_file(clip_id: int, download: bool = False,
              settings: Settings = Depends(get_settings)) -> FileResponse:
    path = _clip_path(clip_id, settings)
    return FileResponse(path, media_type="video/mp4", filename=path.name if download else None,
                        content_disposition_type="attachment" if download else "inline")


class ClipPatch(BaseModel):
    status: Literal[tuple(STATUSES)] | None = None  # type: ignore[valid-type]
    caption: str | None = None
    title: str | None = None
    format: str | None = None
    platform: str | None = None
    url: str | None = None
    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    note: str | None = None
    reject_reason: str | None = None  # bara på ett nekat klipp; None tar bort orsaken

    @field_validator("reject_reason")
    @classmethod
    def _reason(cls, value: str | None) -> str | None:
        return None if value is None else check_reject_reason(value)


def _caption_problems(problems: list[str], caption: str, profile: Profile) -> list[str]:
    """Byt ut captionens problem mot en ny kontroll. Övriga problem ligger kvar."""
    others = [p for p in problems if not p.startswith(PROBLEM_STARTS)]  # alla problem från check_caption
    return others + check_caption(caption, profile)


@router.patch("/clips/{clip_id}", summary="Change a clip: status, caption, link or stats",
              dependencies=[Depends(verify_api_key)])
def patch_clip(clip_id: int, body: ClipPatch, settings: Settings = Depends(get_settings)) -> dict:
    # Status och caption kan byta klippets status, så de väntar inte in en redigering som pågår.
    changes_status = bool({"status", "caption"} & body.model_fields_set)
    if changes_status and not editor.lock.acquire(blocking=False):
        if editor.editing == clip_id:
            raise HTTPException(409, "The clip is being edited right now. Try again when the edit is done.")
        changes_status = False  # låset gäller ett annat klipp: det här klippet rörs inte av redigeringen
    try:
        return _patch_clip(clip_id, body, settings)
    finally:
        if changes_status:
            editor.lock.release()


def _patch_clip(clip_id: int, body: ClipPatch, settings: Settings) -> dict:
    log = _log(settings)
    clip = _fresh(_get(log, clip_id))
    profile = _profile(clip["profile"], settings)
    fields = body.model_dump(exclude_unset=True)
    if "status" in fields and fields["status"] is None:
        raise HTTPException(400, "Status cannot be empty.")
    if fields.get("reject_reason") and fields.get("status", clip["status"]) != "nekad":
        raise HTTPException(400, "A reason can only be given for a rejected clip.")

    if "format" in fields and profile.formats and fields["format"] not in profile.format_ids:
        raise HTTPException(400, f"The format {fields['format']!r} does not exist in the campaign.")
    if "platform" in fields and fields["platform"] not in PLATFORMS:
        raise HTTPException(400, "The platform must be tiktok, youtube_shorts or instagram_reels.")
    if "url" in fields and fields["url"]:
        problem = _link_problem(fields["url"], fields.get("platform") or clip["platform"])
        if problem:
            raise HTTPException(400, problem)

    problems = clip["problems"] or []
    status = clip["status"]
    if "caption" in fields:
        if fields["caption"] != clip["caption"] and body.status not in (None, status, "nekad"):
            raise HTTPException(400, "Save the caption first. Then a new yes is needed.")
        problems = _caption_problems(problems, fields["caption"], profile)
        fields["problems"] = problems
        # Ett ja gäller den caption som fanns. Ändras den måste klippet godkännas igen.
        if status in ("renderad", "underkand", "godkand") and body.status in (None, status):
            fields["status"] = "underkand" if problems else "renderad"

    new = body.status
    if new and new != status:
        if new not in NEXT_STATUS[status]:
            raise HTTPException(400, f"A clip with status {status} cannot become {new}.")
        if new == "godkand":
            _refuse_approval(log, clip, problems, fields.get("caption", clip["caption"]), profile)
            fields["problems"] = []  # de gamla texterna om saknad kampanj tas bort ur klipp.db
            if profile.formats and not (fields.get("format") or clip["format"]):
                raise HTTPException(400, "Choose a format before you approve.")
        if new == "renderad" and problems:
            fields["status"] = "underkand"
        if new == "postad":
            if problems:
                raise HTTPException(400, "The clip has problems. It may not be posted.")
            if not (fields.get("url") or clip["url"]):
                raise HTTPException(400, "Paste the link to the posted clip.")
            if not (fields.get("platform") or clip["platform"]):
                raise HTTPException(400, "Choose a platform.")
        if new == "analytics_inskickad":
            _check_min_views(fields.get("views", clip["views"]), profile)

    _apply_to_posts(log, clip, fields)
    if fields:
        try:  # ett klipp som lämnar godkänt får sina väntande uppladdningar avbrutna i klipploggen
            log.update(clip_id, **fields)
        except UploadRunning as error:
            raise HTTPException(409, str(error)) from error
    return _public(log.get(clip_id), settings)


def _refuse_approval(log: ClipLog, clip: dict, problems: list[str], caption: str, profile: Profile) -> None:
    """Ett ja kontrollerar captionen mot kampanjens förbjudna ord som de är nu, t.ex. ett ord som kom efter
    klippet. Nya problem sparas i klippet, och ett problem nekar ja:et."""
    checked = approval_problems(problems, caption, profile)
    if checked != problems:
        log.update(clip["id"], problems=checked, **({"status": "underkand"} if clip["status"] == "renderad" else {}))
    if checked:
        raise HTTPException(400, "The clip has problems. Fix them before you approve.")


def _check_min_views(views: int | None, profile: Profile) -> None:
    """Analytics inskickad går först när inlägget har nått kampanjens min_views."""
    if (views or 0) < profile.min_views:
        raise HTTPException(400, f"Analytics is submitted only at {profile.min_views} views. "
                                 f"The post has {views or 0}.")


def _apply_to_posts(log: ClipLog, clip: dict, fields: dict) -> None:
    """Ändringar på klippnivå som egentligen gäller inläggen. Ett klipp med ett inlägg fungerar som förut.
    Det som gäller inläggen tas bort ur `fields`; klippets värden räknas sedan fram ur inläggen."""
    posts = log.posts(clip["id"])
    new = fields.get("status")
    if new == "postad" and clip["status"] == "godkand":  # första inlägget, som förut med en länk
        log.add_post(clip["id"], fields.pop("platform", None) or clip["platform"], fields.pop("url", None) or clip["url"])
        fields.pop("status")
    elif new == "godkand" and clip["status"] == "postad":  # ångra postningen: inläggen tas bort
        for post in posts:
            log.delete_post(post["id"])
        fields.pop("status")
        # Länken står kvar i klippet, så att samma postning går att göra igen med ett klick.
        fields.setdefault("url", clip["url"])
        fields.setdefault("platform", clip["platform"])
        posts = []
    elif new in POST_STATUSES and posts:  # ett steg för klippet gäller alla dess inlägg
        for post in posts:
            log.update_post(post["id"], status=new)
        fields.pop("status")
    link = {key: fields.pop(key) for key in ("url", "platform") if key in fields}
    stats = {key: fields.pop(key) for key in STAT_KEYS if key in fields}
    if (link or stats) and posts:
        if len(posts) > 1:
            raise HTTPException(400, "The clip has several posts. Change link and numbers per post.")
        log.update_post(posts[0]["id"], **link, **stats)
    elif link or stats:
        fields.update(link, **stats)


# ---------- inställningar ----------


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")  # okända nycklar ger 422
    submit_helper: bool


@router.get("/preferences", summary="Robin's choices: the submit help for Content Rewards")
def get_preferences(settings: Settings = Depends(get_settings)) -> dict:
    return {"submit_helper": preferences.submit_helper(settings)}


@router.put("/preferences", summary="Turn the submit help on or off", dependencies=[Depends(verify_api_key)])
def put_preferences(body: Preferences, settings: Settings = Depends(get_settings)) -> dict:
    preferences.save_submit_helper(settings, body.submit_helper)
    return {"submit_helper": preferences.submit_helper(settings)}


# ---------- översikt ----------


@router.get("/summary", summary="Budget, number of clips per status and to do")
def summary(profile: str | None = None, settings: Settings = Depends(get_settings)) -> dict:
    """profile: antalen, Att göra, intjänat och visningarna gäller bara den kampanjen, även om den är avstängd."""
    log = _log(settings)
    every = log.list()
    if profile:
        every = [c for c in every if c["profile"] == profile]
    off = set() if profile else _turned_off(settings)
    # Raderade kampanjer syns bara i intäkterna.
    hidden = off if profile else off | _deleted(settings)
    clips = [c for c in every if c["profile"] not in hidden]
    counts: dict[str, int] = {}
    for clip in clips:
        counts[clip["status"]] = counts.get(clip["status"], 0) + 1
    # Intäkterna räknar också postade klipp från avstängda kampanjer, som Statistik visar.
    earned = [c for c in every if c["profile"] not in off or c["status"] in POST_STATUSES]
    # Budgeten gäller alla kampanjer, så den räknas som förut.
    # Att göra: en vald kampanj hoppar över alla andra.
    skip = {c["profile"] for c in log.list()} - {profile} if profile else hidden
    posts = log.posts()
    return {"budget": budget_from_settings(settings).summary(), "counts": counts, "todo": log.todo(skip=skip),
            "disk": storage(settings), "earnings": _earnings(earned, settings, posts),
            "views_by_week": overview.views_by_week(earned, posts)}


@router.get("/viral-formats", summary="Postade klipp, visningar och engagemang per viralt format")
def viral_formats(profile: str | None = None, settings: Settings = Depends(get_settings)) -> list[dict]:
    """profile: bara den kampanjens klipp. Postade klipp från avstängda kampanjer räknas med, som i Statistik."""
    clips = _log(settings).list()
    return format_stats([clip for clip in clips if not profile or clip["profile"] == profile])


def _payout(views: int, payment: dict) -> float:
    """Vad ett klipp tjänar enligt kampanjens payment: 0 under min_views, visningar / 1000 * cpm_usd,
    högst max_payout_per_clip_usd, och 0 under min_payout_usd."""
    if views < int(payment.get("min_views") or 0):
        return 0.0
    usd = views / 1000 * float(payment.get("cpm_usd") or 0)
    if payment.get("max_payout_per_clip_usd") is not None:
        usd = min(usd, float(payment["max_payout_per_clip_usd"]))
    return round(usd, 2) if usd >= float(payment.get("min_payout_usd") or 0) else 0.0


def _deleted(settings: Settings) -> set[str]:
    """Kampanjerna som har raderats: klippdata/raderade/<id>.yaml."""
    return {p.stem for p in (settings.data_dir / "raderade").glob("*.yaml")}


def _deleted_payment(profile: str, settings: Settings) -> dict:
    """Betalningsreglerna för en raderad kampanj, ur klippdata/raderade/<id>.yaml. Saknas filen: inga regler."""
    path = settings.data_dir / "raderade" / f"{profile}.yaml"
    if Path(profile).name != profile or not path.is_file():  # id:t ur klipploggen får inte peka ut ur mappen
        return {}
    try:
        payment = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("payment")
    except (OSError, yaml.YAMLError, AttributeError):
        return {}
    return payment if isinstance(payment, dict) else {}


def _earnings(clips: list[dict], settings: Settings, posts: list[dict]) -> dict:
    """Intäkter per klipp och månad. min_views och taket gäller varje inlägg för sig, så ett klipp med
    inlägg räknas per inlägg. Utbetalt gäller betalda inlägg: vad Whop betalade när beloppet är ifyllt, annars
    uppskattningen.
    Gamla klipp utan inlägg räknas på klippets egna siffror."""
    payments: dict[str, dict] = {}
    by_clip: dict[int, list[dict]] = {}
    for post in posts:
        by_clip.setdefault(post["clip_id"], []).append(post)
    per_clip, months, paid = [], {}, 0.0
    for clip in clips:
        if not clip["views"]:
            continue
        if clip["profile"] not in payments:
            try:
                payments[clip["profile"]] = load_profile(clip["profile"], settings.profiles_dir).payment
            except (SystemExit, Exception):  # kampanjen finns inte längre: reglerna som sparades när den raderades
                payments[clip["profile"]] = _deleted_payment(clip["profile"], settings)
        parts = by_clip.get(clip["id"]) or [{"views": clip["views"], "status": clip["status"], "paid_usd": None}]
        usd = 0.0
        for part in parts:
            estimate = _payout(part["views"] or 0, payments[clip["profile"]])
            usd += estimate
            if part["status"] == "betald":  # efter Ångra från Betald står beloppet kvar, men det räknas inte
                paid += estimate if part["paid_usd"] is None else float(part["paid_usd"])
        usd = round(usd, 2)
        per_clip.append({"id": clip["id"], "views": clip["views"], "usd": usd})
        if clip["created"]:
            months[clip["created"][:7]] = months.get(clip["created"][:7], 0.0) + usd
    return {"estimated_usd": round(sum(c["usd"] for c in per_clip), 2), "paid_usd": round(paid, 2),
            "by_month": [{"month": m, "usd": round(usd, 2)} for m, usd in sorted(months.items())],
            "per_clip": per_clip}


# Vägarna för inlägg ligger i posts_api.py och registreras på samma router.
from . import chat_api, general_api, moments_api, posts_api, receptbok_api, uploads_api, versions_api  # noqa: E402, F401
