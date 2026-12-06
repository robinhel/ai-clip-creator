"""Fas 5: nyckelbilder, genomskinlighet och textanimationer i ASS-filen (campaign.recipe_ass). Bara text, ingen
ffmpeg. Bildrutorna provas i test_fas5_render.py."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from campaign import recipe_ass

SIZE = (1080, 1920)


def _recipe(tracks: list[dict], cuts: list[dict] | None = None, out_s: float = 6.0) -> dict:
    return {
        "version": 1,
        "source": {"kind": "raw", "file": "raw.mp4", "in": 0.0, "out": out_s, "fps": 30},
        "format": {"width": 1080, "height": 1920, "fps": 30},
        "layout": {"mode": "center"},
        "cuts": cuts or [],
        "cold_open": None,
        "tracks": tracks,
    }


def _layer(**extra) -> dict:
    layer = {
        "id": "t1",
        "type": "text",
        "text": "HEJ",
        "start": 0.0,
        "end": 4.0,
        "transform": {"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0},
        "style": {"font": "Montserrat", "size": 0.05, "color": "#FF0000", "stroke": "#000000"},
    }
    layer.update(extra)
    return layer


def _captions(**extra) -> dict:
    track = {
        "id": "captions",
        "type": "captions",
        "enabled": True,
        "words_per_page": 3,
        "max_lines": 2,
        "animation": "word-highlight",
        "position": {"x": 0.5, "y": 0.7},
        "style": {
            "font": "Montserrat",
            "size": 0.05,
            "spoken": "#FFFFFF",
            "active": "#FFD400",
            "upcoming": "#FFFFFF",
            "stroke": "#000000",
            "stroke_width": 0.004,
            "shadow": False,
            "box": None,
        },
        "words": [{"text": "hej", "start": 0.5, "end": 1.5}],
    }
    track.update(extra)
    return track


def _events(recipe: dict, tmp_path: Path, words: list[dict] | None = None) -> list[dict]:
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(recipe, words or [], out, SIZE)
    found = []
    for line in out.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("Dialogue:"):
            parts = line.split(",", 9)
            found.append(
                {
                    "start": _sec(parts[1]),
                    "end": _sec(parts[2]),
                    "text": parts[9],
                    "layer": parts[0],
                }
            )
    return found


def _sec(stamp: str) -> float:
    h, m, s = stamp.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _xy(text: str) -> tuple[float, float, float, float]:
    """Platsen i händelsen: (x0, y0, x1, y1) ur \\move eller \\pos."""
    move = re.search(r"\\move\(([-\d.]+),([-\d.]+),([-\d.]+),([-\d.]+)\)", text)
    if move:
        return tuple(float(v) for v in move.groups())  # type: ignore[return-value]
    pos = re.search(r"\\pos\(([-\d.]+),([-\d.]+)\)", text)
    assert pos, text
    x, y = float(pos.group(1)), float(pos.group(2))
    return x, y, x, y


# ---------- utan nya fält: som förut ----------


def test_a_layer_without_new_fields_is_one_event_as_before(tmp_path) -> None:
    events = _events(
        _recipe([_layer()], cuts=[{"start": 1.0, "end": 2.0, "why": "hand"}]), tmp_path
    )
    assert len(events) == 1
    text = events[0]["text"]
    assert "\\pos(540,576)" in text and "\\move" not in text and "\\t(" not in text
    assert "\\1a" not in text and "\\alpha" not in text and "\\fad" not in text
    assert (events[0]["start"], events[0]["end"]) == (0.0, 3.0)


def test_captions_without_keyframes_are_as_before(tmp_path) -> None:
    recipe = _recipe([_captions()])
    events = _events(recipe, tmp_path, [{"text": "hej", "start": 0.5, "end": 1.5}])
    assert events and all(e["text"].startswith("{\\an5\\pos(540,1344)}") for e in events)
    assert not any("\\move" in e["text"] or "\\t(" in e["text"] for e in events)


# ---------- genomskinlighet ----------


def test_opacity_on_a_layer_gives_alpha_tags(tmp_path) -> None:
    layer = _layer(transform={"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0, "opacity": 0.5})
    (event,) = _events(_recipe([layer]), tmp_path)
    assert "\\1a&H80&" in event["text"] and "\\3a&H80&" in event["text"]


def test_opacity_1_adds_nothing(tmp_path) -> None:
    layer = _layer(transform={"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0, "opacity": 1})
    (event,) = _events(_recipe([layer]), tmp_path)
    assert "\\1a" not in event["text"]


# ---------- nyckelbilder ----------


def test_two_linear_keyframes_give_a_move_between_the_places(tmp_path) -> None:
    layer = _layer(
        keyframes=[
            {"t": 0.0, "x": 0.25, "y": 0.25, "ease": "linear"},
            {"t": 4.0, "x": 0.75, "y": 0.75},
        ]
    )
    (event,) = _events(_recipe([layer]), tmp_path)
    assert _xy(event["text"]) == (270, 480, 810, 1440)


def test_before_the_first_and_after_the_last_keyframe_the_value_stays(tmp_path) -> None:
    layer = _layer(keyframes=[{"t": 1.0, "x": 0.25}, {"t": 2.0, "x": 0.75}])
    events = _events(_recipe([layer]), tmp_path)
    assert _xy(events[0]["text"])[0] == 270 and _xy(events[0]["text"])[2] == 270
    assert _xy(events[-1]["text"])[0] == 810 and _xy(events[-1]["text"])[2] == 810
    assert events[0]["start"] == 0.0 and events[-1]["end"] == 4.0


def test_a_curve_is_split_into_steps_that_follow_the_ease(tmp_path) -> None:
    layer = _layer(keyframes=[{"t": 0.0, "x": 0.0, "ease": "in"}, {"t": 4.0, "x": 1.0}])
    events = _events(_recipe([layer]), tmp_path)
    assert len(events) > 3
    for e in events:  # varje steg börjar där kurvan in (u^2) är
        u = e["start"] / 4.0
        assert _xy(e["text"])[0] == pytest.approx(1080 * u * u, abs=6)


def test_scale_rotation_and_opacity_move_with_t(tmp_path) -> None:
    layer = _layer(
        keyframes=[
            {"t": 0.0, "scale": 1, "rotate": 0, "opacity": 1},
            {"t": 4.0, "scale": 2, "rotate": 90, "opacity": 0},
        ]
    )
    (event,) = _events(_recipe([layer]), tmp_path)
    text = event["text"]
    assert "\\fscx100" in text and "\\t(" in text
    after = text.split("\\t(", 1)[1]
    assert "\\fscx200" in after and "\\frz-90" in after and "\\1a&HFF&" in after


def test_keyframes_follow_the_source_across_a_cut(tmp_path) -> None:
    """Nyckelbildernas tid räknas från source.in: efter klippet fortsätter rörelsen där källan är."""
    layer = _layer(end=6.0, keyframes=[{"t": 0.0, "x": 0.0}, {"t": 6.0, "x": 1.0}])
    events = _events(_recipe([layer], cuts=[{"start": 2.0, "end": 4.0, "why": "hand"}]), tmp_path)
    assert len(events) == 2
    first, second = events
    assert _xy(first["text"])[0] == 0 and _xy(first["text"])[2] == pytest.approx(360)
    assert second["start"] == 2.0 and _xy(second["text"])[0] == pytest.approx(720)
    assert _xy(second["text"])[2] == pytest.approx(1080)


def test_caption_keyframes_move_and_scale_the_subtitles(tmp_path) -> None:
    track = _captions(
        keyframes=[{"t": 0.0, "x": 0.5, "y": 0.5, "scale": 1}, {"t": 2.0, "y": 0.7, "scale": 2}]
    )
    words = [{"text": "hej", "start": 0.0, "end": 2.0}]
    events = _events(_recipe([track]), tmp_path, words)
    first = events[0]
    assert _xy(first["text"])[1] == pytest.approx(960)
    assert "\\fscx100" in first["text"] and "\\fscx200" in first["text"].split("\\t(", 1)[1]


# ---------- textanimationer ----------


def test_fade_in_and_out_go_from_and_to_invisible(tmp_path) -> None:
    layer = _layer(animation={"in": "fade", "out": "fade", "duration": 0.5})
    events = _events(_recipe([layer]), tmp_path)
    assert events[0]["start"] == 0.0 and events[0]["end"] == pytest.approx(0.5)
    assert "\\1a&HFF&" in events[0]["text"].split("\\t(")[0]
    assert "\\1a&HFF&" in events[-1]["text"].split("\\t(")[1] and events[-1]["end"] == 4.0
    middle = [e for e in events if e["start"] >= 0.5 and e["end"] <= 3.5]
    assert middle and all("\\1a" not in e["text"] for e in middle)


def test_pop_grows_from_nothing(tmp_path) -> None:
    layer = _layer(animation={"in": "pop", "out": "none", "duration": 0.3})
    events = _events(_recipe([layer]), tmp_path)
    assert "\\fscx0\\" in events[0]["text"]
    assert "\\fscx100" in events[-1]["text"] and "\\t(" not in events[-1]["text"]


def test_slide_up_comes_from_below_and_slide_down_leaves_downwards(tmp_path) -> None:
    layer = _layer(animation={"in": "slide-up", "out": "slide-down", "duration": 0.3})
    events = _events(_recipe([layer]), tmp_path)
    assert _xy(events[0]["text"])[1] > 576
    assert _xy(events[-1]["text"])[3] > 576
    assert any(_xy(e["text"]) == (540, 576, 540, 576) for e in events)


def test_typewriter_shows_one_more_letter_per_step(tmp_path) -> None:
    layer = _layer(animation={"in": "typewriter", "out": "none", "duration": 0.3})
    events = _events(_recipe([layer]), tmp_path)
    hidden = [e["text"].split("}", 1)[1] for e in events[:3]]
    assert hidden == ["H{\\alpha&HFF&}EJ", "HE{\\alpha&HFF&}J", "HEJ"]


def test_a_long_animation_is_shortened_to_half_the_layer(tmp_path) -> None:
    layer = _layer(end=1.0, animation={"in": "fade", "out": "fade", "duration": 2.0})
    events = _events(_recipe([layer]), tmp_path)
    assert events[0]["end"] == pytest.approx(0.5) and events[-1]["start"] == pytest.approx(0.5)
