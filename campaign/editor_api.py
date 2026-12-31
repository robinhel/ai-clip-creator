"""Vägar för redigeraren: läget för ett klipp, originalet för förhandsvisningen och själva redigeringen.
Editorn (Editing-fliken) har sitt recept här också: campaign.recipe, Klar, mallar, ljudvåg och chatt."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from clipsmith.api.deps import verify_api_key
from clipsmith.rendering import face

from . import (
    bakgrunder,
    edit_templates,
    editor,
    editor_media,
    effektljud,
    fraga,
    montage,
    music_library,
    rad,
    recipe,
    recipe_render,
)
from .api import _get, _log, _profile, _public, _refuse_approval, _start_lock, get_settings
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .cliplog import ClipLog, UploadRunning
from .config import Settings
from .finish import hook_clean, hook_fits
from .media import probe
from .profile import Profile
from .repliker import MODEL
from .rules import check_clip
from .timemap import PAD_S, is_filler

router = APIRouter(prefix="/campaign", tags=["campaign"])
logger = logging.getLogger(__name__)


@router.get("/clips/{clip_id}/edit", summary="Can the clip be edited, and how is it trimmed")
def get_edit(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    clip = _get(_log(settings), clip_id)
    profile = _profile(clip["profile"], settings)
    info = editor.edit_info(clip, profile, settings)
    r = recipe.load(clip_id, settings) if clip["status"] == "redigeras" else None
    # korta klipp har inget rubrikspår och renderas utan rubrik (montage._recipe)
    shown = recipe.headline_shown(profile) and clip.get("note") != montage.NOTE
    return {**info, "headline_shown": shown, "recipe": r,
            "advice": rad.advice(clip, r, profile, settings),
            **({"check": recipe.check(r, clip, profile, settings)} if r else {})}


@router.get("/clips/{clip_id}/original", summary="The raw clip before trimming (with Range support)")
def get_original(clip_id: int, settings: Settings = Depends(get_settings)) -> FileResponse:
    raw = editor.raw_path(_get(_log(settings), clip_id), settings)
    if raw is None or not raw.is_file():
        raise HTTPException(404, "The raw clip does not exist.")
    return FileResponse(editor.source_path(raw), media_type="video/mp4")


class WordIn(BaseModel):
    start: float
    end: float
    word: str  # tomt eller för långt ger 400 med svensk text i editor._check_words


class EditBody(BaseModel):
    in_s: float | None = None
    out_s: float | None = None
    title: str | None = Field(default=None, max_length=120)
    headline: str | None = Field(default=None, max_length=80)  # texten i bilden; None oförändrad, "" ger titeln
    words: list[WordIn] | None = None  # hela listan; fler än 1 000 ord ger 400 i editor._check_words


@router.post("/clips/{clip_id}/edit", summary="Trim the clip and change the headline",
             dependencies=[Depends(verify_api_key)])
def post_edit(clip_id: int, body: EditBody, request: Request, settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    if not editor.lock.acquire(blocking=False):
        raise HTTPException(409, "Another edit is running. Wait until it is done.")
    editor.editing = clip_id
    try:
        with _start_lock:  # samma lås som när en körning startar, så att de inte kan börja samtidigt
            if getattr(request.app.state, "active_run_id", None) is not None:
                raise HTTPException(409, "A project is running. Wait until it is done.")
        clip = _get(log, clip_id)  # läs inuti låset
        profile = _profile(clip["profile"], settings)
        words = None if body.words is None else [w.model_dump() for w in body.words]
        editor.edit_clip(clip, profile, settings, log, in_s=body.in_s, out_s=body.out_s, title=body.title,
                         words=words, headline=body.headline)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except (editor.EditConflict, UploadRunning) as error:
        raise HTTPException(409, str(error)) from error
    except RuntimeError as error:  # ffmpeg misslyckades
        raise HTTPException(500, f"The clip could not be remade: {error}") from error
    finally:
        editor.editing = None
        editor.lock.release()
    return _public(log.get(clip_id), settings)


# ---------- Editing och receptet (campaign.recipe) ----------

ROUTE_STATUSES = ("renderad", "underkand", "godkand")  # To review och Ready to post
NOT_IN_EDITING = "The clip is not in Editing."
_recipe_lock = threading.Lock()  # PUT läser, jämför version och sparar utan att två anrop blandas
KEYWORDS_SCHEMA = {"type": "object", "properties": {"indices": {"type": "array", "items": {"type": "integer"}}},
                   "required": ["indices"]}
KEYWORDS_SYSTEM = ("You pick the key words of a short clip's subtitles: the few words that carry the punchline or "
                   "the emotion, which get their own colour. Answer with their numbers. Pick at most one word in "
                   "five, and none when nothing stands out.")


def _brain(settings: Settings) -> Brain:
    return Brain(settings, budget_from_settings(settings))


@contextmanager
def _clip_lock(clip_id: int) -> Iterator[None]:
    """Samma lås som PATCH: bara när just det här klippet renderas blir det 409."""
    got = editor.lock.acquire(blocking=False)
    if not got and editor.editing == clip_id:
        raise HTTPException(409, "The clip is being edited right now. Try again when the edit is done.")
    try:
        yield
    finally:
        if got:
            editor.lock.release()


def _editing(clip_id: int, settings: Settings) -> tuple[dict, dict, Profile]:
    """Klippet i Editing, dess recept och kampanj. 400 när klippet inte är i Editing."""
    clip = _get(_log(settings), clip_id)
    r = recipe.load(clip_id, settings)
    if clip["status"] != "redigeras" or r is None:
        raise HTTPException(400, NOT_IN_EDITING)
    return clip, r, _profile(clip["profile"], settings)


@router.post("/clips/{clip_id}/editing", summary="Move the clip to Editing", dependencies=[Depends(verify_api_key)])
def start_editing(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    with _clip_lock(clip_id):
        clip = _get(log, clip_id)
        if clip["status"] not in ROUTE_STATUSES:
            raise HTTPException(400, "Only a clip in To review or Ready to post can be opened in the editor.")
        if clip.get("version_of"):
            raise HTTPException(400, "A version cannot be edited. Make a new version of the original instead.")
        if editor.in_format(clip):
            raise HTTPException(400, editor.FORMAT_CLIP)
        profile = _profile(clip["profile"], settings)
        r = recipe.load(clip_id, settings)
        if r is None or recipe.source_path(r, settings) is None:  # källan städad: nytt recept ur råklippet
            try:
                r = recipe.default_recipe(clip, profile, settings)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            except RuntimeError as error:  # ffprobe eller ffmpeg
                raise HTTPException(500, f"The clip could not be read: {error}") from error
            recipe.save(r, settings)
        if "mute" in r:  # kort klipp: Avbryt lägger tillbaka receptet som det var nu
            shutil.copyfile(recipe.path(clip_id, settings), _opened(clip_id, settings))
        try:
            log.update(clip_id, status="redigeras")
        except UploadRunning as error:
            raise HTTPException(409, str(error)) from error
    return {"recipe": r, "check": recipe.check(r, clip, profile, settings)}


@router.delete("/clips/{clip_id}/editing", summary="Move the clip back to To review",
               dependencies=[Depends(verify_api_key)])
def stop_editing(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    with _clip_lock(clip_id):
        clip = _get(log, clip_id)
        if clip["status"] != "redigeras":
            raise HTTPException(400, NOT_IN_EDITING)
        log.update(clip_id, status="underkand" if clip["problems"] else "renderad")
        opened = _opened(clip_id, settings)
        if opened.is_file():  # kort klipp (montage): inget råklipp att bygga receptet ur igen
            os.replace(opened, recipe.path(clip_id, settings))
        elif "mute" not in (recipe.load(clip_id, settings) or {}):
            recipe.remove(clip_id, settings)
    return _public(log.get(clip_id), settings)


def _opened(clip_id: int, settings: Settings) -> Path:
    """Kopian av ett kort klipps recept från när det öppnades."""
    path = recipe.path(clip_id, settings)
    return path.with_name(f".{path.stem}.opened.json")


class RecipeBody(BaseModel):
    recipe: dict
    base_version: int


@router.put("/clips/{clip_id}/edit", summary="Save the clip's recipe", dependencies=[Depends(verify_api_key)])
def put_recipe(clip_id: int, body: RecipeBody, settings: Settings = Depends(get_settings)) -> dict:
    clip, saved, profile = _editing(clip_id, settings)
    with suppress(ValueError):  # före låset, som alla klipp delar. Ett trasigt recept ger sitt fel i update
        recipe.find_face(saved, body.recipe, clip, profile, settings)
    with _recipe_lock:
        if editor.editing == clip_id:  # inuti låset: Klar sparar rendered_version under samma lås
            raise HTTPException(409, "The clip is rendering. Wait until it is done.")
        clip, saved, profile = _editing(clip_id, settings)  # läs om: Robin kan ha avbrutit under sökningen
        if body.base_version != saved["version"]:
            raise HTTPException(409, "The recipe was changed somewhere else. Load the clip again.")
        try:
            new = recipe.update(saved, body.recipe, clip, profile, settings)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        recipe.save(new, settings)
    return {"recipe": new, "check": recipe.check(new, clip, profile, settings),
            "advice": rad.advice(clip, new, profile, settings)}


def _finish(clip: dict, r: dict, profile: Profile, settings: Settings, log: ClipLog) -> str:
    """Rendera receptet, kör regelkontrollen som edit_clip och sätt status (B9). Anroparen håller editor.lock.
    Svarar "posta" (Ready to post) eller "granska" (To review)."""
    raw = editor.raw_path(clip, settings)
    if raw is None:
        raise ValueError("The clip's file is not in out/, so the clip cannot be rendered.")
    done = raw.parent / "klara" / raw.name
    done.parent.mkdir(parents=True, exist_ok=True)
    tmp = done.with_name(f".{done.stem}.recipe.mp4")  # punkt först: finish_vod letar bara efter clip_*
    try:
        rendered = recipe_render.render(r, clip, profile, settings, tmp)
        if log.get(clip["id"])["status"] != "redigeras":  # flyttades ur Editing under renderingen
            raise editor.EditConflict("The clip changed during the render. It is no longer in Editing.")
        os.replace(tmp, done)
    finally:
        tmp.unlink(missing_ok=True)
    caption = clip["caption"] or ""
    manifest = editor._manifest(rendered, clip, profile, settings)
    problems, warnings = check_clip(probe(done), manifest, profile, caption, clip["format"], clip["review"])
    done.with_suffix(".txt").write_text(caption + "\n", encoding="utf-8")
    head = next((t["text"] for t in r["tracks"] if t.get("role") == "headline"), clip["headline"])
    fields: dict = {"file": str(done), "headline": hook_clean(head or ""), "caption": caption, "problems": problems,
                    "warnings": warnings, "status": "underkand" if problems else "renderad",
                    "cold_open": int((rendered.get("cold_open_s") or 0) > 0)}  # för vinnare.hook_type
    source = r["source"]
    if source["offset"] is not None and clip.get("note") != montage.NOTE:  # VOD-tid; korta klipp: poängens spann
        fields.update(start_s=round(source["offset"] + source["in"], 3),
                      end_s=round(source["offset"] + source["out"], 3))
    log.update(clip["id"], **fields)
    with _recipe_lock:  # läs om: en PUT som hann före renderingen skrivs inte över
        saved = recipe.load(clip["id"], settings) or r
        recipe.save({**saved, "rendered_version": r["version"]}, settings)
        _opened(clip["id"], settings).unlink(missing_ok=True)
    if problems or (profile.formats and not clip["format"]):
        return "granska"
    try:  # samma kontroll som ett ja med PATCH
        _refuse_approval(log, log.get(clip["id"]), [], caption, profile)
    except HTTPException:
        return "granska"
    log.update(clip["id"], status="godkand", problems=[])
    return "posta"


@router.post("/clips/{clip_id}/edit/done", summary="Render the recipe and move the clip on",
             dependencies=[Depends(verify_api_key)])
def finish_recipe(clip_id: int, request: Request, settings: Settings = Depends(get_settings)) -> dict:
    log = _log(settings)
    if not editor.lock.acquire(blocking=False):
        raise HTTPException(409, "Another edit is running. Wait until it is done.")
    editor.editing = clip_id
    try:
        with _start_lock:  # samma kontroll som POST /edit: ingen körning samtidigt
            if getattr(request.app.state, "active_run_id", None) is not None:
                raise HTTPException(409, "A project is running. Wait until it is done.")
        clip, r, profile = _editing(clip_id, settings)
        result = recipe.check(r, clip, profile, settings)
        if not result["ok"]:
            reds = " ".join(rule["text"] for rule in result["rules"] if rule["level"] == "red")
            raise HTTPException(400, f"Fix the red rules first. {reds}")
        moved = _finish(clip, r, profile, settings, log)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except (editor.EditConflict, UploadRunning) as error:
        raise HTTPException(409, str(error)) from error
    except RuntimeError as error:  # ffmpeg misslyckades
        raise HTTPException(500, f"The clip could not be rendered: {error}") from error
    finally:
        editor.editing = None
        editor.lock.release()
    return {**_public(log.get(clip_id), settings), "moved_to": moved}


def _source_file(r: dict, settings: Settings) -> Path:
    path = recipe.source_path(r, settings)
    if path is None:
        raise HTTPException(404, "The source video is missing.")
    return path


@router.get("/clips/{clip_id}/edit/source", summary="The recipe's source video (with Range support)")
def get_source(clip_id: int, settings: Settings = Depends(get_settings)) -> FileResponse:
    _, r, _ = _editing(clip_id, settings)
    return FileResponse(_source_file(r, settings), media_type="video/mp4")


@router.get("/clips/{clip_id}/edit/frame", summary="One exact frame of the saved recipe, as PNG")
def get_frame(clip_id: int, t: float = Query(ge=0), w: int | None = Query(None, ge=16, le=2160),
              h: int | None = Query(None, ge=16, le=3840), settings: Settings = Depends(get_settings)) -> Response:
    clip, r, profile = _editing(clip_id, settings)
    if (w is None) != (h is None):
        raise HTTPException(400, "Give both w and h, or neither.")
    if t > recipe.length(r):
        raise HTTPException(400, "The time is after the end of the clip.")
    with tempfile.TemporaryDirectory(prefix="ruta-") as folder:
        out = Path(folder) / "frame.png"
        try:
            recipe_render.frame(r, clip, profile, settings, t, out, (w, h) if w and h else None)
        except RuntimeError as error:
            raise HTTPException(500, f"The frame could not be made: {error}") from error
        return Response(out.read_bytes(), media_type="image/png")


def _span(r: dict, start: float | None, end: float | None) -> tuple[float, float]:
    """Källans tid start-end, som förval klippets in och out."""
    s = r["source"]
    a, b = s["in"] if start is None else start, s["out"] if end is None else end
    if not s["min"] <= a < b <= s["max"]:
        raise HTTPException(400, f"start and end must be within {s['min']:g}–{s['max']:g} s, start first.")
    return a, b


@router.get("/clips/{clip_id}/edit/waveform", summary="Sound peaks of the source")
def get_waveform(clip_id: int, start: float | None = None, end: float | None = None,
                 buckets: int = Query(400, ge=1, le=4000), settings: Settings = Depends(get_settings)) -> dict:
    _, r, _ = _editing(clip_id, settings)
    a, b = _span(r, start, end)
    try:
        peaks = recipe_render.peaks(_source_file(r, settings), a, b, buckets)
    except RuntimeError as error:
        raise HTTPException(500, f"The sound could not be read: {error}") from error
    return {"start": a, "end": b, "peaks": peaks}


@router.get("/clips/{clip_id}/edit/chat", summary="Chat messages per bucket of the source")
def get_chat(clip_id: int, start: float | None = None, end: float | None = None,
             buckets: int = Query(200, ge=1, le=4000), settings: Settings = Depends(get_settings)) -> dict:
    clip, r, _ = _editing(clip_id, settings)
    a, b = _span(r, start, end)
    offset = r["source"]["offset"]
    try:
        data = json.loads((settings.work_dir / clip["vod_id"] / "chat.json").read_text(encoding="utf-8"))
        times = [float(m["time_in_seconds"]) - offset for m in data["messages"]] if offset is not None else None
    except (OSError, ValueError, KeyError, TypeError):
        times = None
    if times is None:
        return {"start": a, "end": b, "counts": []}
    counts = [0] * buckets
    step = (b - a) / buckets
    for t in times:
        if a <= t < b:
            counts[min(buckets - 1, int((t - a) / step))] += 1
    return {"start": a, "end": b, "counts": counts}


def _ask(settings: Settings, **kwargs: Any) -> dict:
    brain = _brain(settings)
    if not brain.available:
        raise HTTPException(400, "Claude key is missing. Add it under Settings.")
    try:
        return brain.ask(**kwargs)
    except BudgetExceeded as error:
        raise HTTPException(400, f"The Claude budget is used up: {error}") from error
    except Exception as error:  # nätverk, nyckel
        raise HTTPException(502, f"Claude could not answer: {error}") from error


@router.post("/clips/{clip_id}/edit/headlines", summary="Three headline suggestions from Claude",
             dependencies=[Depends(verify_api_key)])
def suggest_headlines(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    _, r, profile = _editing(clip_id, settings)
    mode = r["layout"]["mode"]
    clip = fraga.Clip(words=recipe.output_words(r), length=sum(b - a for a, b in recipe.kept_pieces(r)), mode=mode,
                      language=profile.language, fits=partial(hook_fits, profile, settings.root, frame=mode),
                      rules=fraga.campaign_rules(profile, settings))
    answer = _ask(settings, purpose="editor_headlines", model=MODEL, schema=fraga.SCHEMA, max_tokens=500,
                  system=fraga.system(clip), content=f"Clip text:\n{clip.said}")
    found, warning = fraga.headlines(answer.get("headlines"), clip, _brain(settings), MODEL)
    return {"suggestions": found[:3], "warning": warning}


@router.post("/clips/{clip_id}/edit/keywords", summary="Key words of the subtitles from Claude",
             dependencies=[Depends(verify_api_key)])
def suggest_keywords(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    _, r, _ = _editing(clip_id, settings)
    captions = next((t for t in r["tracks"] if t.get("type") == "captions"), None)
    words = captions["words"] if captions else []
    if not words:
        return {"indices": []}
    content = "\n".join(f"{i}: {w['text']}" for i, w in enumerate(words))
    answer = _ask(settings, purpose="editor_keywords", model=settings.review_model, schema=KEYWORDS_SCHEMA,
                  max_tokens=300, system=KEYWORDS_SYSTEM, content=content)
    found = {i for i in answer.get("indices") or [] if isinstance(i, int) and 0 <= i < len(words)}
    return {"indices": sorted(found)}


@router.get("/edit/presets", summary="Subtitle presets, fonts and safe zones")
def get_presets() -> dict:
    return {"presets": recipe.presets(),
            "fonts": [{"name": name, "url": f"/campaign/edit/fonts/{file}"} for name, file in recipe.fonts().items()],
            "safe_zones": recipe.SAFE_ZONES}


@router.get("/edit/fonts/{file}", summary="A font file from campaign/fonts/")
def get_font(file: str) -> FileResponse:
    if file not in recipe.fonts().values():
        raise HTTPException(404, "The font does not exist.")
    return FileResponse(recipe.FONTS_DIR / file, media_type="font/ttf")


class TemplateBody(BaseModel):
    name: str = Field(max_length=60)
    part: dict


class ApplyBody(BaseModel):
    clip_ids: list[int] = Field(max_length=200)


@router.get("/edit/templates", summary="The editor's saved templates")
def list_templates(settings: Settings = Depends(get_settings)) -> dict:
    return {"templates": edit_templates.load(settings)}


@router.post("/edit/templates", summary="Save a template", dependencies=[Depends(verify_api_key)])
def save_template(body: TemplateBody, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return edit_templates.add(body.name, body.part, settings)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.delete("/edit/templates/{template_id}", summary="Delete a template", dependencies=[Depends(verify_api_key)])
def delete_template(template_id: int, settings: Settings = Depends(get_settings)) -> dict:
    if not edit_templates.delete(template_id, settings):
        raise HTTPException(404, "The template does not exist.")
    return {"deleted": template_id}


@router.post("/edit/templates/{template_id}/apply", summary="Put a template on clips in Editing",
             dependencies=[Depends(verify_api_key)])
def apply_template(template_id: int, body: ApplyBody, settings: Settings = Depends(get_settings)) -> dict:
    template = edit_templates.get(template_id, settings)
    if template is None:
        raise HTTPException(404, "The template does not exist.")
    log = _log(settings)
    applied, skipped = [], []
    for clip_id in dict.fromkeys(body.clip_ids):
        # före låset, som i put_recipe. Ett trasigt recept svarar loopen under på
        with suppress(HTTPException, LookupError, TypeError, ValueError):
            clip, saved, profile = _editing(clip_id, settings)
            recipe.find_face(saved, edit_templates.with_layout(template, saved), clip, profile, settings)
        with _recipe_lock:
            r = recipe.load(clip_id, settings)
            try:
                in_editing = log.get(clip_id)["status"] == "redigeras"
            except SystemExit:
                in_editing = False
            if r is None or not in_editing or editor.editing == clip_id:
                skipped.append({"clip_id": clip_id, "reason": NOT_IN_EDITING if editor.editing != clip_id
                                else "The clip is rendering."})
                continue
            try:
                recipe.save(edit_templates.apply(template, r, settings), settings)
                applied.append(clip_id)
            except ValueError as error:
                skipped.append({"clip_id": clip_id, "reason": str(error)})
    return {"applied": applied, "skipped": skipped}


@router.get("/editing", summary="The clips in Editing")
def list_editing(profile: str | None = None, settings: Settings = Depends(get_settings)) -> list[dict]:
    out = []
    for clip in _log(settings).list("redigeras"):
        if profile and clip["profile"] != profile:
            continue
        r = recipe.load(clip["id"], settings)
        if editor.editing == clip["id"]:
            state = "rendering"
        else:
            state = "not_opened" if r is None or r["version"] == 1 else "started"
        out.append({"clip_id": clip["id"], "title": clip["title"], "profile": clip["profile"],
                    "vod_id": clip["vod_id"], "length_s": round(recipe.length(r), 2) if r else None,
                    "score": clip["score"], "state": state, "version": r["version"] if r else None})
    return out


@router.get("/fast-winners", summary="Own posts at least twice as fast as the campaign's median, newest first")
def list_fast_winners(profile: str | None = None, settings: Settings = Depends(get_settings)) -> list[dict]:
    return _log(settings).fast_winners(profile)


# ---------- version 2: musik, media, automatiska klipp och ansiktet ----------

PAUSE_S = 0.6  # som web/lib/recipe.ts pauseCuts
MUSIC_SCHEMA = {"type": "object", "properties": {"track_id": {"type": "string"}, "why": {"type": "string"}},
                "required": ["track_id", "why"]}
MUSIC_SYSTEM = ("You pick background music for a short gaming clip from a library. Pick the song whose mood and "
                "tempo fit the clip best. Answer with the song's id and one short sentence why.")


def _song(song: dict) -> dict:
    return {**song, "url": f"/campaign/music/{quote(song['id'])}/file"}


def _campaign(clip_id: int | None, profile: str | None, settings: Settings) -> str:
    """Kampanjen vars mapp musik/<kampanj>/ används: klippets, annars profile. 400 för en okänd kampanj."""
    name = _get(_log(settings), clip_id)["profile"] if clip_id is not None else profile
    if not name or not music_library.CAMPAIGN.match(name) or not (settings.profiles_dir / f"{name}.yaml").is_file():
        raise HTTPException(400, f"The campaign {name} does not exist.")
    return name


@router.get("/music", summary="The campaign's music (musik/<campaign>/) with license, mood and bpm")
def list_music(clip_id: int | None = None, profile: str | None = None,
               settings: Settings = Depends(get_settings)) -> dict:
    songs = music_library.load(settings.root, _campaign(clip_id, profile, settings))
    try:
        songs += effektljud.listing(settings.root)  # riser och smäll, i alla kampanjer
    except OSError as error:  # full disk eller låst mapp: kampanjens egna låtar ska ändå synas
        logger.warning("The effect sounds are not in the music list: %s", error)
    return {"tracks": [_song(s) for s in songs], "moods": list(music_library.MOODS)}


@router.post("/music", summary="Add a song with its license to the campaign's music folder",
             dependencies=[Depends(verify_api_key)])
def add_music(title: Annotated[str, Form()], mood: Annotated[str, Form()], license: Annotated[str, Form()] = "",
              bpm: Annotated[float | None, Form()] = None, source_url: Annotated[str | None, Form()] = None,
              profile: Annotated[str | None, Form()] = None, clip_id: Annotated[int | None, Form()] = None,
              file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict:
    name = _campaign(clip_id, profile, settings)
    try:
        return _song(music_library.add(settings.root, name, file.file, file.filename or "", title, mood, bpm,
                                       license, source_url))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


class MusicInfoBody(BaseModel):
    title: str | None = None
    mood: str | None = None
    bpm: float | None = None
    license: str = ""
    source_url: str | None = None


@router.put("/music/{song_id:path}", summary="Save license, mood and bpm for a song in the music folder",
            dependencies=[Depends(verify_api_key)])
def update_music(song_id: str, body: MusicInfoBody, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return _song(music_library.set_info(settings.root, song_id, body.title, body.mood, body.bpm, body.license,
                                            body.source_url))
    except KeyError as error:
        raise HTTPException(404, "The song does not exist.") from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.get("/music/{song_id:path}/file", summary="A song's sound file (with Range support)")
def get_music_file(song_id: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    path = music_library.path(settings.root, song_id)
    if path is None:
        raise HTTPException(404, "The song does not exist.")
    return FileResponse(path)


@router.post("/clips/{clip_id}/edit/music-suggest", summary="A song from the library that fits the clip, from Claude",
             dependencies=[Depends(verify_api_key)])
def suggest_music(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    _, r, profile = _editing(clip_id, settings)
    songs = [s for s in music_library.load(settings.root, profile.name) if s["license"]]
    if not songs:
        raise HTTPException(400, "The music library is empty.")
    said = " ".join(w["text"] for w in recipe.output_words(r))[:2000]
    library = "\n".join(f"{s['id']}: {s['title']} (mood {s['mood']}, bpm {s.get('bpm') or '?'})" for s in songs)
    answer = _ask(settings, purpose="musikforslag", model=settings.review_model, schema=MUSIC_SCHEMA,
                  max_tokens=200, system=MUSIC_SYSTEM,
                  content=f"Campaign mood: {profile.music_mood}\nClip text:\n{said}\n\nSongs:\n{library}")
    track_id = answer.get("track_id")
    if track_id not in {s["id"] for s in songs}:
        raise HTTPException(502, "Claude suggested a song that is not in the library. Try again.")
    return {"track_id": track_id, "why": str(answer.get("why") or "")}


@router.get("/clips/{clip_id}/edit/media", summary="The pictures and videos uploaded to the clip")
def list_media(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    _editing(clip_id, settings)
    return {"files": editor_media.listing(settings, clip_id)}


@router.post("/clips/{clip_id}/edit/media", summary="Upload a picture or video to the clip",
             dependencies=[Depends(verify_api_key)])
def upload_media(clip_id: int, file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict:
    _editing(clip_id, settings)
    try:
        return editor_media.save(settings, clip_id, file.file, file.filename or "")
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.get("/edit/media/{clip_id}/{file}", summary="A picture or video uploaded to a clip")
def get_media(clip_id: int, file: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    path = editor_media.path(settings, clip_id, file)
    if path is None:
        raise HTTPException(404, "The file does not exist.")
    return FileResponse(path)


@router.get("/backgrounds", summary="The background videos for the split layout")
def list_backgrounds(settings: Settings = Depends(get_settings)) -> list[dict]:
    return bakgrunder.listing(settings.root)


@router.post("/backgrounds", summary="Add a background video to the library", dependencies=[Depends(verify_api_key)])
def upload_background(file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict:
    try:
        return bakgrunder.save(settings.root, file.file, file.filename or "")
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.get("/backgrounds/{file}/file", summary="A background video (with Range support)")
def get_background(file: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    path = bakgrunder.path(settings.root, file)
    if path is None:
        raise HTTPException(404, "The background video does not exist.")
    return FileResponse(path)


class AutoCutsBody(BaseModel):
    kind: Literal["fillers", "pauses"]
    base_version: int


def _auto_cuts(r: dict, kind: str) -> list[dict]:
    """Samma regler som web fillerCuts och pauseCuts."""
    captions = next((t for t in r["tracks"] if t.get("type") == "captions"), None)
    words = [w for w in (captions["words"] if captions else []) if not recipe.muted(r, w["start"])]  # montaget
    if kind == "fillers":
        return [{"start": w["start"], "end": w["end"], "why": "utfyllnad"}
                for w in words if is_filler({**w, "word": w["text"]})]
    return [{"start": round(a["end"] + PAD_S, 6), "end": round(b["start"] - PAD_S, 6), "why": "paus"}
            for a, b in zip(words, words[1:]) if b["start"] - a["end"] > PAUSE_S]


@router.post("/clips/{clip_id}/edit/auto-cuts", summary="Cut fillers or long pauses, as a new version",
             dependencies=[Depends(verify_api_key)])
def auto_cuts(clip_id: int, body: AutoCutsBody, settings: Settings = Depends(get_settings)) -> dict:
    clip, _, profile = _editing(clip_id, settings)
    with _recipe_lock:  # som PUT
        if editor.editing == clip_id:
            raise HTTPException(409, "The clip is rendering. Wait until it is done.")
        saved = recipe.load(clip_id, settings)
        if saved is None:
            raise HTTPException(400, NOT_IN_EDITING)
        if body.base_version != saved["version"]:
            raise HTTPException(409, "The recipe was changed somewhere else. Load the clip again.")
        changed = {**saved, "cuts": [*saved["cuts"], *_auto_cuts(saved, body.kind)]}
        try:
            new = recipe.update(saved, changed, clip, profile, settings)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        recipe.save(new, settings)
    return {"recipe": new, "check": recipe.check(new, clip, profile, settings)}


FACE_MAX_S = 180.0  # get_face spårar högst så lång bit av källan


@router.get("/clips/{clip_id}/edit/face", summary="Where the face is in the source, for the face layout")
def get_face(clip_id: int, start: float | None = None, end: float | None = None,
             settings: Settings = Depends(get_settings)) -> dict:
    _, r, _ = _editing(clip_id, settings)
    a, b = _span(r, start, end)
    if b - a > FACE_MAX_S:  # spårningen läser varje stickprov ur källan: en lång bit tar minuter
        raise HTTPException(400, f"The face track can cover at most {FACE_MAX_S:g} s. Choose a shorter part.")
    video = _source_file(r, settings)
    points = face.smooth(face.track(video, a, b))
    return {"points": [{"t": round(t, 3), "x": round(x, 4)} for t, x in points]}
