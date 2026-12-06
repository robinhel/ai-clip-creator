"""Vägar för kanalpaket, dagens plan och startsidan Idag."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from clipsmith.api.deps import verify_api_key

from . import dagsplan
from .api import get_settings
from .config import Settings
from .kanalpaket import PackMissing, Packs, check_profile

router = APIRouter(prefix="/campaign", tags=["campaign"])
SettingsDep = Annotated[Settings, Depends(get_settings)]


class PackChange(BaseModel):
    name: str | None = None
    youtube: str | None = None
    tiktok: str | None = None
    instagram: str | None = None
    post_time: str | None = None  # "HH:MM", svensk tid
    youtube_start: str | None = None  # "YYYY-MM-DD"; utan datum: i dag
    tiktok_start: str | None = None
    instagram_start: str | None = None


class PackBody(PackChange):
    profile: str


class Shown(BaseModel):
    pack_id: int
    clip_id: int


class PlanBody(BaseModel):
    profile: str
    date: str | None = None
    clip_ids: list[int] | None = None
    expected: list[Shown] | None = None  # förslaget som visades; skiljer det sig blir det 409


def _run(call: Callable[..., Any], *args: Any) -> Any:
    """ValueError blir 400, ett saknat paket 404 och en ändrad plan 409, med texten i detail."""
    try:
        return call(*args)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except PackMissing as error:
        raise HTTPException(404, str(error)) from error
    except dagsplan.PlanChanged as error:
        raise HTTPException(409, str(error)) from error


@router.get("/packs", summary="The campaign's channel packs")
def list_packs(profile: str, settings: SettingsDep) -> dict:
    _run(check_profile, settings, profile)
    return {"packs": Packs(settings).list(profile)}


@router.post(
    "/packs",
    status_code=201,
    summary="Create a channel pack",
    dependencies=[Depends(verify_api_key)],
)
def create_pack(body: PackBody, settings: SettingsDep) -> dict:
    return _run(
        Packs(settings).create,
        body.profile,
        body.model_dump(exclude={"profile"}, exclude_unset=True),
    )


@router.patch(
    "/packs/{pack_id}", summary="Change a channel pack", dependencies=[Depends(verify_api_key)]
)
def change_pack(pack_id: int, body: PackChange, settings: SettingsDep) -> dict:
    return _run(Packs(settings).update, pack_id, body.model_dump(exclude_unset=True))


@router.delete(
    "/packs/{pack_id}",
    status_code=204,
    summary="Delete a channel pack; scheduled posts stay",
    dependencies=[Depends(verify_api_key)],
)
def delete_pack(pack_id: int, settings: SettingsDep) -> Response:
    _run(Packs(settings).delete, pack_id)
    return Response(status_code=204)


@router.get("/plan", summary="Today's plan: one clip per channel pack, as a proposal")
def get_plan(profile: str, settings: SettingsDep, date: str | None = None) -> dict:
    return _run(dagsplan.plan, settings, profile, date)


@router.post(
    "/plan/schedule",
    summary="Schedule today's plan, or chosen clips in free slots",
    dependencies=[Depends(verify_api_key)],
)
def schedule_plan(body: PlanBody, settings: SettingsDep) -> dict:
    expected = None if body.expected is None else [shown.model_dump() for shown in body.expected]
    return _run(dagsplan.schedule_plan, settings, body.profile, body.date, body.clip_ids, expected)


@router.get(
    "/today",
    summary="The start page: goal, plan, to review, to submit, warming accounts and winners",
)
def get_today(profile: str, settings: SettingsDep) -> dict:
    return _run(dagsplan.today, settings, profile)
