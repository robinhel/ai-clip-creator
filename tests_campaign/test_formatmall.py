"""Formatmallar: namngivna recept i format/<namn>.yaml, byggda ur mätningar av virala klipp.
Inga riktiga nedladdningar och ingen measure.py körs här."""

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
        hook={"seconds": 31.0, "position": "top", "max_words": 9, "style": "sans"},
        captions={"words_per_chunk": 3, "position": "bottom", "caps": True, "size_px": 58},
        zoom={"on_payoff": True, "scale": 1.2},
    )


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
    _write(tmp_path, "ren-film", _changed(name="ren-film"))
    _write(tmp_path, "rubrik-over-bild")
    (tmp_path / "format" / "matningar.json").write_text("[]", encoding="utf-8")
    assert [m.name for m in formatmall.all_malls(tmp_path)] == ["ren-film", "rubrik-over-bild"]


def test_from_measures_takes_length_from_the_shortest_and_longest_clip() -> None:
    measures = [_measure(length_s=14.2), _measure(length_s=30.4), _measure(length_s=21.0)]
    mall = formatmall.from_measures("ren-film", measures, [])
    assert mall.length_s == [14, 31]  # hela sekunder: nedåt för den kortaste, uppåt för den längsta
    assert mall.name == "ren-film"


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
    assert hook == {"seconds": 6.0, "position": "top", "max_words": 9, "style": "sans"}


def test_from_measures_hook_uses_the_app_defaults_when_only_hook_text_is_known() -> None:
    hook = formatmall.from_measures("a", [_measure(hook_text=True), _measure(hook_text=True)], []).hook
    assert hook == {"seconds": 3.0, "position": "top", "max_words": 8, "style": "sans"}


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
    assert captions == {"words_per_chunk": 3, "position": "bottom", "caps": True, "size_px": 58}


def test_from_measures_no_captions_when_fewer_than_half_the_clips_have_them() -> None:
    measures = [_measure(caption_words=3.0, caption_position="bottom"), _measure(), _measure()]
    assert formatmall.from_measures("a", measures, []).captions["words_per_chunk"] == 0


def test_from_measures_zoom_needs_a_punch_in_in_at_least_half_the_clips() -> None:
    often = [_measure(punch_zoom=1.3), _measure(punch_zoom=1.1), _measure(punch_zoom=1.2), _measure()]
    seldom = [_measure(punch_zoom=1.3), _measure(), _measure()]
    assert formatmall.from_measures("a", often, []).zoom == {"on_payoff": True, "scale": 1.2}
    assert formatmall.from_measures("a", seldom, []).zoom == {"on_payoff": False, "scale": 1.0}


def test_from_measures_keeps_only_the_four_source_fields() -> None:
    sources = [{"url": f"{CDN}/tiktok_1.mp4", "views": 17800, "title": "The cinematic trailers", "rank": 1},
               {"url": f"{CDN}/tiktok_2.mp4", "views": 5946, "views_per_day": 310.5, "outlier": 4.2}]
    mall = formatmall.from_measures("a", [_measure(), _measure()], sources)
    assert mall.source_clips == [
        {"url": f"{CDN}/tiktok_1.mp4", "views": 17800, "views_per_day": None, "outlier": None},
        {"url": f"{CDN}/tiktok_2.mp4", "views": 5946, "views_per_day": 310.5, "outlier": 4.2},
    ]


def test_from_measures_refuses_no_measures_and_a_bad_name() -> None:
    with pytest.raises(ValueError, match="minst ett"):
        formatmall.from_measures("a", [], [])
    with pytest.raises(ValueError, match="enkelt namn"):
        formatmall.from_measures("Två Ord", [_measure()], [])


def test_from_measures_result_can_be_saved_and_loaded(tmp_path: Path) -> None:
    mall = formatmall.from_measures("a", [_measure(hook_text=True, caption_words=2.0, punch_zoom=1.25)], [])
    formatmall.save(mall, tmp_path)
    assert formatmall.load("a", tmp_path) == mall


