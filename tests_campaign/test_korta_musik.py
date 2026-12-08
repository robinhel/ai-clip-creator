"""Korta klipp: låten väljs i tur och ordning bland kampanjens låtar med stämningen och licens (K9)."""

from __future__ import annotations

from campaign import music_library

from .conftest import needs_ffmpeg
from .test_fas5_recipe import tone

pytestmark = needs_ffmpeg

P = "skiimasktimmy"


def _add(root, tmp_path, name: str, mood: str = "hype") -> None:
    with tone(tmp_path / "ton.wav").open("rb") as f:
        music_library.add(root, P, f, name, None, mood, None, "CC0, testton", None)


def test_two_calls_give_two_different_songs_in_turn(settings, tmp_path) -> None:
    root = settings.root
    _add(root, tmp_path, "a.wav")
    _add(root, tmp_path, "b.wav")
    _add(root, tmp_path, "c.wav", mood="calm")
    ids = [music_library.next_track(root, P, "hype")["id"] for _ in range(3)]
    assert ids == [f"{P}/a.wav", f"{P}/b.wav", f"{P}/a.wav"]
    assert music_library.next_track(root, P, "calm")["id"] == f"{P}/c.wav"


def test_an_empty_library_gives_none(settings) -> None:
    assert music_library.next_track(settings.root, P, "hype") is None


def test_pick_still_gives_the_first_song(settings, tmp_path) -> None:
    root = settings.root
    _add(root, tmp_path, "a.wav")
    _add(root, tmp_path, "b.wav")
    music_library.next_track(root, P, "hype")
    assert music_library.pick(root, P, "hype")["id"] == f"{P}/a.wav"
