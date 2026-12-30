"""Enkel redigerare: trimma ett klipp och byt rubrik.

Klippet trimmas ur clipsmiths råklipp out/<vod>/clip_NN.mp4 (före overlay och text). Första gången
sparas råklippet som out/<vod>/original/clip_NN.mp4, med trimningen i original/clip_NN.json, så att
varje ny trimning utgår från originalet. clipsmith tömmer inte out/<vod>/ vid en ny körning, så json-filen
har också råklippets storlek och ändringstid: stämmer de inte är råklippet nytt och originalet gäller inte. Sedan görs klippet kampanjklart igen med finish_clip och
regelkontrollen körs med den sparade bildgranskningen.

Fel ger ValueError med svensk text.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import NamedTuple

from clipsmith.config.loaders import load_config
from clipsmith.rendering.clipper import _build_ffmpeg_cmd, split_reframe
from clipsmith.settings import CaptionConfig, ReframeConfig

from . import bakgrunder, drafts
from .caption import build_caption, headline_text
from .cliplog import ClipLog
from .config import Settings
from .effektfinish import finish as finish_with_effects
from .finish import finish_clip, hook_clean, mellanfil_args
from .media import need, probe, run
from .profile import Profile
from .rubrik import SWEAR
from .rules import check_clip
from .subtitles import WORD_CHARS, load_words, save_words, words_path
from .timemap import prepare

lock = threading.Lock()  # en redigering åt gången
editing: int | None = None  # klippet som redigeras just nu; andra klipp går att ändra under tiden
LOCKED = ("postad", "inskickad", "analytics_inskickad", "betald")
ROUNDING_S = 0.05  # webben avrundar till tiondelar
WORDS_MAX = 1000
CONTROL = re.compile(r"[\x00-\x1f\x7f]")  # radbrytning, tabb m.m. skulle bryta raden i undertextfilen
BURNED = ("The subtitles are burned into this clip, so words cannot be corrected. It works for clips cut "
          "from now on.")
NO_SUBTITLES = "The campaign has no subtitles."
STALE = "The word list no longer belongs to the clip, so words cannot be corrected."


class EditConflict(Exception):
    """Klippet ändrades under redigeringen, till exempel postades. Ger 409."""


def raw_path(clip: dict, settings: Settings) -> Path | None:
    """Råklippet. Det färdiga klippet ligger i klara/, råklippet med samma namn en mapp upp."""
    done = Path(clip["file"] or "").resolve()
    raw = done.parent.parent / done.name if done.parent.name == "klara" else done
    if not raw.is_relative_to(settings.out_dir.resolve()) or raw.suffix != ".mp4":
        return None
    return raw


def _original(raw: Path) -> tuple[Path, Path]:
    folder = raw.parent / "original"
    return folder / raw.name, folder / f"{raw.stem}.json"


def edit_meta(raw: Path) -> dict | None:
    """Trimningen i original/clip_NN.json, om den hör till råklippet som ligger där nu."""
    original, meta_path = _original(raw)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        stat = raw.stat()
    except (OSError, ValueError):
        return None
    same = (isinstance(meta, dict) and meta.get("raw_size") == stat.st_size
            and meta.get("raw_mtime_ns") == stat.st_mtime_ns)
    return meta if same and original.is_file() else None


def source_path(raw: Path) -> Path:
    """Originalet om klippet har trimmats, annars råklippet."""
    return _original(raw)[0] if edit_meta(raw) else raw


class Cut(NamedTuple):
    """Råklippet och det som recipe.default_recipe bygger receptet av."""

    raw: Path
    original: Path  # raw, eller originalet när klippet är trimmat
    words: dict | None  # ordfilen, med originalets tider
    in_s: float  # var råklippet börjar i originalet
    start_s: float | None  # var originalet börjar i VOD:en


def saved_cut(raw: Path, start_s: float | None) -> Cut:
    """Det som ligger på disken. start_s är klippets start i klipploggen, för ett klipp som inte är trimmat."""
    original, meta = source_path(raw), edit_meta(raw) or {}
    return Cut(raw, original, load_words(raw, original), float(meta.get("in_s", 0.0)), meta.get("start_s", start_s))


def limits(profile: Profile) -> tuple[float, float]:
    """Profilens längd, samma gränser som regelkontrollen (check_clip) använder."""
    return profile.min_seconds, profile.max_seconds


# Editorn och Ny version renderar om med finish_clip, som inte kan de virala formaten: klippet skulle tappa sitt.
FORMAT_CLIP = "A clip made in a viral format cannot be edited yet."


def in_format(clip: dict) -> bool:
    """Klippet är gjort i ett viralt format (kolumnen viral_format i klipploggen)."""
    return bool(str(clip.get("viral_format") or "").strip())


IN_EDITING = "The clip is in Editing. Open it there."
MADE_IN_EDITOR = "The clip was made in the editor. Open it in Editing."


def why_not(clip: dict, raw: Path | None, settings: Settings | None = None) -> str | None:
    """Varför klippet inte kan ändras i den gamla dialogen. Med settings: ett klipp som Klar i editorn har
    renderat (rendered_version i receptet) kan bara ändras i Editing, annars skulle receptet tappas (B10)."""
    if clip["status"] == "redigeras":
        return IN_EDITING
    if settings is not None:
        from .recipe import load  # recipe importerar editor

        made = load(clip["id"], settings)
        if made and made.get("rendered_version") is not None:
            return MADE_IN_EDITOR
    if clip.get("version_of"):  # versionen delar råklipp med originalet
        return "A version cannot be edited. Make a new version of the original instead."
    if in_format(clip):
        return FORMAT_CLIP
    if clip["status"] in LOCKED:
        return "The clip is posted. It cannot be changed."
    if clip["status"] == "nekad":
        return "The clip is rejected. Undo the no first if you want to change it."
    if raw is None or not raw.is_file():
        return "The raw clip is missing, so the clip cannot be trimmed."
    return None


def _state(clip: dict, raw: Path) -> dict:
    """Originalets längd och början i VOD:en, och nuvarande trimning. Skriver inget."""
    duration = round(probe(source_path(raw))["duration"], 2)
    meta = edit_meta(raw) or {}
    start = meta.get("start_s", clip["start_s"])
    return {"duration_s": duration, "start_s": start, "in_s": meta.get("in_s", 0.0),
            "out_s": meta.get("out_s", duration)}


def _words(raw: Path | None, profile: Profile, settings: Settings) -> tuple[dict | None, str | None]:
    """Ordfilen och, om den inte går att använda, varför."""
    data = load_words(raw, source_path(raw)) if raw is not None and raw.is_file() else None
    if data is not None:
        return data, None
    if raw is not None and words_path(raw).exists():  # till exempel ett nytt råklipp från en ny körning
        return None, STALE
    try:
        enabled = load_config(settings.root / (profile.clipsmith_config or "")).caption.enabled
    except Exception:  # ingen eller trasig config: kampanjen skär inga undertexter
        enabled = False
    return None, BURNED if enabled else NO_SUBTITLES


def _check_words(words: list[dict], duration: float) -> list[dict]:
    """Robins ord, kontrollerade. Ett ord som saknas är borttaget; nya ord kan inte läggas till."""
    if len(words) > WORDS_MAX:
        raise ValueError(f"The subtitles can have at most {WORDS_MAX} words.")
    checked, last = [], 0.0
    for w in words:
        text, start, end = str(w["word"]).strip(), float(w["start"]), float(w["end"])
        if not text or len(text) > WORD_CHARS:
            raise ValueError(f"A word can be 1–{WORD_CHARS} characters.")
        if CONTROL.search(text):
            raise ValueError(f"The word {text!r} cannot have line breaks, tabs or other control characters.")
        if not 0 <= start < end <= duration + 0.5:
            raise ValueError(f"The word {text!r} must be within the clip, and start before its end.")
        if start < last:
            raise ValueError(f"The word {text!r} starts before the word before it.")
        checked.append({"start": start, "end": end, "word": text})
        last = start
    return checked


def edit_info(clip: dict, profile: Profile, settings: Settings) -> dict:
    raw = raw_path(clip, settings)
    reason = why_not(clip, raw, settings)
    min_s, max_s = limits(profile)
    original = trim = None
    if raw is not None and raw.is_file():
        state = _state(clip, raw)
        start = state["start_s"]
        original = {"duration_s": state["duration_s"], "start_s": start,
                    "end_s": None if start is None else round(start + state["duration_s"], 2),
                    "url": f"/campaign/clips/{clip['id']}/original"}
        trim = {"in_s": state["in_s"], "out_s": state["out_s"]}
    data, why = _words(raw, profile, settings)
    look = drafts.EditLook.of(raw) if raw is not None else drafts.EditLook(None)  # webben räknar längden med den
    return {"clip_id": clip["id"], "title": clip["title"], "headline": clip.get("headline") or "",
            "original": original, "trim": trim, "min_s": min_s, "max_s": max_s, "speed": look.speed,
            "length_extra_s": look.extra_s,
            "editable": reason is None, "reason": reason,
            "subtitles": {"editable": data is not None, "reason": why, "words": data["words"] if data else [],
                          "style": data["caption"].get("style") if data else None}}


def _game(log: ClipLog, clip: dict) -> str | None:
    games = [r["game"] for r in log.runs()
             if r["vod_id"] == clip["vod_id"] and r["profile"] == clip["profile"] and r["game"]]
    return games[-1] if games else None


def _caption(clip: dict, title: str, profile: Profile, game: str | None) -> str:
    """Ny caption från mallen, om den gamla var mallens. En handskriven caption behålls."""
    for old_game in dict.fromkeys((game, None)):
        if clip["caption"] == build_caption(clip["title"] or "", profile, old_game):
            return build_caption(title, profile, old_game)
    return clip["caption"]


def _tmp(path: Path, tag: str) -> Path:
    return path.with_name(f".{path.stem}.{tag}.mp4")  # punkt först: finish_vod letar bara efter clip_*


def _trim(src: Path, out: Path, in_s: float, out_s: float, encoder: str) -> None:
    """Koda om (inte -c copy), så att klippet börjar på rätt bildruta. Nästan förlustfritt: det är en mellanfil."""
    run([need("ffmpeg"), "-y", "-v", "error", "-ss", f"{in_s:.3f}", "-i", str(src), "-t", f"{out_s - in_s:.3f}",
         "-map", "0:v:0", "-map", "0:a:0?", *mellanfil_args(encoder),
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _new_trim(state: dict, in_s: float | None, out_s: float | None) -> tuple[float, float]:
    """Webben avrundar till tiondelar: ett slut strax efter originalet kapas till dess längd, och värden
    nära nuvarande trimning räknas som oförändrade, så att ett rubrikbyte inte kodar om klippet."""
    duration = state["duration_s"]
    new_in = state["in_s"] if in_s is None or abs(in_s - state["in_s"]) < ROUNDING_S else in_s
    new_out = state["out_s"] if out_s is None else out_s
    if duration < new_out <= duration + ROUNDING_S:
        new_out = duration
    if abs(new_out - state["out_s"]) < ROUNDING_S:
        new_out = state["out_s"]
    return new_in, new_out


def _check_trim(state: dict, trim: tuple[float, float], profile: Profile, look: drafts.EditLook) -> None:
    """Den nya trimningen inom originalet och inom kampanjens längd. Klippet blir kortare med hastigheten. En
    egen video med val-fil blir drafts.EXTRA_S längre, som i utkastens kontroll."""
    new_in, new_out = trim
    if not 0 <= new_in < new_out <= state["duration_s"]:
        raise ValueError(f"Start and end must be within the clip: 0 to {state['duration_s']:g} s, "
                         "and the start before the end.")
    min_s, max_s = limits(profile)
    extra = drafts.EXTRA_S if look.choices else 0.0
    length = round((new_out - new_in) / look.speed + extra, 3)  # exakt kampanjens gränser
    if not min_s <= length <= max_s:
        raise ValueError(f"The clip will be {length:.1f} s. "
                         f"The campaign allows {min_s:g}–{max_s:g} s.")


def _texts(clip: dict, title: str | None, headline: str | None) -> tuple[str, str | None, str, str]:
    """Klippets nya titel och headline, och texten i bilden före och efter (caption.headline_text). None
    behåller klippets, och headline "" ger titeln i bilden. En ny titel eller headline med svordom (rubrik.SWEAR)
    ger ValueError, så att API:et svarar 400. Klippets egna kontrolleras inte, så att en trimning alltid går."""
    new_title = clip["title"] if title is None else title.strip()
    if not new_title:
        raise ValueError("The title cannot be empty.")
    new = clip["headline"] if headline is None else hook_clean(headline)
    for name, text in (("title", title), ("headline", headline)):
        if text is not None and SWEAR.search(text):
            raise ValueError(f"The {name} has a swear word. Write it without one.")
    return new_title, new, headline_text(clip), headline_text({"headline": new, "title": new_title})


def edit_clip(clip: dict, profile: Profile, settings: Settings, log: ClipLog, *,
              in_s: float | None = None, out_s: float | None = None, title: str | None = None,
              words: list[dict] | None = None, headline: str | None = None) -> None:
    """Trimma och/eller byt rubrik och texten i bilden (headline). Anroparen håller `lock`."""
    raw = raw_path(clip, settings)
    reason = why_not(clip, raw, settings)
    if reason:
        raise ValueError(reason)
    assert raw is not None
    state = _state(clip, raw)
    new_in, new_out = _new_trim(state, in_s, out_s)
    trimmed = (new_in, new_out) != (state["in_s"], state["out_s"])
    look = drafts.EditLook.of(raw)  # en egen video: valen från uppladdningen
    if trimmed:
        _check_trim(state, (new_in, new_out), profile, look)
    new_title, new_headline, old_text, new_text = _texts(clip, title, headline)
    look = look.titled(old_text, new_text)
    own = look.args(settings, profile, new_out - new_in)
    data, why = _words(raw, profile, settings)
    new_words = data["words"] if data else None
    if words is not None:
        if data is None:
            raise ValueError(why)
        new_words = _check_words(words, state["duration_s"])
    words_changed = data is not None and new_words != data["words"]

    done = raw.parent / "klara" / raw.name
    caption = _caption(clip, new_title, profile, _game(log, clip))
    rendered = None
    original, meta_path = _original(raw)
    tmp_raw, tmp_done = _tmp(raw, "trim"), _tmp(done, "edit")
    tmp_original = original.with_name(f".{original.name}.tmp")
    ass: Path | None = None
    try:
        new_hook = profile.hook_text and new_text != old_text  # rubriken står i bilden
        if trimmed or new_hook or words_changed or not done.exists():
            if trimmed:
                _trim(source_path(raw), tmp_raw, new_in, new_out, settings.encoder)
            src = tmp_raw if trimmed else raw
            plan = cut = None
            if data:  # orden har originalets tider: undertexten för in_s–out_s, samma plan som körningen
                ass = raw.with_name(f".{raw.stem}.edit.ass")  # punkt först, som _tmp
                said = {**data, "words": new_words}
                plan = prepare(src, said, new_in, new_out, profile, ass)
                cut = Cut(src, source_path(raw), said, new_in, state["start_s"])
            shape = (data or {}).get("reframe", {})
            rendered = finish_with_effects(finish_clip, src, tmp_done, profile, settings, clip, cut, title=look.hook,
                                           subtitles=ass, plan=plan, frame=shape.get("mode", ""),
                                           background=shape.get("background"), **own, **look.sound(settings))

        # Precis före bytet: klippet kan ha postats under tiden. Sedan tas ett gammalt ja bort, så att
        # inget godkännande gäller den nya filen om något går fel efteråt.
        now = log.get(clip["id"])
        reason = why_not(now, raw, settings)
        if reason:
            raise EditConflict(f"The clip changed during the edit. {reason}")
        log.update(clip["id"], status="renderad")

        if trimmed:
            if source_path(raw) == raw:  # första trimningen av det här råklippet: spara det som original
                original.parent.mkdir(exist_ok=True)
                shutil.copy2(raw, tmp_original)
                os.replace(tmp_original, original)
            os.replace(tmp_raw, raw)
            stat = raw.stat()
            _write_atomic(meta_path, json.dumps({
                "start_s": state["start_s"], "in_s": new_in, "out_s": new_out,
                "raw_size": stat.st_size, "raw_mtime_ns": stat.st_mtime_ns}).encode("utf-8"))
        if rendered:
            os.replace(tmp_done, done)
        look.remember(raw)
        if data and (trimmed or words_changed):
            # Efter metafilen: source_path(raw) är nu originalet, så ordfilen hör till det. Efter klippet: går
            # bytet fel gäller de gamla orden fortfarande det klipp som ligger där.
            save_words(raw, new_words or [], CaptionConfig(**data["caption"]), ReframeConfig(**data["reframe"]),
                       source_path(raw), hook=data.get("hook"), keep=data.get("keep"))
    finally:
        if ass:
            ass.unlink(missing_ok=True)
        tmp_raw.unlink(missing_ok=True)
        tmp_done.unlink(missing_ok=True)
        tmp_original.unlink(missing_ok=True)
    manifest = _manifest(rendered, clip, profile, settings)
    problems, warnings = check_clip(probe(done), manifest, profile, caption, clip["format"], clip["review"])
    warnings += (rendered or {}).get("notes", [])
    done.with_suffix(".txt").write_text(caption + "\n", encoding="utf-8")

    fields: dict = {"title": new_title, "headline": new_headline, "caption": caption, "problems": problems,
                    "warnings": warnings, "file": str(done), "status": "underkand" if problems else "renderad"}
    if trimmed and state["start_s"] is not None:
        fields.update(start_s=round(state["start_s"] + new_in, 3), end_s=round(state["start_s"] + new_out, 3))
    if rendered:  # för vinnare.hook_type; utan ny rendering gäller det gamla värdet
        fields["cold_open"] = int((rendered.get("cold_open_s") or 0) > 0)
    log.update(clip["id"], **fields)


def _manifest(rendered: dict | None, clip: dict, profile: Profile, settings: Settings) -> dict:
    """Det check_clip behöver. Utan ny rendering: kampanjens overlay och text, och ordfilens bakgrund. En egen video
    får vara utan ljud."""
    saved = _saved_background(raw_path(clip, settings))
    shown = rendered or {"overlay_applied": _has_overlay(profile, settings), "text_applied": bool(profile.text),
                         "background": saved,
                         "background_missing": saved if saved and not bakgrunder.path(settings.root, saved) else None}
    return {"background": shown.get("background"), "background_missing": shown.get("background_missing"), "overlay_applied": shown["overlay_applied"], "text_applied": shown["text_applied"],
            "own_video": clip["vod_id"] == drafts.UPLOAD, **drafts.heard(raw_path(clip, settings))}


def _saved_background(raw: Path | None) -> str | None:
    data = load_words(raw, source_path(raw)) if raw is not None and raw.is_file() else None
    return data["reframe"].get("background") if data else None


def reframe_clip(clip: dict, profile: Profile, settings: Settings, log: ClipLog) -> None:
    """Gör om klippet i kampanjens bildläge (clipsmith-configens reframe). Råklippet skärs om ur källvideon
    work/<vod>/<vod>.mp4 över samma del av den. Rubrik, ord och trimning är kvar, och sedan görs klippet
    kampanjklart som efter en redigering, med en ny regelkontroll. Anroparen håller `lock`."""
    raw = raw_path(clip, settings)
    reason = why_not(clip, raw, settings)
    if reason:
        raise ValueError(reason)
    assert raw is not None
    video = settings.work_dir / clip["vod_id"] / f"{clip['vod_id']}.mp4"
    if not video.is_file():
        raise ValueError(f"The source video is missing: {video}. It is needed to recut the clip.")
    state = _state(clip, raw)
    if state["start_s"] is None:
        raise ValueError("The clip lacks its time in the source video, so it cannot be recut.")
    config = load_config(settings.root / (profile.clipsmith_config or ""))
    reframe = config.reframe
    reframe = reframe.model_copy(update={"video_args": mellanfil_args(settings.encoder)})
    data, _ = _words(raw, profile, settings)
    start = state["start_s"]
    reframe = split_reframe(reframe, video, start, start + state["duration_s"])
    if reframe.mode == "split":  # klippets egen bakgrund, configens eller nästa i tur; tomt bibliotek ger ValueError
        name = (data or {}).get("reframe", {}).get("background") or reframe.background
        name = name or bakgrunder.next_file(settings.root)
        bakgrunder.resolve(settings.root, name)
        reframe = reframe.model_copy(update={"background": name})  # en saknad fil ger en varning i finish
        data = data or {"words": [], "caption": config.caption.model_dump()}  # bildläget läses ur ordfilen
    meta, source = edit_meta(raw), source_path(raw)
    done = raw.parent / "klara" / raw.name
    tmp_source, tmp_raw, old_done = _tmp(source, "reframe"), _tmp(raw, "trim"), _tmp(done, "old")
    try:
        run(_build_ffmpeg_cmd(video, start, start + state["duration_s"], None, reframe, tmp_source))
        os.replace(tmp_source, source)
        if meta:  # trimmat: råklippet skärs ur det nya originalet, och metafilen får råklippets nya identitet
            _trim(source, tmp_raw, meta["in_s"], meta["out_s"], settings.encoder)
            os.replace(tmp_raw, raw)
            stat = raw.stat()
            _write_atomic(_original(raw)[1], json.dumps({
                **meta, "raw_size": stat.st_size, "raw_mtime_ns": stat.st_mtime_ns}).encode("utf-8"))
        if data:  # samma ord, nu till det nya råklippet och dess bildläge
            save_words(raw, data["words"], CaptionConfig(**data["caption"]), reframe, source_path(raw),
                       hook=data.get("hook"), keep=data.get("keep"))
        if done.exists():  # edit_clip gör klippet kampanjklart när det färdiga klippet saknas
            os.replace(done, old_done)
        try:
            edit_clip(log.get(clip["id"]), profile, settings, log)
        except Exception:
            if old_done.exists():
                os.replace(old_done, done)
            raise
    finally:
        for path in (tmp_source, tmp_raw, old_done):
            path.unlink(missing_ok=True)


def _has_overlay(profile: Profile, settings: Settings) -> bool:
    overlay = profile.overlay_path(settings.root)
    return overlay is not None and overlay.exists()
