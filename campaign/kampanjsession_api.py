"""Vägar för kampanjsessioner, och märkningen som räknar en sessions kostnad på dess egen ram."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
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


def _asker(x_kampanj_owner: Annotated[str | None, Header()] = None) -> str:
    """Den som anropar. Tom för webben."""
    return (x_kampanj_owner or "").strip()


AskerDep = Annotated[str, Depends(_asker)]


def _owner(asker: AskerDep) -> str:
    if not asker:
        raise HTTPException(400, "The header X-Kampanj-Owner is missing.")
    return asker


OwnerDep = Annotated[str, Depends(_owner)]


def _shown(session: dict, asker: str) -> dict:
    """Sessionen utan ägarens id, eftersom den som har det kan skriva som sessionen. mine: den är anroparens."""
    return {k: v for k, v in session.items() if k != "owner"} | {"mine": session["owner"] == asker}


def _only_the_web(request: Request) -> None:
    """Robin godkänner ramen, aldrig sessionen själv. Skyddar mot misstag: den som utelämnar huvudena kommer förbi."""
    if "x-kampanj-owner" in request.headers or "x-kampanj-session" in request.headers:
        raise HTTPException(
            403, "Only Robin can approve the cost frame, on the start page of the app."
        )


class SessionBody(BaseModel):
    ref: str  # scoutens ref, till exempel "kazlic/clipping"
    title: str
    name: str  # Claude-sessionens namn, så att Robin ser vem som har kampanjen
    take_over: bool = False


class NoteBody(BaseModel):
    kind: str
    text: str


class SessionChange(BaseModel):
    """Bara fälten som skickas ändras. null tömmer profile, kontona, next_step och waiting. En budget_usd över den
    godkända ramen blir ett förslag (budget_wanted_usd) som Robin godkänner i webben."""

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


class BudgetBody(BaseModel):
    usd: float  # summan som Robin såg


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
def list_sessions(asker: AskerDep, settings: SettingsDep) -> dict:
    found = Sessions(settings).list()
    return found | {"sessions": [_shown(session, asker) for session in found["sessions"]]}


@router.post(
    "/sessions",
    status_code=201,
    summary="Open a campaign session, or take over a free one",
    dependencies=[Depends(verify_api_key)],
)
def open_session(body: SessionBody, owner: OwnerDep, settings: SettingsDep) -> dict:
    session = _run(Sessions(settings).open, body.ref, body.title, body.name, owner, body.take_over)
    return _shown(session, owner)


@router.get(
    "/sessions/{session_id}", summary="A campaign session with notes, cost, clips and posts"
)
def get_session(session_id: int, asker: AskerDep, settings: SettingsDep) -> dict:
    return _shown(_run(Sessions(settings).get, session_id), asker)


@router.patch(
    "/sessions/{session_id}",
    summary="Change a campaign session; only its owner may",
    dependencies=[Depends(verify_api_key)],
)
def change_session(
    session_id: int, body: SessionChange, owner: OwnerDep, settings: SettingsDep
) -> dict:
    changes = body.model_dump(exclude_unset=True)
    return _shown(_run(Sessions(settings).update, session_id, owner, changes), owner)


@router.post(
    "/sessions/{session_id}/budget",
    summary="Approve the cost frame that the campaign session proposes; only from the web",
    dependencies=[Depends(verify_api_key), Depends(_only_the_web)],
)
def approve_budget(session_id: int, body: BudgetBody, settings: SettingsDep) -> dict:
    return _shown(_run(Sessions(settings).approve_budget, session_id, body.usd), "")


class SessionGuard:
    """Ett skrivande anrop med huvudet X-Kampanj-Session kommer från en kampanjsession. Bara ägaren till en öppen
    session släpps igenom, och betalda anrop räknas på sessionens ram, också i BackgroundTasks. Saknas numret gäller
    ägarens öppna session: MCP-servern glömmer numret när Claude Code startar om. En ägare som har haft en session
    men inte har någon öppen nekas.

    Ren ASGI: BaseHTTPMiddleware kör vägen i en annan task, och då är det inte säkert att ramen följer med."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope) if _writes(scope) else Headers()
        marked, owner = headers.get("x-kampanj-session"), headers.get("x-kampanj-owner", "").strip()
        if marked is None and not owner:
            return await self.app(scope, receive, send)
        try:
            # Middleware har inga Depends, så testernas inställningar slås upp här.
            settings = scope["app"].dependency_overrides.get(get_settings, get_settings)
            session = await run_in_threadpool(lambda: _enter(settings(), marked, owner))
        except (ValueError, OverflowError):  # inget nummer, eller större än databasen kan ha
            return await _refuse("The campaign session does not exist.")(scope, receive, send)
        except (SessionMissing, SessionTaken) as error:
            return await _refuse(str(error))(scope, receive, send)
        if session is None:  # en vanlig Claude-session använder också MCP-servern
            return await self.app(scope, receive, send)
        with session_scope(session):
            await self.app(scope, receive, send)


def _enter(settings: Settings, marked: str | None, owner: str) -> int | None:
    """Sessionen som anropet räknas på. None när ägaren aldrig har öppnat någon."""
    sessions = Sessions(settings)
    session_id = sessions.open_id(owner) if marked is None else int(marked)
    if session_id is not None:
        sessions.enter(session_id, owner)
    return session_id


def _writes(scope: Scope) -> bool:
    """Läsa går alltid, och en session får alltid öppna eller ta tillbaka en kampanj."""
    if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
        return False
    return not (scope["method"] == "POST" and scope["path"].rstrip("/") == PATH)


def _refuse(detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=409)
