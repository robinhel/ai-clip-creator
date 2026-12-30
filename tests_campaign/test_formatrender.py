"""Rendera i ett viralt format: tidslinjen, undertextens bitar och det färdiga klippet mätt i bildrutor."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from campaign import formatjobb, formatrender, fraga
from campaign.cliplog import ClipLog
from campaign.config import Settings
from campaign.efterlikna import own_span
from campaign.formatmall import Mall, all_malls, load
from campaign.media import probe
from campaign.profile import Profile, load_profile
from campaign.subtitles import load_words, save_words
from clipsmith.candidates.builder import save_candidates
from clipsmith.llm.base import ClipPick
from clipsmith.models.candidates import CandidateMoment
from clipsmith.pipeline import save_picks
from clipsmith.selection.selector import PickResult
from clipsmith.settings import CaptionConfig, ReframeConfig

from .conftest import PAKET, make_overlay, needs_ffmpeg

W, H = 1080, 1920
SAFE_TOP, SAFE_BOTTOM = int(H * 0.07), int(H * 0.80)  # profilens säkra zon: 7 % uppe, 20 % nere
SIDE = 60  # så mycket luft ska texten minst ha till bildens kanter


BASE = Mall(
    name="prov", title="Prov", why="", source_clips=[], length_s=[5.0, 60.0], cold_open=False, layout="center",
    hook={"seconds": 3.0, "position": "top", "max_words": 8, "style": "sans", "box": False},
    captions={"words_per_chunk": 2, "position": "bottom", "caps": True, "size_px": 80, "highlight": False},
    zoom={"on_payoff": False, "scale": 1.15},
)


def _mall(**changes) -> Mall:
    """En mall där hook, captions och zoom ändras fält för fält: _mall(captions={"position": "top"})."""
    parts = {key: {**getattr(BASE, key), **changes.pop(key)} for key in ("hook", "captions", "zoom") if key in changes}
    return replace(BASE, **parts, **changes)


def _w(start: float, end: float, word: str) -> dict:
    return {"start": start, "end": end, "word": word}


def _profile(**changes) -> Profile:
    return Profile(name="prov", streamer="Prov", **changes)


def _source(duration: float, fps: float, silences: list | tuple = (), **campaign) -> formatrender.Raw:
    """Råklippet på tidslinjen, för en kampanj där bara det som står i campaign är ändrat."""
    return formatrender.Raw(duration, fps, silences, _profile(**campaign))


def _length(pieces: list[tuple[float, float]]) -> float:
    return sum(end - start for start, end in pieces)


# ---------- tidslinjen: längd, tystnad och payoffen först ----------


def test_a_clip_inside_the_length_is_left_whole() -> None:
    plan = formatrender.timeline(_source(10.0, 30.0, []), [], 6.0, _mall(length_s=(5.0, 60.0)))
    assert plan["pieces"] == [(0.0, 10.0)]
    assert plan["cold_open"] is False
    assert plan["payoff_s"] == pytest.approx(6.0)


def test_a_too_long_clip_without_payoff_keeps_its_start() -> None:
    plan = formatrender.timeline(_source(40.0, 30.0, []), [], None, _mall(length_s=(5.0, 20.0)))
    assert plan["pieces"] == [(0.0, 20.0)]
    assert plan["payoff_s"] is None


def test_a_too_long_clip_keeps_the_payoff_and_the_reaction_after_it() -> None:
    plan = formatrender.timeline(_source(40.0, 30.0, []), [], 35.0, _mall(length_s=(5.0, 20.0)))
    (start, end), = plan["pieces"]
    assert end - start == pytest.approx(20.0)
    assert plan["payoff_s"] == pytest.approx(35.0 - start)
    assert 35.0 + 2.0 <= end  # minst två sekunder reaktion efter payoffen


def test_cold_open_puts_the_payoff_first_and_stays_inside_the_length() -> None:
    plan = formatrender.timeline(_source(40.0, 30.0, []), [], 30.0, _mall(length_s=(5.0, 20.0), cold_open=True))
    first, *main = plan["pieces"]
    assert plan["cold_open"] is True
    assert first[0] == pytest.approx(30.0)
    assert 1.0 <= first[1] - first[0] <= 3.0
    assert plan["cold_open_s"] == pytest.approx(first[1] - first[0])
    assert _length(plan["pieces"]) == pytest.approx(20.0)
    assert main[0][0] <= 30.0 <= main[-1][1]  # payoffen finns också kvar på sin plats
    assert plan["payoff_s"] == pytest.approx(plan["cold_open_s"] + 30.0 - main[0][0])


def test_no_teaser_when_the_campaign_has_cold_open_off() -> None:
    plan = formatrender.timeline(_source(40.0, 30.0, [], cold_open=False), [], 30.0,
                                 _mall(length_s=(5.0, 20.0), cold_open=True))
    assert plan["cold_open"] is False
    assert plan["cold_open_s"] == 0.0
    assert plan["pieces"][0][0] < 30.0  # klippet börjar inte med payoffen


def test_the_teaser_ends_with_a_whole_word() -> None:
    words = [_w(30.0, 30.4, "no"), _w(30.5, 31.2, "way"), _w(31.3, 32.6, "dude"), _w(32.8, 33.5, "what")]
    plan = formatrender.timeline(_source(40.0, 100.0, []), words, 30.0, _mall(cold_open=True))
    assert plan["pieces"][0] == (30.0, 32.6)  # "what" slutar efter tre sekunder och klipps inte mitt i


def test_the_teaser_starts_with_the_word_that_is_being_said() -> None:
    words = [_w(29.8, 30.4, "no"), _w(30.5, 31.2, "way")]
    plan = formatrender.timeline(_source(40.0, 100.0, []), words, 30.0, _mall(cold_open=True))
    assert plan["pieces"][0][0] == pytest.approx(29.8)


@pytest.mark.parametrize("payoff", [None, 1.0])
def test_no_teaser_without_a_payoff_or_when_the_payoff_already_is_the_start(payoff: float | None) -> None:
    plan = formatrender.timeline(_source(10.0, 30.0, []), [], payoff, _mall(cold_open=True))
    assert plan["cold_open"] is False
    assert plan["pieces"] == [(0.0, 10.0)]


def test_no_teaser_when_the_rest_would_be_shorter_than_the_format_allows() -> None:
    plan = formatrender.timeline(_source(40.0, 30.0, []), [], 30.0, _mall(length_s=(6.0, 8.0), cold_open=True))
    assert plan["cold_open"] is False
    assert _length(plan["pieces"]) == pytest.approx(8.0)


def test_the_campaign_narrows_the_length_of_the_format() -> None:
    # mallen tillåter 8–15 s, men regelkontrollen underkänner ett klipp utanför kampanjens gränser
    mall, silences = _mall(length_s=[8.0, 15.0]), [(4.0, 7.0)]
    loose = formatrender.timeline(_source(12.0, 100.0, silences), [], None, mall)
    assert _length(loose["pieces"]) == pytest.approx(9.3)  # tystnaden är borta
    strict = formatrender.timeline(_source(12.0, 100.0, silences, min_seconds=11.0), [], None, mall)
    assert strict["pieces"] == [(0.0, 12.0)]  # kampanjen kräver minst 11 s: tystnaden är kvar
    capped = formatrender.timeline(_source(40.0, 30.0, max_seconds=12.0), [], None, mall)
    assert _length(capped["pieces"]) == pytest.approx(12.0)  # kampanjen tillåter högst 12 s


def test_the_campaign_decides_the_length_when_it_and_the_format_do_not_meet() -> None:
    campaign = {"min_seconds": 11.0, "max_seconds": 30.0}  # mallen har 8–10 s
    plan = formatrender.timeline(_source(40.0, 30.0, **campaign), [], None, _mall(length_s=[8.0, 10.0]))
    assert _length(plan["pieces"]) == pytest.approx(30.0)


def test_a_moment_shorter_than_the_format_gets_its_build_up_and_keeps_its_end() -> None:
    mall = _mall(length_s=[22.0, 44.0])
    (own,) = own_span([(30.0, 45.0)], 7.0, 60.0, 600.0)  # förebilden är 15 s: efterlikna ger 29,5–46,5 s
    assert formatjobb.cut_span(own, mall, _profile()) == (24.5, 46.5)  # 22 s: början tidigare, slutet orört
    assert formatjobb.cut_span((2.0, 20.5), mall, _profile()) == (0.0, 20.5)  # VOD:en börjar: slutet flyttas inte
    assert formatjobb.cut_span((100.0, 130.0), mall, _profile()) == (100.0, 130.0)  # långt nog som det är
    # kampanjens gränser går före mallens: minst 30 s, och högst 20 s gör att mallens 22 s inte gäller
    assert formatjobb.cut_span(own, mall, _profile(min_seconds=30.0)) == (16.5, 46.5)
    assert formatjobb.cut_span(own, mall, _profile(max_seconds=20.0)) == own


def test_silence_is_removed_and_the_payoff_moves_with_it() -> None:
    plan = formatrender.timeline(_source(10.0, 100.0, [(4.0, 6.0)]), [], 7.0, _mall())
    assert plan["pieces"] == [(0.0, 4.15), (5.85, 10.0)]
    assert plan["payoff_s"] == pytest.approx(5.3)


def test_filler_words_stay_when_the_campaign_turns_it_off() -> None:
    words = [_w(2.0, 2.4, "uh")]
    assert formatrender.timeline(_source(10.0, 100.0, []), words, None, _mall())["pieces"] == [(0.0, 2.0), (2.4, 10.0)]
    kept = formatrender.timeline(_source(10.0, 100.0, cut_fillers=False), words, None, _mall())
    assert kept["pieces"] == [(0.0, 10.0)]


# ---------- undertextens bitar ----------

FIVE = [_w(0.0, 0.3, "one"), _w(0.3, 0.6, "two"), _w(0.6, 0.9, "three"), _w(0.9, 1.2, "four"), _w(1.2, 1.5, "five")]


def test_the_chunks_hold_as_many_words_as_the_format_says() -> None:
    chunks = formatrender.caption_chunks(FIVE, _mall(captions={"words_per_chunk": 2, "caps": True}))
    assert [c["text"] for c in chunks] == ["ONE TWO", "THREE FOUR", "FIVE"]
    assert [c["start"] for c in chunks] == [0.0, 0.6, 1.2]
    assert chunks[0]["end"] <= chunks[1]["start"] and chunks[1]["end"] <= chunks[2]["start"]
    assert chunks[2]["end"] >= 1.5


def test_one_word_at_a_time_and_lower_case() -> None:
    chunks = formatrender.caption_chunks(FIVE, _mall(captions={"words_per_chunk": 1, "caps": False}))
    assert [c["text"] for c in chunks] == ["one", "two", "three", "four", "five"]


def test_a_pause_starts_a_new_chunk_and_no_text_shows_during_it() -> None:
    words = [_w(0.0, 0.3, "wait"), _w(2.0, 2.3, "what")]
    chunks = formatrender.caption_chunks(words, _mall(captions={"words_per_chunk": 3}))
    assert [c["text"] for c in chunks] == ["WAIT", "WHAT"]
    assert chunks[0]["end"] < 1.0


def test_emoji_leave_the_chunks_because_the_font_cannot_draw_them() -> None:
    words = [_w(0.0, 0.3, "nice🔥"), _w(0.3, 0.6, "🔥"), _w(0.6, 0.9, "shot")]
    chunks = formatrender.caption_chunks(words, _mall(captions={"words_per_chunk": 2}))
    assert [c["text"] for c in chunks] == ["NICE SHOT"]


def test_the_longest_word_of_each_chunk_gets_the_colour() -> None:
    words = [_w(0.0, 0.3, "no"), _w(0.3, 0.6, "way"), _w(0.6, 0.9, "wait"), _w(0.9, 1.2, "what"),
             _w(3.0, 3.3, "uh"), _w(6.0, 6.5, "insane")]
    chunks = formatrender.caption_chunks(words, _mall(captions={"words_per_chunk": 2, "highlight": True}))
    # numret är ordets plats i biten. Vid lika långa ord det första. Ett ensamt kort ord får ingen färg.
    assert [(c["text"], c["highlight"]) for c in chunks] == [
        ("NO WAY", 1), ("WAIT WHAT", 0), ("UH", None), ("INSANE", 0)]


def test_no_word_gets_the_colour_when_the_format_does_not_ask_for_it() -> None:
    assert [c["highlight"] for c in formatrender.caption_chunks(FIVE, _mall())] == [None, None, None]


def test_a_serif_hook_is_written_in_capitals_and_a_sans_hook_as_it_is() -> None:
    assert formatrender.hook_text(_mall(hook={"style": "serif"}), _profile(), "No way, dude!") == "NO WAY, DUDE!"
    assert formatrender.hook_text(_mall(hook={"style": "sans"}), _profile(), "No way, dude!") == "No way, dude!"


def test_the_hook_style_of_the_campaign_yaml_goes_before_the_format() -> None:
    serif = _profile(hook_style="serif", raw={"on_screen_text": {"hook_style": "serif"}})
    sans = _profile(hook_style="sans", raw={"on_screen_text": {"hook_style": "sans"}})
    assert formatrender.hook_text(_mall(hook={"style": "sans"}), serif, "No way, dude!") == "NO WAY, DUDE!"
    # sans i YAML är formulärets standard, inget val: ett serif-format behåller serif
    assert formatrender.hook_text(_mall(hook={"style": "serif"}), sans, "No way, dude!") == "NO WAY, DUDE!"
    # utan hook_style i YAML (eller null) bestämmer mallen, fast profilens standard är sans
    unset = _profile(raw={"on_screen_text": {"hook_style": None}})
    assert formatrender.hook_text(_mall(hook={"style": "serif"}), unset, "No way, dude!") == "NO WAY, DUDE!"


@needs_ffmpeg
def test_the_hook_style_of_the_campaign_also_gives_the_font(black: Path, tmp_path: Path) -> None:
    """En serif-kampanj i ett sans-format ser ut som samma rubrik i ett serif-format: typsnittet följer också."""
    def render(name: str, style: str, profile: Profile) -> Path:
        return formatrender.render(black, tmp_path / name, _mall(hook={"seconds": 2.0, "style": style}), words=[],
                                   payoff_s=None, headline="No way dude", profile=profile)

    campaign = render("campaign.mp4", "sans", _profile(hook_style="serif",
                                                       raw={"on_screen_text": {"hook_style": "serif"}}))
    assert _apart(campaign, render("serif.mp4", "serif", _profile()), 1.0) < 0.5
    assert _apart(campaign, render("sans.mp4", "sans", _profile()), 1.0) > 0.5  # provet ser skillnaden


def test_no_captions_when_the_format_has_zero_words_per_chunk() -> None:
    assert formatrender.caption_chunks(FIVE, _mall(captions={"words_per_chunk": 0})) == []


def test_a_headline_longer_than_the_format_allows_is_cut_and_says_so() -> None:
    mall, profile = _mall(hook={"max_words": 3}), _profile()
    assert formatrender.hook_text(mall, profile, "He did not see that coming") == "He did not…"
    assert formatrender.hook_text(mall, profile, "No way, dude!") == "No way, dude!"
    assert formatrender.hook_text(mall, profile, "🔥  ") == ""


def test_the_format_decides_the_hook_when_the_campaign_says_nothing() -> None:
    profile = _profile()
    shown, hidden = _mall(hook={"seconds": 2.0}), _mall(hook={"seconds": 0})
    assert formatrender.hook_text(shown, profile, "No way") == "No way"
    assert formatrender.hook_seconds(shown, profile) == 2.0
    assert formatrender.hook_text(hidden, profile, "No way") == ""
    assert formatrender.hook_seconds(hidden, profile) == 0.0


def test_a_campaign_that_requires_the_hook_gets_it_even_when_the_format_has_none() -> None:
    # on_screen_text.hook_text: true i kampanjens YAML
    profile = _profile(hook_text=True, raw={"on_screen_text": {"hook_text": True}})
    hidden = _mall(hook={"seconds": 0})
    assert formatrender.hook_text(hidden, profile, "He did not see that coming") == "He did not see that coming"
    assert formatrender.hook_seconds(hidden, profile) == 3.0  # mallen har ingen tid: 3 s
    assert formatrender.hook_seconds(_mall(hook={"seconds": 2.0}), profile) == 2.0  # annars mallens tid


@pytest.mark.parametrize("no", [{"hook_text": False}, {"text": "twitch.tv/prov", "text_required": True}])
def test_a_campaign_that_says_no_to_the_hook_gets_none_whatever_the_format_says(no: dict) -> None:
    profile = _profile(**no)  # rubriken är av, uttryckligen eller för att kampanjens egen text krävs
    assert formatrender.hook_text(_mall(), profile, "He did not see that coming") == ""
    assert formatrender.hook_seconds(_mall(), profile) == 0.0


def test_a_format_with_only_a_hook_as_text_is_blocked_for_a_campaign_without_hook(settings: Settings) -> None:
    timmy = _timmy(settings)  # kampanjen kräver sin egen text, så rubriken är av
    for name in ("rubrik-over-bilden", "text-pa-bilden"):
        reason = formatrender.blocked(load(name), timmy)
        assert load(name).title in reason and "rubrik" in reason
    assert formatrender.blocked(load("ett-ord-i-taget"), timmy) is None  # formatet har ingen rubrik
    assert formatrender.blocked(load("rubrik-och-ordtext"), timmy) is None  # utan rubrik, men ordtexten är kvar
    assert formatrender.blocked(load("rubrik-over-bilden"), _profile()) is None  # kampanjen tillåter rubrik
    assert formatrender.blocked(_mall(hook={"seconds": 0}), _profile(hook_text=False)) is None


# ---------- det färdiga klippet, mätt i bildrutor ----------


def _ffmpeg(*args: str) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", *args], capture_output=True, check=True).stdout


def _raw(path: Path, picture: str, seconds: int = 8) -> Path:
    """Ett liggande råklipp (1280x720) med ton. picture: ett lavfi-filter för bilden."""
    _ffmpeg("-y", "-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(path))
    return path


@pytest.fixture(scope="module")
def black(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _raw(tmp_path_factory.mktemp("raw") / "black.mp4", "color=c=black:s=1280x720:r=30")


@pytest.fixture(scope="module")
def pattern(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _raw(tmp_path_factory.mktemp("raw") / "pattern.mp4", "testsrc=size=1280x720:rate=30")


@pytest.fixture(scope="module")
def brighter(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Bilden blir ljusare med tiden, så att en bildrutas ljushet säger vilken sekund i råklippet den är."""
    return _raw(tmp_path_factory.mktemp("raw") / "brighter.mp4",
                "color=c=black:s=1280x720:r=30,format=gray,geq=lum='16+18*T'", seconds=12)


