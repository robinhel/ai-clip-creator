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

HIT, WHOOSH, RISER = "small-deep.wav", "whoosh-fast.wav", "riser-long.wav"
SPEECH_DB = -20.0


def _talk() -> dict:
    """Någon talar 0-8 s och 12-20 s."""
    words = [
        *_say("we were talking about lunch " * 4),
        *_say("and then about dinner now " * 4, 12.0),
    ]
    return _recipe(words, 24.0)


def _levels(monkeypatch, a: float, b: float, down_db: float) -> None:
    """Talet ligger på SPEECH_DB, och down_db lägre mellan a och b (från source.in)."""
    levels = [SPEECH_DB - (down_db if a <= i * effektniva.STEP_S < b else 0.0) for i in range(480)]
    power = tuple(10 ** (level / 10) for level in levels)
    monkeypatch.setattr(effektniva, "_power", lambda r, settings: power)


def _cut(name: str, t: float) -> float:
    """Så många dB som ljudet sänks."""
    volume = effektniva.volumes(_talk(), None, [(name, t)])[0]
    return 20 * math.log10(effektljud.VOLUMES[name] / volume)


@pytest.mark.parametrize("name", [HIT, WHOOSH, RISER])
def test_a_sound_over_quiet_speech_ends_up_9_db_under(monkeypatch, name):
    usual = effektniva._loudest(name)[0][1] + 20 * math.log10(effektljud.VOLUMES[name])
    speech = usual + 5.0  # talet är bara 5 dB starkare än ljudet
    _levels(monkeypatch, 4.0, 8.0, SPEECH_DB - speech)
    assert _cut(name, 4.5) == pytest.approx(effektniva.UNDER_DB - 5.0, abs=0.1)
    assert 8 <= effektniva.UNDER_DB <= 10


def test_never_more_than_6_db(monkeypatch):
    for down in (30.0, 300.0):
        _levels(monkeypatch, 4.0, 8.0, down)
        assert _cut(HIT, 4.5) == pytest.approx(6.0, abs=0.1)


def test_unchanged_in_a_pause_and_over_normal_speech(monkeypatch):
    _levels(monkeypatch, 8.0, 12.0, 40.0)
    assert _cut(HIT, 9.0) == 0  # ingen talar
    assert _cut(HIT, 7.9) == 0  # ordet slutar i början av smällen
    assert all(_cut(name, 14.0) == 0 for name in effektljud.VOLUMES)


def test_a_riser_is_measured_where_it_is_loudest(monkeypatch):
    """Risern börjar i en paus men är starkast i slutet, där någon talar."""
    _levels(monkeypatch, 12.0, 14.0, 15.0)
    assert _cut(RISER, 11.0) > 3
    assert _cut(RISER, 10.0) == 0


def test_the_cuts_are_counted(monkeypatch):
    """Tiderna är från source.in, men ljudet spelas i det färdiga klippet: efter en klippning följer nästa bit."""
    r = _talk() | {"cuts": [{"start": 4.8, "end": 12.4, "why": "hand"}]}
    _levels(monkeypatch, 12.0, 14.0, 40.0)
    got = effektniva.volumes(r, None, [(RISER, 3.4)])[0]
    assert got == pytest.approx(0.1, abs=0.003)


def test_the_usual_volume_when_the_source_cannot_be_read(tmp_path):
    r, sounds = _talk(), [(HIT, 4.5), (WHOOSH, 6.0)]
    usual = [effektljud.VOLUMES[name] for name, _ in sounds]
    settings = Settings(root=tmp_path)
    assert effektniva.volumes(r, settings, sounds) == usual
    (tmp_path / "ra").mkdir()
    (tmp_path / "ra" / "saknas.mp4").write_bytes(b"ingen video")
    assert effektniva.volumes(r, settings, sounds) == usual


@needs_ffmpeg
@pytest.mark.parametrize("level", effekter.LEVELS)
def test_the_volume_is_in_the_track(tmp_path, level):
    """Från en riktig fil: talet är 25 dB svagare 10,2 till 12 s, där risern före smällen är starkast. Källan börjar
    0,5 s in i filen."""
    words = [
        *_say("we were just talking about lunch " * 4),
        *_say("so I lost"),
        *_say("fifty thousand dollars", 12.0),
    ]
    words[24:27] = _say("so I lost", 10.8)
    r = _recipe(words, 20.0)
    t = np.arange(round(21 * 48000)) / 48000
    x = 0.4 * np.sin(2 * np.pi * 1000 * t) * np.where((t > 10.7) & (t < 12.5), 10 ** (-25 / 20), 1)
    (tmp_path / "ra").mkdir()
    with wave.open(str(tmp_path / "ra" / "saknas.mp4"), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(48000)
        out.writeframes((x * 32767).astype("<i2").tobytes())
    made, found = effekter.add(r, Settings(root=tmp_path), level=level)
    assert 12.0 in [m["t"] for m in found]
    volumes = {s["src"].split("/")[1]: s["volume"] for s in made["tracks"] if s["type"] == "sfx"}
    risers = [v for name, v in volumes.items() if name in effektljud.RISERS]
    assert risers and min(risers) == pytest.approx(0.1, abs=0.03), volumes
    assert effekter.remove(made) == r
