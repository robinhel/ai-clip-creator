"""Formatprov: mät ett färdigt klipp och ge avståndet till en formatmall. measure.py körs bara i testet som
är märkt slow (KLIPP_SLOW=1)."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from campaign import formatprov
from campaign.finish import HOOK_FONTS
from campaign.formatmall import Mall
from campaign.profile import Profile

from .conftest import needs_ffmpeg


HOOK = {"seconds": 3, "position": "top", "max_words": 4, "style": "sans", "box": False}
CAPTIONS = {"words_per_chunk": 2, "position": "bottom", "caps": True, "size_px": 45, "highlight": False}


def make_mall(length_s=(20, 30), hook: dict | None = None, captions: dict | None = None) -> Mall:
    """En formatmall som del F bygger den. hook och captions byter bara de fält som anges: hook.seconds 0
    är ingen hook och captions.words_per_chunk 0 ingen undertext."""
    return Mall(
        name="prov", title="Prov", why="", source_clips=[], length_s=list(length_s), cold_open=True,
        layout="stacked", hook={**HOOK, **(hook or {})}, captions={**CAPTIONS, **(captions or {})},
        zoom={"on_payoff": True, "scale": 1.2},
    )


# measures.json som measure.py skriver den, bara de delar som formatprov läser
RAW = {
    "format": {"duration": 24.0, "width": 1080, "height": 1920},
    "shots": {"first_cut_at": 3.0, "cuts_per_min": 17.5},
    "text": {"captions": {"words_per_caption_median": 2.0, "y_centre_pct": 78.0,
                          "all_caps_pct": 100.0, "approx_cap_height_px_at_1080w": 45,
                          "hold_median_s": 0.83}},
    "text_events": [
        {"kind": "title", "start": 0.0, "end": 3.0, "text": "WAIT FOR IT",
         "box": {"y0": 0.13, "y1": 0.17}},
        {"kind": "caption", "start": 0.0, "end": 0.8, "text": "OKAY SO",
         "box": {"y0": 0.76, "y1": 0.80}},
        {"kind": "ui/small", "start": 0.0, "end": 24.0, "text": "12:04",
         "box": {"y0": 0.50, "y1": 0.51}},
        {"kind": "text", "start": 12.0, "end": 14.0, "text": "a sign in the game",
         "box": {"y0": 0.50, "y1": 0.53}},
    ],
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
    "hook_seconds": 3.0,
    "hook_position": "top",
    "hook_words": 3,
    "caption_caps": True,
    "caption_size_px": 45,
    "caption_hold_s": 0.83,
    "width": 1080,
    "height": 1920,
}
NO_CAPTIONS = {"caption_words": None, "caption_position": None, "caption_caps": None,
               "caption_size_px": None, "caption_hold_s": None}
NO_HOOK = {"hook_seconds": None, "hook_position": None, "hook_words": None}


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


def test_measure_runs_measure_py_as_taste_does_and_picks_the_fields(video, monkeypatch) -> None:
    """Mätningen körs av campaign.taste.measure: utan stems, med Whisper-modellen ur inställningarna
    (LOCAL_WHISPER_MODEL), i en arbetsmapp som raderas. formatprov väljer fälten."""
    calls: list = []
    monkeypatch.setenv("KLIPP_ROOT", str(video.parent))
    monkeypatch.setenv("LOCAL_WHISPER_MODEL", "medium")
    monkeypatch.setattr(subprocess, "run", fake_measure(calls=calls))
    assert formatprov.measure(video) == GOOD
    (call,) = calls
    cmd = call["cmd"]
    assert cmd[cmd.index("--stems") + 1] == "off"
    assert cmd[cmd.index("--model") + 1] == "medium"
    assert call["files"] == ["meta.json", "video.mp4"]
    assert not call["workdir"].exists()


def test_pick_gives_the_fields_of_taste_and_adds_its_own() -> None:
    from campaign import taste

    picked = formatprov.pick(RAW)
    assert {key: picked[key] for key in taste.pick(RAW)} == taste.pick(RAW)
    assert sorted(set(picked) - set(taste.pick(RAW))) == [
        "caption_caps", "caption_hold_s", "caption_size_px", "height", "hook_position", "hook_seconds",
        "hook_words", "width"]


def test_measure_without_captions_hook_or_cuts_gives_none_and_false(video, monkeypatch) -> None:
    raw = {"format": {"duration": 9.0}, "shots": {"first_cut_at": None, "cuts_per_min": 0.0},
           "text": None, "text_events": [], "faces": None, "speech": {"words": 0}}
    monkeypatch.setattr(subprocess, "run", fake_measure(raw))
    assert formatprov.measure(video) == {
        "length_s": 9.0, "first_cut_s": None, "cuts_per_min": 0.0, "caption_words": None,
        "caption_position": None, "hook_text": False, "has_face": None, "words_per_min": None,
        "hook_seconds": None, "hook_position": None, "hook_words": None, "caption_caps": None,
        "caption_size_px": None, "caption_hold_s": None, "width": None, "height": None,
    }


def test_the_hook_is_the_text_outside_the_captions_that_starts_before_3_s(video, monkeypatch) -> None:
    """Två rader hook mäts som en hook: orden läggs ihop, tiden är den sista radens slut."""
    two_lines = [
        {"kind": "title", "start": 0.0, "end": 4.0, "text": "HE DID NOT", "box": {"y0": 0.44, "y1": 0.48}},
        {"kind": "title", "start": 0.25, "end": 4.25, "text": "SEE THAT COMING",
         "box": {"y0": 0.50, "y1": 0.54}},
        {"kind": "caption", "start": 0.0, "end": 0.8, "text": "OKAY SO", "box": {"y0": 0.76, "y1": 0.80}},
    ]
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": two_lines}))
    measures = formatprov.measure(video)
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        4.25, "middle", 6)
    only_captions = [two_lines[2]]
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text_events": only_captions}))
    measures = formatprov.measure(video)
    assert measures["hook_text"] is True  # undertexten börjar före 3 s
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        None, None, None)


def test_a_hook_line_that_ocr_reads_in_two_ways_is_counted_once() -> None:
    """Prov 2026-11-29: OCR läste samma rad som WAIT FOR IT och sedan WAITFOR IT. Det gav 5 ord."""
    events = [
        {"kind": "title", "start": 0.0, "end": 2.0, "text": "WAIT FOR IT",
         "box": {"y0": 0.125, "y1": 0.175}},
        {"kind": "title", "start": 2.0, "end": 3.0, "text": "WAITFOR IT",
         "box": {"y0": 0.126, "y1": 0.174}},
    ]
    measures = formatprov.pick({**RAW, "text_events": events})
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        3.0, "top", 3)


def test_the_hook_is_only_the_largest_text_and_not_the_streams_own_text() -> None:
    """Fynd från del F 2026-11-29: streamens chatt och HUD räknades in i hooken (22 ord där rubriken har
    7, och tiden blev hela klippet). Hooken är den största texten, med sina rader."""
    events = [
        {"kind": "title", "start": 0.2, "end": 4.5, "text": "HE DID NOT SEE",
         "box": {"y0": 0.110, "y1": 0.150}},
        {"kind": "title", "start": 0.2, "end": 4.5, "text": "THAT ONE COMING",
         "box": {"y0": 0.155, "y1": 0.195}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "xqcfan22 no way he did that",
         "box": {"y0": 0.400, "y1": 0.422}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "mod_anna clip it clip it",
         "box": {"y0": 0.426, "y1": 0.448}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "AMMO 24 of 90",
         "box": {"y0": 0.530, "y1": 0.552}},
    ]
    measures = formatprov.pick({**RAW, "text_events": events})
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        4.3, "top", 7)


def test_a_smaller_line_next_to_the_hook_is_not_part_of_it() -> None:
    """En rad som är mycket mindre än rubriken hör inte till den, också när den står precis under."""
    events = [
        {"kind": "title", "start": 0.0, "end": 3.0, "text": "WAIT FOR IT",
         "box": {"y0": 0.130, "y1": 0.180}},
        {"kind": "text", "start": 0.0, "end": 24.0, "text": "follow for more clips every day",
         "box": {"y0": 0.190, "y1": 0.212}},
    ]
    measures = formatprov.pick({**RAW, "text_events": events})
    assert (measures["hook_seconds"], measures["hook_words"]) == (3.0, 3)


def test_small_text_is_not_a_hook_when_the_clip_has_no_large_text() -> None:
    """Prov 2026-11-29 (klipp R1): utan egen rubrik blev streamens chatt den största texten och räknades
    som en hook på 11 ord i 26 s. Chatten var 2,5 % av bildens höjd, en hook på 64 px är 4 %."""
    chat = [
        {"kind": "text", "start": 0.0, "end": 26.0, "text": "xqcfan22 no way he did that",
         "box": {"y0": 0.3906, "y1": 0.4167}},
        {"kind": "text", "start": 0.0, "end": 26.0, "text": "mod_anna clip it clip it",
         "box": {"y0": 0.4177, "y1": 0.4427}},
    ]
    measures = formatprov.pick({**RAW, "text_events": chat})
    assert (measures["hook_seconds"], measures["hook_position"], measures["hook_words"]) == (
        None, None, None)
    large_enough = [{"kind": "text", "start": 0.0, "end": 3.0, "text": "wait for it",
                     "box": {"y0": 0.130, "y1": 0.162}}]
    assert formatprov.pick({**RAW, "text_events": large_enough + chat})["hook_words"] == 3


def test_measure_raises_runtime_error_on_timeout(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_with_the_error_text_when_measure_py_fails(
    video, monkeypatch
) -> None:
    monkeypatch.setattr(subprocess, "run", fake_measure(returncode=1))
    with pytest.raises(RuntimeError, match="boom in measure"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_without_measures_json(video, monkeypatch) -> None:
    monkeypatch.setattr(subprocess, "run", fake_measure(raw=None))
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_measures_json_is_broken(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        (Path(cmd[3]) / "measures.json").write_text("{halv", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_the_program_cannot_start(video, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise OSError("ingen python")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="ingen python"):
        formatprov.measure(video)


def test_measure_raises_runtime_error_when_the_video_is_missing(tmp_path, monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(subprocess, "run", fake_measure(calls=calls))
    with pytest.raises(RuntimeError, match="finns inte"):
        formatprov.measure(tmp_path / "saknas.mp4")
    assert calls == []


def test_distance_is_zero_and_score_100_when_the_clip_follows_the_mall() -> None:
    result = formatprov.distance(GOOD, make_mall())
    assert result["parts"] == {"length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    assert result["score"] == 100
    assert result["notes"] == []


def test_length_inside_the_span_is_zero_and_grows_with_the_gap_outside() -> None:
    def length(seconds: float) -> float:
        return formatprov.distance({**GOOD, "length_s": seconds}, make_mall())["parts"]["length"]

    assert length(20) == length(30) == 0.0
    assert 0 < length(33) < length(40) < 1.0
    assert 0 < length(18) < length(14) < 1.0
    assert length(9) == length(60) == 1.0  # mer än halva gränsen bort räknas som helt fel


def test_hook_is_wrong_when_the_mall_has_a_hook_and_the_clip_only_has_captions() -> None:
    """hook_text är sann också av undertext före 3 s, så den räcker inte som hook."""
    result = formatprov.distance({**GOOD, **NO_HOOK}, make_mall())
    assert result["parts"]["hook"] == 1.0
    assert result["score"] == 100 - formatprov.WEIGHTS["hook"]
    assert any("hook" in note.lower() for note in result["notes"])


def test_a_hook_that_is_there_but_too_long_or_too_wordy_costs_at_most_half() -> None:
    def hook(**changes) -> float:
        return formatprov.distance({**GOOD, **changes}, make_mall())["parts"]["hook"]

    assert hook(hook_seconds=3.25) == 0.0  # measure.py läser texten 4 gånger i sekunden
    assert 0 < hook(hook_seconds=5.0) < hook(hook_seconds=24.0) == 0.25
    assert hook(hook_words=4) == 0.0
    assert 0 < hook(hook_words=6) < hook(hook_words=9) == 0.25
    assert hook(hook_seconds=24.0, hook_words=9) == 0.5


def test_a_hook_that_stays_the_whole_clip_is_compared_with_the_clips_own_length() -> None:
    """hook.seconds lika med length_s[1] betyder att hooken står kvar hela klippet (del F). Ett klipp
    på 22 s med hooken kvar i 22 s följer då mallen, fast mallen säger 44."""
    mall = make_mall(length_s=[22, 44], hook={"seconds": 44, "position": "top", "max_words": 16,
                                         "style": "sans"})

    def hook(length: float, shown: float) -> dict:
        return formatprov.distance({**GOOD, "length_s": length, "hook_seconds": shown}, mall)

    assert hook(22.4, 22.4)["parts"]["hook"] == 0.0
    assert hook(43.2, 43.0)["parts"]["hook"] == 0.0
    half = hook(40.0, 20.0)
    assert half["parts"]["hook"] == 0.12  # en fjärdedel av (20 - 0,5) / 40
    assert half["notes"] == ["Hooken visas 20 s, mallen vill ha hela klippet (40 s)."]
    assert hook(40.0, 20.0)["parts"]["hook"] < hook(40.0, 4.0)["parts"]["hook"] <= 0.25


def test_a_mall_without_hook_wants_no_hook_also_when_it_has_captions() -> None:
    mall = make_mall(hook={"seconds": 0})
    with_hook = formatprov.distance(GOOD, mall)
    assert with_hook["parts"]["hook"] == 1.0
    assert any("hook" in note.lower() for note in with_hook["notes"])
    assert formatprov.distance({**GOOD, **NO_HOOK}, mall)["parts"]["hook"] == 0.0


def test_captions_distance_follows_words_per_chunk() -> None:
    def captions(words: float | None) -> float:
        return formatprov.distance({**GOOD, "caption_words": words}, make_mall())["parts"]["captions"]

    assert captions(2) == 0.0
    assert 0 < captions(3) < captions(4) == 0.6  # dubbelt så många ord: ordens hela andel
    assert captions(1) == captions(3)
    assert captions(7) == 0.6
    assert captions(None) == 1.0  # mallen har undertext, klippet har ingen


def test_captions_in_the_wrong_case_cost_a_quarter_of_words_and_case() -> None:
    lower = {**GOOD, "caption_caps": False}
    assert formatprov.distance(lower, make_mall())["parts"]["captions"] == 0.25
    unknown = {**GOOD, "caption_caps": None}
    assert formatprov.distance(unknown, make_mall())["parts"]["captions"] == 0.0


def test_caption_size_may_differ_a_little_and_costs_at_most_a_fifth() -> None:
    def captions(size: float | None) -> float:
        return formatprov.distance({**GOOD, "caption_size_px": size}, make_mall())["parts"]["captions"]

    assert captions(45) == captions(41) == captions(49) == 0.0  # inom 10 procent
    assert 0 < captions(56) < captions(68) == 0.2  # hälften större eller mer är helt fel
    assert 0 < captions(34) < captions(22) == 0.2
    assert captions(None) == 0.0
    result = formatprov.distance({**GOOD, "caption_size_px": 68}, make_mall())
    assert result["notes"] == ["Undertextens versalhöjd är 68 px, mallen vill ha 45 px."]


def test_caption_size_is_not_judged_when_the_case_differs_from_the_mall() -> None:
    """Prov 2026-11-29: samma typsnitt på 64 px mättes till 45 px i versaler och 62 px i gemener.
    measure.py mäter versalhöjden på två sätt, så talen går bara att jämföra i samma stil."""
    lower = {**GOOD, "caption_caps": False, "caption_size_px": 62}
    result = formatprov.distance(lower, make_mall())
    assert result["parts"]["captions"] == 0.25  # bara versalerna är fel, av det som går att bedöma
    assert result["notes"] == ["Undertexten ska vara i versaler."]


def test_captions_with_everything_wrong_are_fully_wrong() -> None:
    wrong = {**GOOD, "caption_words": 7.0, "caption_size_px": 90}
    assert formatprov.distance(wrong, make_mall())["parts"]["captions"] == 0.8
    wrong_case = {**GOOD, "caption_words": 7.0, "caption_caps": False}
    result = formatprov.distance(wrong_case, make_mall())
    assert result["parts"]["captions"] == 1.0
    assert result["score"] == 100 - formatprov.WEIGHTS["captions"]


def test_position_is_the_mean_of_how_far_the_captions_and_the_hook_are_from_their_place() -> None:
    def position(captions: str | None, hook: str | None = "top") -> float | None:
        measures = {**GOOD, "caption_position": captions, "hook_position": hook}
        return formatprov.distance(measures, make_mall())["parts"]["position"]

    assert position("bottom") == 0.0
    assert position("middle") == 0.25  # undertexten ett steg bort, hooken rätt
    assert position("top") == 0.5
    assert position("bottom", "middle") == 0.25
    assert position("top", "bottom") == 1.0
    # en text som saknas har ingen plats: den kostar i sin egen del, inte här
    assert position(None) == 0.0
    assert position("top", None) == 1.0
    assert position("bottom", None) == 0.0
    assert position(None, None) is None


def test_a_clip_that_differs_in_every_part_gets_score_0() -> None:
    bad = {**GOOD, **NO_HOOK, "length_s": 9.0, "caption_words": 7.0, "caption_caps": False,
           "caption_size_px": 90, "caption_position": "top"}
    result = formatprov.distance(bad, make_mall())
    assert result["parts"] == {"length": 1.0, "hook": 1.0, "captions": 1.0, "position": 1.0}
    assert result["score"] == 0
    assert len(result["notes"]) == 5  # längd, hook, ord per bit, versaler, plats


def test_one_wrong_part_costs_its_weight() -> None:
    assert sum(formatprov.WEIGHTS.values()) == 100
    for part, measures in {
        "length": {**GOOD, "length_s": 60.0},
        "hook": {**GOOD, **NO_HOOK},
        "captions": {**GOOD, "caption_words": 7.0, "caption_caps": False, "caption_size_px": 90},
        "position": {**GOOD, "caption_position": "top", "hook_position": "bottom"},
    }.items():
        assert formatprov.distance(measures, make_mall())["score"] == 100 - formatprov.WEIGHTS[part]


def test_a_mall_without_captions_wants_no_captions_and_judges_only_the_hook_position() -> None:
    mall = make_mall(captions={"words_per_chunk": 0})
    assert formatprov.distance({**GOOD, **NO_CAPTIONS}, mall)["parts"] == {
        "length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    with_captions = formatprov.distance({**GOOD, "caption_position": "top"}, mall)
    assert with_captions["parts"] == {"length": 0.0, "hook": 0.0, "captions": 1.0, "position": 0.0}
    assert with_captions["notes"] == ["Klippet har undertext, mallen har ingen."]
    assert with_captions["score"] == 100 - formatprov.WEIGHTS["captions"]


def test_the_hook_is_not_judged_when_the_campaign_says_no_to_a_hook() -> None:
    """Kampanjen går före mallen om rubriken (formatrender.hook_seconds): med hook_text av renderas ingen
    rubrik, och då ska den inte kosta 25 poäng mot en mall som har en."""
    no_hook = Profile(name="prov", streamer="x", hook_text=False)
    measures = {**GOOD, **NO_HOOK}
    result = formatprov.distance(measures, make_mall(), no_hook)
    assert result["parts"] == {"length": 0.0, "hook": None, "captions": 0.0, "position": 0.0}
    assert (result["score"], result["notes"]) == (100, [])
    wrong_captions = {**measures, "caption_words": 7.0, "caption_caps": False}
    assert formatprov.distance(wrong_captions, make_mall(), no_hook)["score"] == 60  # 30 av 75
    assert formatprov.distance(GOOD, make_mall(), no_hook)["parts"]["hook"] is None  # inte heller en hook som finns
    allowed = Profile(name="prov", streamer="x")
    assert formatprov.distance(measures, make_mall(), allowed)["parts"]["hook"] == 1.0
    assert formatprov.distance(measures, make_mall())["parts"]["hook"] == 1.0


def test_check_passes_the_profile_on_to_distance(video, monkeypatch) -> None:
    raw = {**RAW, "text_events": []}
    monkeypatch.setattr(subprocess, "run", fake_measure(raw))
    result = formatprov.check(video, make_mall(), Profile(name="prov", streamer="x", hook_text=False))
    assert result["parts"]["hook"] is None
    assert result["score"] == 100


ONLY_HOOK = {"captions": {"words_per_chunk": 0}}  # rubriken är mallens enda text
NO_TEXT = {**GOOD, **NO_HOOK, "caption_words": None, "caption_position": None, "caption_caps": None,
           "caption_size_px": None, "caption_hold_s": None}


def test_a_format_the_campaign_blocks_scores_0_with_the_reason_as_the_only_note() -> None:
    """formatrender.blocked: ett format där rubriken är den enda texten går inte att göra för en kampanj
    som inte visar rubrik. Utan spärren bedöms ingen textdel, och ett klipp utan text får 100."""
    no_hook = Profile(name="prov", streamer="x", hook_text=False)
    result = formatprov.distance(NO_TEXT, make_mall(**ONLY_HOOK), no_hook)
    assert result["score"] == 0
    assert result["notes"] == ["Formatet Prov bygger på en rubrik i bilden, men kampanjen prov visar ingen rubrik."]
    assert result["parts"] == {"length": 0.0, "hook": None, "captions": 0.0, "position": None}
    assert formatprov.distance(GOOD, make_mall(**ONLY_HOOK), no_hook)["score"] == 0  # också med text i klippet
    assert formatprov.distance(NO_TEXT, make_mall(), no_hook)["score"] > 0  # mallen har undertext: går att göra
    allowed = Profile(name="prov", streamer="x")
    with_hook = {**NO_TEXT, **{key: GOOD[key] for key in NO_HOOK}}
    assert formatprov.distance(with_hook, make_mall(**ONLY_HOOK), allowed)["score"] == 100
    assert formatprov.distance(with_hook, make_mall(**ONLY_HOOK))["score"] == 100  # utan kampanj: ingen spärr


def test_a_landscape_clip_of_a_blocked_format_gets_both_reasons() -> None:
    no_hook = Profile(name="prov", streamer="x", hook_text=False)
    result = formatprov.distance({**NO_TEXT, "width": 1920, "height": 1080}, make_mall(**ONLY_HOOK), no_hook)
    assert result["score"] == 0
    assert result["notes"] == [
        "Klippet är liggande (1920x1080). Mallarna gäller stående klipp.",
        "Formatet Prov bygger på en rubrik i bilden, men kampanjen prov visar ingen rubrik.",
    ]


def test_check_gives_0_for_a_blocked_format(video, monkeypatch) -> None:
    monkeypatch.setattr(subprocess, "run", fake_measure({**RAW, "text": {}, "text_events": []}))
    result = formatprov.check(video, make_mall(**ONLY_HOOK), Profile(name="prov", streamer="x", hook_text=False))
    assert result["score"] == 0
    assert result["notes"] == ["Formatet Prov bygger på en rubrik i bilden, men kampanjen prov visar ingen rubrik."]


@pytest.mark.parametrize(
    ("name", "blocked"),
    [("rubrik-over-bilden", True), ("text-pa-bilden", True), ("rubrik-och-ordtext", False), ("ett-ord-i-taget", False)],
)
def test_a_timmy_clip_without_text_scores_0_against_the_formats_timmy_cannot_make(name, blocked) -> None:
    """Kampanjen skiimasktimmy visar ingen rubrik. De två format där rubriken är den enda texten gav 100
    för ett klipp utan text, fast formatet inte går att göra för kampanjen."""
    from campaign import formatmall
    from campaign.profile import load_profile

    mall = formatmall.load(name)
    timmy = load_profile("skiimasktimmy", FORMAT.parent / "profiles")
    result = formatprov.distance({**NO_TEXT, "length_s": sum(mall.length_s) / 2}, mall, timmy)
    reason = f"Formatet {mall.title} bygger på en rubrik i bilden, men kampanjen skiimasktimmy visar ingen rubrik."
    assert (result["score"] == 0, result["notes"] == [reason]) == (blocked, blocked)


def test_a_landscape_clip_scores_0_and_a_portrait_clip_is_judged_as_usual() -> None:
    """Mallarna är stående klipp. Ett liggande klipp fick 90 mot rubrik-over-bilden (klipp 1 i
    matningar.json), eftersom delarna inte ser bildens form. Vikterna och delarna ändras inte."""
    landscape = formatprov.distance({**GOOD, "width": 1920, "height": 1080}, make_mall())
    assert landscape["score"] == 0
    assert landscape["parts"] == {"length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    assert landscape["notes"] == ["Klippet är liggande (1920x1080). Mallarna gäller stående klipp."]
    portrait = formatprov.distance({**GOOD, "width": 1080, "height": 1920}, make_mall())
    assert (portrait["score"], portrait["notes"]) == (100, [])
    square = formatprov.distance({**GOOD, "width": 1080, "height": 1080}, make_mall())
    assert square["score"] == 100  # bara bredare än högt spärras
    unknown = formatprov.distance({**GOOD, "width": None, "height": None}, make_mall())
    assert unknown["score"] == 100  # äldre mätningar saknar bildens storlek


def test_a_mall_that_says_nothing_about_position_skips_the_part_and_shares_its_weight() -> None:
    mall = make_mall(hook={"seconds": 0}, captions={"words_per_chunk": 0})
    clean = {**GOOD, **NO_HOOK, **NO_CAPTIONS}
    result = formatprov.distance(clean, mall)
    assert result["parts"]["position"] is None
    assert result["score"] == 100
    too_long = formatprov.distance({**clean, "length_s": 60.0}, mall)
    assert too_long["score"] == round(100 * (1 - 25 / 80))


def test_check_measures_the_video_and_gives_the_distance(video, monkeypatch) -> None:
    monkeypatch.setattr(subprocess, "run", fake_measure())
    result = formatprov.check(video, make_mall())
    assert result["measures"] == GOOD
    assert result["score"] == 100
    assert set(result["parts"]) == {"length", "hook", "captions", "position"}


def test_check_counts_a_title_that_stands_still_as_the_hook(video, monkeypatch) -> None:
    """measure.py läser en rubrik som står still som undertext som hålls länge. check räknar den som
    klippets hook, på samma sätt som mallen byggdes (formatmall.title_as_hook)."""
    still = {"words_per_caption_median": 11.0, "y_centre_pct": 12.0, "all_caps_pct": 0.0,
             "approx_cap_height_px_at_1080w": 38, "hold_median_s": 24.0}
    raw = {**RAW, "text": {"captions": still}, "text_events": []}
    mall = make_mall(hook={"seconds": 24, "position": "top", "max_words": 16, "style": "sans"},
                captions={"words_per_chunk": 0, "position": "bottom", "caps": False, "size_px": 0})
    monkeypatch.setattr(subprocess, "run", fake_measure(raw))
    result = formatprov.check(video, mall)
    assert result["parts"] == {"length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    assert result["score"] == 100
    judged = result["measures"]  # mätvärdena som betyget räknades på
    assert (judged["hook_seconds"], judged["hook_words"], judged["hook_position"]) == (24.0, 11, "top")
    assert judged["caption_words"] is None


# ---------------------------------------------------------------- kampanjens fasta text döljs före mätningen
BLUE = 100  # ungefärligt ljus i testklippets blå bild; en dold ruta är svart


def _plain_clip(path: Path) -> Path:
    """En sekund enfärgad bild i 1080x1920, utan ljud."""
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-t", "1", "-i", "color=c=0x3f8fdf:s=1080x1920:r=10",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _overlay(path: Path, box: str) -> Path:
    """En genomskinlig overlay i 1080x1920 med en täckande vit ruta (ffmpeg drawbox)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920,format=rgba",
         "-vf", f"drawbox={box}:color=white@1.0:replace=1", "-frames:v", "1", str(path)], check=True)
    return path


