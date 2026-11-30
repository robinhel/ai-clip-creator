"""Formatprov, betyget: distance mot en mall, check med kampanjen, och källklippen i format/matningar.json
mot de riktiga mallarna."""

from __future__ import annotations

import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from campaign import formatprov
from campaign.profile import Profile

from .formatprov_data import (
    ALL_CLIPS,
    BELOW_OWN_SCORE,
    CLOSER_TO_ANOTHER,
    FORMAT,
    GOOD,
    MARGIN,
    NO_CAPTIONS,
    NO_HOOK,
    OVER_AND_ON_CLOSE,
    OWN_SCORE,
    RAW,
    SOURCE_CLIPS,
    fake_measure,
    fake_video,
    make_mall,
)


@pytest.fixture
def video(tmp_path: Path) -> Path:
    return fake_video(tmp_path)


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


def test_a_hook_without_the_malls_box_costs_half_of_the_hook() -> None:
    """Granskningen 2026-11-30: rutan bakom rubriken syns tydligast i bild men mättes inte, och
    rubrik-over-bilden (ruta) och text-pa-bilden (ingen ruta) skildes bara med 10 poäng."""
    def hook(box: bool | None, wanted: bool, **changes) -> dict:
        return formatprov.distance({**GOOD, "hook_box": box, **changes}, make_mall(hook={"box": wanted}))

    assert hook(True, True)["parts"]["hook"] == hook(False, False)["parts"]["hook"] == 0.0
    boxed = hook(True, False)
    assert (boxed["parts"]["hook"], boxed["notes"]) == (0.5, ["Hooken står i en ljus ruta, mallen vill ha den utan ruta."])
    bare = hook(False, True)
    assert (bare["parts"]["hook"], bare["notes"]) == (0.5, ["Hooken står inte i en ljus ruta, mallen vill ha en."])
    assert boxed["score"] == 88  # 100 - 25 / 2, avrundat
    assert hook(None, True)["parts"]["hook"] == 0.0  # rutan gick inte att mäta: den bedöms inte
    assert hook(True, False, hook_seconds=24.0, hook_words=9)["parts"]["hook"] == 1.0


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


ONLY_HOOK = {"captions": {"words_per_chunk": 0}}  # rubriken är mallens enda text
NO_TEXT = {**GOOD, **NO_HOOK, **NO_CAPTIONS}


def test_the_length_follows_the_mall_within_the_campaigns_limits() -> None:
    """formatrender.length_s: klippet görs inom kampanjens min och max, så betyget räknar med samma spann."""
    def length(seconds: float, profile: Profile | None) -> float:
        return formatprov.distance({**GOOD, "length_s": seconds}, make_mall(), profile)["parts"]["length"]

    short = Profile(name="prov", streamer="x", max_seconds=25.0)
    assert length(28.0, None) == 0.0
    assert length(28.0, short) > 0
    assert length(24.0, short) == 0.0
    late = Profile(name="prov", streamer="x", min_seconds=22.0)
    assert (length(21.0, None), length(21.0, late) > 0) == (0.0, True)
    note = formatprov.distance({**GOOD, "length_s": 28.0}, make_mall(), short)["notes"]
    assert note == ["Längden är 28 s, mallen vill ha 20–25 s."]


def test_a_hook_the_campaign_requires_is_not_judged_as_a_hook_the_mall_lacks() -> None:
    """formatrender.hook_seconds: kräver kampanjen rubrik (on_screen_text.hook_text: true) visas den i
    finish.HOOK_SECONDS, också när mallen inte har någon. Den ska då inte kosta som en hook mallen saknar."""
    from campaign.finish import HOOK_SECONDS

    required = Profile(name="prov", streamer="x", raw={"on_screen_text": {"hook_text": True}})
    mall = make_mall(hook={"seconds": 0})
    hooked = {**GOOD, "hook_seconds": float(HOOK_SECONDS)}
    assert formatprov.distance(hooked, mall)["parts"]["hook"] == 1.0
    assert formatprov.distance(hooked, mall, Profile(name="prov", streamer="x"))["parts"]["hook"] == 1.0
    result = formatprov.distance(hooked, mall, required)
    assert (result["parts"]["hook"], result["score"]) == (0.0, 100)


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
    blocked = formatprov.check(video, make_mall(**ONLY_HOOK), Profile(name="prov", streamer="x", hook_text=False))
    assert blocked["score"] == 0  # formatet är spärrat för kampanjen
    assert blocked["notes"] == ["Formatet Prov bygger på en rubrik i bilden, men kampanjen prov visar ingen rubrik."]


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
    with_hook = {**GOOD, **NO_CAPTIONS}
    assert formatprov.distance(with_hook, make_mall(**ONLY_HOOK), allowed)["score"] == 100
    assert formatprov.distance(with_hook, make_mall(**ONLY_HOOK))["score"] == 100  # utan kampanj: ingen spärr
    both = formatprov.distance({**NO_TEXT, "width": 1920, "height": 1080}, make_mall(**ONLY_HOOK), no_hook)
    assert both["notes"] == ["Klippet är liggande (1920x1080). Mallarna gäller stående klipp.", result["notes"][0]]


