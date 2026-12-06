"""Egna videor: en uppladdad video görs om till 9:16 med spegling, filter och hastighet, och sparas som ett klipp
som Robin granskar. Ett godkänt klipp hamnar i Att posta som alla andra. Samma val som en ny version finns också:
font, klipp i början, egen overlay och klistermärke, med kampanjens regler.

Ett utkast visar klippet innan det sparas: en bild som följer valen, ett helt klipp som förhandsvisning och
Spara som använder samma fil. Logiken ligger i campaign.drafts.

Vägarna registreras på campaign.api.router, som importerar den här modulen sist.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Annotated

from fastapi import Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse

from clipsmith.api.deps import verify_api_key

from . import audio, drafts, music_library, versions
from .api import _log, _profile, _profile_names, _public, get_settings, router
from .config import Settings
from .media import probe
from .drafts import FRAMINGS, UPLOAD, VIDEO_TYPES, Choices, FrameChoices, Plan
from .profile import Profile
from .rules import NO_CAMPAIGN, is_general

KEY = [Depends(verify_api_key)]


def _known(profile: str, settings: Settings) -> bool:
    """En kampanj i listan, eller General (_ingen). Bara ett namn, ingen sökväg."""
    if is_general(profile):
        return (settings.profiles_dir / f"{NO_CAMPAIGN}.yaml").is_file()
    return profile in _profile_names(settings)


@router.get("/uploads/options", summary="The choices for uploads in a campaign")
def upload_options(profile: str, settings: Settings = Depends(get_settings)) -> dict:
    if not _known(profile, settings):
        raise HTTPException(400, f"The campaign {profile} does not exist.")
    campaign = _profile(profile, settings)
    return {"fonts": [{"name": name, "label": name} for name in versions.fonts()],
            "stickers": versions._files(settings.root / "stickers", "/campaign/stickers"),
            "overlays": versions._files(settings.root / "overlays", "/campaign/overlays", "overlays/"),
            "overlay_locked": campaign.overlay_required, "max_start_cut_s": versions.MAX_CUT_S,
            "min_seconds": campaign.min_seconds, "max_seconds": campaign.max_seconds,
            "safe_zone": {"top": campaign.safe_top, "bottom": campaign.safe_bottom},
            "hook_text": bool(campaign.hook_text), "framings": list(FRAMINGS),
            "source_allowed": (campaign.raw.get("source") or {}).get("allowed"),  # visas under kampanjväljaren
            "music": audio.music_list(settings.root, profile), "audio_rules": audio.rules(campaign)}


@router.post("/uploads/music", status_code=201, summary="Put an audio file or video in the campaign's music folder",
             dependencies=KEY)
def add_music(profile: Annotated[str, Form()], file: UploadFile = File(...),
              mood: Annotated[str | None, Form()] = None, bpm: Annotated[float | None, Form()] = None,
              license: Annotated[str | None, Form()] = None, settings: Settings = Depends(get_settings)) -> dict:
    if not _known(profile, settings):  # bara ett namn, ingen sökväg
        raise HTTPException(400, f"The campaign {profile} does not exist.")
    if not (license or "").strip():
        with _as_http():
            saved = audio.add_music(settings.root, profile, file.file, file.filename or "")
        music_library.forget(settings.root, f"{profile}/{saved['file']}")  # en gammal rad ger annars fel licens
        return saved
    try:  # med licens: stämning, BPM och licens sparas i musik/index.json, så att editorn kan använda låten
        song = music_library.add(settings.root, profile, file.file, file.filename or "", None, mood, bpm, license,
                                 None)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return {"file": song["file"], "duration_s": song["duration_s"]}


def _video_name(file: UploadFile) -> Path:
    name = Path(file.filename or "")
    if name.suffix.lower() not in VIDEO_TYPES:
        raise HTTPException(400, f"The file type {name.suffix or 'missing'} does not work. Choose {', '.join(VIDEO_TYPES)}.")
    return name


def _campaign(choices: Choices, settings: Settings) -> Profile:
    if not _known(choices.profile, settings):  # bara ett namn, ingen sökväg
        raise HTTPException(400, f"The campaign {choices.profile} does not exist.")
    return _profile(choices.profile, settings)


@contextmanager
def _as_http() -> Iterator[None]:
    try:
        yield
    except versions.VersionError as error:
        raise HTTPException(error.status, str(error)) from error


def _choices_only(settings: Settings, choices: Choices, duration: float) -> Plan:
    """Valen kontrollerade, utan kampanjens längd: en bild nekas aldrig för längden."""
    campaign = _campaign(choices, settings)
    with _as_http():
        return drafts.make_plan(settings, campaign, choices, duration)


def _plan(settings: Settings, choices: Choices, duration: float, strict: bool) -> Plan:
    """Valen kontrollerade. strict: kampanjens min och max gäller alltid (utkasten). Annars bara när start
    eller slut är valt; utan dem säger regelkontrollen till, som förut."""
    plan = _choices_only(settings, choices, duration)
    if strict or plan.trimmed:
        with _as_http():
            drafts.check_length(plan)
    return plan


def _ffmpeg_failed(error: RuntimeError) -> HTTPException:
    return HTTPException(500, f"The video could not be made: {error}")


@router.post("/uploads", status_code=201, summary="Upload your own video and turn it into a clip to review",
             dependencies=KEY)
def upload(choices: Annotated[Choices, Form()], file: UploadFile = File(...),
           settings: Settings = Depends(get_settings)) -> dict:
    name = _video_name(file)
    _campaign(choices, settings)
    stem = drafts.stem_for(name.name)
    folder = settings.out_dir / UPLOAD
    source, raw, done = folder / f".{stem}.src{name.suffix.lower()}", folder / f"{stem}.mp4", folder / "klara" / f"{stem}.mp4"
    done.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open("wb") as out:
            shutil.copyfileobj(file.file, out)
        try:
            duration = probe(source)["duration"]
        except RuntimeError as error:
            raise HTTPException(400, "The file cannot be read as a video.") from error
        plan = replace(_plan(settings, choices, duration, strict=False), name=name.name)
        drafts.make_raw(source, raw, plan)
        manifest = drafts.finish(raw, done, plan)
    except BaseException as error:
        raw.unlink(missing_ok=True)
        done.unlink(missing_ok=True)
        if isinstance(error, RuntimeError):  # ffmpeg misslyckades
            raise _ffmpeg_failed(error) from error
        raise
    finally:
        source.unlink(missing_ok=True)
    log = _log(settings)
    return _public(log.get(drafts.store(log, plan, done, manifest)), settings)


# ---------- Utkast ----------

def _draft(settings: Settings, draft_id: str) -> Path:
    with _as_http():
        return drafts.folder(settings, draft_id)


@contextmanager
def _locked(settings: Settings, draft_id: str) -> Iterator[Path]:
    """Utkastets mapp, med utkastets lås: render, save och delete väntar på varandra."""
    if not drafts.DRAFT_ID.fullmatch(draft_id):
        raise HTTPException(404, "The draft does not exist.")
    with drafts.lock(draft_id):
        yield _draft(settings, draft_id)


@router.post("/uploads/drafts", status_code=201, summary="Upload a video as a draft, without a campaign",
             dependencies=KEY)
def create_draft(file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict:
    name = _video_name(file)
    with _as_http():
        return drafts.create(settings, file.file, name.name)


@router.get("/uploads/drafts/{draft_id}/frame", summary="A frame from the clip at time t, as it will be",
            response_class=Response)
def draft_frame(draft_id: str, choices: Annotated[FrameChoices, Query()],
                settings: Settings = Depends(get_settings)) -> Response:
    if not math.isfinite(choices.t):
        raise HTTPException(400, "The time t must be a number in seconds.")
    path = _draft(settings, draft_id)
    choices = choices.model_copy(update={"audio": "keep"})  # bilden bryr sig inte om ljudet
    plan = _choices_only(settings, choices, drafts.meta(path)["duration_s"])
    try:
        picture = drafts.frame(path, plan, choices.t)
    except RuntimeError as error:
        raise _ffmpeg_failed(error) from error
    return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/uploads/drafts/{draft_id}/render", summary="Make the whole clip as a preview", dependencies=KEY)
def render_draft(draft_id: str, choices: Annotated[Choices, Form()],
                 settings: Settings = Depends(get_settings)) -> dict:
    with _locked(settings, draft_id) as path:
        plan = _plan(settings, choices, drafts.meta(path)["duration_s"], strict=True)
        try:
            state = drafts.render(path, plan)
        except RuntimeError as error:
            raise _ffmpeg_failed(error) from error
    return {"video_url": f"/campaign/uploads/drafts/{draft_id}/video?v={state['key']}",
            "length_s": state["length_s"], "problems": state["problems"], "warnings": state["warnings"],
            "caption": state["caption"], "choices_key": state["key"]}


@router.get("/uploads/drafts/{draft_id}/video", summary="The preview (with Range support)")
def draft_video(draft_id: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    video = _draft(settings, draft_id) / "render.mp4"
    if not video.is_file():
        raise HTTPException(404, "The clip is not made yet. Press Preview.")
    return FileResponse(video, media_type="video/mp4")


@router.post("/uploads/drafts/{draft_id}/save", status_code=201, summary="Save the draft as a clip to review",
             dependencies=KEY)
def save_draft(draft_id: str, choices: Annotated[Choices, Form()],
               settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    with _locked(settings, draft_id) as path:
        plan = _plan(settings, choices, drafts.meta(path)["duration_s"], strict=True)
        try:
            clip_id = drafts.save(log, path, plan)
        except RuntimeError as error:
            raise _ffmpeg_failed(error) from error
    return _public(log.get(clip_id), settings)


@router.delete("/uploads/drafts/{draft_id}", status_code=204, summary="Delete the draft", dependencies=KEY)
def delete_draft(draft_id: str, settings: Settings = Depends(get_settings)) -> Response:
    try:
        with _locked(settings, draft_id) as path:
            shutil.rmtree(path)
    except HTTPException as error:
        if error.status_code != 404 or not drafts.DRAFT_ID.fullmatch(draft_id):
            raise  # ett utkast som redan är borta: klart ändå
    return Response(status_code=204)
