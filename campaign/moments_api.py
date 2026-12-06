"""Ögonblickslistan: läsa, avfärda och klippa de ögonblick som Robin väljer. Vägarna registreras på
campaign.api.router, som importerar modulen sist. Klippningen går chattens väg (chat.clip_picks)."""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from clipsmith.api.deps import get_db, verify_api_key
from clipsmith.api.worker import _emit
from clipsmith.db.models import Run, RunStatus
from clipsmith.db.session import get_session

from . import chat, editor, pipeline, search
from .api import _log, _mp4, _profile, _start_lock, get_settings, router
from .budget import run_scope
from .chat_api import NO_VIDEO
from .config import Settings, load_settings
from .moments import Moments, pick_result, public
from .profile import load_profile

log = logging.getLogger(__name__)


class MomentChange(BaseModel):
    status: str  # 400, inte 422, för andra värden än ny och avfardad (kontraktet)


class MomentIds(BaseModel):
    moment_ids: list[int]


class SearchBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)  # bara mellanslag är en tom fråga: 422
    query: str = Field(min_length=1, max_length=200)


def _store(settings: Settings) -> Moments:
    return Moments(settings.data_dir / "klipp.db")


def start(settings: Settings | None = None) -> None:
    """Vid serverstart: en klippning dör med servern, så ögonblick som står som vald blir ny igen. Bara här,
    inte i Moments(), som en pågående klippning också gör. Utan settings: aldrig i tester."""
    if settings is None and "PYTEST_CURRENT_TEST" in os.environ:
        return
    try:
        settings = settings or load_settings()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        _store(settings).fail_interrupted()
    except Exception:  # ett fel här får aldrig stoppa servern
        log.exception("Ögonblick som klipptes när servern dog")


@router.get("/runs/{run_id}/moments", summary="The moments a project found, by start")
def list_moments(run_id: int, settings: Settings = Depends(get_settings)) -> dict:
    meta = _log(settings).run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not exist.")
    has_video = _mp4(meta["vod_id"], settings).exists()
    store = _store(settings)
    rows = store.of_run(run_id)
    clips = store.clip_statuses([row["clip_id"] for row in rows if row["clip_id"] is not None])
    return {
        "run_id": run_id,
        "vod_id": meta["vod_id"],
        "game": meta["game"],
        "mode": meta["mode"] or "klipp",
        "profile": meta["profile"] or None,
        "moments": [public(row, has_video, clips.get(row["clip_id"])) for row in rows],
    }


@router.post(
    "/runs/{run_id}/moments/search",
    summary="Search a project for moments and add the new hits",
    dependencies=[Depends(verify_api_key)],
)
def search_moments(run_id: int, body: SearchBody, settings: Settings = Depends(get_settings)) -> dict:
    """Direkt, utan bakgrundsjobb: högst två anrop till Haiku. Kontraktet i planen för fas 2."""
    try:
        found = search.search_run(settings, run_id, body.query)
    except search.RunMissing as error:
        raise HTTPException(404, "The project does not exist.") from error
    except FileNotFoundError as error:
        raise HTTPException(409, "The project has no transcript yet. Wait until it is transcribed.") from error
    except (ValueError, SystemExit) as error:  # kampanjen eller dess clipsmith-config går inte att läsa
        raise HTTPException(400, str(error) or "The campaign cannot be read.") from error
    has_video = _mp4(found["rows"][0]["vod_id"], settings).exists() if found["rows"] else False
    store = _store(settings)
    clips = store.clip_statuses([row["clip_id"] for row in found["rows"] if row["clip_id"] is not None])
    return {
        **{key: found[key] for key in ("query", "terms", "added", "alternatives", "ranked")},
        "moments": [public(row, has_video, clips.get(row["clip_id"])) for row in found["rows"]],
    }


@router.get("/profiles/{profile_id}/search-ideas", summary="Ideas for what to search for, without AI")
def search_ideas(profile_id: str, game: str | None = None, settings: Settings = Depends(get_settings)) -> dict:
    if not (settings.profiles_dir / f"{profile_id}.yaml").is_file():
        raise HTTPException(404, f"The campaign {profile_id} does not exist.")
    return {"ideas": search.ideas(settings, profile_id, game)}


@router.patch(
    "/moments/{moment_id}",
    summary="Dismiss a moment, or undo it",
    dependencies=[Depends(verify_api_key)],
)
def change_moment(
    moment_id: int, body: MomentChange, settings: Settings = Depends(get_settings)
) -> dict:
    store = _store(settings)
    row = store.get(moment_id)
    if row is None:
        raise HTTPException(404, "The moment does not exist.")
    if body.status not in ("ny", "avfardad"):
        raise HTTPException(400, "The status can be ny or avfardad.")
    if row["status"] not in ("ny", "avfardad"):
        raise HTTPException(400, "The moment is already clipped or being clipped.")
    store.update([moment_id], status=body.status)
    return public(store.get(moment_id) or row, _mp4(row["vod_id"], settings).exists())


