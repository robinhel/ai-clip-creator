"""Vägar för kampanjsessioner, och märkningen som räknar en sessions kostnad på dess egen ram."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from clipsmith.api.deps import verify_api_key

from .api import get_settings
from .budget import session_scope
from .config import Settings
from .kampanjsession import Sessions, SessionMissing, SessionTaken

PATH = "/campaign/sessions"
router = APIRouter(prefix="/campaign", tags=["campaign"])
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _owner(x_kampanj_owner: Annotated[str | None, Header()] = None) -> str:
    owner = (x_kampanj_owner or "").strip()
    if not owner:
        raise HTTPException(400, "The header X-Kampanj-Owner is missing.")
    return owner


OwnerDep = Annotated[str, Depends(_owner)]


class SessionBody(BaseModel):
    ref: str  # scoutens ref, till exempel "kazlic/clipping"
    title: str
    name: str  # Claude-sessionens namn, så att Robin ser vem som har kampanjen
    take_over: bool = False


class NoteBody(BaseModel):
    kind: str
    text: str


class SessionChange(BaseModel):
    """Bara fälten som skickas ändras. null tömmer profile, kontona, next_step och waiting."""

    profile: str | None = None
    tiktok: str | None = None
    youtube: str | None = None
    instagram: str | None = None
    step: str | None = None
    next_step: str | None = None
    waiting: str | None = None
    budget_usd: float | None = None
    note: NoteBody | None = None
    closed: bool | None = None


def _run(call: Callable[..., Any], *args: Any) -> Any:
    try:
        return call(*args)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except SessionMissing as error:
        raise HTTPException(404, str(error)) from error
    except SessionTaken as error:
        raise HTTPException(409, str(error)) from error


@router.get("/sessions", summary="All campaign sessions and the latest lessons")
def list_sessions(settings: SettingsDep) -> dict:
    return Sessions(settings).list()


@router.post(
    "/sessions",
    status_code=201,
    summary="Open a campaign session, or take over a free one",
    dependencies=[Depends(verify_api_key)],
)
def open_session(body: SessionBody, owner: OwnerDep, settings: SettingsDep) -> dict:
    return _run(Sessions(settings).open, body.ref, body.title, body.name, owner, body.take_over)


@router.get(
    "/sessions/{session_id}", summary="A campaign session with notes, cost, clips and posts"
)
def get_session(session_id: int, settings: SettingsDep) -> dict:
    return _run(Sessions(settings).get, session_id)


@router.patch(
    "/sessions/{session_id}",
    summary="Change a campaign session; only its owner may",
    dependencies=[Depends(verify_api_key)],
)
def change_session(
    session_id: int, body: SessionChange, owner: OwnerDep, settings: SettingsDep
) -> dict:
    return _run(Sessions(settings).update, session_id, owner, body.model_dump(exclude_unset=True))


class SessionGuard:
    """Ett skrivande anrop med huvudet X-Kampanj-Session kommer från en kampanjsession. Bara ägaren till en öppen
    session släpps igenom, och betalda anrop räknas på sessionens ram, också i BackgroundTasks.

    Ren ASGI: BaseHTTPMiddleware kör vägen i en annan task, och då är det inte säkert att ramen följer med."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        marked = Headers(scope=scope).get("x-kampanj-session") if _writes(scope) else None
        if marked is None:
            return await self.app(scope, receive, send)
        try:
            session_id = int(marked)
            owner = Headers(scope=scope).get("x-kampanj-owner", "").strip()
            # Middleware har inga Depends, så testernas inställningar slås upp här.
            settings = scope["app"].dependency_overrides.get(get_settings, get_settings)
            budget_usd = await run_in_threadpool(
                lambda: Sessions(settings()).enter(session_id, owner)
            )
        except (ValueError, OverflowError):  # inget nummer, eller större än databasen kan ha
            return await _refuse("The campaign session does not exist.")(scope, receive, send)
        except (SessionMissing, SessionTaken) as error:
            return await _refuse(str(error))(scope, receive, send)
        with session_scope(session_id, budget_usd):
            await self.app(scope, receive, send)


def _writes(scope: Scope) -> bool:
    """Läsa går alltid, och en session får alltid öppna eller ta tillbaka en kampanj."""
    if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
        return False
    return not (scope["method"] == "POST" and scope["path"].rstrip("/") == PATH)


def _refuse(detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=409)
