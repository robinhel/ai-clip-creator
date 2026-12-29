"""Effektljuden är svagare där någon talar tyst (campaign.effektniva)."""

from __future__ import annotations

import math
import wave

import numpy as np
import pytest

from campaign import effekter, effektljud, effektniva
from campaign.config import Settings

from .conftest import needs_ffmpeg
from .test_effekter import _recipe, _say

HIT, TICK = "small-deep.wav", "tick.wav"


def _talk() -> dict:
    """Någon talar 0-8 s och 12-20 s."""
    words = [
        *_say("we were talking about lunch " * 4),
        *_say("and then about dinner now " * 4, 12.0),
    ]
    return _recipe(words, 24.0)


def _levels(monkeypatch, quiet: tuple[float, float], down_db: float) -> None:
    """Källans ljud: jämnt starkt, men down_db svagare mellan tiderna quiet (från source.in)."""
    low = 10 ** (-down_db / 10)
    power = [low if quiet[0] <= i * effektniva.STEP_S < quiet[1] else 1.0 for i in range(480)]
    monkeypatch.setattr(effektniva, "_power", lambda r, settings: power)


def _cut(name: str, t: float) -> float:
    """Så många dB som ljudet sänks."""
    volume = effektniva.volumes(_talk(), None, [(name, t)])[0]
    return 20 * math.log10(effektljud.VOLUMES[name] / volume)


def test_a_hit_over_quiet_speech_is_softer(monkeypatch):
    _levels(monkeypatch, (4.0, 6.0), 4.0)
    usual = effektniva.SPEECH_DB - effektniva._loudest(HIT)[1] - 20 * math.log10(0.5)
    assert _cut(HIT, 4.5) == pytest.approx(effektniva.UNDER_DB - (usual - 4.0), abs=0.2)
    assert 8 <= effektniva.UNDER_DB <= 10


def test_never_more_than_6_db(monkeypatch):
    _levels(monkeypatch, (4.0, 6.0), 30.0)
    assert _cut(HIT, 4.5) == pytest.approx(6.0, abs=0.1)
    _levels(monkeypatch, (4.0, 6.0), 300.0)
    assert _cut(HIT, 4.5) == pytest.approx(6.0, abs=0.1)


def test_unchanged_in_a_pause_and_over_normal_speech(monkeypatch):
    _levels(monkeypatch, (8.0, 12.0), 30.0)
    assert _cut(HIT, 9.0) == 0  # ingen talar
    assert _cut(HIT, 7.9) == 0  # ordet slutar i början av smällen
    assert _cut(HIT, 14.0) == _cut(TICK, 14.0) == 0


def test_a_riser_is_measured_where_it_is_loudest(monkeypatch):
    """Risern börjar i en paus men är starkast i slutet, där någon talar."""
    _levels(monkeypatch, (12.0, 13.0), 10.0)
    assert _cut("riser-long.wav", 11.0) > 3
    assert _cut("riser-long.wav", 10.0) == 0


def test_the_cuts_are_counted(monkeypatch):
    """Tiderna är från source.in, men ljudet spelas i det färdiga klippet: efter en klippning följer nästa bit."""
    r = _talk() | {"cuts": [{"start": 4.8, "end": 12.4, "why": "hand"}]}
    _levels(monkeypatch, (12.0, 14.0), 30.0)
    got = effektniva.volumes(r, None, [(HIT, 4.7)])[0]
    assert got == pytest.approx(0.25, abs=0.01)


def test_the_usual_volume_when_the_source_cannot_be_read(tmp_path):
    r, sounds = _talk(), [(HIT, 4.5), (TICK, 6.0)]
    usual = [effektljud.VOLUMES[name] for name, _ in sounds]
    settings = Settings(root=tmp_path)
    assert effektniva.volumes(r, settings, sounds) == usual
    (tmp_path / "ra").mkdir()
    (tmp_path / "ra" / "saknas.mp4").write_bytes(b"ingen video")
    assert effektniva.volumes(r, settings, sounds) == usual


@needs_ffmpeg
@pytest.mark.parametrize("level", effekter.LEVELS)
def test_the_volume_is_in_the_track(tmp_path, level):
    """Från en riktig fil: talet är 15 dB svagare när beloppet sägs, och källan börjar 0,5 s in i filen."""
    words = [*_say("we were just talking about lunch " * 4), *_say("fifty thousand dollars", 12.0)]
    r = _recipe(words, 20.0)
    t = np.arange(round(21 * 48000)) / 48000
    x = 0.4 * np.sin(2 * np.pi * 1000 * t) * np.where(t < 12.0, 1.0, 10 ** (-15 / 20))
    (tmp_path / "ra").mkdir()
    with wave.open(str(tmp_path / "ra" / "saknas.mp4"), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(48000)
        out.writeframes((x * 32767).astype("<i2").tobytes())
    made, found = effekter.add(r, Settings(root=tmp_path), level=level)
    assert [m["t"] for m in found] == [12.0]
    hit = next(s for s in made["tracks"] if s["type"] == "sfx" and s["start"] == 12.0)
    assert hit["volume"] == pytest.approx(0.25, abs=0.01)
    assert effekter.remove(made) == r