GRAY = "format=gray"
RED, BLUE = ("format=gbrp,extractplanes=r", "format=gbrp,extractplanes=b")  # vitt är ljust i båda, gult bara i rött


def _gray(video: Path, t: float, look: str = GRAY, size: str = f"{W}:{H}") -> bytes:
    """Bildrutan vid t som gråskala, en byte per pixel. look: gråskalan, eller bara den röda eller blå färgen.
    size: bredd:höjd, mindre när bara ljusheten ska mätas."""
    return _ffmpeg("-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", "-vf", f"scale={size},{look}",
                   "-f", "rawvideo", "-")


def _luma(video: Path, t: float) -> float:
    frame = _gray(video, t, size="54:96")
    return sum(frame) / len(frame)


def _apart(a: Path, b: Path, t: float) -> float:
    """Hur olika två klipp är vid t: medelskillnaden per pixel (0 = samma bild)."""
    one, two = _gray(a, t, size="108:192"), _gray(b, t, size="108:192")
    return sum(abs(x - y) for x, y in zip(one, two, strict=True)) / len(one)


_LIGHT = bytes(1 if value > 128 else 0 for value in range(256))


def _bands(video: Path, t: float, look: str = GRAY) -> list[tuple[int, int, int, int]]:
    """Den ljusa textens rader i bildrutan vid t: (x1, y1, x2, y2) per sammanhängande band av rader."""
    frame = _gray(video, t, look=look).translate(_LIGHT)
    bands: list[list[int]] = []
    for y in range(H):
        row = frame[y * W:(y + 1) * W]
        if 1 not in row:
            continue
        left, right = row.find(1), row.rfind(1)
        if bands and y - bands[-1][3] <= 2:
            bands[-1] = [min(bands[-1][0], left), bands[-1][1], max(bands[-1][2], right), y]
        else:
            bands.append([left, y, right, y])
    return [(x1, y1, x2, y2) for x1, y1, x2, y2 in bands]


