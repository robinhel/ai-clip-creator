"""Vägar för kampanjbevakningen: listan med betyg, Kontrollera nu, dölj eller visa en kampanj, och Robins land."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from clipsmith.api.deps import verify_api_key

from . import creator, organizer, preferences, scout_brief
from .api import get_settings
from .config import Settings
from .scout import Scout

router = APIRouter(prefix="/campaign", tags=["campaign"])


@router.get("/scout", summary="New clipping campaigns from ClippingAlpha with scores")
def scout_overview(settings: Settings = Depends(get_settings)) -> dict:
    return Scout(settings).overview()


@router.post(
    "/scout/refresh",
    status_code=202,
    summary="Kontrollera nu",
    dependencies=[Depends(verify_api_key)],
)
def scout_refresh(tasks: BackgroundTasks, settings: Settings = Depends(get_settings)) -> dict:
    scout = Scout(settings)
    if scout.ran_recently():  # sparar anrop: gränsen är 300 per dygn
        raise HTTPException(429, "Wait a moment. The last check was just now.")
    tasks.add_task(scout.run_once)
    return {"started": True}


@router.get("/scout/candidates", summary="Short list of campaigns to start with now, best first")
def scout_candidates(
    limit: int = Query(default=8, ge=1, le=20), settings: Settings = Depends(get_settings)
) -> dict:
    return scout_brief.candidates(settings, limit)


@router.get("/scout/{ref:path}/brief", summary="Everything saved about one campaign")
def scout_campaign_brief(ref: str, settings: Settings = Depends(get_settings)) -> dict:
    found = scout_brief.brief(settings, ref)
    if found is None:
        raise HTTPException(404, "The campaign is not in the scout.")
    return found


class CountryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    country: str


def _country(settings: Settings) -> dict:
    return {
        "country": preferences.country(settings),
        "choices": [{"code": code, "name": name} for code, name in preferences.COUNTRIES.items()],
    }


@router.get(
    "/scout/country",
    summary="Robin's country for the campaign score, and the countries to choose from",
)
def scout_country(settings: Settings = Depends(get_settings)) -> dict:
    return _country(settings)


@router.put(
    "/scout/country",
    summary="Change country and recalculate the scores",
    dependencies=[Depends(verify_api_key)],
)
def scout_set_country(body: CountryBody, settings: Settings = Depends(get_settings)) -> dict:
    try:
        preferences.save_country(settings, body.country)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    Scout(settings).rescore()  # ur sparad data, inga anrop till ClippingAlpha
    return _country(settings)


class CreatorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    points: int | None = Field(ge=0, le=20)  # None tar bort rättelsen


@router.put(
    "/scout/creator/{login}",
    summary="Set or remove your own points for a creator (0-20)",
    dependencies=[Depends(verify_api_key)],
)
def scout_set_creator(
    login: str, body: CreatorBody, settings: Settings = Depends(get_settings)
) -> dict:
    try:
        creator.set_override(settings, login, body.points)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    Scout(settings).rescore()
    return {"login": login, "points": body.points}


class OrganizerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    banned: bool | None = None
    rejected: int | None = Field(default=None, ge=0, le=10_000)


@router.put(
    "/scout/organizer/{brand}",
    summary="Save your experience of an organizer: banned and rejected posts",
    dependencies=[Depends(verify_api_key)],
)
def scout_set_organizer(
    brand: str, body: OrganizerBody, settings: Settings = Depends(get_settings)
) -> dict:
    try:
        found = organizer.save(settings, brand, banned=body.banned, rejected=body.rejected)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    Scout(settings).rescore()
    return found


def _dismiss(ref: str, dismissed: bool, settings: Settings) -> dict:
    if not Scout(settings).dismiss(ref, dismissed):
        raise HTTPException(404, "The campaign is not in the scout.")
    return {"ref": ref, "dismissed": dismissed}


@router.post(
    "/scout/{ref:path}/dismiss", summary="Hide a campaign", dependencies=[Depends(verify_api_key)]
)
def scout_dismiss(ref: str, settings: Settings = Depends(get_settings)) -> dict:
    return _dismiss(ref, True, settings)


@router.post(
    "/scout/{ref:path}/undismiss",
    summary="Show a hidden campaign again",
    dependencies=[Depends(verify_api_key)],
)
def scout_undismiss(ref: str, settings: Settings = Depends(get_settings)) -> dict:
    return _dismiss(ref, False, settings)
