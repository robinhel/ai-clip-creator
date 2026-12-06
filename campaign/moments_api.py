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
from clipsmith.llm.base import ClipPick
from clipsmith.models.candidates import CandidateMoment
from clipsmith.selection.selector import PickResult

from . import chat, edit_templates, editor, pipeline, search
from .api import _log, _mp4, _profile, _start_lock, get_settings, router
from .budget import run_scope
from .chat_api import NO_VIDEO
from .config import Settings, load_settings
from .media import probe
from .moments import Moments, pick_result, public
from .profile import load_profile

log = logging.getLogger(__name__)


class MomentChange(BaseModel):
    status: str  # 400, inte 422, för andra värden än ny och avfardad (kontraktet)


class MomentIds(BaseModel):
    moment_ids: list[int] = Field(max_length=200)
    edit: bool = False  # öppna klippen i editorn när de är gjorda
    template_id: str | None = None  # mallen som läggs på i editorn; bara med edit


class OwnMoment(BaseModel):
    start_s: float
    end_s: float
    title: str | None = Field(default=None, max_length=120)


STILL_CHOOSING = "Claude is still choosing. Wait until the project is done."
OWN_TITLE = "Own moment"


class SearchBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)  # bara mellanslag är en tom fråga: 422
    query: str = Field(min_length=1, max_length=200)


def _store(settings: Settings) -> Moments:
    return Moments(settings.data_dir / "klipp.db")


def _running(run_id: int, db: Session) -> bool:
    """Urvalet pågår. Statusen i clipsmiths runs, inte app.state.active_run_id: den är tom efter en omstart och
    sätts inte av alla som startar körningar, medan serverstarten gör pending och running till failed."""
    run = db.get(Run, run_id)
    return run is not None and run.status in (RunStatus.pending, RunStatus.running)


def _template_exists(template_id: str, settings: Settings) -> bool:
    return any(str(t["id"]) == template_id for t in edit_templates.load(settings))


def _check_template(body: MomentIds, settings: Settings) -> None:
    if body.template_id is None:
        return
    if not body.edit:
        raise HTTPException(400, "A template can only be used when the clips open in the editor.")
    if not _template_exists(body.template_id, settings):
        raise HTTPException(404, "The template does not exist.")


def _vod_length(meta: dict, settings: Settings) -> float:
    """VOD:ens längd i sekunder, 0 när den inte är känd."""
    if meta.get("duration_s"):
        return float(meta["duration_s"])
    mp4 = _mp4(meta["vod_id"], settings)
    try:
        return float(probe(mp4)["duration"]) if mp4.exists() else 0.0
    except (RuntimeError, SystemExit, OSError):  # ffprobe saknas eller kan inte läsa filen
        return 0.0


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
def list_moments(
    run_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> dict:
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
        "running": _running(run_id, db),  # under urvalet går listan bara att läsa
    }


