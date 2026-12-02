"""Vägar för en ny version av ett godkänt klipp för ett annat konto, förslag på ny hook och bilderna versionen kan
använda.

Vägarna registreras på campaign.api.router, som importerar den här modulen sist.
"""

from __future__ import annotations

import logging
import threading
from typing import Literal

from fastapi import BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from clipsmith.api.deps import verify_api_key

from . import editor, variant, versions
from .api import _get, _log, _public, _start_lock, get_settings, router
from .config import Settings

Platform = Literal["tiktok", "youtube"]
log = logging.getLogger(__name__)
_variant_job = threading.Lock()  # ett variantjobb i taget


class VersionBody(BaseModel):
    platform: Platform
    account: str  # TikToks open_id eller YouTubes channel_id
    font: str | None = None  # None: samma font som originalet
    start_cut_s: float = 0.0  # startpunkten från originalets start: negativ tidigare, positiv senare
    overlay: str | None = None  # None: kampanjens overlay
    sticker: dict | None = None  # {file, position, start_s, duration_s}; kontrolleras i versions.make
    mirror: bool = False
    speed: float = 1.0  # en av versions.SPEEDS
    filter: str = "none"  # en av versions.FILTERS
    brightness: float = 0.0
    saturation: float = 0.0
    hook: str | None = None  # None eller tom: originalets hook, rubrik och caption; för lång ger 400


@router.get("/clips/{clip_id}/versions/options", summary="The choices for a new version for another account")
def version_options(clip_id: int, platform: Platform, account: str, settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    return versions.options(settings, log, _get(log, clip_id), platform, account)


@router.post("/clips/{clip_id}/versions", status_code=201, summary="Make a new version of the clip for another account",
             dependencies=[Depends(verify_api_key)])
def make_version(clip_id: int, body: VersionBody, request: Request, settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    if not editor.lock.acquire(blocking=False):  # samma lås som redigeraren: råklippet kan bytas under tiden
        raise HTTPException(409, "Another edit is running. Wait until it is done.")
    editor.editing = clip_id
    try:
        with _start_lock:
            if getattr(request.app.state, "active_run_id", None) is not None:
                raise HTTPException(409, "A project is running. Wait until it is done.")
        clip = _get(log, clip_id)
        new_id = versions.make(settings, log, clip, body.platform, body.account, body.font, body.start_cut_s,
                               body.overlay, body.sticker, body.mirror, body.speed, body.filter,
                               body.brightness, body.saturation, body.hook)
    except versions.VersionError as error:
        raise HTTPException(error.status, str(error)) from error
    except RuntimeError as error:  # ffmpeg misslyckades
        raise HTTPException(500, f"The version could not be made: {error}") from error
    finally:
        editor.editing = None
        editor.lock.release()
    return _public(log.get(new_id), settings)


class VariantsBody(BaseModel):
    n: int = Field(ge=1, le=3)


def _make_variants(settings: Settings, clip_id: int, n: int, app) -> None:
    """Varianterna en i taget under editor.lock, som en ny version. Ett fel stoppar resten och loggas. Startar ett
    projekt under tiden blir resten inte gjorda (som make_version)."""
    try:
        for _ in range(n):
            with editor.lock:
                with _start_lock:
                    if getattr(app.state, "active_run_id", None) is not None:
                        log.warning("Variants of clip %s stopped: a project is running", clip_id)
                        return
                editor.editing = clip_id
                try:
                    versions.variant(settings, _log(settings), clip_id)
                finally:
                    editor.editing = None
    except (versions.VersionError, RuntimeError) as error:
        log.warning("Variant of clip %s failed: %s", clip_id, error)
    finally:
        _variant_job.release()


def _ready_or_release(settings: Settings, log_, clip: dict) -> None:
    """versions._ready före jobbet: fel direkt (ingen ordfil, viralt format). Alla fel släpper _variant_job,
    annars ger nästa anrop 409 för alltid."""
    try:
        versions._ready(settings, log_, clip)
    except versions.VersionError as error:
        _variant_job.release()
        raise HTTPException(error.status, str(error)) from error
    except BaseException:
        _variant_job.release()
        raise


@router.post("/clips/{clip_id}/variants", status_code=202, summary="Make 1-3 variants of the clip in the background",
             dependencies=[Depends(verify_api_key)])
def make_variants(clip_id: int, body: VariantsBody, request: Request, tasks: BackgroundTasks,
                  settings: Settings = Depends(get_settings)) -> dict:
    log_ = _log(settings)
    clip = _get(log_, clip_id)
    with _start_lock:
        if getattr(request.app.state, "active_run_id", None) is not None:
            raise HTTPException(409, "A project is running. Wait until it is done.")
    if not _variant_job.acquire(blocking=False):
        raise HTTPException(409, "Variants are already being made. Wait until they are done.")
    _ready_or_release(settings, log_, clip)
    tasks.add_task(_make_variants, settings, clip_id, body.n, request.app)
    return {"started": True, "n": body.n}


@router.post("/clips/{clip_id}/versions/hook", summary="Suggest a new hook for a new version of the clip (Claude)",
             dependencies=[Depends(verify_api_key)])
def suggest_version_hook(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    clip = _get(_log(settings), clip_id)
    try:
        return variant.suggest_hook(settings, clip)
    except variant.VariantError as error:
        raise HTTPException(error.status, str(error)) from error


def _image(settings: Settings, folder: str, name: str) -> FileResponse:
    base = (settings.root / folder).resolve()
    path = (base / name).resolve()
    if not path.is_relative_to(base) or path.suffix.lower() != ".png" or not path.is_file():
        raise HTTPException(404, "The image does not exist.")
    return FileResponse(path, media_type="image/png")


@router.get("/stickers/{name}", summary="A sticker (PNG) for preview")
def sticker_file(name: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    return _image(settings, "stickers", name)


@router.get("/overlays/{name}", summary="An overlay (PNG) for preview")
def overlay_file(name: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    return _image(settings, "overlays", name)
