"""Formatprov: mät ett färdigt klipp och ge avståndet till en formatmall. measure.py körs aldrig här."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from campaign import formatprov


@dataclass
class Mall:
    """Samma form som campaign.formatmall.Mall (del F), som inte finns än."""

    length_s: list[float] = field(default_factory=lambda: [20, 30])
    cold_open: bool = True
    layout: str = "stacked"
    hook: dict | None = field(
        default_factory=lambda: {"seconds": 3, "position": "top", "max_words": 4, "style": "sans"}
    )
    captions: dict | None = field(
        default_factory=lambda: {
            "words_per_chunk": 2,
            "position": "bottom",
            "caps": True,
            "size_px": 64,
        }
    )
    zoom: dict = field(default_factory=lambda: {"on_payoff": True, "scale": 1.2})


# measures.json som measure.py skriver den, bara de delar som formatprov läser
RAW = {
    "format": {"duration": 24.0},
    "shots": {"first_cut_at": 3.0, "cuts_per_min": 17.5},
    "text": {"captions": {"words_per_caption_median": 2.0, "y_centre_pct": 78.0}},
    "text_events": [{"kind": "title", "start": 0.0, "end": 3.0, "text": "WAIT FOR IT"}],
    "faces": {"on_screen_pct": 0.0},
    "speech": {"wpm_overall": 150},
}
GOOD = {
    "length_s": 24.0,
    "first_cut_s": 3.0,
    "cuts_per_min": 17.5,
    "caption_words": 2.0,
    "caption_position": "bottom",
    "hook_text": True,
    "has_face": False,
    "words_per_min": 150,
}


def fake_measure(raw: dict | None = RAW, returncode: int = 0, calls: list | None = None):
    """Låtsas-measure.py: sparar kommandot och skriver measures.json i arbetsmappen."""

    def run(cmd, **kwargs):
        workdir = Path(cmd[3])
        if calls is not None:
            calls.append({"cmd": cmd, "kwargs": kwargs, "workdir": workdir,
                          "files": sorted(p.name for p in workdir.iterdir())})
        if raw is not None:
            (workdir / "measures.json").write_text(json.dumps(raw), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr="boom in measure")

    return run


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "klipp.mp4"
    path.write_bytes(b"inte en riktig video")
    return path


def test_measure_runs_measure_py_without_stems_and_picks_the_fields(video, monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(formatprov.subprocess, "run", fake_measure(calls=calls))
    assert formatprov.measure(video) == GOOD
    (call,) = calls
    cmd = call["cmd"]
    assert cmd[1] == "-I"
    assert Path(cmd[2]) == formatprov.MEASURE and formatprov.MEASURE.is_file()
    assert cmd[cmd.index("--stems") + 1] == "off"
    assert call["files"] == ["meta.json", "video.mp4"]
    assert call["kwargs"]["timeout"] == formatprov.TIMEOUT_S
    assert not call["workdir"].exists()  # arbetsmappen raderas efter mätningen


def test_measure_without_captions_hook_or_cuts_gives_none_and_false(video, monkeypatch) -> None:
    raw = {"format": {"duration": 9.0}, "shots": {"first_cut_at": None, "cuts_per_min": 0.0},
           "text": None, "text_events": [], "faces": None, "speech": {"words": 0}}
    monkeypatch.setattr(formatprov.subprocess, "run", fake_measure(raw))
    assert formatprov.measure(video) == {
        "length_s": 9.0, "first_cut_s": None, "cuts_per_min": 0.0, "caption_words": None,
        "caption_position": None, "hook_text": False, "has_face": None, "words_per_min": None,
    }


def test_measure_raises_runtime_error_on_timeout(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(formatprov.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="tidsgräns"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_with_the_error_text_when_measure_py_fails(
    video, monkeypatch
) -> None:
    monkeypatch.setattr(formatprov.subprocess, "run", fake_measure(returncode=1))
    with pytest.raises(RuntimeError, match="boom in measure"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_without_measures_json(video, monkeypatch) -> None:
    monkeypatch.setattr(formatprov.subprocess, "run", fake_measure(raw=None))
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_measures_json_is_broken(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        (Path(cmd[3]) / "measures.json").write_text("{halv", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(formatprov.subprocess, "run", run)
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_the_program_cannot_start(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise OSError("ingen python")

    monkeypatch.setattr(formatprov.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="ingen python"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_the_video_is_missing(tmp_path, monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(formatprov.subprocess, "run", fake_measure(calls=calls))
    with pytest.raises(RuntimeError, match="finns inte"):
        formatprov.measure(tmp_path / "saknas.mp4")
    assert calls == []


def test_distance_is_zero_and_score_100_when_the_clip_follows_the_mall() -> None:
    result = formatprov.distance(GOOD, Mall())
    assert result["parts"] == {"length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    assert result["score"] == 100
    assert result["notes"] == []


def test_length_inside_the_span_is_zero_and_grows_with_the_gap_outside() -> None:
    def length(seconds: float) -> float:
        return formatprov.distance({**GOOD, "length_s": seconds}, Mall())["parts"]["length"]

    assert length(20) == length(30) == 0.0
    assert 0 < length(33) < length(40) < 1.0
    assert 0 < length(18) < length(14) < 1.0
    assert length(9) == length(60) == 1.0  # mer än halva gränsen bort räknas som helt fel


def test_hook_is_wrong_when_the_mall_has_a_hook_and_the_clip_has_no_text_at_the_start() -> None:
    result = formatprov.distance({**GOOD, "hook_text": False}, Mall())
    assert result["parts"]["hook"] == 1.0
    assert result["score"] < 100
    assert any("hook" in note.lower() for note in result["notes"])


def test_captions_distance_follows_words_per_chunk() -> None:
    def captions(words: float | None) -> float:
        return formatprov.distance({**GOOD, "caption_words": words}, Mall())["parts"]["captions"]

    assert captions(2) == 0.0
    assert 0 < captions(3) < captions(4) <= 1.0
    assert captions(1) == captions(3)
    assert captions(7) == 1.0
    assert captions(None) == 1.0  # mallen har undertext, klippet har ingen


def test_position_is_half_wrong_one_step_away_and_fully_wrong_on_the_other_side() -> None:
    def position(where: str | None) -> float:
        measures = {**GOOD, "caption_position": where}
        return formatprov.distance(measures, Mall())["parts"]["position"]

    assert position("bottom") == 0.0
    assert position("middle") == 0.5
    assert position("top") == 1.0
    assert position(None) == 1.0


def test_a_clip_that_differs_in_every_part_gets_a_low_score() -> None:
    bad = {**GOOD, "length_s": 9.0, "hook_text": False, "caption_words": 7.0,
           "caption_position": "top"}
    result = formatprov.distance(bad, Mall())
    assert result["parts"] == {"length": 1.0, "hook": 1.0, "captions": 1.0, "position": 1.0}
    assert result["score"] == 0
    assert len(result["notes"]) == 4


def test_one_wrong_part_costs_its_weight() -> None:
    assert sum(formatprov.WEIGHTS.values()) == 100
    for part, measures in {
        "length": {**GOOD, "length_s": 60.0},
        "hook": {**GOOD, "hook_text": False},
        "captions": {**GOOD, "caption_words": 7.0},
        "position": {**GOOD, "caption_position": "top"},
    }.items():
        assert formatprov.distance(measures, Mall())["score"] == 100 - formatprov.WEIGHTS[part]


def test_a_mall_without_captions_wants_no_captions_and_skips_position() -> None:
    mall = Mall(captions=None)
    clean = formatprov.distance({**GOOD, "caption_words": None, "caption_position": None}, mall)
    assert clean["parts"]["captions"] == 0.0
    assert clean["parts"]["position"] is None
    assert clean["score"] == 100
    with_captions = formatprov.distance(GOOD, mall)
    assert with_captions["parts"]["captions"] == 1.0
    assert with_captions["score"] < 100


def test_a_mall_without_hook_wants_no_text_at_the_start_when_it_has_no_captions_either() -> None:
    mall = Mall(hook=None, captions=None)
    measures = {**GOOD, "caption_words": None, "caption_position": None}
    assert formatprov.distance(measures, mall)["parts"]["hook"] == 1.0
    assert formatprov.distance({**measures, "hook_text": False}, mall)["parts"]["hook"] == 0.0


def test_a_mall_without_hook_but_with_captions_cannot_judge_the_hook() -> None:
    """hook_text är sann också när undertexten börjar före 3 sekunder, så delen hoppas över."""
    result = formatprov.distance(GOOD, Mall(hook=None))
    assert result["parts"]["hook"] is None
    assert result["score"] == 100


def test_distance_reads_a_mall_with_objects_or_dicts() -> None:
    @dataclass
    class Hook:
        seconds: float = 3
        position: str = "top"
        max_words: int = 4
        style: str = "sans"

    @dataclass
    class Captions:
        words_per_chunk: int = 2
        position: str = "bottom"
        caps: bool = True
        size_px: int = 64

    as_objects = Mall(hook=Hook(), captions=Captions())
    as_dict = {"length_s": [20, 30], "hook": {"seconds": 3}, "captions": {"words_per_chunk": 2,
                                                                         "position": "bottom"}}
    assert formatprov.distance(GOOD, as_objects)["score"] == 100
    assert formatprov.distance(GOOD, as_dict)["score"] == 100


def test_check_measures_the_video_and_gives_the_distance(video, monkeypatch) -> None:
    monkeypatch.setattr(formatprov.subprocess, "run", fake_measure())
    result = formatprov.check(video, Mall())
    assert result["measures"] == GOOD
    assert result["score"] == 100
    assert set(result["parts"]) == {"length", "hook", "captions", "position"}
