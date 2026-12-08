"""Korta klipp: takten i en låt (campaign.beats). Ljudet görs i testet, aldrig en riktig låt."""

from __future__ import annotations

import wave

import numpy as np

from campaign import beats

from .conftest import needs_ffmpeg

pytestmark = needs_ffmpeg

RATE = 16000
BEAT_S = 0.454  # 132 BPM, som förebilden


def _wav(path, samples: np.ndarray):
    data = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data.tobytes())
    return path


def _clicks(seconds: float = 20.0) -> np.ndarray:
    x = np.zeros(int(seconds * RATE), np.float32)
    click = np.hanning(160).astype(np.float32) * np.sin(np.arange(160) * 0.9)
    for t in np.arange(0.2, seconds - 0.1, BEAT_S):
        i = int(t * RATE)
        x[i : i + 160] += click
    return x


def test_a_click_track_gives_132_bpm_and_beats_on_the_clicks(tmp_path) -> None:
    found = beats.find(_wav(tmp_path / "klick.wav", _clicks()))
    assert abs(found["bpm"] - 132) <= 2
    assert found["confidence"] >= 0.3
    clicks = np.arange(0.2, 19.9, BEAT_S)
    assert len(found["beats"]) >= 30
    for b in found["beats"][:20]:  # ett montage är under 9 s; takten glider cirka 1 ms per beat
        assert np.min(np.abs(clicks - b)) < 0.04


def test_noise_gives_low_confidence(tmp_path) -> None:
    noise = np.random.default_rng(1).normal(0, 0.3, 20 * RATE).astype(np.float32)
    assert beats.find(_wav(tmp_path / "brus.wav", noise))["confidence"] < 0.3


def test_silence_gives_low_confidence(tmp_path) -> None:
    found = beats.find(_wav(tmp_path / "tyst.wav", np.zeros(20 * RATE, np.float32)))
    assert found["confidence"] < 0.3 and set(found) == {"bpm", "beats", "confidence"}
