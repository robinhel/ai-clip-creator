"""Receptbokens vägar (/campaign/receptbok): starta en analys av 1 till 5 referensklipp, lista recepten och visa
miniaturerna. Logiken ligger i campaign.receptbok.

En analys tar minuter och körs som bakgrundsjobb: svaret är 202 med raden (status running). Bara en analys i taget
i hela appen; en till ger 409. Registreras på campaign.api.router, som importerar den här modulen sist.
"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from collections.abc import Callable
from typing import Annotated, NamedTuple

from fastapi import BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from clipsmith.api.deps import verify_api_key

from . import api, receptbok, viral
from .api import SSD_MISSING, _profile, _profile_names, get_settings, router
from .config import Settings
from .drafts import VIDEO_TYPES
from .profile import GENRES, Profile

KEY = [Depends(verify_api_key)]
MAX_CLIPS = 5
MAX_BYTES = 100 * 1024 * 1024
RUNNING: dict[str, int | None] = {"id": None}  # receptets id medan en analys körs; bara i minnet
_lock = threading.Lock()
BUSY = "An analysis is already running. Wait until it is done."


class Choice(NamedTuple):
    campaign: Profile | None
    genre: str | None


class Analyse(BaseModel):
    urls: list[str]
    profile: str | None = None
    genre: str | None = None


def _count(n: int) -> None:
    if not 1 <= n <= MAX_CLIPS:
        raise HTTPException(400, f"Give 1 to {MAX_CLIPS} clips.")


def _genre(genre: str | None) -> str | None:
    if genre and genre not in GENRES:
        raise HTTPException(400, f"The genre must be one of {', '.join(GENRES)}.")
    return genre or None


def _choice(profile: str | None, genre: str | None, settings: Settings) -> Choice:
    """Kampanjen (streamer och genre kommer därifrån), annars bara genren."""
    genre = _genre(genre)
    if not profile:
        return Choice(None, genre)
    if profile not in _profile_names(settings):  # bara ett namn, ingen sökväg
        raise HTTPException(400, f"The campaign {profile} does not exist.")
    campaign = _profile(profile, settings)
    return Choice(campaign, campaign.genre or genre)


def _ready(settings: Settings) -> None:
    if not api.storage(settings)["connected"]:
        raise HTTPException(400, SSD_MISSING)
    if RUNNING["id"] is not None:
        raise HTTPException(409, BUSY)


def _start(
    settings: Settings, tasks: BackgroundTasks, choice: Choice, sources: list[dict], tmp: Path
) -> dict:
    """Skapa raden och starta jobbet. 409 när en analys redan körs; då raderas tmp."""
    campaign = choice.campaign
    with _lock:
        if RUNNING["id"] is not None:
            shutil.rmtree(tmp, ignore_errors=True)
            raise HTTPException(409, BUSY)
        row = receptbok.create(
            settings,
            campaign.name if campaign else None,
            campaign.streamer if campaign else None,
            choice.genre,
            len(sources),
        )
        RUNNING["id"] = row["id"]
    tasks.add_task(_run, lambda: receptbok.analyse(settings, row["id"], sources, campaign, tmp))
    return row


def _run(work: Callable[[], None]) -> None:
    try:
        work()
    finally:
        RUNNING["id"] = None


@router.post(
    "/receptbok",
    status_code=202,
    summary="Analyse 1 to 5 reference clips from links",
    dependencies=KEY,
)
def analyse_links(
    body: Analyse, tasks: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    urls = [url.strip() for url in body.urls]
    _count(len(urls))
    for url in urls:
        try:
            viral.check_link(url)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
    choice = _choice(body.profile, body.genre, settings)
    _ready(settings)
    return _start(
        settings, tasks, choice, [{"url": url} for url in urls], receptbok.new_tmp(settings)
    )


def _video_suffixes(files: list[UploadFile]) -> list[str]:
    suffixes = [Path(file.filename or "").suffix.lower() for file in files]
    for file, suffix in zip(files, suffixes, strict=True):
        if suffix not in VIDEO_TYPES:
            raise HTTPException(
                400, f"{file.filename} is not a video. Choose {', '.join(VIDEO_TYPES)}."
            )
    return suffixes


def _save(file: UploadFile, target: Path) -> dict:
    """Spara filen i analysens tillfälliga mapp. Ger källan till analysen."""
    size = 0
    with target.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise HTTPException(400, f"{file.filename} is larger than 100 MB.")
            out.write(chunk)
    return {"path": str(target), "filename": file.filename}


@router.post(
    "/receptbok/upload",
    status_code=202,
    summary="Analyse 1 to 5 uploaded reference clips",
    dependencies=KEY,
)
def analyse_files(
    tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    profile: Annotated[str | None, Form()] = None,
    genre: Annotated[str | None, Form()] = None,
    settings: Settings = Depends(get_settings),
) -> dict:
    _count(len(files))
    suffixes = _video_suffixes(files)
    choice = _choice(profile, genre, settings)
    _ready(settings)
    tmp = receptbok.new_tmp(settings)
    try:
        sources = [
            _save(file, tmp / f"upload_{n}{suffix}")
            for n, (file, suffix) in enumerate(zip(files, suffixes, strict=True))
        ]
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return _start(settings, tasks, choice, sources, tmp)


@router.get("/receptbok", summary="The recipes, newest first")
def list_recipes(
    profile: str | None = None, genre: str | None = None, settings: Settings = Depends(get_settings)
) -> dict:
    return {
        "running": RUNNING["id"] is not None,
        "recipes": receptbok.list_recipes(settings, profile, genre),
    }


@router.get("/receptbok/{recipe_id}", summary="One recipe")
def get_recipe(recipe_id: int, settings: Settings = Depends(get_settings)) -> dict:
    recipe = receptbok.get(settings, recipe_id)
    if recipe is None:
        raise HTTPException(404, "The recipe does not exist.")
    return recipe


@router.get(
    "/receptbok/{recipe_id}/thumbs/{clip}/{n}", summary="A small picture from a reference clip"
)
def recipe_thumb(
    recipe_id: int, clip: int, n: int, settings: Settings = Depends(get_settings)
) -> FileResponse:
    path = (
        settings.data_dir / "receptbok" / str(recipe_id) / f"{clip}_{n}.jpg"
    )  # bara heltal: ingen annan sökväg
    if not path.is_file():
        raise HTTPException(404, "The picture does not exist.")
    return FileResponse(path, media_type="image/jpeg")
