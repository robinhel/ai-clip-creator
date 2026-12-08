"""Takten i en låt: BPM, beat-tider och en säkerhet 0-1. Bara numpy; ljudet avkodas med ffmpeg som en pipe.

onset_env och tempo är kopierade ur campaign/vendor/reverse_video/measure.py (reverse-video, MIT), som inte går
att importera (den läser kommandoraden vid import). confidence under 0.3: använd fast 0,5 s per bild.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from .media import need

RATE = 16000


def _samples(path: Path) -> np.ndarray:
    result = subprocess.run(
        [
            need("ffmpeg"),
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg could not read the sound:\n{result.stderr.decode(errors='replace')[-1500:]}"
        )
    return np.frombuffer(result.stdout[: len(result.stdout) // 4 * 4], dtype="<f4")


def onset_env(
    x: np.ndarray, sr: int = RATE, n_fft: int = 1024, hop: int = 256
) -> tuple[np.ndarray, float]:
    n = 1 + (len(x) - n_fft) // hop
    if n < 8:
        return np.zeros(1), sr / hop
    win = np.hanning(n_fft).astype(np.float32)
    out = np.empty(n, np.float32)
    prev = None
    for i0 in range(0, n, 2048):
        i1 = min(n, i0 + 2048)
        idx = np.arange(n_fft)[None, :] + hop * np.arange(i0, i1)[:, None]
        mag = np.log1p(100 * np.abs(np.fft.rfft(x[idx] * win, axis=1)))
        mag_full = (
            np.vstack([prev[None, :], mag]) if prev is not None else np.vstack([mag[:1], mag])
        )
        out[i0:i1] = np.maximum(0, np.diff(mag_full, axis=0)).sum(1)
        prev = mag[-1]
    return out, sr / hop


def tempo(env: np.ndarray, rate: float) -> dict | None:
    e = env - env.mean()
    if len(e) < rate * 8:
        return None
    ac = np.correlate(e, e, "full")[len(e) - 1 :]
    if ac[0] <= 0:
        return None
    lags = np.arange(int(rate * 60 / 200), int(rate * 60 / 60) + 1)
    bpms = 60 * rate / lags
    prior = np.exp(-0.5 * (np.log2(bpms / 120) / 0.9) ** 2)
    score = ac[lags] * prior
    k = int(np.argmax(score))
    lag = lags[k]
    if 0 < k < len(lags) - 1:  # parabolic refinement
        y0, y1, y2 = ac[lag - 1], ac[lag], ac[lag + 1]
        den = y0 - 2 * y1 + y2
        lag = lag + (0.5 * (y0 - y2) / den if den else 0)
    period = lag / rate
    phases = np.arange(0, int(lag))
    best = max(
        phases,
        key=lambda ph: env[
            np.round(np.arange(ph, len(env), lag)).astype(int).clip(0, len(env) - 1)
        ].sum(),
    )
    beats = [round(float(b / rate), 3) for b in np.arange(best, len(env), lag)]
    return {
        "bpm": round(60 / period, 1),
        "confidence": round(float(ac[int(round(lag))] / ac[0]), 3),
        "beats": beats,
    }


def find(path: Path | str) -> dict:
    """{"bpm", "beats" (sekunder), "confidence" 0-1}. Tyst eller för kort ljud: bpm 0, inga beats, confidence 0."""
    found = tempo(*onset_env(_samples(Path(path))))
    if found is None:
        return {"bpm": 0.0, "beats": [], "confidence": 0.0}
    return {
        "bpm": found["bpm"],
        "beats": found["beats"],
        "confidence": max(0.0, min(1.0, found["confidence"])),
    }
