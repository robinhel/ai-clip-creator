"""Ljuden till risern och smällen, gjorda med kod: inget laddas ner och ingen annan har rättigheter till dem.

Filerna ligger i musik/_effekter/ med en rad var i musik/index.json. Samma kod ger samma bytes varje gång.
"""

from __future__ import annotations

import os
import wave
import zlib
from pathlib import Path

import numpy as np

from . import audio, music_library

FOLDER = "_effekter"  # ingen kampanj: profile_edit.ID tillåter inget _ först
LICENSE = "Made by this app's own code. No third-party rights."
RATE = 48000
# Filen och dess längd i sekunder. Hela millisekunder, så att risern slutar exakt där smällen börjar.
RISERS = {"riser-short.wav": 0.8, "riser-medium.wav": 1.2, "riser-long.wav": 1.8}
HITS = {"small-deep.wav": 1.4, "small-punch.wav": 1.0, "small-wide.wav": 1.5}
# De små ljuden, för effekter genom hela klippet.
WHOOSHES = {"whoosh-fast.wav": 0.35, "whoosh-soft.wav": 0.6, "whoosh-deep.wav": 0.7}
SMALL = {
    "pop-high.wav": 0.08,
    "pop-low.wav": 0.12,
    "tick.wav": 0.06,
    "ding.wav": 0.7,
    "thud.wav": 0.3,
}
LENGTHS = {**RISERS, **HITS, **WHOOSHES, **SMALL}
# Var toppen ligger i sekunder: lägg den på klippningen. Risern är starkast i slutet, övriga börjar direkt.
PEAK = {
    **dict.fromkeys(LENGTHS, 0.0),
    **RISERS,
    "whoosh-fast.wav": 0.16,
    "whoosh-soft.wav": 0.3,
    "whoosh-deep.wav": 0.34,
}
# Minst 10 dB under talet i 300-4000 Hz, de små 14 till 18 dB under (test_effektljud).
VOLUMES = {
    **dict.fromkeys(RISERS, 0.2),
    **dict.fromkeys(HITS, 0.5),
    "whoosh-fast.wav": 0.17,
    "whoosh-soft.wav": 0.11,
    "whoosh-deep.wav": 0.1,
    "pop-high.wav": 0.13,
    "pop-low.wav": 0.13,
    "tick.wav": 0.23,
    "ding.wav": 0.06,
    "thud.wav": 0.26,
}
TITLES = {
    "riser-short.wav": "Riser short",
    "riser-medium.wav": "Riser medium",
    "riser-long.wav": "Riser long",
    "small-deep.wav": "Hit deep",
    "small-punch.wav": "Hit punch",
    "small-wide.wav": "Hit wide",
}
# Smällens karaktär: kroppens tonhöjd (från, till Hz), övertonerna (Hz), svansens tid och brusets andel.
HIT_SHAPES: dict[str, tuple[float, float, tuple[float, ...], float, float]] = {
    "small-deep.wav": (110, 42, (126, 168), 0.32, 0.10),
    "small-punch.wav": (170, 58, (145, 232), 0.18, 0.22),
    "small-wide.wav": (90, 48, (132, 198, 247), 0.42, 0.30),
}


def _noise(n: int, name: str) -> np.ndarray:
    """Stereobrus med fast frö per fil."""
    return np.random.Generator(np.random.PCG64(zlib.crc32(name.encode()))).standard_normal((n, 2))


def _band(noise: np.ndarray, low: float, high: float) -> np.ndarray:
    spectrum = np.fft.rfft(noise, axis=0)
    freq = np.fft.rfftfreq(len(noise), 1 / RATE)
    spectrum[(freq < low) | (freq >= high)] = 0
    return np.fft.irfft(spectrum, len(noise), axis=0)


def _sweep(freq: np.ndarray) -> np.ndarray:
    return np.sin(2 * np.pi * np.cumsum(freq) / RATE)[:, None]


def _riser(name: str) -> np.ndarray:
    n = round(RISERS[name] * RATE)
    u = np.linspace(0, 1, n)[:, None]
    noise, opened = _noise(n, name), np.zeros((n, 2))
    edges = np.geomspace(200, 12000, 9)  # filtret öppnas: ett band i taget, det högsta sist
    for i, (low, high) in enumerate(zip(edges, edges[1:])):
        opened += _band(noise, low, high) / (1 + np.exp(-14 * (u - i / len(edges))))
    tone = _sweep(180 * 5 ** u[:, 0]) + 0.4 * _sweep(362 * 5 ** u[:, 0])
    x = (opened / np.abs(opened).max() + 0.22 * tone) * np.expm1(4 * u) / np.expm1(4)
    fade = round(0.004 * RATE)
    x[-fade:] *= np.linspace(1, 0, fade)[:, None]
    return x


def _hit(name: str) -> np.ndarray:
    top, bottom, overtones, tail, noise = HIT_SHAPES[name]
    n = round(HITS[name] * RATE)
    t = np.arange(n) / RATE
    body = _sweep(bottom + (top - bottom) * np.exp(-t / 0.06))
    for i, freq in enumerate(overtones):  # en mobilhögtalare spelar inte kroppen, bara de här
        body = body + 0.6 / (i + 1) * _sweep(freq * (1 + 0.25 * np.exp(-t / 0.04)))
    x = body * np.exp(-t / tail)[:, None]
    raw = _noise(n, name)
    x = x + 0.8 * _band(raw, 800, 6000) * np.exp(-t / 0.012)[:, None]  # anslaget
    x = x + noise * _band(raw, 120, 1500) * np.exp(-t / (tail * 0.8))[:, None]
    fade_in, fade_out = round(0.001 * RATE), round(0.25 * RATE)
    x[:fade_in] *= np.linspace(0, 1, fade_in)[:, None]
    x[-fade_out:] *= np.linspace(1, 0, fade_out)[:, None] ** 2
    return x


def _save(target: Path) -> None:
    x = _riser(target.name) if target.name in RISERS else _hit(target.name)
    data = np.round(x / np.abs(x).max() * 0.89 * 32767).astype("<i2").tobytes()
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with wave.open(str(tmp), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(data)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def ensure(root: Path) -> None:
    """Skriv de filer och rader i index.json som saknas. En rad som finns ändras aldrig."""
    folder = audio.folder(Path(root), FOLDER)
    rows = {
        f"{FOLDER}/{name}": {
            "title": title,
            "mood": "sfx",
            "bpm": None,
            "license": LICENSE,
            "source_url": None,
        }
        for name, title in TITLES.items()
    }
    with music_library._lock:
        folder.mkdir(parents=True, exist_ok=True)
        for name in TITLES:
            if not (folder / name).is_file():
                _save(folder / name)
        if rows.keys() - music_library._infos(root).keys():
            music_library._write(root, {**rows, **music_library._infos(root, writing=True)})


def listing(root: Path) -> list[dict]:
    """Ljuden i samma form som music_library.load, utan att mäta filerna: längderna är kända."""
    ensure(root)
    infos, lengths = music_library._infos(root), {**RISERS, **HITS}
    return [
        music_library._song(FOLDER, name, lengths[name], infos.get(f"{FOLDER}/{name}", {}))
        for name in sorted(lengths)
    ]
