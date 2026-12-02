"""Vägarna för att radera och städa. Logiken ligger i cleanup.py. Webben når dem via /api/campaign/..."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from clipsmith.api.deps import get_db, verify_api_key

from . import api, cleanup
from .config import Settings

router = APIRouter(prefix="/campaign", tags=["campaign"])


def _busy(request: Request, db: Session) -> cleanup.Busy:
    return lambda vod_id, run_id: api._vod_in_use(vod_id, run_id, request, db)


def _answer(work: Callable[[], dict]) -> dict:
    try:
        return work()
    except cleanup.NotFound as error:
        raise HTTPException(404, str(error)) from error
    except cleanup.BadRequest as error:
        raise HTTPException(400, str(error)) from error
    except cleanup.Blocked as error:
        raise HTTPException(
            409, {"message": error.message, "reasons": error.reasons, "posts": error.posts}
        ) from error


@router.delete(
    "/profiles/{profile_id}",
    summary="Delete an archived campaign for good",
    dependencies=[Depends(verify_api_key)],
)
def delete_campaign(
    profile_id: str,
    request: Request,
    confirm: str | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(api.get_settings),
) -> dict:
    from .profiles_api import _write_lock

    with (
        api._start_lock,
        _write_lock,
    ):  # ingen körning startar och ingen ändrar kampanjfilerna under tiden
        return _answer(
            lambda: cleanup.delete_campaign(settings, profile_id, confirm, _busy(request, db), db)
        )


@router.delete(
    "/clips/{clip_id}",
    summary="Delete a clip without posts, with its files",
    dependencies=[Depends(verify_api_key)],
)
def delete_clip(clip_id: int, settings: Settings = Depends(api.get_settings)) -> dict:
    return _answer(lambda: cleanup.delete_clip(settings, clip_id))


@router.delete(
    "/runs/{run_id}",
    summary="Delete a project with its clips and files",
    dependencies=[Depends(verify_api_key)],
)
def delete_run(
    run_id: int,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(api.get_settings),
) -> dict:
    with api._start_lock:
        return _answer(lambda: cleanup.delete_run(settings, run_id, _busy(request, db), db))


@router.get(
    "/cleanup",
    summary="Disk per campaign, VOD files, backup files and old rows that can be removed",
)
def get_cleanup(
    request: Request, db: Session = Depends(get_db), settings: Settings = Depends(api.get_settings)
) -> dict:
    return cleanup.overview(settings, _busy(request, db))


@router.get("/deleted", summary="Deleted campaigns with what they earned and what was paid")
def deleted_campaigns(settings: Settings = Depends(api.get_settings)) -> dict:
    """En rad per klippdata/raderade/<id>.yaml, räknat som intjänat i summary."""
    paths = sorted(
        p
        for p in (settings.data_dir / "raderade").glob("*.yaml")
        if cleanup.PROFILE_ID.fullmatch(p.stem)
    )
    if not paths:
        return {"campaigns": []}
    log = api._log(settings)
    clips, posts = log.list(), log.posts()
    out = []
    for path in paths:
        earnings = api._earnings([c for c in clips if c["profile"] == path.stem], settings, posts)
        name = cleanup._raw(path).get("campaign")
        out.append(
            {
                "id": path.stem,
                "name": name if isinstance(name, str) and name else path.stem,
                "earned": earnings["estimated_usd"],
                "paid": earnings["paid_usd"],
            }
        )
    return {"campaigns": out}


class VodsBody(BaseModel):
    profile: str
    force: bool = False


class DryRun(BaseModel):
    dry_run: bool = True  # ett anrop utan fältet raderar aldrig


@router.post(
    "/cleanup/vods",
    summary="Delete the VOD files of a campaign's projects",
    dependencies=[Depends(verify_api_key)],
)
def cleanup_vods(
    body: VodsBody,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(api.get_settings),
) -> dict:
    with api._start_lock:
        return _answer(
            lambda: cleanup.remove_vods(settings, body.profile, body.force, _busy(request, db))
        )


@router.post(
    "/cleanup/backups",
    summary="Keep the three newest backups per file and delete the rest",
    dependencies=[Depends(verify_api_key)],
)
def cleanup_backups(body: DryRun, settings: Settings = Depends(api.get_settings)) -> dict:
    return cleanup.remove_backups(settings, body.dry_run)


@router.post(
    "/cleanup/scheduled",
    summary="Delete scheduled posts that are cancelled or done, older than 30 days",
    dependencies=[Depends(verify_api_key)],
)
def cleanup_scheduled(body: DryRun, settings: Settings = Depends(api.get_settings)) -> dict:
    return cleanup.remove_old(settings, "scheduled", body.dry_run)


@router.post(
    "/cleanup/scout",
    summary="Delete hidden scout suggestions not seen for 30 days",
    dependencies=[Depends(verify_api_key)],
)
def cleanup_scout(body: DryRun, settings: Settings = Depends(api.get_settings)) -> dict:
    return cleanup.remove_old(settings, "scout", body.dry_run)
