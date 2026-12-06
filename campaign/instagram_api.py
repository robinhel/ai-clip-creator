"""Vägar för Instagram: koppla ett eller flera konton med Facebook Login, läget, kvoten och uppladdning av
godkända klipp som Reels. Knappen postar direkt; schemat tar också Instagram, med samma uppladdning."""

from __future__ import annotations

import contextlib
import secrets
from datetime import UTC, datetime
from time import monotonic
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from clipsmith.api.deps import verify_api_key

from . import editor
from .api import _get, _log, get_settings
from .caption import check_caption
from .config import Settings
from .instagram import AUTH_URL, SCOPES, Instagram, InstagramError
from .keys import only_local
from .schedule import Schedule, ScheduleError, _profile, clip_file

router = APIRouter(prefix="/campaign", tags=["campaign"])
STATE_S = 600  # inloggningen måste vara klar inom 10 minuter
_pending: dict[str, float] = {}  # state -> när. Bara i minnet.


@router.get("/instagram/status", summary="Connected Instagram accounts")
def instagram_status(settings: Settings = Depends(get_settings)) -> dict:
    # Adressen som servern använder, så att webben visar samma som ska stå hos Meta.
    return {**Instagram(settings).status(), "redirect_uri": settings.instagram_redirect_uri}


@router.get("/instagram/connect", summary="Log in with Facebook (opens directly against :8000)",
            dependencies=[Depends(only_local)])
def instagram_connect(settings: Settings = Depends(get_settings)) -> RedirectResponse:
    if not Instagram(settings).configured:
        raise HTTPException(400, "Instagram is not set up. Add App ID and App secret under Settings.")
    now = monotonic()
    for state in [s for s, at in _pending.items() if now - at > STATE_S]:
        del _pending[state]
    state = secrets.token_urlsafe(24)
    _pending[state] = now
    # Facebook Login for Business tar ett config_id i stället för scope. Metas manuella flöde har ingen PKCE:
    # koden byts mot token från servern med App secret, och state stoppar en inloggning som inte kom härifrån.
    asked = ({"config_id": settings.instagram_login_config_id} if settings.instagram_login_config_id
             else {"scope": SCOPES})
    query = urlencode({"client_id": settings.instagram_app_id, "redirect_uri": settings.instagram_redirect_uri,
                       "response_type": "code", "state": state, **asked})
    return RedirectResponse(f"{AUTH_URL}?{query}", status_code=302)


class LoginAnswer(BaseModel):
    """Det Facebook skickar med i adressen efter inloggningen."""

    state: str = ""
    code: str = ""
    error: str = ""
    error_description: str = ""


@router.get("/instagram/callback/", summary="Facebook redirects here after login",
            dependencies=[Depends(only_local)])
def instagram_callback(answer: LoginAnswer = Depends(),
                       settings: Settings = Depends(get_settings)) -> RedirectResponse:
    def back(reason: str | None = None) -> RedirectResponse:
        query = {"instagram": "ok"} if reason is None else {"instagram": "fel", "orsak": reason[:200]}
        return RedirectResponse(f"{settings.web_url}/settings?{urlencode(query)}", status_code=302)

    found = _pending.pop(answer.state, None)  # state gäller en gång
    if found is None or monotonic() - found > STATE_S:
        return back("The login expired or did not come from the app. Try again.")
    if answer.error or not answer.code:
        return back(f"Facebook: {answer.error_description or answer.error or 'no code'}")
    try:
        Instagram(settings).connect(answer.code)
    except InstagramError as failure:
        return back(str(failure))
    except Exception:  # oväntat fel; token får inte hamna i texten
        return back("Instagram did not answer. Try again.")
    return back()


@router.post("/instagram/accounts/{ig_user_id}/disconnect", summary="Disconnect an Instagram account",
             dependencies=[Depends(verify_api_key)])
def instagram_disconnect(ig_user_id: str, settings: Settings = Depends(get_settings)) -> dict:
    try:
        Instagram(settings).disconnect(ig_user_id)
    except InstagramError as error:
        raise HTTPException(error.status, str(error)) from error
    return instagram_status(settings)


@router.get("/instagram/accounts/{ig_user_id}/limit", summary="The account's quota for posts the last 24 hours")
def instagram_limit(ig_user_id: str, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return Instagram(settings).limit(ig_user_id)
    except InstagramError as error:
        raise HTTPException(error.status, str(error)) from error


class InstagramBody(BaseModel):
    ig_user_id: str | None = None  # vilket konto; utan val används det enda kopplade
    caption: str | None = None  # utan text används klippets caption


def _account(instagram: Instagram, ig_user_id: str | None) -> str | None:
    """Kontot som spärrarna gäller: det valda, annars det enda kopplade. Inte kopplat: upload ger felet."""
    if ig_user_id is not None:
        return ig_user_id
    with contextlib.suppress(InstagramError):
        return instagram.choose(None)
    return None


def _caption(settings: Settings, clip: dict, caption: str | None) -> str:
    """Texten som postas. Regelkontrollen gällde klippets caption. Texten kan vara ändrad, så kampanjens
    regler (till exempel en hashtag som måste vara med) kontrolleras på just den."""
    caption = (clip["caption"] if caption is None else caption) or ""
    profile = _profile(settings, clip["profile"])
    problems = check_caption(caption, profile) if profile else []
    if problems:
        raise HTTPException(400, " ".join(problems))
    return caption


@router.post("/clips/{clip_id}/instagram", status_code=202, summary="Upload the clip as an Instagram Reel",
             dependencies=[Depends(verify_api_key)])
def instagram_upload_clip(clip_id: int, body: InstagramBody | None = None,
                          settings: Settings = Depends(get_settings)) -> dict:
    if editor.lock.locked():  # filen kan bytas mitt i uppladdningen
        raise HTTPException(409, "A clip is being edited right now. Wait until the edit is done.")
    clip = _get(_log(settings), clip_id)
    body = body or InstagramBody()
    instagram = Instagram(settings)
    try:
        path = clip_file(settings, clip, "instagram", "Only approved clips can be uploaded to Instagram.")
        Schedule(settings).check_account(clip, "instagram", _account(instagram, body.ig_user_id), datetime.now(UTC))
    except ScheduleError as error:
        raise HTTPException(error.status, str(error)) from error
    caption = _caption(settings, clip, body.caption)
    try:
        return instagram.upload(clip, path, body.ig_user_id, caption)
    except InstagramError as error:
        raise HTTPException(error.status, str(error)) from error


@router.get("/clips/{clip_id}/instagram", summary="The latest upload to Instagram for the clip")
def instagram_clip_upload(clip_id: int, settings: Settings = Depends(get_settings)) -> dict | None:
    _get(_log(settings), clip_id)
    return Instagram(settings).latest(clip_id)