def _light(video: Path, x: int, y: int) -> float:
    """Medelljuset (0–255) i 16x16 px runt punkten i klippets första bild."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-frames:v", "1",
         "-vf", f"crop=16:16:{x - 8}:{y - 8},format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True).stdout
    return sum(raw) / len(raw)


@pytest.fixture
def measured(monkeypatch, tmp_path) -> dict:
    """check mäter inte på riktigt: sparar vilken fil som mättes och ljuset i några punkter i den."""
    seen: dict = {"points": [], "light": {}}

    def measure(path: Path) -> dict:
        seen["path"] = Path(path)
        seen["light"] = {point: _light(path, *point) for point in seen["points"]}
        return GOOD

    monkeypatch.setattr(formatprov, "measure", measure)
    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    return seen


def _hidden_and_shown(seen: dict) -> tuple[list, list]:
    hidden = [point for point, light in seen["light"].items() if light < 30]
    shown = [point for point, light in seen["light"].items() if light > BLUE - 40]
    assert len(hidden) + len(shown) == len(seen["points"])
    return hidden, shown


@needs_ffmpeg
def test_check_hides_the_campaign_text_at_the_top_before_measuring(tmp_path, measured) -> None:
    """Kampanjens vita text ritas på safe_top (134 px) och hooken börjar 73 px under den (finish.py).
    Texten döljs på en kopia. Hookens och undertextens plats rörs inte, och inte originalet."""
    video = _plain_clip(tmp_path / "klipp.mp4")
    before = video.read_bytes()
    profile = Profile(name="prov", streamer="x", text="twitch.tv/x", text_required=True)
    measured["points"] = [(540, 160), (60, 160), (540, 100), (540, 225), (540, 1500)]
    result = formatprov.check(video, make_mall(), profile)
    assert _hidden_and_shown(measured) == ([(540, 160), (60, 160)], [(540, 100), (540, 225), (540, 1500)])
    assert measured["path"] != video and not measured["path"].exists()  # kopian raderas
    assert video.read_bytes() == before
    assert result["measures"] == GOOD


@needs_ffmpeg
def test_check_hides_the_campaign_text_at_the_bottom(tmp_path, measured) -> None:
    """Nere slutar texten vid safe_bottom: 1920 - 384 = 1536 px."""
    profile = Profile(name="prov", streamer="x", text="twitch.tv/x", text_position="bottom")
    measured["points"] = [(540, 1500), (540, 1440), (540, 1560), (540, 160)]
    formatprov.check(_plain_clip(tmp_path / "klipp.mp4"), make_mall(), profile)
    assert _hidden_and_shown(measured) == ([(540, 1500)], [(540, 1440), (540, 1560), (540, 160)])


@needs_ffmpeg
def test_check_hides_the_overlays_text_and_not_the_white_text_it_replaces(tmp_path, measured) -> None:
    """Med en overlay ritas inte den vita texten (finish.py): overlayen har redan kanalens text. Då döljs
    overlayens täckande del, här en remsa på rad 300–380 och kolumn 200–880."""
    _overlay(tmp_path / "overlays" / "prov.png", "x=200:y=300:w=680:h=80:t=fill")
    profile = Profile(name="prov", streamer="x", text="twitch.tv/x", overlay_file="overlays/prov.png")
    measured["points"] = [(540, 340), (230, 340), (100, 340), (540, 260), (540, 420), (540, 160)]
    formatprov.check(_plain_clip(tmp_path / "klipp.mp4"), make_mall(), profile)
    assert _hidden_and_shown(measured) == (
        [(540, 340), (230, 340)], [(100, 340), (540, 260), (540, 420), (540, 160)])


@needs_ffmpeg
@pytest.mark.parametrize("box", ["x=0:y=0:w=1080:h=1920:t=20", "x=0:y=0:w=1080:h=1:t=fill"],
                         ids=["en ram runt hela bilden", "en nästan tom overlay"])
def test_check_measures_the_clip_as_it_is_when_the_overlay_has_no_text_band(tmp_path, measured, box) -> None:
    """En ram runt hela bilden är inget textband: att dölja den skulle dölja hela klippet."""
    _overlay(tmp_path / "overlays" / "prov.png", box)
    video = _plain_clip(tmp_path / "klipp.mp4")
    formatprov.check(video, make_mall(), Profile(name="prov", streamer="x", overlay_file="overlays/prov.png"))
    assert measured["path"] == video


def test_check_measures_the_clip_as_it_is_without_campaign_text(video, measured) -> None:
    formatprov.check(video, make_mall(), Profile(name="prov", streamer="x"))
    assert measured["path"] == video
    formatprov.check(video, make_mall())
    assert measured["path"] == video


# ---------------------------------------------------------------- den riktiga measure.py
FONT = HOOK_FONTS["sans"]
SPOKEN = "OKAY SO WE GO IN THROUGH THE DOOR ON THE LEFT AND THEN UP THE STAIRS THE KEY SHOULD BE".split()
# Mätningen tar cirka en minut, och rapidocr hämtar sina modeller första gången. Körs med KLIPP_SLOW=1.
real_measure = pytest.mark.skipif(os.environ.get("KLIPP_SLOW") != "1", reason="kör med KLIPP_SLOW=1")


def _draw(line: str, size: int, y: int, shown: str = "") -> str:
    on = f":enable='{shown}'" if shown else ""
    return (f"drawtext=fontfile={FONT}:text='{line}':fontsize={size}:fontcolor=white:borderw=4:"
            f"bordercolor=black:x=(w-text_w)/2:y={y}{on}")


def _campaign_clip(path: Path, campaign_text: str, seconds: int = 8) -> Path:
    """Ett klipp utan ljud med texterna där finish.py ritar dem: kampanjens vita text på safe_top hela
    klippet, hooken WAIT FOR IT under den i 3 s och undertext med två ord i versaler nere. Ett hårt klipp
    i mitten."""
    top = int(1920 * 0.07)
    chunks = [" ".join(SPOKEN[i:i + 2]) for i in range(0, len(SPOKEN), 2)]
    step = seconds / len(chunks)
    draws = [_draw(campaign_text.replace(":", "\\:"), 46, top), _draw("WAIT FOR IT", 64, top + 73, "lt(t,3)")]
    draws += [_draw(chunk, 64, 1480, f"between(t,{i * step:.3f},{(i + 1) * step - 0.001:.3f})")
              for i, chunk in enumerate(chunks)]
    colours = [arg for colour in ("0x1f3a5f", "0x5f1f3a")
               for arg in ("-f", "lavfi", "-t", str(seconds / 2), "-i", f"color=c={colour}:s=1080x1920:r=30")]
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *colours,
         "-filter_complex", f"[0:v][1:v]concat=n=2:v=1:a=0,{','.join(draws)}",
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@pytest.mark.slow
@real_measure
@needs_ffmpeg
def test_a_clip_with_the_campaigns_fixed_text_follows_the_mall_when_measured_for_real(
    tmp_path, monkeypatch
) -> None:
    """Granskningen 2026-11-29: kampanjens text mättes som undertext, och ett rätt renderat klipp fick 61.
    Samma klipp utan döljningen fick 50 här: texten och hooken lästes som en bit undertext uppe."""
    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    video = _campaign_clip(tmp_path / "klipp.mp4", "twitch.tv/skiimasktimmy")
    profile = Profile(name="prov", streamer="x", text="twitch.tv/skiimasktimmy", hook_text=True)
    result = formatprov.check(video, make_mall(length_s=(6, 10)), profile)
    measures = result["measures"]
    assert (measures["hook_seconds"], measures["hook_words"], measures["hook_position"]) == (3.0, 3, "top")
    assert (measures["caption_words"], measures["caption_position"], measures["caption_caps"]) == (
        2.0, "bottom", True)
    assert result["parts"] == {"length": 0.0, "hook": 0.0, "captions": 0.0, "position": 0.0}
    assert result["score"] == 100


# ---------------------------------------------------------------- källklippen mot de riktiga mallarna
FORMAT = Path(__file__).resolve().parent.parent / "format"
ALL_CLIPS = json.loads((FORMAT / "matningar.json").read_text(encoding="utf-8"))["clips"]
SOURCE_CLIPS = [clip for clip in ALL_CLIPS if clip["format"]]
OWN_SCORE = 80  # ett källklipp ska få minst så mycket mot sin egen mall
MARGIN = 10  # och minst så mycket lägre mot varje annan mall
# Ett källklipp som skiljer sig från sin egen mall i tre saker. Betyget säger det, och det är inte ett fel
# i distance. Testet säger till (strict) när mallen eller klippets format ändras så att kravet hålls.
BELOW_OWN_SCORE = {
    "https://www.youtube.com/watch?v=eFDqyeWubuQ": "rubrik-och-ordtext: rubriken står kvar hela klippet "
    "(mallen 4,3 s), ett ord per bit (mallen 2) och gemener (mallen versaler): betyg 75",
}
CLOSER_TO_ANOTHER: dict[str, str] = {}


def _source_clips(known: dict[str, str]) -> list:
    return [
        pytest.param(
            clip,
            id=f"{clip['format']}:{clip['url'].rstrip('/').rsplit('/', 1)[-1]}",
            marks=[pytest.mark.xfail(strict=True, reason=known[clip["url"]])] if clip["url"] in known else [],
        )
        for clip in SOURCE_CLIPS
    ]


def _scores(clip: dict, video: Path, monkeypatch) -> dict[str, int]:
    """Betyget mot varje mall i format/, som check räknar det. Mätningen kommer från matningar.json."""
    from campaign import formatmall

    monkeypatch.setattr(formatprov, "measure", lambda path: clip["measures"])
    return {mall.name: formatprov.check(video, mall)["score"] for mall in formatmall.all_malls()}


def test_the_fixture_has_source_clips_for_every_mall() -> None:
    from campaign import formatmall

    assert {clip["format"] for clip in SOURCE_CLIPS} == {mall.name for mall in formatmall.all_malls()}


@pytest.mark.parametrize("name", sorted(path.stem for path in FORMAT.glob("*.yaml")))
def test_the_mall_file_is_what_from_measures_builds_from_the_measured_clips(name) -> None:
    """format/<namn>.yaml byggs av klippen med det formatet i matningar.json, med flest visningar först.
    title och why skrivs för hand och jämförs inte. Ändras ett klipp eller en mätning ska mallen byggas om."""
    from campaign import formatmall

    clips = sorted((c for c in SOURCE_CLIPS if c["format"] == name), key=lambda c: -c["views"])
    built = asdict(formatmall.from_measures(name, [c["measures"] for c in clips], clips))
    saved = asdict(formatmall.load(name))
    by_hand = ("title", "why")
    assert {k: v for k, v in saved.items() if k not in by_hand} == {
        k: v for k, v in built.items() if k not in by_hand}


@pytest.mark.parametrize("clip", _source_clips(BELOW_OWN_SCORE))
def test_a_source_clip_scores_high_against_its_own_mall(clip, video, monkeypatch) -> None:
    assert _scores(clip, video, monkeypatch)[clip["format"]] >= OWN_SCORE


@pytest.mark.parametrize("clip", _source_clips(CLOSER_TO_ANOTHER))
def test_a_source_clip_scores_clearly_lower_against_the_other_malls(clip, video, monkeypatch) -> None:
    scores = _scores(clip, video, monkeypatch)
    own = scores.pop(clip["format"])
    assert max(scores.values()) <= own - MARGIN


LANDSCAPE = [clip for clip in ALL_CLIPS if clip["platform"] == "x"]


def test_the_fixture_has_the_two_landscape_clips_from_x() -> None:
    assert len(LANDSCAPE) == 2
    assert all(clip["format"] is None for clip in LANDSCAPE)


@pytest.mark.parametrize("clip", LANDSCAPE, ids=lambda clip: clip["url"].rsplit("/", 1)[-1])
def test_a_landscape_clip_from_x_scores_0_against_every_mall(clip, video, monkeypatch) -> None:
    assert set(_scores(clip, video, monkeypatch).values()) == {0}
