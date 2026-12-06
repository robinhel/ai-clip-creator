"""Undertexten och textlagren ur receptet som ASS (campaign.recipe_ass)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from campaign import recipe_ass

from .conftest import needs_subtitles


def _words(texts: list[str], gap: float = 0.1, length: float = 0.3) -> list[dict]:
    out, t = [], 0.0
    for text in texts:
        out.append({"text": text, "start": round(t, 3), "end": round(t + length, 3)})
        t += length + gap
    return out


def _recipe(words: list[dict], width: int = 1080, height: int = 1920, **caption) -> dict:
    track = {
        "id": "captions",
        "type": "captions",
        "enabled": True,
        "preset": "box",
        "words_per_page": 3,
        "max_lines": 2,
        "animation": "word-highlight",
        "position": {"x": 0.5, "y": 0.7},
        "style": {
            "font": "Montserrat",
            "size": 0.055,
            "spoken": "#FFFFFF",
            "active": "#FFD400",
            "upcoming": "#FFFFFF",
            "stroke": "#000000",
            "stroke_width": 0.006,
            "shadow": True,
            "box": None,
            "uppercase": True,
        },
        "words": words,
    }
    track.update(caption)
    return {
        "version": 1,
        "clip_id": 1,
        "source": {
            "kind": "raw",
            "file": "x.mp4",
            "in": 0.0,
            "out": 20.0,
            "min": 0.0,
            "max": 20.0,
            "offset": 0.0,
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
        },
        "format": {"width": width, "height": height, "fps": 30},
        "cuts": [],
        "cold_open": None,
        "layout": {"mode": "center", "webcam": None, "game": None, "split": 0.4},
        "tracks": [track],
    }


def _dialogues(text: str) -> list[list[str]]:
    return [line.split(",", 9) for line in text.splitlines() if line.startswith("Dialogue:")]


def _plain(ass_text: str) -> str:
    return re.sub(r"{[^}]*}", "", ass_text)


# ---------- A5: ord per sida ----------


def test_three_words_per_page_never_more_than_three_words_or_two_lines() -> None:
    words = _words(
        ["a", "superlongword", "hej", "jättelångt", "ord", "x", "y", "zz", "mycketlängre", "slut"]
    )
    for page in recipe_ass.pages(words, 3, 2):
        assert sum(len(line) for line in page) <= 3
        assert 1 <= len(page) <= 2


def test_the_written_ass_has_at_most_three_words_and_two_lines_per_event(tmp_path: Path) -> None:
    words = _words(
        ["a", "superlongword", "hej", "jättelångt", "ord", "x", "y", "zz", "mycketlängre", "slut"]
    )
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(_recipe(words), words, out, (1080, 1920))
    events = _dialogues(out.read_text(encoding="utf-8-sig"))
    assert events
    for event in events:
        text = _plain(event[9])
        assert text.count("\\N") <= 1
        assert len(text.replace("\\N", " ").split()) <= 3


def test_a_gap_of_half_a_second_starts_a_new_page() -> None:
    words = [
        {"text": "a", "start": 0.0, "end": 0.2},
        {"text": "b", "start": 0.7, "end": 0.9},
        {"text": "c", "start": 1.0, "end": 1.2},
    ]
    assert [
        [w["text"] for line in page for w in line] for page in recipe_ass.pages(words, 3, 2)
    ] == [["a"], ["b", "c"]]


def test_a_long_page_is_split_at_half_and_a_short_one_stays_on_one_line() -> None:
    long_page = recipe_ass.pages(_words(["superlong", "words", "here"]), 3, 2)
    assert [[w["text"] for w in line] for line in long_page[0]] == [
        ["superlong", "words"],
        ["here"],
    ]
    assert len(recipe_ass.pages(_words(["a", "b", "c"]), 3, 2)[0]) == 1
    assert len(recipe_ass.pages(_words(["superlong", "words", "here"]), 3, 1)[0]) == 1


def test_a_page_shows_until_the_next_page_but_at_most_0_8_s_after_its_last_word(
    tmp_path: Path,
) -> None:
    words = [{"text": "a", "start": 0.0, "end": 0.2}, {"text": "b", "start": 3.0, "end": 3.2}]
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(_recipe(words, words_per_page=1), words, out, (1080, 1920))
    events = _dialogues(out.read_text(encoding="utf-8-sig"))
    assert [(e[1], e[2]) for e in events] == [
        ("0:00:00.00", "0:00:00.20"),
        ("0:00:00.20", "0:00:01.00"),
        ("0:00:03.00", "0:00:03.20"),
        ("0:00:03.20", "0:00:04.00"),
    ]


# ---------- färger, animationer och stil ----------


def test_colours_are_ass_bgr_and_a_word_keeps_its_own_colour_and_scale(tmp_path: Path) -> None:
    words = [
        {"text": "nej", "start": 0.0, "end": 0.3, "style": {"color": "#FF3B30", "scale": 1.3}},
        {"text": "då", "start": 0.4, "end": 0.6},
    ]
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(_recipe(words), words, out, (1080, 1920))
    text = out.read_text(encoding="utf-8-sig")
    events = _dialogues(text)
    assert all(
        "\\1c&H303BFF&\\fscx130\\fscy130}NEJ" in e[9] for e in events
    )  # versaler, egen färg i alla lägen
    assert "\\1c&H00D4FF&\\fscx100\\fscy100}DÅ" in events[2][9]  # [1] är luckan  # aktiv: #FFD400


def test_karaoke_colours_spoken_words_active_and_word_by_word_hides_upcoming(
    tmp_path: Path,
) -> None:
    words = _words(["a", "b", "c"])
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(_recipe(words, animation="karaoke"), words, out, (1080, 1920))
    second = _dialogues(out.read_text(encoding="utf-8-sig"))[2][9]  # [1] är luckan mellan a och b
    assert re.search(r"\\1c&H00D4FF&[^}]*}A .*\\1c&H00D4FF&[^}]*}B .*\\1c&HFFFFFF&[^}]*}C", second)
    recipe_ass.write_ass(_recipe(words, animation="word-by-word"), words, out, (1080, 1920))
    first = _dialogues(out.read_text(encoding="utf-8-sig"))[0][9]
    assert re.search(r"\\alpha&HFF&[^}]*}B", first) and re.search(r"\\alpha&HFF&[^}]*}C", first)


def test_box_draws_a_box_layer_behind_the_active_word_only(tmp_path: Path) -> None:
    words = _words(["a", "b"])
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(
        _recipe(words, style={**_recipe([])["tracks"][0]["style"], "box": "#FFD400"}),
        words,
        out,
        (1080, 1920),
    )
    text = out.read_text(encoding="utf-8-sig")
    assert re.search(
        r"Style: Box,Montserrat ExtraBold,[\d.]+,&H00FFFFFF,&H000000FF,&H0000D4FF,", text
    )
    boxes = [e for e in _dialogues(text) if e[3] == "Box"]
    active = [e[9] for e in boxes if "\\3a&H00&" in e[9]]
    assert len(active) == 2 and "\\3a&H00&}A" in active[0] and "\\3a&H00&}B" in active[1]
    assert len(boxes) == len([e for e in _dialogues(text) if e[3] == "Text"])


def test_a_disabled_caption_track_writes_no_captions(tmp_path: Path) -> None:
    words = _words(["a"])
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(_recipe(words, enabled=False), words, out, (1080, 1920))
    assert _dialogues(out.read_text(encoding="utf-8-sig")) == []


def test_ass_special_characters_are_removed(tmp_path: Path) -> None:
    words = [{"text": "{\\b1}hej", "start": 0.0, "end": 0.3}]
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(_recipe(words), words, out, (1080, 1920))
    assert "B1}HEJ" not in out.read_text(encoding="utf-8-sig") and "HEJ" in out.read_text(
        encoding="utf-8-sig"
    )


def test_a_free_text_layer_has_its_place_time_scale_and_rotation(tmp_path: Path) -> None:
    recipe = _recipe([])
    recipe["tracks"].append(
        {
            "id": "t1",
            "type": "text",
            "text": "hej då",
            "start": 1.0,
            "end": 3.0,
            "transform": {"x": 0.25, "y": 0.3, "scale": 1.5, "rotate": 10},
            "style": {"font": "Montserrat", "size": 0.05, "color": "#00FF00", "stroke": "#000000"},
        }
    )
    recipe["tracks"].append(
        {
            "id": "t2",
            "type": "text",
            "text": "till slutet",
            "start": 2.0,
            "transform": {"x": 0.5, "y": 0.5, "scale": 1, "rotate": 0},
            "style": {"font": "Montserrat", "size": 0.05, "color": "#FFFFFF", "stroke": "#000000"},
        }
    )
    recipe["tracks"].append(
        {"id": "rubrik", "type": "text", "role": "headline", "text": "rubriken"}
    )
    recipe["cuts"] = [{"start": 0.0, "end": 0.5, "why": "hand"}]  # tiderna räknas från source.in
    out = tmp_path / "a.ass"
    recipe_ass.write_ass(recipe, [], out, (1080, 1920))
    events = _dialogues(out.read_text(encoding="utf-8-sig"))
    assert len(events) == 2  # rubriken ritas av finish_clip
    assert (events[0][1], events[0][2]) == ("0:00:00.50", "0:00:02.50")
    assert "\\pos(270,576)" in events[0][9] and "\\fscx150\\fscy150" in events[0][9]
    assert (
        "\\frz-10" in events[0][9]
        and "\\1c&H00FF00&" in events[0][9]
        and events[0][9].endswith("hej då")
    )
    assert events[1][2] == "0:00:19.50"  # utan end: till klippets slut


# ---------- A7: samma relativa plats i två storlekar ----------


def _numbers(text: str, pattern: str) -> list[float]:
    return [
        float(x) for m in re.findall(pattern, text) for x in (m if isinstance(m, tuple) else (m,))
    ]


def test_the_same_recipe_in_two_sizes_has_the_same_relative_place_and_size(tmp_path: Path) -> None:
    words = _words(["hej", "på", "dig"])
    small, big = tmp_path / "s.ass", tmp_path / "b.ass"
    recipe_ass.write_ass(_recipe(words, 540, 960), words, small, (540, 960))
    recipe_ass.write_ass(_recipe(words), words, big, (1080, 1920))
    s, b = small.read_text(encoding="utf-8-sig"), big.read_text(encoding="utf-8-sig")
    assert "PlayResX: 540" in s and "PlayResY: 960" in s and "PlayResX: 1080" in b
    pos = r"\\pos\(([\d.]+),([\d.]+)\)"
    assert [x * 2 for x in _numbers(s, pos)] == _numbers(b, pos)
    style = r"Style: Text,Montserrat ExtraBold,([\d.]+),"
    assert [x * 2 for x in _numbers(s, style)] == _numbers(b, style)


def _bright_box(ass: Path, size: tuple[int, int]) -> tuple[float, float, float, float]:
    """Textens ljusa pixlar på svart, som andelar av bilden: (vänster, topp, höger, botten)."""
    w, h = size
    fontsdir = str(recipe_ass.FONTS).replace(":", "\\:")
    pixels = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s={w}x{h}:d=1",
            "-vf",
            f"subtitles=filename='{ass}':fontsdir='{fontsdir}'",
            "-ss",
            "0.1",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    lit = [(i % w, i // w) for i, v in enumerate(pixels) if v > 128]
    xs, ys = [p[0] for p in lit], [p[1] for p in lit]
    return min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h


@needs_subtitles
def test_the_text_lands_on_the_same_relative_place_in_two_rendered_sizes(tmp_path: Path) -> None:
    words = _words(["hej", "på", "dig"])
    small, big = tmp_path / "s.ass", tmp_path / "b.ass"
    recipe_ass.write_ass(_recipe(words, 540, 960), words, small, (540, 960))
    recipe_ass.write_ass(_recipe(words), words, big, (1080, 1920))
    a, b = _bright_box(small, (540, 960)), _bright_box(big, (1080, 1920))
    assert all(abs(x - y) < 0.01 for x, y in zip(a, b)), (a, b)


@needs_subtitles
def test_libass_finds_the_recipe_fonts_in_the_fonts_folder(tmp_path: Path) -> None:
    words = _words(["hej"])
    for font, file in (
        ("Montserrat", "Montserrat-ExtraBold"),
        ("DM Serif Display", "DMSerifDisplay-Regular"),
        ("Poppins", "Poppins-Bold"),
        ("Anton", "Anton-Regular"),
        ("Bebas Neue", "BebasNeue-Regular"),
        ("Luckiest Guy", "LuckiestGuy-Regular"),
        ("Bangers", "Bangers-Regular"),
    ):
        ass = tmp_path / "a.ass"
        style = {**_recipe([])["tracks"][0]["style"], "font": font}
        recipe_ass.write_ass(_recipe(words, style=style), words, ass, (540, 960))
        fontsdir = str(recipe_ass.FONTS).replace(":", "\\:")
        log = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "debug",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=540x960:d=1",
                "-vf",
                f"subtitles=filename='{ass}':fontsdir='{fontsdir}'",
                "-frames:v",
                "1",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
        ).stderr
        selected = [line for line in log.splitlines() if "fontselect" in line]
        assert selected and all(f"-> {file}" in line for line in selected), selected


def test_the_google_fonts_can_be_chosen_with_licence_and_widths() -> None:
    from campaign import recipe

    widths = (recipe.FONTS_DIR / "widths.json").read_text(encoding="utf-8")
    for name in ("Poppins", "Anton", "Bebas Neue", "Luckiest Guy", "Bangers"):
        file = recipe.fonts()[name]
        assert file in widths
        # licensen ligger bredvid
        assert list(recipe.FONTS_DIR.glob(file.split("-")[0] + "-*.txt")), name