@router.post(
    "/runs/{run_id}/moments/clip",
    status_code=202,
    summary="Make clips of selected moments",
    dependencies=[Depends(verify_api_key)],
)
def clip_these(
    run_id: int,
    body: MomentIds,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """En ny körning per omgång, som chatten: en andra omgång i samma körning krockar med clip_NN."""
    log = _log(settings)
    meta = log.run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not exist.")
    store = _store(settings)
    rows = {row["id"]: row for row in store.of_run(run_id)}
    wanted = list(dict.fromkeys(body.moment_ids))
    if not wanted or any(moment_id not in rows for moment_id in wanted):
        raise HTTPException(400, "Choose one or more moments from the list.")
    if any(rows[moment_id]["status"] != "ny" for moment_id in wanted):
        raise HTTPException(
            400, "One of the moments is already clipped, being clipped or dismissed."
        )
    vod_id = meta["vod_id"]
    if (
        not vod_id.isdigit() and not _mp4(vod_id, settings).exists()
    ):  # bara en Twitch-VOD kan hämtas i delar
        raise HTTPException(400, NO_VIDEO)
    profile = _profile(meta["profile"], settings)
    try:
        pipeline.clipsmith_config(profile, settings)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error

    with _start_lock:
        if request.app.state.active_run_id is not None:
            raise HTTPException(409, "A project is already running. Wait until it is done.")
        if editor.lock.locked() or chat.lock.locked():
            raise HTTPException(
                409, "A clip is being edited or Claude is searching. Wait until it is done."
            )
        run = Run(
            vod_id=vod_id,
            channel=(meta["channel_name"] or profile.streamer).lower(),
            status=RunStatus.pending,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        request.app.state.active_run_id = run.id
    try:
        # origin chat: som chattens körning tar den inte över videons kort, som är ögonblickslistan.
        log.add_run(
            run.id,
            vod_id,
            profile.name,
            meta["game"],
            focus=meta["focus"],
            title=meta["title"],
            channel_name=meta["channel_name"],
            thumbnail_url=meta["thumbnail_url"],
            duration_s=meta["duration_s"],
            origin="chat",
        )
        store.update(wanted, status="vald", problem=None)
    except Exception:  # annars står körningen som pågående tills servern startas om
        run.status, run.error = (
            RunStatus.failed,
            "The project could not be saved in the clip log. Try again.",
        )
        db.commit()
        request.app.state.active_run_id = None
        raise
    background_tasks.add_task(
        clip_moments, run.id, vod_id, wanted, profile.name, settings, request.app
    )
    return {"run_id": run.id}


def clip_moments(
    run_id: int,
    vod_id: str,
    moment_ids: list[int],
    profile_name: str,
    settings: Settings,
    app: Any = None,
) -> None:
    """Bakgrundsjobb för Klipp dessa. Ett gjort klipp blir klippt med clip_id, annars ny med problem."""
    db = None
    try:  # låset släpps också när databasen inte går att öppna
        store = _store(settings)
        db = get_session()
        rows = sorted(
            (row for row in map(store.get, moment_ids) if row), key=lambda row: row["start_s"]
        )
        try:
            profile = load_profile(profile_name, settings.profiles_dir)
            game = (_log(settings).run(run_id) or {}).get("game")
            with run_scope(run_id):  # kostnaden per körning
                results = chat.clip_picks(
                    db, run_id, vod_id, [pick_result(row) for row in rows], game, profile, settings
                )
            done = 0
            for row, result in zip(rows, results, strict=True):
                if result is None:
                    store.update([row["id"]], status="ny", problem="The clip was not made.")
                elif "id" in result:
                    store.update([row["id"]], status="klippt", clip_id=result["id"], problem=None)
                    done += 1
                else:
                    store.update([row["id"]], status="ny", problem=f"No clip: {result['skipped']}.")
            _emit(
                db,
                run_id,
                "done",
                100.0,
                f"{done} clip{'' if done == 1 else 's'} from the moments.",
                status=RunStatus.done,
            )
        except BaseException as error:  # SystemExit från kampanjlagret ska också synas i appen
            pipeline._fail(db, run_id, error)
            still = [
                row["id"] for row in map(store.get, moment_ids) if row and row["status"] == "vald"
            ]
            store.update(still, status="ny", problem=f"The clip could not be made: {error}")
            if not isinstance(error, Exception | SystemExit):
                raise
    finally:
        if db is not None:
            db.close()
        if app is not None:
            app.state.active_run_id = None
