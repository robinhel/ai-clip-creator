"""Effektljudens volym mot talet: ett ljud blir svagare just där någon talar tyst, så att orden hörs.

Källans ljud läses en gång per klipp, med samma loudnorm som den färdiga filen får: den lyfter tysta partier, så utan
den blir talet fel med upp till 6 dB.
"""

from __future__ import annotations

import functools
import math
import subprocess

import numpy as np

from . import effekter, effektljud, recipe, recipe_ass
from .config import Settings
from .media import need

# ---------- talen att finjustera ----------

UNDER_DB = 9.0  # så långt under talet ska ljudet ligga där det är starkast
MOST_DB = 6.0  # sänk aldrig mer: smällen ska kännas
SPEAKS = 0.5  # så stor del av ljudets starkaste del ska någon tala
LOUDEST_S = 0.4  # ljudets starkaste del
ALIKE_DB = 1.5  # delar av ljudet som är nästan lika starka räknas alla
STEP_S = 0.05
NORM = "loudnorm=I=-14:TP=-1.5:LRA=11"  # som finish._graph, med profilernas vanliga ljudstyrka
BAND = (300, 4000)  # Hz, där orden hörs
RATE = 8000


def _band(x: np.ndarray, rate: int) -> np.ndarray:
    """Styrkan per sampel i BAND."""
    spectrum, freq = np.fft.rfft(x), np.fft.rfftfreq(len(x), 1 / rate)
    spectrum[(freq < BAND[0]) | (freq > BAND[1])] = 0
    return np.fft.irfft(spectrum, len(x)) ** 2


def _db(power: float) -> float:
    return 10 * math.log10(max(power, 1e-14))


@functools.lru_cache(maxsize=None)
def _loudest(name: str) -> list[tuple[float, float]]:
    """Ljudets starkaste delar på LOUDEST_S, den starkaste först: var de börjar, och nivån i dB med volymen 1. En riser
    är starkast allra sist, så en del som slutar strax efter den räknas också."""
    rate, n = effektljud.RATE, round(LOUDEST_S * effektljud.RATE)
    x = effektljud._sound(name)
    x = np.pad(x / np.abs(x).max() * effektljud.TOP, ((0, n), (0, 0)))
    power = np.mean([_band(side, rate) for side in x.T], axis=0)
    total = np.concatenate([[0.0], np.cumsum(power)])
    parts = [
        (i / rate, _db((total[i + n] - total[i]) / n))
        for i in range(0, len(power) - n, round(STEP_S * rate))
    ]
    parts.sort(key=lambda part: -part[1])
    return [part for part in parts if part[1] >= parts[0][1] - ALIKE_DB]


@functools.lru_cache(maxsize=16)
def _read(path: str, start: float, end: float, mtime: float) -> tuple[float, ...]:
    """Källans styrka per STEP_S. Tomt när filen inte går att läsa eller saknar ljud. mtime: en ny fil läses om."""
    cut = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}"]
    form = ["-vn", "-af", NORM, "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    result = subprocess.run(
        [need("ffmpeg"), "-v", "error", *cut, "-i", path, *form], capture_output=True, check=False
    )
    samples = np.frombuffer(result.stdout[: len(result.stdout) // 2 * 2], "<i2") / 32768
    step = round(STEP_S * RATE)
    if result.returncode or len(samples) < step:
        return ()
    power = _band(samples, RATE)[: len(samples) // step * step]
    return tuple(power.reshape(-1, step).mean(axis=1).tolist())


def _power(r: dict, settings: Settings) -> tuple[float, ...]:
    path, src = recipe.source_path(r, settings), r["source"]
    return _read(str(path), src["in"], src["out"], path.stat().st_mtime) if path else ()


def _mean(power: tuple[float, ...], times: list[float]) -> float:
    """Medelstyrkan i stegen vid times (från source.in)."""
    return sum(power[min(int(t / STEP_S), len(power) - 1)] for t in times) / len(times)


def volumes(r: dict, settings: Settings, sounds: list[tuple[str, float]]) -> list[float]:
    """Volymen per ljud (filen och starten från source.in). Den vanliga när källan inte går att läsa."""
    usual, words = [effektljud.VOLUMES[name] for name, _ in sounds], effekter._spoken(r)
    power = _power(r, settings) if sounds and words else ()
    if not power:
        return usual
    return [
        round(volume * 10 ** (-_down(r, power, words, sound, volume) / 20), 3)
        for sound, volume in zip(sounds, usual)
    ]


def _down(
    r: dict, power: tuple[float, ...], words: list[dict], sound: tuple[str, float], volume: float
) -> float:
    """Så många dB som ljudet ska sänkas, efter den del där talet är svagast. 0 när ingen talar i den starkaste."""
    pieces, cold = recipe.kept_pieces(r), bool(r.get("cold_open"))
    at, downs = recipe_ass.out_time(sound[1], pieces, cold), [0.0]
    for first, level in _loudest(sound[0]):
        begin, end = at + first, at + first + LOUDEST_S
        said = sum(max(0.0, min(w["end"], end) - max(w["at"], begin)) for w in words)
        if said < SPEAKS * LOUDEST_S - 1e-6:
            break
        steps = [begin + STEP_S * (i + 0.5) for i in range(round(LOUDEST_S / STEP_S))]
        speech = _db(_mean(power, [effekter._source_time(r, t) for t in steps]))
        downs.append(UNDER_DB - (speech - level - 20 * math.log10(volume)))
    return min(MOST_DB, max(downs))
