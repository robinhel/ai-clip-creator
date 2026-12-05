"""Vägar för redigeraren: läget för ett klipp, originalet för förhandsvisningen och själva redigeringen.
Editorn (Editing-fliken) har sitt recept här också: campaign.recipe, Klar, mallar, ljudvåg och chatt."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from clipsmith.api.deps import verify_api_key
from clipsmith.llm.prompts import HEADLINE_RULES

from . import edit_templates, editor, recipe
from .api import _get, _log, _profile, _public, _refuse_approval, _start_lock, get_settings
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .cliplog import ClipLog, UploadRunning
from .config import Settings
from .finish import hook_clean
from .media import probe
from .profile import Profile
from .repliker import MODEL
from .rubrik import WRITE_SYSTEM, headline_problems
from .rules import check_clip

router = APIRouter(prefix="/campaign", tags=["campaign"])


@router.get("/clips/{clip_id}/edit", summary="Can the clip be edited, and how is it trimmed")
def get_edit(clip_id: int, settings: Settings = Depends(get_settings)) -> dict:
    clip = _get(_log(settings), clip_id)
    profile = _profile(clip["profile"], settings)
    info = editor.edit_info(clip, profile, settings)
    r = recipe.load(clip_id, settings)
    return {**info, "recipe": r, **({"check": recipe.check(r, clip, profile, settings)} if r else {})}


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
HEADLINES_SCHEMA = {"type": "object", "properties": {"headlines": {"type": "array", "items": {"type": "string"}}},
                    "required": ["headlines"]}
KEYWORDS_SCHEMA = {"type": "object", "properties": {"indices": {"type": "array", "items": {"type": "integer"}}},
                   "required": ["indices"]}
KEYWORDS_SYSTEM = ("You pick the key words of a short clip's subtitles: the few words that carry the punchline or "
                   "the emotion, which get their own colour. Answer with their numbers. Pick at most one word in "
                   "five, and none when nothing stands out.")


def _brain(settings: Settings) -> Brain:
    return Brain(settings, budget_from_settings(settings))


def _render(r: dict, clip: dict, profile: Profile, settings: Settings, out: Path) -> dict:
    from .recipe_render import render  # W2:s rendering

    return render(r, clip, profile, settings, out)


def _frame(r: dict, clip: dict, profile: Profile, settings: Settings, t: float, out: Path,
           size: tuple[int, int] | None) -> None:
    from .recipe_render import frame

    frame(r, clip, profile, settings, t, out, size)


def _peaks(path: Path, start: float, end: float, buckets: int) -> list[float]:
    from .recipe_render import peaks

    return peaks(path, start, end, buckets)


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
        if r is None:
            try:
                r = recipe.default_recipe(clip, profile, settings)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            except RuntimeError as error:  # ffprobe eller ffmpeg
                raise HTTPException(500, f"The clip could not be read: {error}") from error
            recipe.save(r, settings)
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
        recipe.remove(clip_id, settings)
    return _public(log.get(clip_id), settings)


class RecipeBody(BaseModel):
    recipe: dict
    base_version: int


@router.put("/clips/{clip_id}/edit", summary="Save the clip's recipe", dependencies=[Depends(verify_api_key)])
def put_recipe(clip_id: int, body: RecipeBody, settings: Settings = Depends(get_settings)) -> dict:
    clip, _, profile = _editing(clip_id, settings)
    if editor.editing == clip_id:
        raise HTTPException(409, "The clip is rendering. Wait until it is done.")
    with _recipe_lock:
        saved = recipe.load(clip_id, settings)
        if saved is None:
            raise HTTPException(400, NOT_IN_EDITING)
        if body.base_version != saved["version"]:
            raise HTTPException(409, "The recipe was changed somewhere else. Load the clip again.")
        try:
            new = recipe.update(saved, body.recipe, clip, profile, settings)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        recipe.save(new, settings)
    return {"recipe": new, "check": recipe.check(new, clip, profile, settings)}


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
        rendered = _render(r, clip, profile, settings, tmp)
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
                    "warnings": warnings, "status": "underkand" if problems else "renderad"}
    source = r["source"]
    if source["offset"] is not None:  # VOD-tid
        fields.update(start_s=round(source["offset"] + source["in"], 3),
                      end_s=round(source["offset"] + source["out"], 3))
    log.update(clip["id"], **fields)
    with _recipe_lock:
        recipe.save({**r, "rendered_version": r["version"]}, settings)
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
    path = (settings.root / r["source"]["file"]).resolve()
    if not path.is_file():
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
            _frame(r, clip, profile, settings, t, out, (w, h) if w and h else None)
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
        peaks = _peaks(_source_file(r, settings), a, b, buckets)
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
    said = " ".join(w["text"] for w in recipe.output_words(r))
    system = WRITE_SYSTEM.format(language=profile.language, rules=HEADLINE_RULES, avoid="-")
    answer = _ask(settings, purpose="editor_headlines", model=MODEL, schema=HEADLINES_SCHEMA, max_tokens=300,
                  system=system + "\nWrite three different headlines.", content=f"Clip text:\n{said}")
    texts = [" ".join(str(h).split()) for h in answer.get("headlines") or []]
    return {"suggestions": [h for h in dict.fromkeys(texts) if h and not headline_problems(h, said, ())][:3]}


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
    with _recipe_lock:
        for clip_id in dict.fromkeys(body.clip_ids):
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
                recipe.save(edit_templates.apply(template, r), settings)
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
