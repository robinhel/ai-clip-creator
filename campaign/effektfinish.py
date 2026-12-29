"""Effekterna på nya klipp, när kampanjen har effects: auto (hela klippet) eller moments.

finish() ligger runt finish_clip i körningen (workflow.finish_vod) och i den gamla redigeringen (editor.edit_clip).
Med effekter görs klippet ur receptet som editorn skulle öppna det med (recipe.default_recipe), av samma rendering.
Därför har klippet samma effekter på samma plats som när det öppnas i editorn, och ser likadant ut. Poängklipp,
versioner och format går inte hit: det är ett val.
"""

from __future__ import annotations

import dataclasses
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .config import Settings
from .profile import Profile

if TYPE_CHECKING:
    from .editor import Cut

logger = logging.getLogger(__name__)

CAMPAIGN_LOOK = {"title", "subtitles", "plan", "frame"}  # det som receptet också har


def _recipe(clip: dict, cut: Cut | None, src: Path, profile: Profile, settings: Settings) -> dict:
    """Editorns recept med effekterna men utan musik (beslut B7). Effekterna väljs ur editorns källa, men bilden tas
    ur råklippet: det är redan skuret, med webbkameran som valdes för klippet."""
    from . import effekter, recipe  # här: recipe importerar editor, som importerar den här modulen

    bare = dataclasses.replace(profile, effects="off", music="off")
    r = recipe.default_recipe(clip, bare, settings, cut)
    r, _ = effekter.add(
        r, settings, sounds=profile.music != "forbidden", level=profile.effects_level
    )
    source = r["source"]
    file, seconds = os.path.relpath(src, settings.root), source["out"] - source["in"]
    r["source"] = {**source, "kind": "raw", "file": file, "in": 0.0, "out": seconds}
    return r


def finish(
    render: Callable[..., dict],
    src: Path,
    out: Path,
    profile: Profile,
    settings: Settings,
    clip: dict,
    cut: Cut | None = None,
    **kw,
) -> dict:
    """render (finish_clip) med kampanjens effekter. src är råklippet, clip klippet som det blir i klipploggen och cut
    det som inte ligger på disken än (editor.Cut). kw går vidare till render som det är. Med effects off, egna val
    (fart, ljud, utseende), utan undertext ur ordfilen eller utan ögonblick: bara render. Går effekterna fel görs
    klippet utan dem, med en rad i manifestets notes."""

    def plain() -> dict:
        return render(src, out, profile, settings.root, settings.encoder, **kw)

    if any((not profile.effects_level, not kw.get("subtitles"), set(kw) - CAMPAIGN_LOOK)):
        return plain()
    from . import recipe_render  # här: se _recipe

    try:
        # texten i bilden är redan vald: samma i receptet
        shown = {**clip, "title": kw["title"], "headline": kw["title"]}
        r = _recipe(shown, cut, src, profile, settings)
        if "effects_level" in r:
            return {**recipe_render.render(r, shown, profile, settings, out), "source": str(src)}
    except Exception as error:  # ett fel i effekterna ska aldrig kosta klippet
        logger.warning("The effects failed for %s", src, exc_info=True)
        note = f"The clip was made without effects: {str(error)[:300]}"
        return {**plain(), "notes": [note]}
    return plain()
