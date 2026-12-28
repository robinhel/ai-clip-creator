"""Vägen för editorns flik Effects: lägg in eller ta bort riser, smäll och zoom i receptet, utan att spara."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from clipsmith.api.deps import verify_api_key

from . import effekter, recipe
from .api import get_settings
from .config import Settings
from .editor_api import _editing
from .profile import Profile

router = APIRouter(prefix="/campaign", tags=["campaign"])

NO_MOMENT = "No strong moment was found in the clip, so nothing was added."
FULL = "The clip has too many tracks, so nothing was added. Remove some sound effects first."
NO_MUSIC = "The campaign does not allow music or sound effects, so only the zoom was added."
OWN_KEYS = "The layout has your own keyframes, so the zoom was skipped."
NOTHING = (
    "The campaign does not allow music or sound effects, and the layout has your own keyframes, "
    "so nothing was added."
)


class EffectsBody(BaseModel):
    recipe: dict
    remove: bool = False


def _note(r: dict, found: list[dict], profile: Profile, settings: Settings) -> str | None:
    """Varför något inte lades till. r är receptet innan effekterna lades in."""
    if not found:
        return FULL if effekter.plan(r, settings) else NO_MOMENT
    silent, own = profile.music == "forbidden", bool(r["layout"].get("keyframes"))
    if silent and own:
        return NOTHING
    return NO_MUSIC if silent else OWN_KEYS if own else None


@router.post(
    "/clips/{clip_id}/edit/effects",
    summary="Add or remove riser, hit and zoom in the recipe, without saving it",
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
    r = effekter.remove(r)
    if body.remove:
        return {"recipe": r, "moments": [], "note": None}
    try:
        new, found = effekter.add(r, settings, sounds=profile.music != "forbidden")
        note = _note(r, found, profile, settings)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(400, f"The effects could not be added: {error}") from error
    return {"recipe": new, "moments": found, "note": note}
