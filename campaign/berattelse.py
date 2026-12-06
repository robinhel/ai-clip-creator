"""Nya fas 2: ett svagt öppningsbetyg sänker poängen när klippet inte kan börja med hooken (cold open)."""

from __future__ import annotations

from clipsmith.selection.selector import PickResult

from .timemap import hook_span

WEAK_OPENING = 12  # öppningsbetyg under detta är en svag start
PENALTY = 10


def weak_start(picks: list[PickResult], cold_open: bool) -> None:
    """Efter urvalet och kalibreringen: poängen sänks med 10 (golv 0) och skälet får " Weak start." när
    öppningen är svag och cold open inte går. Gamla svar utan öppningsbetyg ändras inte."""
    for result in picks:
        pick = result.pick
        if pick.opening is None or pick.opening >= WEAK_OPENING:
            continue
        if cold_open and hook_span(pick) is not None:
            continue
        pick.score = max(0, pick.score - PENALTY)
        pick.reason = f"{pick.reason.rstrip()} Weak start.".lstrip()
