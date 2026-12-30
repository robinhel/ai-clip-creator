"""Vägar för kontokollen (campaign/konton.py): kampanjens TikTok-konton, lägg till eller kontrollera igen, ta bort.

Ingår i taste_api.router. Vägar som skriver kräver API-nyckeln. Fel ger detail på engelska."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from clipsmith.api.deps import verify_api_key

from . import konton
from .api import get_settings
from .config import Settings
from .konton import suggestions
from .profile import Profile

router = APIRouter()
KEY = [Depends(verify_api_key)]


class NewAccount(BaseModel):
    account: str = Field(min_length=1, max_length=2000)  # @namn, eller en länk till kontot eller ett inlägg


def _load(profile_id: str, settings: Settings) -> Profile:
    from .profiles_api import _load as load  # profiles_api tar in den här routern via taste_api

    return load(profile_id, settings)


def _state(profile: Profile, settings: Settings) -> dict:
    accounts = konton.load(settings.data_dir, profile.name)
    return {
        "accounts": [konton.analyse(a) for a in accounts],
        "suggestions": suggestions(settings.data_dir, profile, {a["handle"] for a in accounts}),
    }


@router.get("/profiles/{profile_id}/accounts", summary="TikTok accounts to learn from, and what stood out")
def get_accounts(profile_id: str, settings: Settings = Depends(get_settings)) -> dict:
    return _state(_load(profile_id, settings), settings)


@router.post("/profiles/{profile_id}/accounts", summary="Add a TikTok account, or check it again", dependencies=KEY)
def check_account(profile_id: str, body: NewAccount, settings: Settings = Depends(get_settings)) -> dict:
    profile = _load(profile_id, settings)
    try:
        konton.check(settings.data_dir, profile.name, body.account)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return _state(profile, settings)


@router.delete("/profiles/{profile_id}/accounts/{handle}", summary="Remove a TikTok account", dependencies=KEY)
def delete_account(profile_id: str, handle: str, settings: Settings = Depends(get_settings)) -> dict:
    profile = _load(profile_id, settings)
    konton.remove(settings.data_dir, profile.name, handle)
    return _state(profile, settings)
