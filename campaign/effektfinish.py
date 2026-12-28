"""Riser, smäll och zoom på nya klipp, när kampanjen har effects: auto.

finish() ligger runt finish_clip i körningen (workflow.finish_vod) och i den gamla redigeringen (editor.edit_clip).
Ögonblicken väljs ur ett litet recept i råklippets tid med samma regler som editorn (recipe.default_recipe), så att
klippet öppnas där med samma effekter på samma plats. Poängklipp, versioner och format går inte hit: det är ett val.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from .audio import mix_tracks
from .config import Settings
from .media import probe
from .profile import Profile


def _recipe(
    src: Path, words: dict, in_s: float, plan: dict | None, profile: Profile, settings: Settings
) -> dict:
    """Det effekter läser av ett recept, med råklippet src som källa. words är ordfilen, med originalets tider."""
    from . import recipe  # här: recipe importerar editor, som importerar den här modulen

    info, shape = probe(src), words["reframe"]
    cuts, cold_open = recipe.plan_cuts(plan, info["duration"], [])
    split = shape.get("split_ratio") or recipe._reframe(profile, settings).split_ratio
    return {
        "clip_id": 0,
        "source": {
            "kind": "raw",
            "file": os.path.relpath(src, settings.root),
            "in": 0.0,
            "out": info["duration"],
            "fps": info["fps"],
        },
        "layout": {
            "mode": shape["mode"] if shape["mode"] in recipe.LAYOUTS else "center",
            "split": float(split),
        },
        "cuts": recipe.normalize_cuts(cuts, info["duration"]),
        "cold_open": cold_open,
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "words": recipe.raw_words(words, in_s, info["duration"], profile),
            }
        ],
    }


def finish(
    render: Callable[..., dict],
    src: Path,
    out: Path,
    profile: Profile,
    settings: Settings,
    words: dict | None,
    in_s: float,
    **kw,
) -> dict:
    """render (finish_clip) med kampanjens effekter. src är råklippet, words ordfilen och in_s var src börjar i
    originalet. kw går vidare till render som det är. Med effects off, egen fart, eget ljud, utan ord eller utan
    ögonblick: bara render. Går effekterna fel görs klippet utan dem, med en rad i manifestets notes."""

    def plain(video: Path) -> dict:
        return render(video, out, profile, settings.root, settings.encoder, **kw)

    own_sound = kw.get("speed", 1.0) != 1.0 or kw.get("audio")
    if any((profile.effects != "auto", own_sound, not words)):
        return plain(src)
    from . import effekter, recipe_render  # här: se _recipe

    try:
        r = _recipe(src, words, in_s, kw.get("plan"), profile, settings)
        r, found = effekter.add(r, settings, sounds=profile.music != "forbidden")
        if found:
            # egen mapp: _effects skriver filer bredvid kopian. Punkt först, som editor._tmp.
            with tempfile.TemporaryDirectory(prefix=".effekter-", dir=src.parent) as tmp:
                copy = Path(tmp) / "base.mp4"
                shutil.copyfile(src, copy)
                recipe_render._effects(r, settings, copy, 0.0)
                manifest = {**plain(copy), "source": str(src)}
            tracks = recipe_render._sound(r)
            if tracks:  # talet behövs bara för att sänka musik, och här finns ingen
                manifest |= mix_tracks(out, tracks, [], settings.root, profile.lufs)
            return manifest
    except (ValueError, RuntimeError, OSError) as error:
        note = f"The clip was made without riser, hit and zoom: {str(error)[:300]}"
        return {**plain(src), "notes": [note]}
    return plain(src)
