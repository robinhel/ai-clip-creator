"""Är ett mönster på riktigt eller slump? Rangkorrelation, slumptest och justering när flera mönster provas.

Metoden kommer från reels-analyzer (src/lib/calibration.ts, MIT, se THIRD_PARTY_NOTICES.md), omskriven i Python:
blanda siffrorna många gånger och räkna hur ofta slumpen ger ett minst lika starkt mönster. Andelen är p.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence

ALPHA = 0.10  # så stor risk för slump godtas högst
MATURE_DAYS = 7  # yngre inlägg samlar fortfarande visningar
ROUNDS = 2000


def ranks(values: Sequence[float]) -> list[float]:
    """Rang 1..n, med medelrang för lika värden."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _unit(values: Sequence[float]) -> list[float] | None:
    """Värdena runt noll med längden 1, så att _dot ger korrelationen. None när alla är lika."""
    mean = sum(values) / len(values)
    centred = [v - mean for v in values]
    size = _dot(centred, centred) ** 0.5
    return [v / size for v in centred] if size > 1e-9 else None


def _unit_ranks(xs: Sequence[float], ys: Sequence[float]) -> tuple[list[float], list[float]] | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    x, y = _unit(ranks(xs)), _unit(ranks(ys))
    return (x, y) if x and y else None


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Spearmans rangkorrelation, -1 till 1. None med färre än två par eller när alla värden är lika."""
    pair = _unit_ranks(xs, ys)
    return _dot(*pair) if pair else None


def p_value(
    observed: float, draw: Callable[[random.Random], float], rounds: int = ROUNDS, seed: int = 42
) -> float:
    """Andelen dragningar som är minst lika långt från noll som observed. Fast frö: samma data ger samma svar."""
    rng = random.Random(seed)
    limit = abs(observed) - 1e-12
    return (sum(abs(draw(rng)) >= limit for _ in range(rounds)) + 1) / (rounds + 1)


def spearman_p(
    xs: Sequence[float],
    ys: Sequence[float],
    control: Sequence[float] | None = None,
    rounds: int = ROUNDS,
) -> tuple[float, float] | None:
    """(rho, p) för sambandet mellan xs och ys. Med control räknas dess del av sambandet bort (partiell Spearman).
    None när spearman är None."""
    pair = _unit_ranks(xs, ys)
    if pair is None:
        return None
    x, y = pair
    z = _unit(ranks(control)) if control is not None else None
    if z:
        shared = _dot(x, z)
        rest = _unit([a - shared * c for a, c in zip(x, z, strict=True)])
        if rest is None:  # xs följer control helt: det går inte att skilja dem åt
            return 0.0, 1.0
        x = rest

    def rho() -> float:
        if not z:
            return _dot(x, y)
        left = 1 - _dot(y, z) ** 2
        return _dot(x, y) / left**0.5 if left > 1e-9 else 0.0

    def draw(rng: random.Random) -> float:
        rng.shuffle(y)
        return rho()

    observed = rho()
    return observed, p_value(observed, draw, rounds)


def adjust(ps: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg: p justerat för att flera mönster provas samtidigt. Samma ordning som in."""
    out = [0.0] * len(ps)
    lowest = 1.0
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    for place in range(len(ps), 0, -1):
        i = order[place - 1]
        lowest = min(lowest, ps[i] * len(ps) / place)
        out[i] = lowest
    return out


def percent(p: float) -> str:
    """p som text. Under 1 % skrivs aldrig 0 %: slump går inte att utesluta helt."""
    return "under 1%" if p < 0.01 else f"{p:.0%}"