def _box(video: Path, t: float, look: str = GRAY) -> tuple[int, int, int, int] | None:
    bands = _bands(video, t, look)
    if not bands:
        return None
    return min(b[0] for b in bands), bands[0][1], max(b[2] for b in bands), bands[-1][3]


# Kamerans ruta i ett liggande råklipp på 1280x720, som kampanjens webcam_rect i clipsmiths inställningar
CAMERA = ReframeConfig(webcam_rect=[1000, 500, 200, 140], split_ratio=0.4)
TOP = (100, 100, W - 100, int(H * 0.4) - 100)  # mitt i klippets övre del, där kameran ligger i stacked


@pytest.fixture(scope="module")
def with_camera(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ett svart liggande råklipp med en vit kameraruta nere till höger, utanför bildens mitt."""
    x, y, w, h = CAMERA.webcam_rect
    return _raw(tmp_path_factory.mktemp("raw") / "camera.mp4",
                f"color=c=black:s=1280x720:r=30,drawbox=x={x}:y={y}:w={w}:h={h}:color=white:t=fill", seconds=6)


@needs_ffmpeg
def test_a_campaign_that_requires_the_facecam_gets_the_camera_also_in_a_centre_format(
    with_camera: Path, tmp_path: Path,
) -> None:
    def render(name: str, required: bool) -> dict:
        clip = formatrender.Clip(words=[], payoff_s=None, headline="", profile=_profile(facecam_required=required),
                                 reframe=CAMERA)
        return formatrender.render_clip(with_camera, tmp_path / name, _mall(layout="center"), clip)

    required, free = render("required.mp4", True), render("free.mp4", False)
    assert required["layout"] == "stacked"  # center tar bildens mitt och skär bort kameran
    assert _mean(Path(required["file"]), 1.0, TOP, GRAY) > 200  # kameran fyller klippets övre del
    assert any("facecam" in warning for warning in required["warnings"])
    assert (free["layout"], free["warnings"]) == ("center", [])  # utan kravet gäller mallens bildläge
    assert _mean(Path(free["file"]), 1.0, TOP, GRAY) < 40


@needs_ffmpeg
def test_a_campaign_that_requires_the_facecam_gets_the_camera_also_in_a_zoom_format(
    with_camera: Path, tmp_path: Path,
) -> None:
    def render(name: str, required: bool) -> dict:
        clip = formatrender.Clip(words=[], payoff_s=None, headline="", profile=_profile(facecam_required=required),
                                 reframe=CAMERA)
        return formatrender.render_clip(with_camera, tmp_path / name, _mall(layout="zoom"), clip)

    required, free = render("required.mp4", True), render("free.mp4", False)
    assert required["layout"] == "stacked"  # zoom tar bildens mitt och skär bort kameran nere till höger
    assert _mean(Path(required["file"]), 1.0, TOP, GRAY) > 200  # kameran fyller klippets övre del
    assert any("facecam" in warning and "zoom" in warning for warning in required["warnings"])
    assert (free["layout"], free["warnings"]) == ("zoom", [])  # utan kravet gäller mallens bildläge
    assert _mean(Path(free["file"]), 1.0, TOP, GRAY) < 40


@needs_ffmpeg
def test_a_stacked_format_without_a_camera_box_becomes_centre(pattern: Path, tmp_path: Path) -> None:
    def render(name: str, layout: str) -> dict:
        clip = formatrender.Clip(words=[], payoff_s=None, headline="", profile=_profile())  # ingen kameraruta
        return formatrender.render_clip(pattern, tmp_path / name, _mall(layout=layout), clip)

    stacked, centre = render("stacked.mp4", "stacked"), render("centre.mp4", "center")
    assert stacked["layout"] == "center"  # stacked utan kamera vore två utsnitt av samma bild
    assert _apart(Path(stacked["file"]), Path(centre["file"]), 1.0) < 1.0  # samma bild som ett center-format
    assert any("camera" in warning for warning in stacked["warnings"])
    assert centre["warnings"] == []


# Två långa ord i versaler och stor text: de ryms inte på en rad i den storleken
LONG = [_w(0.5, 1.0, "unbelievable"), _w(1.0, 1.5, "extraordinary"), _w(4.0, 4.4, "no"), _w(4.4, 4.9, "way")]


@needs_ffmpeg
@pytest.mark.parametrize(("position", "layout"), [("top", "center"), ("middle", "stacked"), ("bottom", "zoom")])
def test_the_captions_stay_inside_the_picture_and_the_safe_zone(
    black: Path, tmp_path: Path, position: str, layout: str,
) -> None:
    mall = _mall(layout=layout, captions={"position": position, "size_px": 110})
    out = formatrender.render(black, tmp_path / "out.mp4", mall, words=LONG, payoff_s=None, headline="",
                              profile=_profile(), reframe=CAMERA)
    info = probe(out)
    assert (info["width"], info["height"], info["has_audio"]) == (W, H, True)
    for t in (0.75, 4.5):  # de långa orden och de korta
        x1, y1, x2, y2 = _box(out, t)
        assert SIDE <= x1 and x2 <= W - SIDE
        assert SAFE_TOP <= y1 and y2 <= SAFE_BOTTOM
    assert _box(out, 3.0) is None  # ingen text i pausen
    y1, y2 = _box(out, 4.5)[1::2]
    # measure.py räknar mitten som 40–60 % av höjden. I stacked ligger skarven på 40 %, så där står texten strax
    # under den, med marginal till gränsen.
    assert {"top": y2 < H * 0.33, "middle": H * 0.41 < (y1 + y2) / 2 < H * 0.59, "bottom": y1 > H * 0.66}[position]


@needs_ffmpeg
def test_the_capitals_of_the_captions_are_as_high_as_the_format_says(black: Path, tmp_path: Path) -> None:
    mall = _mall(captions={"size_px": 60, "caps": True, "words_per_chunk": 1})
    out = formatrender.render(black, tmp_path / "out.mp4", mall, words=[_w(0.5, 1.5, "hit")], payoff_s=None,
                              headline="", profile=_profile())
    y1, y2 = _box(out, 1.0)[1::2]
    # size_px är versalhöjden som measure.py mäter den, inte typsnittets storlek (då hade höjden varit 42)
    assert y2 - y1 + 1 == pytest.approx(60, abs=3)


@needs_ffmpeg
def test_the_hook_shows_only_during_its_seconds_and_the_captions_stand_below_it(black: Path, tmp_path: Path) -> None:
    mall = _mall(hook={"seconds": 2.0, "position": "top", "max_words": 3}, captions={"position": "top"})
    headline = "ONE TWO THREE four five six seven eight nine ten eleven twelve"
    out = formatrender.render(black, tmp_path / "out.mp4", mall, words=[_w(0.5, 1.0, "no"), _w(1.0, 1.5, "way")],
                              payoff_s=None, headline=headline, profile=_profile())
    hook, caption = _bands(out, 1.0)  # två rader text som inte rör varandra: rubriken och undertexten
    assert SAFE_TOP <= hook[1] and hook[3] - hook[1] < 100  # tre ord ryms på en rad; tolv ord hade gett tre rader
    assert SIDE <= hook[0] and hook[2] <= W - SIDE
    assert caption[1] > hook[3]
    assert _box(out, 2.5) is None  # rubriken är borta och orden är slut


@needs_ffmpeg
def test_a_hook_in_the_middle_stands_in_the_middle(black: Path, tmp_path: Path) -> None:
    mall = _mall(hook={"seconds": 2.0, "position": "middle", "style": "serif"})
    out = formatrender.render(black, tmp_path / "out.mp4", mall, words=[], payoff_s=None,
                              headline="He did not see that coming at all", profile=_profile())
    x1, y1, x2, y2 = _box(out, 1.0)
    assert H * 0.41 < (y1 + y2) / 2 < H * 0.59  # measure.py räknar mitten som 40–60 % av höjden
    assert SIDE <= x1 and x2 <= W - SIDE


def _light_share(video: Path, t: float, box: tuple[int, int, int, int]) -> float:
    """Andelen ljusa pixlar i rutan."""
    x1, y1, x2, y2 = box
    frame = _gray(video, t).translate(_LIGHT)
    light = sum(frame[y * W + x1:y * W + x2 + 1].count(1) for y in range(y1, y2 + 1))
    return light / ((x2 - x1 + 1) * (y2 - y1 + 1))


def _mean(video: Path, t: float, box: tuple[int, int, int, int], look: str) -> float:
    """Medelvärdet i rutan. Färgen mäts över en yta: kanterna på gula bokstäver får blått av videons
    färgsampling, så enstaka pixlar säger inte vilken färg ordet har."""
    x1, y1, x2, y2 = box
    frame = _gray(video, t, look=look)
    rows = [frame[y * W + x1:y * W + x2 + 1] for y in range(y1, y2 + 1)]
    return sum(map(sum, rows)) / sum(map(len, rows))


@needs_ffmpeg
def test_a_hook_with_a_box_is_dark_text_in_a_white_box(black: Path, tmp_path: Path) -> None:
    def render(name: str, box: bool) -> Path:
        return formatrender.render(black, tmp_path / name, _mall(hook={"seconds": 2.0, "box": box}), words=[],
                                   payoff_s=None, headline="He did not see that coming", profile=_profile())

    boxed, plain = render("boxed.mp4", True), render("plain.mp4", False)
    box = _box(boxed, 1.0)
    assert 0.6 < _light_share(boxed, 1.0, box) < 0.97  # mest vitt, med mörk text i
    assert _light_share(plain, 1.0, _box(plain, 1.0)) < 0.5  # utan ruta: vit text med luft emellan
    assert SAFE_TOP <= box[1] and SIDE <= box[0] and box[2] <= W - SIDE
    assert _box(boxed, 2.5) is None  # rutan försvinner med rubriken


SIXTEEN = "He peeked the corner with one bullet left and nobody on his team saw it coming"


@needs_ffmpeg
def test_a_long_hook_shrinks_to_fit_above_the_picture_and_stays_the_whole_clip(black: Path, tmp_path: Path) -> None:
    # hook.seconds lika med length_s[1] betyder att rubriken står kvar hela klippet
    mall = _mall(layout="zoom", length_s=[5.0, 8.0], hook={"seconds": 8, "max_words": 16, "box": True})
    out = tmp_path / "out.mp4"
    clip = formatrender.Clip(words=[], payoff_s=None, headline=SIXTEEN, profile=_profile())
    manifest = formatrender.render_clip(black, out, mall, clip)
    assert manifest["hook_text"] == SIXTEEN
    # raderna som de ritas: hela rubriken, utan "…". I typsnittets vanliga storlek ryms den inte över bilden
    assert " ".join(manifest["hook_lines"]) == SIXTEEN
    for t in (0.5, 7.8):  # också i klippets sista bildrutor
        x1, y1, x2, y2 = _box(out, t)
        assert SAFE_TOP <= y1 and y2 < 416  # ovanför bilden, som börjar på rad 416 i bildläget zoom
        assert SIDE <= x1 and x2 <= W - SIDE


TWENTY = "POV you told the squad you had it under control and then the whole lobby heard what happened next"


@needs_ffmpeg
def test_a_long_hook_in_the_middle_keeps_every_word_and_stays_in_the_middle(black: Path, tmp_path: Path) -> None:
    mall = _mall(layout="zoom", hook={"seconds": 2.0, "position": "middle", "max_words": 20})
    clip = formatrender.Clip(words=[], payoff_s=None, headline=TWENTY, profile=_profile())
    out = tmp_path / "out.mp4"
    manifest = formatrender.render_clip(black, out, mall, clip)
    assert " ".join(manifest["hook_lines"]) == TWENTY
    x1, y1, x2, y2 = _box(out, 1.0)
    assert H * 0.41 < (y1 + y2) / 2 < H * 0.59 and y2 - y1 < H * 0.25
    assert SIDE <= x1 and x2 <= W - SIDE


@needs_ffmpeg
def test_no_hook_gives_no_lines_in_the_manifest(black: Path, tmp_path: Path) -> None:
    clip = formatrender.Clip(words=[], payoff_s=None, headline="No way", profile=_profile())
    manifest = formatrender.render_clip(black, tmp_path / "out.mp4", _mall(hook={"seconds": 0}), clip)
    assert manifest["hook_lines"] == [] and manifest["hook_text"] is None


@needs_ffmpeg
def test_the_key_word_is_yellow_and_the_words_stand_as_without_the_colour(black: Path, tmp_path: Path) -> None:
    def render(name: str, highlight: bool) -> Path:
        mall = _mall(captions={"words_per_chunk": 2, "size_px": 40, "highlight": highlight})
        return formatrender.render(black, tmp_path / name, mall, words=[_w(0.5, 1.0, "unbelievable"), _w(1.0, 1.5, "shot")],
                                   payoff_s=None, headline="", profile=_profile())

    coloured, plain = render("coloured.mp4", True), render("plain.mp4", False)
    line = x1, y1, x2, y2 = _box(coloured, 1.0, RED)
    width = x2 - x1
    first, last = (x1, y1, x1 + int(0.65 * width), y2), (x2 - int(0.2 * width), y1, x2, y2)  # i vart sitt ord

    def blue(video: Path, box: tuple[int, int, int, int]) -> float:
        """Så mycket blått ytan har mot rött: nära 1 för vitt och nära 0 för gult."""
        return _mean(video, 1.0, box, BLUE) / _mean(video, 1.0, box, RED)

    assert blue(coloured, first) < 0.3  # UNBELIEVABLE är gult
    assert blue(coloured, last) > 0.8  # SHOT är vitt
    assert blue(plain, first) > 0.8  # utan färg är hela raden vit
    assert line == pytest.approx(_box(plain, 1.0, RED), abs=10)  # samma plats och bredd som utan färg


@needs_ffmpeg
@pytest.mark.parametrize("mall", all_malls(), ids=lambda mall: mall.name)
def test_every_format_in_the_format_folder_renders_inside_the_safe_zone(black: Path, tmp_path: Path, mall: Mall) -> None:
    out = tmp_path / "out.mp4"
    clip = formatrender.Clip(words=LONG, payoff_s=None, headline=SIXTEEN, profile=_profile())
    manifest = formatrender.render_clip(black, out, mall, clip)
    info = probe(out)
    assert (info["width"], info["height"]) == (W, H)
    assert (manifest["hook_text"] is not None) == (mall.hook["seconds"] > 0)
    assert manifest["subtitles_applied"] == (mall.captions["words_per_chunk"] > 0)
    x1, y1, x2, y2 = _box(out, 0.75)  # rubriken eller undertexten, eller båda
    assert SIDE <= x1 and x2 <= W - SIDE
    assert SAFE_TOP <= y1 and y2 <= SAFE_BOTTOM


@needs_ffmpeg
def test_the_lines_of_a_hook_are_about_equally_wide(black: Path, tmp_path: Path) -> None:
    out = formatrender.render(black, tmp_path / "out.mp4", _mall(hook={"max_words": 12}), words=[], payoff_s=None,
                              headline="He peeked the corner and did not see this", profile=_profile())
    first, second = _bands(out, 1.0)  # bruten efter bredd hade "this" stått ensamt på andra raden
    assert (second[2] - second[0]) > 0.6 * (first[2] - first[0])


@needs_ffmpeg
def test_the_picture_zooms_in_at_the_payoff_and_back_again(pattern: Path, tmp_path: Path) -> None:
    def render(name: str, on: bool) -> Path:
        mall = _mall(layout="stacked", zoom={"on_payoff": on, "scale": 1.3})
        return formatrender.render(pattern, tmp_path / name, mall, words=[], payoff_s=3.0, headline="",
                                   profile=_profile(), reframe=CAMERA)

    plain, zoomed = render("plain.mp4", False), render("zoomed.mp4", True)
    assert _apart(plain, zoomed, 2.0) < 1.0  # före payoffen: samma bild
    assert _apart(plain, zoomed, 3.5) > 8.0  # i payoffen: inzoomad
    assert _apart(plain, zoomed, 7.5) < 1.0  # efteråt: tillbaka


@needs_ffmpeg
def test_a_too_long_clip_is_shortened_and_starts_with_the_payoff(brighter: Path, tmp_path: Path) -> None:
    mall = _mall(length_s=[5.0, 8.0], cold_open=True)  # längden som lista, som i mallens YAML
    # kampanjen tillåter korta klipp: med minst 7 s vore resten efter payoffen för kort, och den visades inte först
    out = formatrender.render(brighter, tmp_path / "out.mp4", mall, words=[], payoff_s=9.0, headline="",
                              profile=_profile(min_seconds=5.0))
    assert out == tmp_path / "out.mp4"
    info = probe(out)
    assert (info["width"], info["height"], info["has_audio"]) == (W, H, True)
    assert info["duration"] == pytest.approx(8.0, abs=0.15)  # råklippet är 12 s, formatet högst 8
    assert _luma(out, 0.2) == pytest.approx(_luma(brighter, 9.2), abs=4)  # klippet börjar med payoffen
    assert _luma(out, 3.3) < _luma(brighter, 9.0) - 10  # sedan hoppar det tillbaka till tiden före den


@needs_ffmpeg
def test_the_campaign_overlay_is_applied_and_the_manifest_says_so(black: Path, tmp_path: Path) -> None:
    make_overlay(tmp_path / "overlays" / "prov.png")
    profile = _profile(overlay_file="overlays/prov.png", text="twitch.tv/prov", text_required=True)
    clip = formatrender.Clip(words=[], payoff_s=None, headline="", profile=profile, root=tmp_path)
    manifest = formatrender.render_clip(black, tmp_path / "out.mp4", _mall(), clip)
    assert manifest["file"] == str(tmp_path / "out.mp4")
    assert manifest["format"] == "prov"
    assert manifest["overlay_applied"] is True and manifest["text_applied"] is True
    assert _luma(tmp_path / "out.mp4", 1.0) > 10  # den lila bilden ligger över den svarta


# ---------- make_finish: finish= till campaign.efterlikna.run ----------

SUBDIR = "efterlikna/20261129-180000"


@pytest.fixture(scope="module")
def tall(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ett stående råklipp, som clipsmith skär dem: redan 1080x1920."""
    return _raw(tmp_path_factory.mktemp("raw") / "tall.mp4", "color=c=black:s=1080x1920:r=30", seconds=9)


def _pick(start: float, title: str, headline: str = "", seconds: float = 9.0) -> PickResult:
    """Ett val som campaign.efterlikna.run sparar det i picks.json."""
    return PickResult(
        candidate=CandidateMoment(t_center=start + seconds / 2, score=5000.0, sources=["viral"], reasons=[]),
        pick=ClipPick(include=True, start_offset_s=start, end_offset_s=start + seconds, title=title,
                      headline=headline, reason="Egen version av ett viralt klipp."),
    )


def _timmy(settings: Settings) -> Profile:
    """Timmys kampanj med sin clipsmith-config och en overlay, så att regelkontrollen kan bli grön."""
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    make_overlay(settings.root / "overlays" / "skiimasktimmy.png")
    return load_profile("skiimasktimmy", settings.profiles_dir)


def _efterlikna(settings: Settings, tall: Path, picks: list[PickResult], mode: str) -> Path:
    """Det efterlikna.run lämnar till finish: picks.json med valen och råklippet med ordfil för det sista valet,
    i out/<VOD>/<subdir>/. mode: bildläget som clipsmith har lagt råklippet i."""
    raw = settings.out_dir / "123" / SUBDIR / f"clip_{len(picks):02d}_no_way.mp4"
    raw.parent.mkdir(parents=True)
    shutil.copy(tall, raw)
    save_words(raw, [_w(0.5, 1.0, "no"), _w(1.0, 1.5, "way")], CaptionConfig(),
               ReframeConfig(mode=mode, split_ratio=0.4))
    save_picks(picks, raw.parent / "picks.json")
    return raw


@needs_ffmpeg
def test_make_finish_renders_checks_and_logs_the_clips_of_efterlikna(settings: Settings, tall: Path) -> None:
    profile = _timmy(settings)
    raw = _efterlikna(settings, tall, [_pick(100.0, "No way he did that", "He did not see that coming")], "stacked")
    log = ClipLog(settings.data_dir / "klipp.db")
    mall = _mall(name="payoff-forst", layout="stacked", captions={"position": "middle"})

    finish = formatjobb.make_finish(mall, formatjobb.Run("123", profile, settings, log))
    result, = finish(SUBDIR)

    assert re.match(r"clip_(\d+)", result["file"]).group(1) == "01"  # så hittar efterlikna.run förebilden
    assert result["problems"] == []
    assert not any("layout" in warning for warning in result["warnings"])  # råklippet och mallen är båda stacked
    assert not {"", fraga.WARNING} & set(result["warnings"])  # valet har ingen varning om rubriken
    clip = log.get(result["id"])
    out = raw.parent / "klara" / raw.name
    assert (clip["status"], clip["file"]) == ("renderad", str(out))
    assert (clip["title"], clip["headline"]) == ("No way he did that", "He did not see that coming")
    assert (clip["start_s"], clip["end_s"]) == (100.0, 109.0)
    assert clip["viral_format"] == "payoff-forst"  # mallens namn, för Statistik per format
    assert out.with_suffix(".txt").read_text(encoding="utf-8").startswith("No way he did that")
    # Timmys kampanj kräver sin egen text, så rubriken är av: bara undertexten, strax under skarven (40 %)
    caption, = _bands(out, 0.75)
    assert H * 0.4 < (caption[1] + caption[3]) / 2 < H * 0.4 + 80


@needs_ffmpeg
def test_make_finish_keeps_the_placeholder_title_and_skips_a_clip_that_is_logged(settings: Settings, tall: Path) -> None:
    profile = _timmy(settings)
    pick = _pick(600.0, "Moment 0:10:00")
    pick.pick.headline_warning = fraga.WARNING  # inget rubrikförslag klarade kontrollen: titeln blir texten i bilden
    _efterlikna(settings, tall, [pick], "stacked")
    said = {"segments": [{"start": 600.0, "end": 603.0, "text": "that title", "words": [
        {"word": "that", "start": 600.5, "end": 601.0, "probability": 1.0},
        {"word": "title", "start": 601.0, "end": 601.5, "probability": 1.0}]}]}
    (settings.work_dir / "123").mkdir(parents=True)
    (settings.work_dir / "123" / "transcript.json").write_text(json.dumps(said), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")

    finish = formatjobb.make_finish(_mall(layout="zoom"), formatjobb.Run("123", profile, settings, log))
    result, = finish(SUBDIR)

    # repliken var förebildens titel, så efterlikna satte platshållaren: den byts inte mot repliken igen
    assert result["title"] == "Moment 0:10:00"
    assert any("placeholder" in problem for problem in result["problems"])
    assert log.get(result["id"])["status"] == "underkand"
    assert fraga.WARNING in result["warnings"] and fraga.WARNING in log.get(result["id"])["warnings"]
    assert any("layout" in warning for warning in result["warnings"])  # råklippet är stacked, mallen zoom
    assert finish(SUBDIR) == [{"file": "clip_01_no_way.mp4", "skipped": "already in the clip log"}]


@needs_ffmpeg
def test_make_finish_skips_a_broken_raw_clip_and_makes_the_next(settings: Settings, tall: Path) -> None:
    profile = _timmy(settings)
    picks = [_pick(50.0, "Broken"), _pick(100.0, "No way he did that")]
    good = _efterlikna(settings, tall, picks, "stacked")  # råklippet för det andra valet
    broken = good.with_name("clip_01_broken.mp4")
    broken.write_bytes(b"not a video")
    log = ClipLog(settings.data_dir / "klipp.db")

    job = formatjobb.Run("123", profile, settings, log)
    first, second = formatjobb.make_finish(_mall(layout="stacked"), job)(SUBDIR)

    assert first["file"] == "clip_01_broken.mp4"
    assert first["skipped"].startswith("rendering failed: ")
    assert not (good.parent / "klara" / broken.name).exists()
    assert second["problems"] == []
    assert [clip["file"] for clip in log.list()] == [str(good.parent / "klara" / good.name)]
    assert job.made == 1  # bara klippet som kom in i klipploggen räknas


@pytest.fixture(scope="module")
def minute(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ett liggande råklipp på 60 s (1920x1080, som VOD:en), som ett långt moment ur efterlikna."""
    return _raw(tmp_path_factory.mktemp("raw") / "minute.mp4", "color=c=black:s=1920x1080:r=30", seconds=60)


@needs_ffmpeg
@pytest.mark.parametrize("name", ["ett-ord-i-taget", "text-pa-bilden"])
def test_without_candidates_the_payoff_is_the_middle_of_the_model(settings: Settings, minute: Path,
                                                                   name: str) -> None:
    """Utan candidates.json och utan Claudes hook är payoffen förebildens mitt (valets kandidat), så att ett för
    långt klipp kortas runt mitten och inte bara behåller början."""
    profile = _timmy(settings)
    raw = settings.out_dir / "123" / SUBDIR / "clip_01_long.mp4"
    raw.parent.mkdir(parents=True)
    shutil.copy(minute, raw)
    save_picks([_pick(100.0, "A long moment", seconds=60.0)], raw.parent / "picks.json")  # kandidaten vid 130 s
    log = ClipLog(settings.data_dir / "klipp.db")

    result, = formatjobb.make_finish(load(name), formatjobb.Run("123", profile, settings, log))(SUBDIR)

    assert result["payoff_s"] == pytest.approx(30.0)  # mitten, räknat från råklippets start


@needs_ffmpeg
def test_the_middle_of_the_model_goes_before_a_better_candidate_in_the_widened_span(settings: Settings,
                                                                                     minute: Path) -> None:
    """Kandidaten med högst poäng ligger i spannet men före förebilden (som börjar 2 s efter spannet). Payoffen
    är ändå förebildens mitt."""
    profile = _timmy(settings)
    raw = settings.out_dir / "123" / SUBDIR / "clip_01_long.mp4"
    raw.parent.mkdir(parents=True)
    shutil.copy(minute, raw)
    save_picks([_pick(100.0, "A long moment", seconds=60.0)], raw.parent / "picks.json")  # kandidaten vid 130 s
    work = settings.work_dir / "123"
    work.mkdir(parents=True)
    save_candidates([CandidateMoment(100.5, 900.0, ["chat"], []), CandidateMoment(140.0, 10.0, ["chat"], [])],
                    work / "candidates.json")
    log = ClipLog(settings.data_dir / "klipp.db")

    result, = formatjobb.make_finish(load("text-pa-bilden"), formatjobb.Run("123", profile, settings, log))(SUBDIR)

    assert result["payoff_s"] == pytest.approx(30.0)


def test_the_payoff_is_the_best_candidate_inside_the_clip(tmp_path: Path) -> None:
    path = tmp_path / "candidates.json"
    save_candidates([CandidateMoment(105.0, 50.0, ["chat"], []), CandidateMoment(108.0, 90.0, ["clip"], []),
                     CandidateMoment(300.0, 500.0, ["clip"], [])], path)
    assert formatjobb.candidate_payoff(path, 102.0, 111.0) == pytest.approx(6.0)  # från råklippets start
    assert formatjobb.candidate_payoff(path, 200.0, 209.0) is None  # ingen kandidat i klippet
    assert formatjobb.candidate_payoff(tmp_path / "saknas.json", 102.0, 111.0) is None


# ---------- make_cut: cut= till campaign.efterlikna.run ----------


@pytest.fixture(scope="module")
def vod(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """En liggande VOD (1920x1080) som går från svart till vitt, så att ljusheten säger vilken sekund det är."""
    return _raw(tmp_path_factory.mktemp("vod") / "vod.mp4", "color=c=white:s=1920x1080:r=30,fade=t=in:st=0:d=12",
                seconds=12)


def _work(settings: Settings, vod: Path, said: float = 3.0) -> Path:
    """work/123/ som efter en vanlig körning: VOD:en, transkriptet ("no way" vid said, 3 s) och en kandidat 5 s
    senare."""
    work = settings.work_dir / "123"
    work.mkdir(parents=True)
    shutil.copy(vod, work / "123.mp4")
    words = [{"word": "no", "start": said, "end": said + 0.5, "probability": 1.0},
             {"word": "way", "start": said + 0.5, "end": said + 1.0, "probability": 1.0}]
    segment = {"start": said, "end": said + 1.0, "text": "no way", "words": words}
    (work / "transcript.json").write_text(json.dumps({"video_id": "123", "language": "en", "segments": [segment]}),
                                          encoding="utf-8")
    save_candidates([CandidateMoment(said + 5.0, 90.0, ["chat"], [])], work / "candidates.json")
    return work


@needs_ffmpeg
def test_make_cut_cuts_the_raw_clip_wide_so_that_the_format_decides_the_layout(settings: Settings, vod: Path) -> None:
    profile = _timmy(settings)
    _work(settings, vod)
    picks = [_pick(2.0, "No way he did that")]  # 2–11 s i VOD:en
    clip_dir = settings.out_dir / "123" / SUBDIR
    clip_dir.mkdir(parents=True)
    save_picks(picks, clip_dir / "picks.json")  # efterlikna.run sparar valen före klippningen
    mall = _mall(layout="stacked")
    run = formatjobb.Run("123", profile, settings, ClipLog(settings.data_dir / "klipp.db"))

    formatjobb.make_cut(mall, run)(picks, clip_dir)

    raw, = clip_dir.glob("clip_01_*.mp4")
    info = probe(raw)
    assert (info["width"], info["height"]) == (1920, 1080)  # liggande, utan reframe
    assert info["duration"] == pytest.approx(9.0, abs=0.1)
    assert _luma(raw, 1.0) == pytest.approx(_luma(vod, 3.0), abs=4)  # råklippet börjar där klippet börjar i VOD:en
    assert [(w["word"], w["start"]) for w in load_words(raw, raw)["words"]] == [("no", 1.0), ("way", 1.5)]
    assert run.uncut == 0

    result, = formatjobb.make_finish(mall, run)(SUBDIR)

    assert result["problems"] == []
    assert not any("layout" in warning for warning in result["warnings"])  # mallens bildläge gick att lägga på
    assert result["payoff_s"] == pytest.approx(4.5)  # förebildens mitt (6,5 s i VOD:en) före kandidaten vid 8 s
    out = probe(clip_dir / "klara" / raw.name)
    assert (out["width"], out["height"]) == (W, H)


@needs_ffmpeg
def test_make_cut_removes_a_broken_raw_clip_and_cuts_the_next(settings: Settings, vod: Path) -> None:
    profile = _timmy(settings)
    _work(settings, vod)
    no_times = ClipPick(include=True, start_offset_s=None, end_offset_s=None, title="No times")
    # VOD:en är 12 s: det första valet är tomt. Det tredje saknar tider.
    picks = [_pick(50.0, "After the end"), _pick(2.0, "No way he did that"),
             PickResult(candidate=CandidateMoment(0.0, 1.0, ["viral"], []), pick=no_times)]
    clip_dir = settings.out_dir / "123" / SUBDIR
    clip_dir.mkdir(parents=True)
    save_picks(picks, clip_dir / "picks.json")
    job = formatjobb.Run("123", profile, settings, ClipLog(settings.data_dir / "klipp.db"))

    formatjobb.make_cut(_mall(layout="stacked"), job)(picks, clip_dir)

    # det tomma råklippet och dess ordfil finns inte kvar
    left = sorted(file.name for file in clip_dir.glob("clip_*"))
    assert left == ["clip_02_no_way_he_did_that.mp4", "clip_02_no_way_he_did_that.words.json"]
    assert job.uncut == 2  # efterlikna.run får inget resultat från cut=, så här står hur många val som föll bort
    result, = formatjobb.make_finish(_mall(layout="stacked"), job)(SUBDIR)
    assert (result["file"], result["problems"]) == ("clip_02_no_way_he_did_that.mp4", [])


@pytest.fixture(scope="module")
def long_vod(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """En liggande VOD (1920x1080, som kampanjens rutor är mätta i) på 60 s som går från svart till vitt."""
    return _raw(tmp_path_factory.mktemp("vod") / "long.mp4", "color=c=white:s=1920x1080:r=30,fade=t=in:st=0:d=60",
                seconds=60)


@needs_ffmpeg
def test_a_short_moment_is_cut_from_earlier_so_that_the_clip_is_as_long_as_the_format(
    settings: Settings, long_vod: Path,
) -> None:
    profile = _timmy(settings)  # kampanjen tillåter 7–60 s
    _work(settings, long_vod, said=40.0)
    ((start, end),) = own_span([(30.0, 45.0)], profile.min_seconds, profile.max_seconds, 60.0)  # förebilden är 15 s
    picks = [_pick(start, "No way he did that", seconds=end - start)]
    clip_dir = settings.out_dir / "123" / SUBDIR
    clip_dir.mkdir(parents=True)
    save_picks(picks, clip_dir / "picks.json")
    mall = _mall(layout="stacked", length_s=[22.0, 44.0])
    log = ClipLog(settings.data_dir / "klipp.db")
    job = formatjobb.Run("123", profile, settings, log)

    formatjobb.make_cut(mall, job)(picks, clip_dir)
    result, = formatjobb.make_finish(mall, job)(SUBDIR)

    raw, = clip_dir.glob("clip_01_*.mp4")
    assert probe(raw)["duration"] == pytest.approx(22.0, abs=0.1)
    assert _luma(raw, 1.0) == pytest.approx(_luma(long_vod, 25.5), abs=4)  # råklippet börjar 24,5 s in i VOD:en
    assert load_words(raw, raw)["words"][0]["start"] == pytest.approx(15.5)  # "no" sägs 40 s in i VOD:en
    clip = log.get(result["id"])
    assert clip["start_s"] == pytest.approx(24.5)  # början flyttas bakåt, till uppbyggnaden före momentet
    assert clip["end_s"] == pytest.approx(45.0 + 1.5)  # slutet ligger kvar 1,5 s efter förebildens slut
    assert result["problems"] == []
    # mitten av det egna spannet (start–end: 38 s in i VOD:en med efterlikna 29,5–46,5 s), från råklippets start
    assert result["payoff_s"] == pytest.approx((start + end) / 2 - 24.5)
    assert probe(Path(clip["file"]))["duration"] >= 22.0 - 0.05  # minst formatets kortaste längd


@needs_ffmpeg
def test_efterlikna_run_makes_a_clip_in_the_format_with_make_cut_and_make_finish(settings: Settings, vod: Path) -> None:
    from campaign import efterlikna

    profile = _timmy(settings)
    work = _work(settings, vod, said=5.0)  # svaret på rubrikens fråga sägs 1,5 s in i klippet
    (work / "viral").mkdir()
    model = "https://www.tiktok.com/@x/video/1"  # bara länken till förebilden: ingen video hämtas
    moment = {"time": "0:00:04", "start": 4.0, "end": 9.0, "note": f"Their title (9000 visningar) {model}"}
    (work / "viral" / "facit.yaml").write_text(json.dumps({"vod": "123", "moments": [moment]}), encoding="utf-8")
    option = {"headline": "He never saw it", "question": "Did he see it?", "answer": "no way"}
    brain = SimpleNamespace(available=True, ask=lambda **_: {"headlines": [option], "title": "No way he did"})
    log = ClipLog(settings.data_dir / "klipp.db")
    mall = _mall(layout="stacked")
    run = formatjobb.Run("123", profile, settings, log)

    done = efterlikna.run("123", profile, settings, log=log, brain=brain, cut=formatjobb.make_cut(mall, run),
                          finish=formatjobb.make_finish(mall, run))

    assert done == 0
    clip, = log.list()
    assert (clip["status"], clip["title"], clip["headline"]) == ("renderad", "No way he did", "He never saw it")
    # egna tider: efterlikna.BEFORE_S före och AFTER_S efter förebildens
    assert (clip["start_s"], clip["end_s"]) == (4.0 - efterlikna.BEFORE_S, 9.0 + efterlikna.AFTER_S)
    assert model in clip["note"]  # efterlikna hittar klippet i resultatet och länkar förebilden
    out = probe(Path(clip["file"]))
    assert (out["width"], out["height"]) == (W, H)
    assert out["duration"] == pytest.approx(clip["end_s"] - clip["start_s"], abs=0.15)