@pytest.mark.parametrize(
    ("name", "blocked"),
    [("rubrik-over-bilden", True), ("text-pa-bilden", True), ("rubrik-och-ordtext", False),
     ("rubrik-kvar-och-ordtext", False), ("ett-ord-i-taget", False)],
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
    assert result["measures"] == {**GOOD, "hook_box": None}  # låtsasvideon har ingen bild att se rutan i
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


def _chunk(i: int, text: str, y0: float = 0.75) -> dict:
    """En bit ordtext som measure.py läser den när rubriken har tagit undertextens band: som title."""
    return {"kind": "title", "start": 0.25 + i * 0.75, "end": 1.0 + i * 0.75, "text": text,
            "box": {"x0": 0.4, "x1": 0.6, "y0": y0, "y1": y0 + 0.042, "h": 0.042}}


def test_check_builds_the_captions_from_the_short_texts_in_one_band_when_the_title_stands_still(
    video, monkeypatch
) -> None:
    """Granskningen 2026-11-30: i rubrik-kvar-och-ordtext läste measure.py rubriken som står kvar som undertext och
    ordtexten som rubriker. Klippet fick 70 med "Undertexten saknas". Undertexten är de korta texterna i ett
    gemensamt band: ord per bit, plats och storlek (0,042 av 1920 px gånger 0,72, som measure.py räknar)."""
    title = {"kind": "caption", "start": 0.0, "end": 24.0, "text": "He did not see that coming",
             "box": {"x0": 0.1, "x1": 0.9, "y0": 0.16, "y1": 0.2, "h": 0.044}}
    words = ["okay so", "we go", "in through", "the door", "on the", "left and", "then up", "the key"]
    sign = {**_chunk(3, "EXIT"), "box": {"x0": 0.1, "x1": 0.2, "y0": 0.5, "y1": 0.53, "h": 0.03}}
    still = {"words_per_caption_median": 6.0, "y_centre_pct": 18.4, "all_caps_pct": 0.0,
             "approx_cap_height_px_at_1080w": 60, "hold_median_s": 24.0}
    raw = {**RAW, "text": {"captions": still},
           "text_events": [title, sign, *(_chunk(i, text) for i, text in enumerate(words))]}
    monkeypatch.setattr(subprocess, "run", fake_measure(raw))
    mall = make_mall(hook={"seconds": 30, "position": "top", "max_words": 11},
                     captions={"words_per_chunk": 2, "position": "bottom", "caps": False, "size_px": 58})
    result = formatprov.check(video, mall)
    judged = result["measures"]
    assert (judged["hook_seconds"], judged["hook_words"], judged["hook_position"]) == (24.0, 6, "top")
    assert (judged["caption_words"], judged["caption_position"], judged["caption_caps"],
            judged["caption_size_px"]) == (2.0, "bottom", False, 58)
    assert (result["parts"]["captions"], result["score"]) == (0.0, 100)
    few = {**raw, "text_events": [title, *(_chunk(i, text) for i, text in enumerate(words[:2]))]}
    monkeypatch.setattr(subprocess, "run", fake_measure(few))
    assert formatprov.check(video, mall)["measures"]["caption_words"] is None  # två texter är inget band
    # text som står samtidigt i samma band (namn över gubbar, HUD) avlöser inte varandra: ingen undertext
    hud = [{**_chunk(0, name), "end": 4.0} for name in ["Ana", "Bo", "Cid", "Dag", "Eva", "Fia"]]
    monkeypatch.setattr(subprocess, "run", fake_measure({**raw, "text_events": [title, *hud]}))
    assert formatprov.check(video, mall)["measures"]["caption_words"] is None
    # fler namn samtidigt högre upp än undertexten har bitar: undertexten vinner ändå
    crowd = [{**_chunk(0, f"Name{i}", 0.4), "end": 4.0} for i in range(10)]
    events = [title, *crowd, *(_chunk(i, text) for i, text in enumerate(words))]
    monkeypatch.setattr(subprocess, "run", fake_measure({**raw, "text_events": events}))
    assert formatprov.check(video, mall)["measures"]["caption_position"] == "bottom"



# ---------------------------------------------------------------- källklippen mot de riktiga mallarna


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


OVER_AND_ON = {"rubrik-over-bilden": "text-pa-bilden", "text-pa-bilden": "rubrik-over-bilden"}


@pytest.mark.parametrize("clip", [p for p in _source_clips(OVER_AND_ON_CLOSE) if p.values[0]["format"] in OVER_AND_ON])
def test_the_box_keeps_rubrik_over_bilden_and_text_pa_bilden_clearly_apart(clip, video, monkeypatch) -> None:
    """Formaten skiljer sig mest i rutan bakom rubriken. Utan den skildes de bara med 10 poäng (klipp 6 och 9)."""
    scores = _scores(clip, video, monkeypatch)
    assert scores[OVER_AND_ON[clip["format"]]] <= scores[clip["format"]] - 2 * MARGIN


@pytest.mark.parametrize("status", ["2123058941253013662", "2123171100314239480"])
def test_a_landscape_clip_from_x_scores_0_against_every_mall(status, video, monkeypatch) -> None:
    (clip,) = (clip for clip in ALL_CLIPS if clip["url"].endswith(f"/status/{status}"))
    assert set(_scores(clip, video, monkeypatch).values()) == {0}
