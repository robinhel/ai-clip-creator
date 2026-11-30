"""Formatmallar: namngivna recept i format/<namn>.yaml, byggda ur mätningar av virala klipp.
Inga riktiga nedladdningar görs här."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
import yaml

from campaign import formatmall
from campaign.formatmall import Mall

FIELDS = ["name", "title", "why", "source_clips", "length_s", "cold_open", "layout", "hook", "captions", "zoom"]
CDN = "https://cdn.contentrewards.com/downloaded-videos/abc"

YAML_TEXT = """
name: rubrik-over-bild
title: Rubrik över bilden
why: Rubriken säger vad klippet visar innan tittaren hinner svepa.
source_clips:
  - {url: "https://cdn.contentrewards.com/downloaded-videos/abc/tiktok_1.mp4", views: 17800, views_per_day: null, outlier: null}
length_s: [14, 31]
cold_open: false
layout: zoom
hook: {seconds: 31.0, position: top, max_words: 9, style: sans}
captions: {words_per_chunk: 3, position: bottom, caps: true, size_px: 58}
zoom: {on_payoff: true, scale: 1.2}
"""


def _write(root: Path, name: str, text: str = YAML_TEXT) -> Path:
    path = root / "format" / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _changed(**changes) -> str:
    data = yaml.safe_load(YAML_TEXT)
    data.update(changes)
    return yaml.safe_dump(data, allow_unicode=True)


def _measure(**changes) -> dict:
    """Ett mätt klipp med kontraktets fält. Ett klipp utan text, klipp och ansikte."""
    base = {"length_s": 20.0, "first_cut_s": None, "cuts_per_min": 0.0, "caption_words": None,
            "caption_position": None, "hook_text": False, "has_face": False, "words_per_min": 120}
    return base | changes


def test_load_reads_every_field_of_the_contract(tmp_path: Path) -> None:
    _write(tmp_path, "rubrik-over-bild")
    mall = formatmall.load("rubrik-over-bild", tmp_path)
    assert mall == Mall(
        name="rubrik-over-bild",
        title="Rubrik över bilden",
        why="Rubriken säger vad klippet visar innan tittaren hinner svepa.",
        source_clips=[{"url": f"{CDN}/tiktok_1.mp4", "views": 17800, "views_per_day": None, "outlier": None}],
        length_s=[14, 31],
        cold_open=False,
        layout="zoom",
        hook={"seconds": 31.0, "position": "top", "max_words": 9, "style": "sans", "box": False},
        captions={"words_per_chunk": 3, "position": "bottom", "caps": True, "size_px": 58, "highlight": False},
        zoom={"on_payoff": True, "scale": 1.2},
    )


def test_load_reads_the_white_box_and_the_coloured_keyword_and_both_are_false_when_missing(tmp_path: Path) -> None:
    """hook.box är en vit ruta bakom rubriken. captions.highlight är ett färgat nyckelord i undertexten."""
    assert formatmall.load("rubrik-over-bild", _write(tmp_path, "rubrik-over-bild").parents[1]).hook["box"] is False
    data = yaml.safe_load(YAML_TEXT)
    data["hook"]["box"] = True
    data["captions"]["highlight"] = True
    _write(tmp_path, "rubrik-over-bild", yaml.safe_dump(data, allow_unicode=True))
    mall = formatmall.load("rubrik-over-bild", tmp_path)
    assert (mall.hook["box"], mall.captions["highlight"]) == (True, True)
    saved = yaml.safe_load(formatmall.save(mall, tmp_path).read_text(encoding="utf-8"))
    assert list(saved["hook"]) == ["seconds", "position", "max_words", "style", "box"]
    assert list(saved["captions"]) == ["words_per_chunk", "position", "caps", "size_px", "highlight"]
    assert formatmall.load("rubrik-over-bild", tmp_path) == mall


@pytest.mark.parametrize(("part", "key"), [("hook", "box"), ("captions", "highlight")])
def test_load_refuses_a_box_or_highlight_that_is_not_true_or_false(tmp_path: Path, part: str, key: str) -> None:
    data = yaml.safe_load(YAML_TEXT)
    data[part][key] = "ja"
    _write(tmp_path, "rubrik-over-bild", yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(ValueError, match=f"{part}.{key}"):
        formatmall.load("rubrik-over-bild", tmp_path)


def test_mall_is_frozen(tmp_path: Path) -> None:
    _write(tmp_path, "rubrik-over-bild")
    mall = formatmall.load("rubrik-over-bild", tmp_path)
    with pytest.raises(FrozenInstanceError):
        mall.layout = "center"  # type: ignore[misc]


def test_save_writes_the_contract_fields_and_load_gives_the_same_mall_back(tmp_path: Path) -> None:
    _write(tmp_path / "källa", "rubrik-over-bild")
    mall = formatmall.load("rubrik-over-bild", tmp_path / "källa")
    path = formatmall.save(mall, tmp_path)
    assert path == tmp_path / "format" / "rubrik-over-bild.yaml"
    assert list(yaml.safe_load(path.read_text(encoding="utf-8"))) == FIELDS
    assert "över" in path.read_text(encoding="utf-8")  # å, ä och ö skrivs som de är
    assert formatmall.load("rubrik-over-bild", tmp_path) == mall


@pytest.mark.parametrize(
    ("changes", "word"),
    [
        ({"layout": "split"}, "layout"),
        ({"hook": {"seconds": 3, "position": "bottom", "max_words": 8, "style": "sans"}}, "hook.position"),
        ({"hook": {"seconds": 3, "position": "top", "max_words": 8, "style": "comic"}}, "hook.style"),
        ({"hook": {"seconds": 3, "position": "top", "max_words": 8}}, "hook.style"),
        ({"captions": {"words_per_chunk": 3, "position": "left", "caps": True, "size_px": 58}}, "captions.position"),
        ({"zoom": {"on_payoff": True}}, "zoom.scale"),
        ({"length_s": [31, 14]}, "length_s"),
        ({"length_s": [14]}, "length_s"),
        ({"name": "ett-annat-namn"}, "name"),
    ],
)
def test_load_names_the_file_and_the_field_that_is_wrong(tmp_path: Path, changes: dict, word: str) -> None:
    _write(tmp_path, "rubrik-over-bild", _changed(**changes))
    with pytest.raises(ValueError, match="format/rubrik-over-bild.yaml") as error:
        formatmall.load("rubrik-over-bild", tmp_path)
    assert word in str(error.value)


@pytest.mark.parametrize(
    ("part", "key", "value"),
    [
        ("hook", "seconds", "abc"),
        ("hook", "seconds", None),
        ("hook", "max_words", "8"),
        ("captions", "words_per_chunk", "two"),
        ("captions", "size_px", True),  # true är inget tal, fast Python räknar bool som int
        ("zoom", "scale", "1.2"),
    ],
)
def test_load_refuses_a_number_field_that_is_not_a_number(tmp_path: Path, part: str, key: str, value) -> None:
    data = yaml.safe_load(YAML_TEXT)
    data[part][key] = value
    _write(tmp_path, "rubrik-over-bild", yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(ValueError, match="format/rubrik-over-bild.yaml") as error:
        formatmall.load("rubrik-over-bild", tmp_path)
    assert f"{part}.{key}" in str(error.value)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cold_open", "no"),
        ("cold_open", 0),
        ("zoom.on_payoff", "yes"),
        ("captions.caps", None),
        ("hook.max_words", 8.5),
        ("hook.max_words", -1),
        ("captions.words_per_chunk", 0.5),
        ("captions.size_px", -10),
        ("captions.size_px", float("inf")),
        ("hook.max_words", float("nan")),
        ("title", ""),
        ("title", 12),
        ("title", "   "),
        ("why", None),
        ("why", 12),
    ],
)
def test_load_refuses_a_wrong_flag_count_or_text(tmp_path: Path, key: str, value) -> None:
    data = yaml.safe_load(YAML_TEXT)
    *parts, last = key.split(".")
    target = data[parts[0]] if parts else data
    target[last] = value
    _write(tmp_path, "rubrik-over-bild", yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(ValueError, match="format/rubrik-over-bild.yaml") as error:
        formatmall.load("rubrik-over-bild", tmp_path)
    assert key in str(error.value)


def test_load_takes_zero_as_a_count_and_an_empty_why(tmp_path: Path) -> None:
    data = yaml.safe_load(YAML_TEXT)
    data["hook"]["max_words"] = 0  # ingen hook-text
    data["captions"]["words_per_chunk"] = 0  # ingen undertext
    data["captions"]["size_px"] = 0
    data["why"] = ""  # from_measures sparar why tom, och en människa skriver den efteråt
    _write(tmp_path, "rubrik-over-bild", yaml.safe_dump(data, allow_unicode=True))
    mall = formatmall.load("rubrik-over-bild", tmp_path)
    assert (mall.hook["max_words"], mall.captions["words_per_chunk"], mall.captions["size_px"]) == (0, 0, 0)


def test_load_says_which_field_is_missing(tmp_path: Path) -> None:
    data = yaml.safe_load(YAML_TEXT)
    del data["why"]
    _write(tmp_path, "rubrik-over-bild", yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(ValueError, match="why"):
        formatmall.load("rubrik-over-bild", tmp_path)


def test_load_refuses_a_path_as_name_and_a_missing_file(tmp_path: Path) -> None:
    _write(tmp_path, "rubrik-over-bild")
    (tmp_path / "hemlig.yaml").write_text(YAML_TEXT, encoding="utf-8")
    with pytest.raises(ValueError, match="enkelt namn"):
        formatmall.load("../hemlig", tmp_path)
    with pytest.raises(ValueError, match="format/finns-inte.yaml"):
        formatmall.load("finns-inte", tmp_path)


def test_all_malls_gives_every_yaml_in_name_order_and_nothing_else(tmp_path: Path) -> None:
    assert formatmall.all_malls(tmp_path) == []  # mappen format/ finns inte än
    assert formatmall.names(tmp_path) == []
    _write(tmp_path, "ren-film", _changed(name="ren-film"))
    _write(tmp_path, "rubrik-over-bild")
    (tmp_path / "format" / "matningar.json").write_text("[]", encoding="utf-8")
    assert [m.name for m in formatmall.all_malls(tmp_path)] == ["ren-film", "rubrik-over-bild"]
    assert formatmall.names(tmp_path) == ["ren-film", "rubrik-over-bild"]


def test_from_measures_takes_length_from_the_shortest_and_longest_clip() -> None:
    measures = [_measure(length_s=14.2), _measure(length_s=30.4), _measure(length_s=21.0)]
    mall = formatmall.from_measures("ren-film", measures, [])
    assert mall.length_s == [14, 31]  # hela sekunder: nedåt för den kortaste, uppåt för den längsta
    assert mall.name == "ren-film"


def test_from_measures_widens_a_narrow_length_span_around_the_median() -> None:
    """Ett eller två klipp ger ett spann på någon sekund, och då förlängs våra klipp in i tystnad för att nå
    mallens kortaste längd. Ett spann smalare än 10 s breddas till 0,75 och 1,25 gånger medianen."""
    one = formatmall.from_measures("a", [_measure(length_s=27.131)], [])
    assert one.length_s == [20, 34]  # 20,3 nedåt och 33,9 uppåt
    two = formatmall.from_measures("a", [_measure(length_s=26.388), _measure(length_s=27.131)], [])
    assert two.length_s == [20, 34]  # medianen 26,76: 20,07 nedåt och 33,4 uppåt


def test_from_measures_leaves_a_length_span_of_ten_seconds_or_more() -> None:
    measures = [_measure(length_s=20.4), _measure(length_s=27.167), _measure(length_s=18.133)]
    assert formatmall.from_measures("a", measures, []).length_s == [18, 28]


def test_from_measures_widening_never_cuts_off_a_measured_clip() -> None:
    """Medianen 10 ger 7 till 13, men ett klipp är 19 s: det längsta mätta klippet ryms alltid."""
    measures = [_measure(length_s=10.0), _measure(length_s=10.0), _measure(length_s=19.0)]
    assert formatmall.from_measures("a", measures, []).length_s == [7, 19]


def test_from_measures_a_hook_that_stays_the_whole_clip_follows_the_widened_span() -> None:
    """hook.seconds lika med length_s[1] betyder hela klippet, också när spannet är breddat."""
    measures = [_measure(length_s=20.0, hook_text=True, hook_seconds=20.0, hook_words=5, hook_position="top")]
    mall = formatmall.from_measures("a", measures, [])
    assert mall.length_s == [15, 25]
    assert mall.hook["seconds"] == 25


def test_from_measures_without_text_cuts_and_faces_gives_a_plain_mall() -> None:
    mall = formatmall.from_measures("ren-film", [_measure(), _measure()], [])
    assert mall.cold_open is False
    assert mall.layout == "center"
    assert mall.hook["seconds"] == 0  # 0 betyder ingen hook-text
    assert mall.captions["words_per_chunk"] == 0  # 0 betyder ingen undertext
    assert mall.zoom == {"on_payoff": False, "scale": 1.0}


def test_from_measures_cold_open_follows_the_typical_first_cut() -> None:
    early = [_measure(first_cut_s=1.2), _measure(first_cut_s=2.9), _measure(first_cut_s=14.0)]
    late = [_measure(first_cut_s=1.2), _measure(first_cut_s=9.0), _measure(first_cut_s=14.0)]
    assert formatmall.from_measures("a", early, []).cold_open is True
    assert formatmall.from_measures("a", late, []).cold_open is False
    # ett klipp utan klipp alls räknas som sent, inte som okänt
    assert formatmall.from_measures("a", [_measure(first_cut_s=1.0), _measure(), _measure()], []).cold_open is False


def test_from_measures_cold_open_seen_in_the_frames_goes_before_the_first_cut() -> None:
    """measure.py ger ibland ett klipp i första bildrutan som ingen har klippt (0,07 s och 0,13 s i de mätta
    klippen). cold_open i mätningen är det som syns i bildrutorna."""
    seen = [_measure(first_cut_s=0.07, cold_open=False), _measure(first_cut_s=0.13, cold_open=False),
            _measure(first_cut_s=1.7)]
    assert formatmall.from_measures("a", seen, []).cold_open is False
    assert formatmall.from_measures("a", [_measure(cold_open=True), _measure()], []).cold_open is False
    assert formatmall.from_measures("a", [_measure(cold_open=True), _measure(first_cut_s=2.0)], []).cold_open is True


def test_from_measures_a_hook_that_leaves_before_the_clip_ends_keeps_its_own_time() -> None:
    measures = [_measure(length_s=30.0, hook_text=True, hook_seconds=30.0, hook_words=5, hook_position="top"),
                _measure(length_s=20.0, hook_text=True, hook_seconds=4.0, hook_words=5, hook_position="top"),
                _measure(length_s=40.0, hook_text=True, hook_seconds=6.0, hook_words=5, hook_position="top")]
    assert formatmall.from_measures("a", measures, []).hook["seconds"] == 6.0


def test_from_measures_layout_is_stacked_when_most_clips_show_a_face() -> None:
    faces = [_measure(has_face=True), _measure(has_face=True), _measure(has_face=False)]
    assert formatmall.from_measures("a", faces, []).layout == "stacked"
    assert formatmall.from_measures("a", faces[1:], []).layout == "center"  # hälften räcker inte
    # en uppmätt layout går före ansiktet
    hinted = [_measure(has_face=True, layout="zoom"), _measure(layout="zoom"), _measure(layout="center")]
    assert formatmall.from_measures("a", hinted, []).layout == "zoom"


def test_from_measures_hook_comes_from_the_clips_that_have_one() -> None:
    measures = [
        _measure(hook_text=True, hook_seconds=4.0, hook_words=6, hook_position="top"),
        _measure(hook_text=True, hook_seconds=20.0, hook_words=9, hook_position="top"),
        _measure(hook_text=True, hook_seconds=6.0, hook_words=4, hook_position="middle"),
        _measure(hook_text=False),
    ]
    hook = formatmall.from_measures("a", measures, []).hook
    assert hook == {"seconds": 6.0, "position": "top", "max_words": 9, "style": "sans", "box": False}


def test_from_measures_hook_uses_the_app_defaults_when_only_hook_text_is_known() -> None:
    hook = formatmall.from_measures("a", [_measure(hook_text=True), _measure(hook_text=True)], []).hook
    assert hook == {"seconds": 3.0, "position": "top", "max_words": 8, "style": "sans", "box": False}


def test_from_measures_box_and_style_of_the_hook_follow_most_clips_that_have_a_hook() -> None:
    """hook_box och hook_style går inte att mäta. De sätts per klipp efter bildrutorna."""
    def hook(**seen) -> dict:
        return _measure(hook_text=True, hook_seconds=4.0, hook_words=5, hook_position="top", **seen)

    measures = [hook(hook_box=True, hook_style="serif"), hook(hook_box=True, hook_style="serif"),
                hook(hook_box=False, hook_style="sans"), _measure(hook_box=False)]
    made = formatmall.from_measures("a", measures, []).hook
    assert (made["box"], made["style"]) == (True, "serif")
    made = formatmall.from_measures("a", [hook(hook_box=True, hook_style="serif"), hook(), hook()], []).hook
    assert (made["box"], made["style"]) == (False, "sans")  # ett klipp av tre räcker inte
    assert formatmall.from_measures("a", [_measure(hook_box=True)], []).hook["box"] is False  # ingen hook, ingen ruta


def test_from_measures_highlight_follows_most_clips_that_have_captions() -> None:
    def captions(**seen) -> dict:
        return _measure(caption_words=2.0, caption_position="bottom", **seen)

    often = [captions(caption_highlight=True), captions(caption_highlight=True), captions(caption_highlight=False),
             _measure()]
    assert formatmall.from_measures("a", often, []).captions["highlight"] is True
    seldom = [captions(caption_highlight=True), captions(), captions()]
    assert formatmall.from_measures("a", seldom, []).captions["highlight"] is False
    assert formatmall.from_measures("a", [_measure(caption_highlight=True)], []).captions["highlight"] is False


def test_from_measures_a_hook_at_the_bottom_is_placed_in_the_middle() -> None:
    """Kontraktet har bara top och middle för hooken."""
    measures = [_measure(hook_text=True, hook_seconds=3.0, hook_words=5, hook_position="bottom")]
    assert formatmall.from_measures("a", measures, []).hook["position"] == "middle"


def test_from_measures_captions_follow_the_clips_with_captions() -> None:
    measures = [
        _measure(caption_words=2.0, caption_position="bottom", caption_caps=True, caption_size_px=50),
        _measure(caption_words=3.0, caption_position="bottom", caption_caps=True, caption_size_px=70),
        _measure(caption_words=5.5, caption_position="middle", caption_caps=False, caption_size_px=58),
        _measure(caption_words=None),
    ]
    captions = formatmall.from_measures("a", measures, []).captions
    assert captions == {"words_per_chunk": 3, "position": "bottom", "caps": True, "size_px": 58,
                        "highlight": False}


def test_from_measures_a_title_that_stays_on_screen_is_the_hook_and_not_captions() -> None:
    """measure.py läser en rubrik som står still i bild som undertext som hålls länge (43, 22 och 9 sekunder i
    de mätta TikTok-klippen). Undertext som följer talet hålls 0,3 till 2 sekunder."""
    measures = [
        _measure(length_s=43.2, caption_words=16.0, caption_hold_s=43.2, caption_position="top", caption_size_px=38),
        _measure(length_s=22.4, caption_words=6.0, caption_hold_s=22.4, caption_position="top", caption_size_px=40),
        _measure(length_s=20.4, caption_words=13.0, caption_hold_s=8.7, caption_position="bottom", caption_size_px=36),
    ]
    mall = formatmall.from_measures("a", measures, [])
    assert mall.captions["words_per_chunk"] == 0
    # två av tre rubriker står kvar hela klippet: då är seconds den längsta längden, alltså hela klippet
    assert mall.hook == {"seconds": 44, "position": "top", "max_words": 16, "style": "sans", "box": False}
    assert mall.hook["seconds"] == mall.length_s[1]


def test_from_measures_a_title_goes_before_other_text_in_the_first_seconds() -> None:
    """En skylt i bilden kan läsas som egen text i början. Rubriken som står still är klippets hook."""
    measures = [_measure(length_s=20.0, caption_words=13.0, caption_hold_s=8.7, caption_position="bottom",
                         hook_text=True, hook_seconds=0.5, hook_words=3, hook_position="top")]
    assert formatmall.from_measures("a", measures, []).hook == {
        "seconds": 8.7, "position": "middle", "max_words": 13, "style": "sans", "box": False}


def test_from_measures_long_sentences_that_follow_the_speech_are_still_captions() -> None:
    """Hela meningar som undertext har många ord per bit men byts ofta (1,4 sekunder i det mätta klippet)."""
    measures = [_measure(caption_words=9.0, caption_hold_s=1.37, caption_position="bottom")]
    mall = formatmall.from_measures("a", measures, [])
    assert mall.captions["words_per_chunk"] == 9
    assert mall.hook["seconds"] == 0


def test_from_measures_does_not_guess_a_title_without_the_hold_time() -> None:
    mall = formatmall.from_measures("a", [_measure(caption_words=16.0, caption_position="top")], [])
    assert mall.captions["words_per_chunk"] == 16
    assert mall.hook["seconds"] == 0


def test_from_measures_when_the_clips_disagree_evenly_the_first_clip_decides() -> None:
    """Klippen ges med flest visningar först. Vid lika följer mallen det första klippet."""
    measures = [_measure(caption_words=1.0, caption_position="middle", caption_caps=True),
                _measure(caption_words=1.0, caption_position="bottom", caption_caps=False)]
    captions = formatmall.from_measures("a", measures, []).captions
    assert (captions["position"], captions["caps"]) == ("middle", True)
    captions = formatmall.from_measures("a", measures[::-1], []).captions
    assert (captions["position"], captions["caps"]) == ("bottom", False)


def test_title_as_hook_moves_a_standing_title_from_captions_to_the_hook() -> None:
    """Provloopen (campaign/formatprov.py) kan köra samma regel på ett mätt klipp före jämförelsen med mallen."""
    standing = _measure(caption_words=6.0, caption_hold_s=22.4, caption_position="top")
    moved = formatmall.title_as_hook(standing)
    assert (moved["hook_seconds"], moved["hook_words"], moved["hook_position"]) == (22.4, 6, "top")
    assert (moved["caption_words"], moved["caption_position"]) == (None, None)
    spoken = _measure(caption_words=2.0, caption_hold_s=0.5, caption_position="bottom")
    assert formatmall.title_as_hook(spoken) == spoken


def test_from_measures_no_captions_when_most_clips_lack_them() -> None:
    measures = [_measure(caption_words=3.0, caption_position="bottom"), _measure(), _measure()]
    assert formatmall.from_measures("a", measures, []).captions["words_per_chunk"] == 0


def test_from_measures_zoom_needs_a_punch_in_in_most_clips() -> None:
    often = [_measure(punch_zoom=1.3), _measure(punch_zoom=1.1), _measure(punch_zoom=1.2), _measure()]
    seldom = [_measure(punch_zoom=1.3), _measure(), _measure()]
    assert formatmall.from_measures("a", often, []).zoom == {"on_payoff": True, "scale": 1.2}
    assert formatmall.from_measures("a", seldom, []).zoom == {"on_payoff": False, "scale": 1.0}


def test_from_measures_a_zoom_out_is_not_a_zoom_on_the_payoff() -> None:
    """measure.py ger skalan 0,69 när bilden zoomar ut i ett klipp. Bara en inzoomning (över 1) räknas."""
    measures = [_measure(punch_zoom=0.69), _measure(punch_zoom=0.8), _measure(punch_zoom=1.4)]
    assert formatmall.from_measures("a", measures, []).zoom == {"on_payoff": False, "scale": 1.0}


def test_from_measures_keeps_only_the_source_fields_of_the_contract_and_the_campaign() -> None:
    post = "https://www.tiktok.com/@ch1psu/video/1"
    sources = [{"url": post, "views": 1780000, "title": "The cinematic trailers", "rank": 1, "campaign": "c21c887c"},
               {"url": "https://www.youtube.com/watch?v=abc", "views": 1000000, "views_per_day": 310.5,
                "outlier": 4.2}]
    mall = formatmall.from_measures("a", [_measure(), _measure()], sources)
    assert mall.source_clips == [
        {"url": post, "views": 1780000, "views_per_day": None, "outlier": None, "campaign": "c21c887c"},
        {"url": "https://www.youtube.com/watch?v=abc", "views": 1000000, "views_per_day": 310.5, "outlier": 4.2,
         "campaign": None},
    ]


def test_from_measures_counts_only_clips_with_a_million_views_or_more() -> None:
    """Ett klipp under 1 000 000 visningar är inte viralt och bygger inte mallen, inte ens som källa."""
    sources = [{"url": "a", "views": 999_999}, {"url": "b", "views": 1_000_000}, {"url": "c", "views": None}]
    measures = [_measure(length_s=60.0), _measure(length_s=20.0), _measure(length_s=90.0)]
    mall = formatmall.from_measures("a", measures, sources)
    assert [source["url"] for source in mall.source_clips] == ["b"]
    assert mall.length_s == [15, 25]  # bara klippet på 20 s, breddat kring medianen
    with pytest.raises(ValueError, match="1 000 000 visningar"):
        formatmall.from_measures("a", measures[:1], sources[:1])


def test_from_measures_refuses_no_measures_and_a_bad_name() -> None:
    with pytest.raises(ValueError, match="minst ett"):
        formatmall.from_measures("a", [], [])
    with pytest.raises(ValueError, match="enkelt namn"):
        formatmall.from_measures("Två Ord", [_measure()], [])


def test_from_measures_result_can_be_saved_and_loaded(tmp_path: Path) -> None:
    mall = formatmall.from_measures("a", [_measure(hook_text=True, caption_words=2.0, punch_zoom=1.25)], [])
    formatmall.save(mall, tmp_path)
    assert formatmall.load("a", tmp_path) == mall


def test_from_measures_text_in_the_first_seconds_without_a_hook_of_its_own_gives_no_hook() -> None:
    """hook_text är sann också när bara undertexten börjar tidigt. hook_seconds None säger att egen hook saknas."""
    measures = [_measure(hook_text=True, hook_seconds=None, hook_words=None, hook_position=None)]
    assert formatmall.from_measures("a", measures, []).hook["seconds"] == 0


def test_from_measures_caption_size_defaults_to_the_cap_height_of_the_apps_font() -> None:
    """size_px är versalhöjd vid 1080 px bredd, inte typsnittets storlek: appens 64 px mäts till cirka 45."""
    captions = formatmall.from_measures("a", [_measure(caption_words=3.0)], []).captions
    assert captions["size_px"] == 45
