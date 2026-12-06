"""Nya fas 2, de första 2 sekunderna (F1-F6): när inget händer i början tas den bort vid renderingen."""

from __future__ import annotations

import math
import subprocess

import pytest

from campaign import recipe, timemap
from campaign.profile import Profile

from .conftest import needs_ffmpeg


def _w(start: float, end: float, word: str) -> dict:
    return {"start": start, "end": end, "word": word}


def _prepare(tmp_path, monkeypatch, words, quiet, in_s=0.0, **profile):
    """prepare med påhittad probe och silencedetect. quiet är tystnaden under LOUD_DB från källans start."""
    calls: list[tuple] = []

    def fake_silences(path, db=timemap.SILENCE_DB, d=timemap.SILENCE_S, start=0.0, limit=None):
        calls.append((db, limit))
        return list(quiet) if db == timemap.LOUD_DB else []

    seen: dict = {}
    monkeypatch.setattr(
        timemap, "probe", lambda path: {"duration": 10.0, "fps": 100.0, "has_audio": True}
    )
    monkeypatch.setattr(timemap, "silences", fake_silences)
    monkeypatch.setattr(
        timemap, "write_ass", lambda data, a, b, out: seen.update(words=data["words"])
    )
    data = {"words": words, "caption": {}, "reframe": {}}
    result = timemap.prepare(
        tmp_path / "x.mp4",
        data,
        in_s,
        in_s + 10.0,
        Profile(name="x", streamer="y", min_seconds=3.0, **profile),
        tmp_path / "a.ass",
    )
    return result, seen, calls


def test_f1_a_word_after_3_s_and_quiet_sound_cuts_the_start_to_0_3_s_before_the_word(
    tmp_path, monkeypatch
) -> None:
    result, _, calls = _prepare(
        tmp_path, monkeypatch, [_w(5.0, 5.5, "go")], [(0.0, math.inf)], in_s=2.0
    )
    assert result["pieces"] == [(2.7, 10.0)]
    assert result["head_cut_s"] == 2.7
    assert (timemap.LOUD_DB, 3.0) in calls  # ljudet mäts bara fram till ordet


def test_f2_a_word_within_2_s_cuts_nothing(tmp_path, monkeypatch) -> None:
    result, _, calls = _prepare(tmp_path, monkeypatch, [_w(1.5, 2.0, "go")], [(0.0, math.inf)])
    assert result is None
    assert all(db != timemap.LOUD_DB for db, _ in calls)  # ingen ny ljudmätning


def test_f3_loud_sound_within_2_s_without_words_cuts_nothing(tmp_path, monkeypatch) -> None:
    result, _, _ = _prepare(tmp_path, monkeypatch, [_w(4.0, 4.5, "go")], [(0.0, 1.0)])
    assert result is None


def test_f3_loud_sound_after_2_s_before_the_word_cuts_to_the_sound(tmp_path, monkeypatch) -> None:
    result, _, _ = _prepare(tmp_path, monkeypatch, [_w(6.0, 6.5, "go")], [(0.0, 4.0)])
    assert result["pieces"] == [(3.7, 10.0)]


def test_f4_nothing_is_cut_when_the_clip_gets_shorter_than_min_seconds() -> None:
    plan = timemap.plan(10.0, 100.0, [_w(3.0, 3.5, "go")], [], None, 8.0, 60.0, start_s=3.0)
    assert plan is None
    assert (
        timemap.plan(10.0, 100.0, [_w(3.0, 3.5, "go")], [], None, 7.0, 60.0, start_s=3.0)
        is not None
    )


def test_f5_cut_silence_off_cuts_nothing_and_measures_nothing(tmp_path, monkeypatch) -> None:
    result, _, calls = _prepare(
        tmp_path, monkeypatch, [_w(5.0, 5.5, "go")], [(0.0, math.inf)], cut_silence=False
    )
    assert result is None and calls == []


def test_f6_the_subtitle_words_move_with_the_cut_start(tmp_path, monkeypatch) -> None:
    words = [_w(5.0, 5.5, "go"), _w(8.0, 8.4, "now")]
    _, seen, _ = _prepare(tmp_path, monkeypatch, words, [(0.0, math.inf)], in_s=2.0)
    assert seen["words"] == [_w(0.3, 0.8, "go"), _w(3.3, 3.7, "now")]


def test_the_head_cut_and_a_silence_in_the_middle_are_not_counted_twice() -> None:
    plan = timemap.plan(
        12.0, 100.0, [_w(3.0, 3.5, "go")], [(0.0, 3.0), (6.0, 8.0)], None, 3.0, 60.0, start_s=3.0
    )
    assert plan["pieces"] == [
        (2.85, 6.15),
        (7.85, 12.0),
    ]  # tystnaden före ordet lämnar 0,15 s som i dag
    assert plan["head_cut_s"] == 2.7 and plan["silence_cut_s"] == 1.85


def test_the_editors_default_recipe_gets_the_same_cut(tmp_path, monkeypatch) -> None:
    """Editorns förvalda recept (recipe._plan_cuts) tar bort samma början som körningen."""
    monkeypatch.setattr(
        recipe, "probe", lambda path: {"duration": 10.0, "fps": 100.0, "has_audio": True}
    )
    monkeypatch.setattr(recipe, "silences", lambda path: [])
    monkeypatch.setattr(timemap, "silences", lambda path, *a, **k: [(0.0, math.inf)])
    words = [{"text": "go", "start": 3.0, "end": 3.5}]
    cuts, cold_open = recipe._plan_cuts(
        tmp_path / "x.mp4",
        words,
        {"words": []},
        0.0,
        Profile(name="x", streamer="y", min_seconds=3.0),
    )
    assert [(c["start"], c["end"]) for c in cuts] == [(0.0, 2.7)] and cold_open is None


@needs_ffmpeg
def test_first_sound_finds_loud_sound_with_ffmpeg(tmp_path) -> None:
    """3 s tystnad och sedan en ton: det första som händer är tonen vid 3 s."""
    src = tmp_path / "tyst.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-af",
            "adelay=3000",
            "-t",
            "6",
            "-c:a",
            "aac",
            str(src),
        ],
        check=True,
    )
    assert timemap.first_sound(src, [], True) == pytest.approx(3.0, abs=0.1)
    assert timemap.first_sound(src, [_w(1.0, 1.5, "hi")], True) == 1.0