MEASURES_JSON = {
    "format": {"duration": 23.4, "width": 1080, "height": 1920},
    "shots": {"first_cut_at": 2.1, "cuts_per_min": 17.9, "punch_zooms": [1.1, 1.3, 1.2]},
    "faces": {"on_screen_pct": 4.0},
    "speech": {"wpm_overall": 141},
    "text": {"captions": {"words_per_caption_median": 3.0, "y_centre_pct": 71.5, "all_caps_pct": 92.0,
                          "approx_cap_height_px_at_1080w": 57}},
    "text_events": [
        {"kind": "title", "start": 0.0, "end": 23.4, "text": "This trailer still gives me chills",
         "box": {"x0": 0.1, "y0": 0.14, "x1": 0.9, "y1": 0.2, "h": 0.03, "lines": 1}},
        {"kind": "caption", "start": 0.4, "end": 1.1, "text": "FOR THE", "box": {"y0": 0.7, "y1": 0.73, "h": 0.03}},
        {"kind": "ui/small", "start": 0.0, "end": 5.0, "text": "@clipper", "box": {"y0": 0.9, "y1": 0.92, "h": 0.01}},
        {"kind": "text", "start": 12.0, "end": 14.0, "text": "wait for it", "box": {"y0": 0.5, "y1": 0.55, "h": 0.05}},
    ],
}


def test_pick_keeps_the_contract_fields_and_the_extra_numbers() -> None:
    assert formatmall.pick(MEASURES_JSON) == {
        "length_s": 23.4, "first_cut_s": 2.1, "cuts_per_min": 17.9, "caption_words": 3.0,
        "caption_position": "bottom", "hook_text": True, "has_face": False, "words_per_min": 141,
        "hook_seconds": 23.4, "hook_words": 6, "hook_position": "top",
        "caption_caps": True, "caption_size_px": 57, "punch_zoom": 1.2,
    }


def test_pick_of_a_clip_without_text_and_cuts() -> None:
    picked = formatmall.pick({"format": {"duration": 12.0}, "shots": {"first_cut_at": None, "cuts_per_min": 0.0,
                                                                      "punch_zooms": []},
                              "faces": None, "speech": {"words": 0}, "text": None, "text_events": []})
    assert picked == {
        "length_s": 12.0, "first_cut_s": None, "cuts_per_min": 0.0, "caption_words": None,
        "caption_position": None, "hook_text": False, "has_face": None, "words_per_min": None,
        "hook_seconds": None, "hook_words": None, "hook_position": None,
        "caption_caps": None, "caption_size_px": None, "punch_zoom": None,
    }


def test_pick_a_caption_in_the_first_seconds_is_hook_text_but_gives_no_hook_of_its_own() -> None:
    """Som i campaign/taste.py räknas undertext i början som text i hooken. En egen hook kräver en rubrik eller text."""
    data = MEASURES_JSON | {"text_events": [MEASURES_JSON["text_events"][1]]}
    picked = formatmall.pick(data)
    assert picked["hook_text"] is True
    assert picked["hook_seconds"] is None
    mall = formatmall.from_measures("a", [picked], [])
    assert mall.hook["seconds"] == 0


@pytest.mark.parametrize("url", [
    "https://www.tiktok.com/@ch1psu/video/1",
    "https://www.instagram.com/reel/abc/",
    "http://cdn.contentrewards.com/downloaded-videos/abc/tiktok_1.mp4",
    "https://cdn.contentrewards.com.evil.example/x.mp4",
    "https://contentrewards.com/api/clips/1.mp4",
])
def test_measure_url_only_downloads_from_the_content_rewards_cdn(monkeypatch, url: str) -> None:
    def no_download(*args, **kwargs):
        raise AssertionError("ingen nedladdning får ske")

    monkeypatch.setattr(formatmall.httpx, "stream", no_download)
    monkeypatch.setattr(formatmall, "measure", no_download)
    with pytest.raises(ValueError, match="cdn.contentrewards.com"):
        formatmall.measure_url(url)


def test_measure_url_deletes_the_video_after_measuring(monkeypatch) -> None:
    seen: list[Path] = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self) -> None:
            pass

        def iter_bytes(self):
            yield b"inte en riktig video"

    def fake_measure(video: Path, model: str = "base") -> dict:
        seen.append(Path(video))
        assert Path(video).read_bytes() == b"inte en riktig video"
        return _measure()

    monkeypatch.setattr(formatmall.httpx, "stream", lambda method, url, **kwargs: Response())
    monkeypatch.setattr(formatmall, "measure", fake_measure)
    assert formatmall.measure_url(f"{CDN}/tiktok_1.mp4") == _measure()
    assert len(seen) == 1
    assert not seen[0].exists()
    assert not seen[0].parent.exists()
