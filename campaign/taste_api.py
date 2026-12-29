"""Vägar för smaken från virala klipp: smaken och klippen, hämta virala klipp, en egen länk och analysen.

Ingår i profiles_api.router (samma prefix /campaign). Vägar som skriver kräver API-nyckeln. Fel ger detail på engelska.
campaign/viral.py och campaign/taste.py importeras inne i funktionerna.

En egen länk och analysen tar minuter (nedladdning, measure.py, whisper) och körs som bakgrundsjobb: svaret är 202,
och GET /taste visar running och error tills jobbet är klart. Ett jobb per kampanj i taget; läget finns bara i minnet.

Efterlikna i ett format (POST /efterlikna) är samma slags bakgrundsjobb: de mest visade virala momenten i VOD:en
görs om till egna klipp i en formatmall (campaign/formatjobb.py). GET /taste visar hur det gick under
"efterlikna", och GET /formats ger mallarna att välja bland. Klippen väntar sedan i Att granska; inget postas.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from clipsmith.api.deps import verify_api_key

from . import konton_api
from .api import _start_lock, get_settings
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .config import Settings
from .profile import Profile
from .vinnare import traits as winner_traits  # överst: test_viral_api byter ut viral, som samling behöver

router = APIRouter()
router.include_router(konton_api.router)
log = logging.getLogger(__name__)
JOBS: dict[str, dict] = {}  # kampanjens namn -> {"running": bool, "error": str | None}
_jobs_lock = threading.Lock()
IDLE = {"running": False, "error": None}
# kampanjens namn -> det senaste efterlikna-jobbet: vod_id, format, title (formatets), state (running | done | error),
# made, uncut och error
EFTERLIKNA: dict[str, dict] = {}


NOTHING_MADE = "Nothing made: already recreated or overlaps another clip."


Genre = Literal["fps", "gta", "prat", "irl"]


class ViralLink(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    views: int | None = Field(default=None, ge=0)
    genre: Genre | Literal[""] | None = None  # viral-grunden; None ger kampanjens genre, "" ingen genre


class UseSuggestion(BaseModel):
    field: Literal["length", "cold_open", "hook_style"]
    changes: list[dict]  # ändringarna som knappen visade: {key, old_value, new_value}


class LinkGenre(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


class Recreate(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


class Efterlikna(BaseModel):
    vod_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")  # mappens namn i work/: ett Twitch-id eller en egen fil
    format: str = Field(min_length=1, max_length=80)  # namnet på en mall i format/
    max: int = Field(default=5, ge=1, le=20)  # högst så många klipp, flest visningar först
    game: str | None = Field(default=None, max_length=80)  # spelets namn, blir en hashtag (som --game)


def _load(profile_id: str, settings: Settings) -> Profile:
    from .profiles_api import _load as load  # profiles_api tar in den här routern

    return load(profile_id, settings)


def _data(profile: Profile, settings: Settings) -> dict:
    """Smaken och klippen. Ett klipp som redan är återskapat (ett klipp har det som förebild) får
    "recreated": true; de andra saknar fältet."""
    from . import efterlikna, taste, viral
    from .cliplog import ClipLog

    clips = viral.load(profile)
    if clips:
        done = efterlikna.models(ClipLog(settings.data_dir / "klipp.db"))
        clips = [{**c, "recreated": True} if c.get("url") in done else c for c in clips]
    return {"taste": taste.load_taste(profile), "clips": clips}


def _state(profile: Profile, settings: Settings) -> dict:
    """Smaken, klippen, texten Claude får och läget för kampanjens bakgrundsjobb."""
    from . import taste

    return {**_data(profile, settings), "text": taste.taste_text(profile, settings.data_dir),
            **JOBS.get(profile.name, IDLE), "efterlikna": EFTERLIKNA.get(profile.name)}


def _start(profile: Profile, settings: Settings, tasks: BackgroundTasks, work: Callable[[], object]) -> dict:
    """Starta work som bakgrundsjobb. 409 när kampanjen redan har ett jobb igång."""
    state = _data(profile, settings)  # före låset: kastar den här står jobbet inte kvar som running
    with _jobs_lock:
        if JOBS.get(profile.name, IDLE)["running"]:
            raise HTTPException(409, "A job is already running for this campaign. Wait until it is done.")
        JOBS[profile.name] = {"running": True, "error": None}
    tasks.add_task(_run, profile.name, work)
    return {**state, "running": True}


def _run(name: str, work: Callable[[], object]) -> None:
    """Kör jobbet och spara hur det gick. Jobbet lämnas aldrig som running."""
    error = None
    try:
        work()
    except BudgetExceeded as exc:
        error = f"{exc} Nothing was saved."
    except (Exception, SystemExit) as exc:  # felet visas i appen; jobbet får inte stå kvar som running
        log.warning("Taste job for %s failed (%s)", name, type(exc).__name__)
        error = str(exc) or type(exc).__name__
    JOBS[name] = {"running": False, "error": error}


@contextmanager
def _errors() -> Iterator[None]:
    """Felen från viral.py och taste.py som svar: fel i det skickade 400, budgettaket 402, nätet 502."""
    try:
        yield
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except BudgetExceeded as error:
        raise HTTPException(402, f"{error} Nothing was saved.") from error
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from error


@router.get("/profiles/{profile_id}/taste", summary="The taste from viral clips, and the clips it comes from")
def get_taste(profile_id: str, settings: Settings = Depends(get_settings)) -> dict:
    return _state(_load(profile_id, settings), settings)


@router.get("/profiles/{profile_id}/learning",
            summary="What the app has learned: examples, yes per week, reject reasons and views")
def get_learning(profile_id: str, settings: Settings = Depends(get_settings)) -> dict:
    from . import larande, metrics, taste, viralpoang
    from .cliplog import ClipLog

    profile = _load(profile_id, settings)
    smak = taste.load_taste(profile)
    log = ClipLog(settings.data_dir / "klipp.db")
    clips = [clip for clip in log.list() if clip["profile"] == profile.name]
    return {  # reglerna står redan i GET /taste
        "examples": (smak or {}).get("examples") or [],  # smakfiler från före etapp 1 saknar exempel
        "yes_rate_weeks": metrics.yes_rate_weeks(metrics.own(clips)),  # återskapade räknas för sig
        "reject_reasons": metrics.reject_reasons(clips),
        "views": metrics.campaign_views(clips, log.posts()),
        "recreated": metrics.recreated(clips),
        "own_winners": log.fast_winners(profile.name),
        "winner_traits": winner_traits(log, profile.name),
        "score_check": viralpoang.check(log),  # alla kampanjer ihop
        "suggestions": larande.suggestions(profile, settings),
    }


@router.post("/profiles/{profile_id}/learning/suggestions", summary="Use a suggestion for a setting you set yourself",
             dependencies=[Depends(verify_api_key)])
def use_suggestion(profile_id: str, body: UseSuggestion, settings: Settings = Depends(get_settings)) -> dict:
    from . import larande

    profile = _load(profile_id, settings)
    try:
        changed = larande.use(profile, body.field, body.changes, settings)
    except LookupError as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    by_itself = "From now on the app can change this by itself. " if larande.owned(profile, body.field, settings) else ""
    return {"changed": changed, "message": f"Saved. {by_itself}You can undo it below."}


@router.post("/profiles/{profile_id}/viral/collect", summary="Fetch the campaign's viral clips and find the outliers",
             dependencies=[Depends(verify_api_key)])
def collect_viral(profile_id: str, settings: Settings = Depends(get_settings)) -> dict:
    from . import viral

    profile = _load(profile_id, settings)
    with _errors():
        viral.collect(profile)
    return _state(profile, settings)


@router.post("/profiles/{profile_id}/viral/link", status_code=202, summary="Add a viral clip from a link",
             dependencies=[Depends(verify_api_key)])
def add_viral_link(profile_id: str, body: ViralLink, tasks: BackgroundTasks,
                   settings: Settings = Depends(get_settings)) -> dict:
    from . import viral

    profile = _load(profile_id, settings)
    url = body.url.strip()
    with _errors():
        viral.check_link(url)
    extra = {} if body.genre is None else {"genre": body.genre}  # None: add_link tar kampanjens genre
    return _start(profile, settings, tasks,
                  lambda: viral.add_link(profile, url, views=body.views, **extra))


@router.post("/profiles/{profile_id}/viral/link/genre", summary="Haiku's genre suggestion for a link",
             dependencies=[Depends(verify_api_key)])
def suggest_link_genre(profile_id: str, body: LinkGenre, settings: Settings = Depends(get_settings)) -> dict:
    from . import grund, viral

    profile = _load(profile_id, settings)
    url = body.url.strip()
    with _errors():
        viral.check_link(url)
    return grund.suggest(url, profile.genre, Brain(settings, budget_from_settings(settings)))


@router.get("/genres/{genre}", summary="The genre's viral base: measured clips and rules")
def get_genre(genre: str, settings: Settings = Depends(get_settings)) -> dict:
    from . import grund

    if genre not in grund.GENRES:
        raise HTTPException(404, f"The genre {genre} does not exist.")
    return grund.status(settings, genre)


@router.post("/profiles/{profile_id}/viral/recreate", status_code=202,
             summary="Make our own clip of a top clip from our own VOD, plus one variant",
             dependencies=[Depends(verify_api_key)])
def recreate_viral(profile_id: str, body: Recreate, request: Request, tasks: BackgroundTasks,
                   settings: Settings = Depends(get_settings)) -> dict:
    from . import efterlikna, viral
    from .cliplog import ClipLog

    profile = _load(profile_id, settings)
    url = body.url.strip()
    clip = next((c for c in viral.load(profile) if c.get("url") == url), None)
    if clip is None:
        raise HTTPException(404, "The clip is not in the campaign's list of viral clips.")
    if not efterlikna.local_vod(settings, (clip.get("location") or {}).get("vod_id")):
        raise HTTPException(409, "The clip has no place in a downloaded and transcribed VOD. Download and "
                                 "transcribe the VOD first.")
    _no_project(request)
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = Brain(settings, budget_from_settings(settings))  # utan nyckel blir en replik ur transkriptet titeln
    _start(profile, settings, tasks, partial(_recreate, settings, log, profile, clip, brain))
    return {"started": True}


def _no_project(request: Request) -> None:
    """409 när ett projekt körs, som versions_api: ett tungt jobb i taget."""
    with _start_lock:
        if getattr(request.app.state, "active_run_id", None) is not None:
            raise HTTPException(409, "A project is running. Wait until it is done.")


def _recreate(settings: Settings, log, profile: Profile, clip: dict, brain: Brain) -> None:
    """run_one som jobb. Inget klipp blir jobbets fel, så att appen säger varför."""
    from . import efterlikna

    if efterlikna.run_one(settings, log, profile, clip, brain=brain) is None:
        raise ValueError(NOTHING_MADE)


@router.post("/profiles/{profile_id}/taste/analyse", status_code=202,
             summary="Ask Claude how the top outliers were made", dependencies=[Depends(verify_api_key)])
def analyse_taste(profile_id: str, tasks: BackgroundTasks, settings: Settings = Depends(get_settings)) -> dict:
    from . import taste

    profile = _load(profile_id, settings)
    brain = Brain(settings, budget_from_settings(settings))
    if not brain.available:
        raise HTTPException(400, "The Claude key is missing. Add it under Settings, then analyse again.")
    return _start(profile, settings, tasks, lambda: taste.analyse(profile, brain=brain))


# ---------- efterlikna i ett format ----------


def _mall(name: str):
    """Mallen i format/<name>.yaml. 400 med formaten som finns när den saknas."""
    from . import formatmall

    try:
        return formatmall.load(name, formatmall.REPO)
    except ValueError:
        # filernas namn, utan att läsa mallarna: en annan trasig mall ska inte ge 500 här
        names = ", ".join(formatmall.names(formatmall.REPO)) or "none"
        raise HTTPException(400, f"There is no format named {name!r}. The formats are: {names}.") from None


def _vod_problem(vod_id: str, settings: Settings) -> str | None:
    """Det som saknas för att efterlikna ur VOD:en, annars None."""
    folder = settings.work_dir / vod_id
    needs = {f"{vod_id}.mp4": "Download the VOD first.", "transcript.json": "Transcribe the VOD first.",
             "viral/facit.yaml": f"Run first: python -m campaign viral vod {vod_id} <sources>"}
    for name, fix in needs.items():
        if not (folder / name).is_file():
            return f"work/{vod_id}/{name} is missing. {fix}"
    return None


def _efterlikna(status: dict, job, run: Callable[[], object]) -> None:
    """Kör efterlikna och skriv hur det gick i status: klippen som gjordes (job.made) och valen som inte gick att
    skära (job.uncut). Felet stannar i status: appen visar det under efterlikna, inte som smakjobbets fel."""
    try:
        run()
        status["state"] = "done"
    except (Exception, SystemExit) as error:  # SystemExit: så stannar efterlikna, med en text (VOD:en saknas)
        log.warning("Efterlikna for VOD %s failed (%s)", status["vod_id"], type(error).__name__)
        status.update(state="error", error=str(error) or type(error).__name__)
    finally:
        status.update(made=job.made, uncut=job.uncut)


@router.get("/profiles/{profile_id}/formats", summary="The viral formats, and whether the campaign allows each one")
def list_formats(profile_id: str, settings: Settings = Depends(get_settings)) -> list[dict]:
    from . import formatmall, formatrender

    profile = _load(profile_id, settings)
    malls = []
    for name in formatmall.names(formatmall.REPO):  # som all_malls, en mall i taget
        try:
            malls.append(formatmall.load(name, formatmall.REPO))
        except ValueError as error:  # en trasig mall syns inte i listan, de andra går att välja
            log.warning("The format %s is left out of the list: %s", name, error)
    return [{"name": mall.name, "title": mall.title, "blocked": formatrender.blocked(mall, profile) is not None}
            for mall in malls]


@router.post("/profiles/{profile_id}/efterlikna", status_code=202,
             summary="Make own clips of the VOD's viral moments in a viral format",
             dependencies=[Depends(verify_api_key)])
def start_efterlikna(profile_id: str, body: Efterlikna, tasks: BackgroundTasks,
                     settings: Settings = Depends(get_settings)) -> dict:
    from . import efterlikna, formatjobb, formatrender
    from .cliplog import ClipLog

    profile = _load(profile_id, settings)
    mall = _mall(body.format)
    if formatrender.blocked(mall, profile):
        raise HTTPException(400, f"The format {mall.title} is built on a headline in the picture, and this campaign "
                                 "shows no headline. Pick another format.")
    problem = _vod_problem(body.vod_id, settings)
    if problem:
        raise HTTPException(400, problem)
    clips = ClipLog(settings.data_dir / "klipp.db")
    game = (body.game or "").strip() or None  # ett tomt fält är inget spel
    job = formatjobb.Run(body.vod_id, profile, settings, clips, game)
    cut, finish = formatjobb.make_cut(mall, job), formatjobb.make_finish(mall, job)
    brain = Brain(settings, budget_from_settings(settings))  # utan nyckel blir en replik ur transkriptet titeln
    status = {"vod_id": body.vod_id, "format": mall.name, "title": mall.title, "state": "running", "made": 0,
              "uncut": 0, "error": None}
    run = partial(efterlikna.run, body.vod_id, profile, settings, log=clips, brain=brain, game=game, max_n=body.max,
                  cut=cut, finish=finish)
    started = _start(profile, settings, tasks, partial(_efterlikna, status, job, run))
    EFTERLIKNA[profile.name] = status  # efter _start: ett nekat jobb (409) skriver inte över det som körs
    return {**started, "efterlikna": dict(status)}
