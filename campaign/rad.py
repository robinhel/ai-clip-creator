"""Editorns gula råd (nya fas 2, beslut 18): tips på engelska som aldrig stoppar Klar."""

from __future__ import annotations

import math

from . import grund, recipe
from .config import Settings
from .profile import Profile
from .rubrik import MAX_CHARS, MAX_WORDS, headline_problems
from .timemap import HEAD_S, LOUD_DB, silences

ARC_WEAK = 12  # subscores["arc"] högst så här: bågen är svag
QUIET_START = "The first 2 seconds are quiet and the start could not be cut. Start closer to the first word or sound."
LONG_HEADLINE = f"The headline is too long to read in one second. Use at most {MAX_WORDS} words and {MAX_CHARS} characters."
WEAK_ARC = "The arc is weak. Start so the before state shows, and end right after the change."


def _quiet_start(r: dict, settings: Settings) -> bool:
    """Det färdiga klippets första HEAD_S s har inget ord och inget högt ljud. Ljudet mäts bara utan tidigt ord."""
    first = min((w["start"] for w in recipe.output_words(r)), default=math.inf)
    src = recipe.source_path(r, settings)
    if first <= HEAD_S or src is None:
        return False
    pieces = recipe.kept_pieces(r)
    # shortcut: mäter bara efter första biten; en cut inom 2 s räknas inte, räcker eftersom cuts sällan är där
    at = r["source"]["in"] + (pieces[0][0] if pieces else 0.0)
    try:
        quiet = silences(src, LOUD_DB, HEAD_S, start=at, limit=HEAD_S + 0.1)
    except RuntimeError:  # källan har inget ljud eller går inte att läsa: inget råd
        return False
    return any(start <= 0.05 for start, _ in quiet)


def advice(clip: dict, r: dict | None, profile: Profile, settings: Settings) -> list[str]:
    """Råden för klippet. r är receptet i Editing, annars None (då hoppas den tysta början över)."""
    out = [QUIET_START] if r is not None and _quiet_start(r, settings) else []
    text = recipe.headline(r, clip) if r is not None else clip.get("headline")
    if text and any(p.startswith("too long") for p in headline_problems(text, "")):
        out.append(LONG_HEADLINE)
    arc = (clip.get("subscores") or {}).get("arc")
    if isinstance(arc, int | float) and arc <= ARC_WEAK:
        out.append(WEAK_ARC)
    if profile.genre:
        out += [
            f"{grund.LABELS[profile.genre]}: {rule['text']}"
            for rule in grund.rules(profile.genre, settings.data_dir)
        ]
    return out
