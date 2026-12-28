"""Ljuden till risern och smällen (campaign.effektljud): kod i stället för filer från nätet (K1, K2, K6)."""

from __future__ import annotations

import json
import re
import wave
from pathlib import Path

import numpy as np
import pytest

from campaign import audio, effektljud, music_library
from campaign.effekter import VOLUME

from .conftest import needs_ffmpeg

# Talets nivå i 300-4000 Hz (dBFS RMS) under orden, i det svagaste av de fem TJR-klippen
# (renderade vid -14 LUFS, mätt 2026-12-28: -20,7 till -18,4).
SPEECH_DB = -20.7


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("ljud")
    effektljud.ensure(path)
    return path


def _files(root: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (root / "musik" / effektljud.FOLDER).iterdir()}


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path)) as f:
        assert (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (48000, 2, 2)
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, 2) / 32768


def _band_db(x: np.ndarray, window_s: float = 0.4) -> float:
    """Den starkaste 0,4 s-biten i 300-4000 Hz, dBFS RMS."""
    spectrum, freq = np.fft.rfft(x, axis=0), np.fft.rfftfreq(len(x), 1 / 48000)
    spectrum[(freq < 300) | (freq > 4000)] = 0
    power = (np.fft.irfft(spectrum, len(x), axis=0) ** 2).mean(axis=1)
    n = int(48000 * window_s)
    total = np.cumsum(power)
    return float(10 * np.log10((total[n:] - total[:-n]).max() / n))


def test_same_bytes_every_time(root, tmp_path):
    effektljud.ensure(tmp_path)
    files = _files(tmp_path)
    assert files == _files(root)
    assert sorted(n.split("-")[0] for n in files) == ["riser"] * 3 + ["small"] * 3


def test_rows_have_a_license_and_are_never_changed(tmp_path):
    index = tmp_path / "musik" / "index.json"
    index.parent.mkdir(parents=True)
    mine = {"title": "Mine", "mood": "sfx", "license": "Mine"}
    kept = f"{effektljud.FOLDER}/{next(iter(effektljud.HITS))}"
    index.write_text(json.dumps({"tjr/a.mp3": mine, kept: mine}))
    effektljud.ensure(tmp_path)
    rows = json.loads(index.read_text())
    assert rows["tjr/a.mp3"] == mine and rows[kept] == mine
    ours = [v for k, v in rows.items() if k.startswith(effektljud.FOLDER) and k != kept]
    assert len(ours) == 5
    assert {r["mood"] for r in ours} == {"sfx"}
    assert {r["license"] for r in ours} == {"Made by this app's own code. No third-party rights."}
    before = index.stat().st_mtime_ns
    effektljud.ensure(tmp_path)
    assert index.stat().st_mtime_ns == before


def test_a_missing_file_comes_back(tmp_path):
    effektljud.ensure(tmp_path)
    file = next((tmp_path / "musik" / effektljud.FOLDER).glob("riser-*.wav"))
    data = file.read_bytes()
    file.unlink()
    effektljud.ensure(tmp_path)
    assert file.read_bytes() == data


@needs_ffmpeg
def test_listing_and_never_picked_as_music(root):
    songs = effektljud.listing(root)
    assert len(songs) == 6 and all(s["license"] and s["mood"] == "sfx" for s in songs)
    assert all(music_library.get(root, s["id"]) == s for s in songs)
    assert all(music_library.pick(root, "tjr", mood) is None for mood in music_library.MOODS)


def test_listing_starts_no_program(root, monkeypatch):
    """Editorn hämtar listan ofta. Längderna är kända."""
    monkeypatch.setattr(audio, "sound_info", lambda path: pytest.fail("ffprobe"))
    lengths = {s["file"]: s["duration_s"] for s in effektljud.listing(root)}
    assert lengths == {**effektljud.RISERS, **effektljud.HITS}


def test_the_editor_knows_the_same_lengths():
    """Editorn räknar ut var risern slutar (effectsMoved i effects.ts)."""
    code = Path(__file__).parents[1] / "web" / "components" / "editor" / "effects.ts"
    found = re.findall(r'"(riser-\w+\.wav)": ([\d.]+)', code.read_text(encoding="utf-8"))
    assert {name: float(seconds) for name, seconds in found} == effektljud.RISERS


def test_riser_grows_and_ends_in_the_last_sample(root):
    for name, seconds in effektljud.RISERS.items():
        x = _read(root / "musik" / effektljud.FOLDER / name)
        assert len(x) == round(seconds * 48000)
        level = [np.sqrt((part**2).mean()) for part in np.array_split(x, 8)]
        assert level == sorted(level) and level[-1] > 5 * level[0]
        assert np.abs(x[-480:-240]).max() > 0.3  # starkt ända till slutet
        assert np.abs(x[-1]).max() < 0.01  # inget klick


def test_hit_starts_at_once_and_dies_out(root):
    for name, seconds in effektljud.HITS.items():
        x = _read(root / "musik" / effektljud.FOLDER / name)
        assert len(x) == round(seconds * 48000)
        assert np.abs(x[: int(0.05 * 48000)]).max() > 0.5
        assert np.abs(x[-48:]).max() < 0.01
        power, freq = np.abs(np.fft.rfft(x[:, 0])) ** 2, np.fft.rfftfreq(len(x), 1 / 48000)
        phone = power[(freq >= 120) & (freq <= 250)].sum() / power.sum()
        assert phone > 0.1, name  # hörs i en mobilhögtalare


def test_at_least_10_db_under_the_speech(root):
    for name in [*effektljud.RISERS, *effektljud.HITS]:
        x = _read(root / "musik" / effektljud.FOLDER / name)
        level = _band_db(x * VOLUME[name.split("-")[0]])
        assert level <= SPEECH_DB - 10, (name, level)