@router.post(
    "/runs/{run_id}/moments",
    status_code=201,
    summary="Add an own moment to a project",
    dependencies=[Depends(verify_api_key)],
)
def add_moment(
    run_id: int, body: OwnMoment, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> dict:
    meta = _log(settings).run(run_id)
    if meta is None:
        raise HTTPException(404, "The project does not exist.")
    if _running(run_id, db):
        raise HTTPException(409, STILL_CHOOSING)
    _check_times(meta, body.start_s, body.end_s, settings)
    try:
        transcript = chat._transcript(settings, meta["vod_id"])
    except FileNotFoundError:
        transcript = None  # utan transkript blir citatet tomt
    store = _store(settings)
    pick = _own_pick(body.start_s, body.end_s, (body.title or "").strip() or OWN_TITLE)
    (moment_id,) = store.add(run_id, meta["vod_id"], [pick], transcript, source="manuell")
    row = store.get(moment_id)
    assert row is not None
    return public(row, _mp4(meta["vod_id"], settings).exists())


def _check_times(meta: dict, start_s: float, end_s: float, settings: Settings) -> None:
    """400 när tiderna inte ligger i VOD:en eller längden inte följer kampanjens gränser."""
    if not 0 <= start_s < end_s:
        raise HTTPException(400, "The start must be 0 or more and before the end.")
    length = _vod_length(meta, settings)
    if length and end_s > length:
        raise HTTPException(400, "The end is after the end of the video.")
    try:
        clip = pipeline.clipsmith_config(_profile(meta["profile"], settings), settings).clip
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if not clip.min_seconds <= end_s - start_s <= clip.max_seconds:
        raise HTTPException(
            400, f"The moment must be {clip.min_seconds}-{clip.max_seconds} seconds long."
        )


def _own_pick(start_s: float, end_s: float, title: str) -> PickResult:
    """Som chattens träffar (chat._clip_vod): ingen kandidat från signalerna, källan manuell."""
    return PickResult(
        candidate=CandidateMoment(
            t_center=(start_s + end_s) / 2, score=0.0, sources=["manuell"], reasons=[]
        ),
        pick=ClipPick(include=True, start_offset_s=start_s, end_offset_s=end_s, title=title),
    )


@router.post(
    "/runs/{run_id}/moments/search",
    summary="Search a project for moments and add the new hits",
    dependencies=[Depends(verify_api_key)],
)
def search_moments(
    run_id: int, body: SearchBody, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> dict:
    """Direkt, utan bakgrundsjobb: högst två anrop till Haiku. Kontraktet i planen för fas 2."""
    if _running(run_id, db):  # en träff kan krocka med urvalets replace_auto
        raise HTTPException(409, STILL_CHOOSING)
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
    moment_id: int,
    body: MomentChange,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    store = _store(settings)
    row = store.get(moment_id)
    if row is None:
        raise HTTPException(404, "The moment does not exist.")
    if row["run_id"] is not None and _running(row["run_id"], db):
        raise HTTPException(409, STILL_CHOOSING)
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
    if _running(run_id, db):  # urvalet ersätter sina rader när det är klart
        raise HTTPException(409, STILL_CHOOSING)
    _check_template(body, settings)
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
        clip_moments,
        run.id,
        vod_id,
        wanted,
        profile.name,
        settings,
        request.app,
        edit=body.edit,
        template_id=body.template_id,
    )
    return {"run_id": run.id}


def clip_moments(
    run_id: int,
    vod_id: str,
    moment_ids: list[int],
    profile_name: str,
    settings: Settings,
    app: Any = None,
    *,
    edit: bool = False,
    template_id: str | None = None,
) -> None:
    """Bakgrundsjobb för Klipp dessa. Ett gjort klipp blir klippt med clip_id, annars ny med problem. edit: de
    gjorda klippen flyttas till Editing, med mallen template_id när den finns."""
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
            if edit:
                _open_in_editor(
                    store, [store.get(row["id"]) for row in rows], template_id, settings
                )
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


def _open_in_editor(
    store: Moments, rows: list[dict | None], template_id: str | None, settings: Settings
) -> None:
    """De klippta ögonblickens klipp till Editing, som POST /clips/{id}/editing, och mallen som
    POST /edit/templates/{id}/apply. Ett fel skrivs i ögonblickets problem; klippet stannar där det är och de
    andra fortsätter. Jobbet håller inget av editorns lås, så inget väntar på sig självt."""
    from . import editor_api  # här: editor_api importerar api, som importerar den här modulen sist

    moment_of: dict[int, int] = {}
    for row in rows:
        if not row or row["status"] != "klippt":  # klippt har alltid clip_id
            continue
        try:
            editor_api.start_editing(row["clip_id"], settings)
            moment_of[row["clip_id"]] = row["id"]
        except Exception as error:  # vilket fel som helst: de andra klippen fortsätter
            detail = getattr(error, "detail", str(error))
            store.update([row["id"]], problem=f"Could not open in the editor: {detail}")
    if template_id is None or not moment_of:
        return
    try:
        answer = editor_api.apply_template(
            int(template_id), editor_api.ApplyBody(clip_ids=list(moment_of)), settings
        )
    except Exception as error:  # t.ex. mallen togs bort under klippningen
        detail = getattr(error, "detail", str(error))
        store.update(list(moment_of.values()), problem=f"The template was not used: {detail}")
        return
    for skipped in answer["skipped"]:
        store.update(
            [moment_of[skipped["clip_id"]]],
            problem=f"The template was not used: {skipped['reason']}",
        )
