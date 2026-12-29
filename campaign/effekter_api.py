"""Vägen för editorns flik Effects: lägg in eller ta bort effekterna i receptet, utan att spara."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from clipsmith.api.deps import verify_api_key

from . import effekter, recipe
from .api import get_settings
from .config import Settings
from .editor_api import _editing
from .profile import Profile

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/campaign", tags=["campaign"])

NO_MOMENT = "No strong moment was found in the clip, so nothing was added."
FULL = "The clip has too many tracks, so nothing was added. Remove some sound effects first."
REMOVED = " The old effects were removed."
NO_FILES = (
    "The sound files for the effects could not be saved or read. "
    "Check that the disk is not full and that the app can write to the folder musik."
)
NO_MUSIC = "The campaign does not allow music or sound effects, so only the zoom was added."
OWN_KEYS = "The layout has your own keyframes, so the zoom was skipped."
NOTHING = (
    "The campaign does not allow music or sound effects, and the layout has your own keyframes, "
    "so nothing was added."
)
# Nivån full lägger in det som går, så texterna säger bara vad som fattas.
NOWHERE = "There was no room for any effect in the clip, so nothing was added."
NO_SOUND = "The campaign does not allow music or sound effects, so no sounds were added."
FULL_OF_SOUNDS = (
    "The clip has too many tracks, so no sounds were added. Remove some sound effects first."
)
AROUND_KEYS = "Your own keyframes are kept, and the effects were placed around them."
ONLY_OWN_KEYS = "Your own keyframes are kept, so no other zoom was added."


class EffectsBody(BaseModel):
    recipe: dict
    level: Literal["full", "moments"] = "full"
    remove: bool = False


def _full_note(r: dict, new: dict, profile: Profile) -> str | None:
    """Vad som fattas i nivån full. r är receptet innan effekterna lades in, new efter."""
    if new == r:
        return NOWHERE
    sounds = any(t["type"] == "sfx" and t.get("group") == effekter.GROUP for t in new["tracks"])
    notes = []
    if not sounds:
        notes.append(NO_SOUND if profile.music == "forbidden" else FULL_OF_SOUNDS)
    if own := r["layout"].get("keyframes"):
        moved = len(new["layout"]["keyframes"]) > len(own)
        notes.append(AROUND_KEYS if moved else ONLY_OWN_KEYS)
    return " ".join(notes) or None


def _moments_note(r: dict, found: list[dict], profile: Profile, settings: Settings) -> str | None:
    """Varför något inte lades till i nivån moments. r är receptet innan effekterna lades in."""
    if not found:
        return FULL if effekter.plan(r, settings) else NO_MOMENT
    silent, own = profile.music == "forbidden", bool(r["layout"].get("keyframes"))
    if silent and own:
        return NOTHING
    return NO_MUSIC if silent else OWN_KEYS if own else None


def _add(
    r: dict, clip_id: int, level: str, profile: Profile, settings: Settings
) -> tuple[dict, list[dict], str | None]:
    """effekter.add med texten till Robin. Fel ger 400."""
    try:
        new, found = effekter.add(r, settings, sounds=profile.music != "forbidden", level=level)
        full = level == "full"
        note = _full_note(r, new, profile) if full else _moments_note(r, found, profile, settings)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(400, f"The effects could not be added: {error}") from error
    except OSError as error:
        logger.warning("The effects could not be added to clip %s: %s", clip_id, error)
        raise HTTPException(400, NO_FILES) from error
    return new, found, note


@router.post(
    "/clips/{clip_id}/edit/effects",
    summary="Add or remove the effects in the recipe, without saving it",
    dependencies=[Depends(verify_api_key)],
)
def edit_effects(
    clip_id: int, body: EffectsBody, settings: Settings = Depends(get_settings)
) -> dict:
    clip, saved, profile = _editing(clip_id, settings)
    try:
        r = recipe.update(saved, body.recipe, clip, profile, settings)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except TypeError as error:  # till exempel tracks: 5, före recipe.validate
        raise HTTPException(400, "The recipe is broken. Load the clip again.") from error
    r["version"] = body.recipe.get("version", saved["version"])  # inget är sparat
    sent, r = r, effekter.remove(r)
    if body.remove:
        return {"recipe": r, "moments": [], "note": None}
    new, found, note = _add(r, clip_id, body.level, profile, settings)
    if note and new == r != sent:
        note += REMOVED
    return {"recipe": new, "moments": found, "note": note}
