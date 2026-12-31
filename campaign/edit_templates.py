"""Editorns mallar: en sparad del av receptet (undertexten eller layouten) som går att lägga på flera klipp.
Sparas i klippdata/editor_mallar.json. Fel ger ValueError med text."""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

from . import delad
from . import recipe as recipes
from .config import Settings
from .finish import seam_height

CAPTION_KEYS = ("preset", "words_per_page", "max_lines", "animation", "position", "style")
LAYOUT_KEYS = ("mode", "webcam", "game", "split", "background")
NAME_MAX, TEMPLATES_MAX = 60, 200
TALLEST = "W " * 60  # fyller tre rader i rubrikrutan
_lock = threading.Lock()  # läs och skriv utan att två anrop blandas


def _path(settings: Settings) -> Path:
    return settings.data_dir / "editor_mallar.json"


def load(settings: Settings) -> list[dict]:
    try:
        data = json.loads(_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _write(templates: list[dict], settings: Settings) -> None:
    path = _path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(json.dumps(templates, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _template_layout(layout: dict, own: dict) -> dict:
    """Mallens layout på klippet med layouten own, som templateLayout i webben. I split hör rutan (ansiktet) och
    bakgrunden till klippet: har det inga egna är de null, och delad.settle fyller i dem."""
    if layout.get("mode") != "split":
        return layout
    game = own.get("game") if own.get("mode") == "split" else None  # en ruta från ett annat läge har en annan form
    return {**layout, "game": game, "background": own.get("background")}


def _check_part(part: dict) -> dict:
    """Bara undertextens och layoutens kända nycklar. Värdena kontrolleras när mallen läggs på ett recept."""
    if not isinstance(part, dict) or not part or set(part) - {"captions", "layout"}:
        raise ValueError("A template can only have captions and layout.")
    for key, allowed in (("captions", CAPTION_KEYS), ("layout", LAYOUT_KEYS)):
        if key in part and (not isinstance(part[key], dict) or set(part[key]) - set(allowed)):
            raise ValueError(f"The template's {key} can only have {', '.join(allowed)}.")
    return {key: _template_layout(copy.deepcopy(value), {}) for key, value in part.items()}


def add(name: str, part: dict, settings: Settings) -> dict:
    name = name.strip()
    if not name or len(name) > NAME_MAX:
        raise ValueError(f"The name must be 1–{NAME_MAX} characters.")
    with _lock:
        templates = load(settings)
        if len(templates) >= TEMPLATES_MAX:
            raise ValueError(f"There can be at most {TEMPLATES_MAX} templates.")
        template = {
            "id": max((t["id"] for t in templates), default=0) + 1,
            "name": name,
            "part": _check_part(part),
        }
        _write([*templates, template], settings)
    return template


def delete(template_id: int, settings: Settings) -> bool:
    with _lock:
        templates = load(settings)
        kept = [t for t in templates if t["id"] != template_id]
        _write(kept, settings)
    return len(kept) != len(templates)


def get(template_id: int, settings: Settings) -> dict | None:
    return next((t for t in load(settings) if t["id"] == template_id), None)


def _home(captions: dict, layout: dict) -> bool:
    """Undertexten står orörd i ett av lägets förval."""
    spots = (recipes.caption_track(layout["mode"], [], layout["split"], style) for style in ("box", "outline"))
    keys = ("preset", "animation", "words_per_page", "max_lines", "style", "position")
    return not captions.get("keyframes") and any(all(captions.get(k) == spot[k] for k in keys) for spot in spots)


def _move_captions(recipe: dict, old: dict, part: dict) -> None:
    """Undertexten efter ett byte in i eller ut ur split, som moveCaptions i webben: ett orört förval blir det nya
    lägets. Robins egen stil behålls, och i split flyttas den bort från rubrikrutan. Mallens egen plats gäller."""
    captions, layout = recipes._captions(recipe), recipe["layout"]
    own = part.get("captions", {})
    if captions is None or "position" in own:
        return
    if not own and _home(captions, old):
        new = recipes.caption_track(layout["mode"], captions["words"], layout["split"])
        captions.update({k: v for k, v in new.items() if k not in ("id", "enabled")})
    elif layout["mode"] == "split":
        # En tom rubrik visar klippets titel, som inte finns här: räkna med den högsta rutan. Utan spår: ingen ruta.
        title = recipes.headline(recipe, {})
        delad.captions_off_seam(captions, seam_height(TALLEST if title == "" else title or ""))


def with_layout(template: dict, recipe: dict) -> dict:
    """Receptet med mallens layout. En mall utan layout ändrar inget."""
    if "layout" not in template["part"]:
        return recipe
    part = copy.deepcopy(template["part"]["layout"])
    return {**recipe, "layout": {**recipe["layout"], **_template_layout(part, recipe["layout"])}}


def apply(template: dict, recipe: dict, settings: Settings) -> dict:
    """Receptet med mallens del, kontrollerat (recipe.validate) och med nästa version. Sparar inte."""
    out = copy.deepcopy(recipe)
    part = template["part"]
    if "captions" in part:
        captions = next((t for t in out["tracks"] if t.get("type") == "captions"), None)
        if captions is None:
            raise ValueError("The clip has no subtitle track.")
        captions.update(copy.deepcopy(part["captions"]))
    out = recipes.validate(with_layout(template, out))
    if delad.settle(out, recipe, settings):
        delad.move_zoom(out, recipe["layout"])
        _move_captions(out, recipe["layout"], part)
    out["version"] = recipe["version"] + 1
    return out
