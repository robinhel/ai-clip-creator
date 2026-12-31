"""Delad skärm (läget split): klippet i 9:8 på övre halvan, en tyst bakgrundsvideo på nederhalvan, rubriken i en
vit ruta på skarven och ett stort ord i taget ovanför den.

Bakgrunden i testerna är 60 bildrutor där ljusheten är 20 + 3 * bildrutans nummer. Då går det att läsa i det
färdiga klippet vilken bildruta ur bakgrunden som visas. Allt görs med ffmpeg lavfi i tmp_path."""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from campaign import (
    bakgrunder,
    edit_templates,
    editor,
    finish,
    pipeline,
    recipe,
    recipe_render,
    review,
    subtitles,
    versions,
)
from campaign.cliplog import ClipLog
from campaign.finish import finish_clip, hook_fits, top_text_end
from campaign.media import probe
from campaign.profile import load_profile
from campaign.rules import check_clip
from campaign.workflow import finish_vod
from clipsmith.rendering import face
from clipsmith.rendering.clipper import _build_ffmpeg_cmd
from clipsmith.settings import CaptionConfig, ReframeConfig

from .conftest import PAKET, needs_ffmpeg, needs_subtitles, set_profile
from .test_api import client  # noqa: F401  (fixture)

FPS, LOOP = 30, 60
WORDS = [{"start": 0.5, "end": 3.5, "word": "MMMMMMMM"}, {"start": 3.6, "end": 4.5, "word": "gggg"}]
EMPTY = "There are no background videos"
BOXES = [  # rubriken, storleken och raderna i rutan. Samma lista finns i webbens test.
    ("What he did next 😳", 60, ["What he did next 😳"]),
    ("What RICH PEOPLE keep asking TJR for 😳", 60, ["What RICH PEOPLE", "keep asking TJR for 😳"]),
    ("TJR reveals how he got EXTRA TIPS at work 😳", 56, ["TJR reveals how he got", "EXTRA TIPS at work 😳"]),
    ("TJR reveals the one trick that got him EXTRA TIPS 😳", 48,
     ["TJR reveals the one trick", "that got him EXTRA TIPS 😳"]),
    ("What he did after losing EVERYTHING", 60, ["What he did after", "losing EVERYTHING"]),
    ("TJR reveals how he got EXTRA TIPS when he was working for DOORDASH 😳", 48,
     ["TJR reveals how he got", "EXTRA TIPS when he was", "working for DOORDASH 😳"]),
    ("Why RICH PEOPLE will never tell you how they made it 😳", 48,
     ["Why RICH PEOPLE", "will never tell you", "how they made it 😳"]),
]
HEADLINES = (BOXES[0][0], BOXES[1][0], BOXES[5][0])  # en, två och tre rader


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    fast = ["-c:v", "libx264", "-threads", "4", "-preset", "ultrafast", "-crf", "8"]
    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", fast)
    monkeypatch.setitem(finish.MELLANFIL_ARGS, "libx264", fast)


@pytest.fixture
def profile(settings):
    """Timmys kampanj utan text i bilden, så att pixlarna går att mäta."""
    base = load_profile("skiimasktimmy", settings.profiles_dir)
    return dataclasses.replace(base, text="", overlay_file=None, hook_text=False, min_seconds=1, max_seconds=60)


def _lavfi(path: Path, picture: str, tone: int, seconds: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", picture, "-f", "lavfi", "-i",
         f"sine=frequency={tone}:sample_rate=48000", "-t", str(seconds), "-c:v", "libx264", "-threads", "4",
         "-preset", "ultrafast", "-crf", "4", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def _counter(path: Path, tone_s: float = LOOP / FPS) -> Path:
    """Bakgrunden: bildruta n har ljusheten 20 + 3n. Ljudet kan vara längre än bilden."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"nullsrc=s=128x96:r={FPS}:d={LOOP / FPS},format=yuv420p,geq=lum='20+3*N':cb=128:cr=128",
         "-f", "lavfi", "-i", f"sine=frequency=3000:sample_rate=48000:duration={tone_s}",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "1", "-c:a", "aac", str(path)], check=True)
    return path


@pytest.fixture
def library(settings) -> Path:
    folder = bakgrunder.folder(settings.root)
    _counter(folder / "a.mp4")
    shutil.copy(folder / "a.mp4", folder / "b.mp4")
    return folder


def _luma(path: Path, crop: str) -> list[float]:
    """Medelljusheten (Y) i rutan crop (w:h:x:y), en per bildruta."""
    w, h = (int(v) for v in crop.split(":")[:2])
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"format=yuv420p,crop={crop},extractplanes=y",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    size = w * h
    return [sum(raw[i:i + size]) / size for i in range(0, len(raw), size)]


def _numbers(path: Path) -> list[int]:
    """Numret på bakgrundens bildruta i varje bildruta av klippet."""
    return [round((y - 20) / 3) for y in _luma(path, "64:64:500:1400")]


def _sound(path: Path) -> str:
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-f", "md5", "-"],
                          capture_output=True, text=True, check=True).stdout


def _rows(graph: str) -> list[int]:
    return [int(y) for y in re.findall(r"drawtext=[^\[]*?:y=(\d+):", graph)]


def _split_raw(settings, seconds: float = 6, colour: str = "white") -> Path:
    vod = _lavfi(settings.work_dir / "123" / "123.mp4", f"color={colour}:s=1920x1080:r={FPS}", 440, seconds)
    raw = settings.out_dir / "123" / "clip_01_no_way.mp4"
    raw.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(_build_ffmpeg_cmd(vod, 0, seconds, None, ReframeConfig(mode="split"), raw),
                   check=True, capture_output=True)
    return raw


# ---------- K1, K4, K5: bilden, ljudet och bakgrunden utan hopp ----------

PLANS = {
    "whole": None,
    "cut": {"pieces": [(0.0, 1.0), (2.0, 5.0)], "cold_open": False},
    "cold_open": {"pieces": [(4.0, 5.0), (0.0, 1.0), (2.0, 4.0)], "cold_open": True},
}


@needs_ffmpeg
@pytest.mark.parametrize("name", PLANS)
def test_the_background_fills_the_lower_half_without_jumps_and_without_sound(
    settings, profile, library, tmp_path, name
) -> None:
    raw = _split_raw(settings)
    plan = PLANS[name] and {**PLANS[name], "silence_cut_s": 0, "head_cut_s": 0, "fillers_cut": 0, "cold_open_s": 0}
    out = {}
    for frame in ("square", "split"):  # square: samma råklipp utan bakgrund
        out[frame] = tmp_path / f"{frame}.mp4"
        manifest = finish_clip(raw, out[frame], profile, settings.root, plan=plan, frame=frame, background="b.mp4")
        assert manifest["background"] == ("b.mp4" if frame == "split" else None)
    done = out["split"]
    info = probe(done)
    assert (info["width"], info["height"]) == (1080, 1920)
    assert min(_luma(done, "1080:956:0:0")) > 225  # klippet 0-960, från kant till kant
    count = len(_luma(out["square"], "2:2:0:0"))
    assert _numbers(done) == [n % LOOP for n in range(count)]  # jämnt över skarvarna, börjar om, samma längd
    assert _luma(done, "1080:2:0:962")[10] == pytest.approx(50, abs=3)  # bakgrunden börjar vid 960
    assert _sound(done) == _sound(out["square"])


@needs_ffmpeg
def test_a_background_with_a_longer_sound_and_another_frame_rate_still_works(settings, profile, tmp_path) -> None:
    folder = bakgrunder.folder(settings.root)
    _lavfi(folder / "wide.mp4", "color=gray:s=640x180:r=25", 3000, 1)
    out = tmp_path / "x.mp4"
    finish_clip(_split_raw(settings, 3), out, profile, settings.root, frame="split")
    lower = _luma(out, "1080:900:0:1000")
    assert len(lower) == 90 and min(lower) > 100  # täcker hela nederhalvan i varje bildruta


@needs_ffmpeg
def test_mirroring_and_speed_keep_the_background(settings, profile, library, tmp_path) -> None:
    out = tmp_path / "x.mp4"
    finish_clip(_split_raw(settings, 3), out, profile, settings.root, frame="split", look=",hflip", speed=1.2)
    assert _numbers(out) == [n % LOOP for n in range(90)]


# ---------- K6: Exact frame ----------


def _recipe(settings, **layout) -> dict:
    _split_raw(settings)
    return {
        "version": 1, "rendered_version": None, "clip_id": 1,
        "source": {"kind": "vod", "file": "work/123/123.mp4", "in": 0.0, "out": 6.0, "min": 0.0, "max": 6.0,
                   "offset": 0.0, "width": 1920, "height": 1080, "fps": FPS},
        "format": {"width": 1080, "height": 1920, "fps": FPS},
        "layout": {"mode": "split", "webcam": None, "game": None, "split": 0.4, "background": "b.mp4", **layout},
        "cuts": [{"start": 1.0, "end": 2.0, "why": "hand"}], "cold_open": [4.0, 5.0],
        "tracks": [{"id": "captions", "type": "captions", "enabled": True, "preset": "ett-ord",
                    **json.loads(json.dumps(recipe.PRESETS["ett-ord"])), "position": {"x": 0.5, "y": 0.395},
                    "words": [{"text": "hello", "start": 0.2, "end": 0.8}]}],
    }


@needs_ffmpeg
@needs_subtitles
def test_the_exact_frame_shows_the_same_background_as_the_finished_clip(
    settings, profile, library, tmp_path, monkeypatch
) -> None:
    r = recipe.validate(_recipe(settings))
    done = tmp_path / "done.mp4"
    manifest = recipe_render.render(r, {"id": 1, "title": ""}, profile, settings, done)
    assert manifest["background"] == "b.mp4"
    numbers = _numbers(done)
    assert numbers == [n % LOOP for n in range(180)]
    for n in (0, 1, 29, 30, 45, 59, 60, 61, 119, 120, 150, 179):  # skarvarna, varvets slut, sista bildrutan
        png, same = tmp_path / f"{n}.png", tmp_path / f"{n}-klar.png"
        recipe_render.frame(r, {"id": 1, "title": ""}, profile, settings, n / FPS, png)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(done), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1",
                        str(same)], check=True)
        assert _luma(png, "1080:960:0:0") == pytest.approx(_luma(same, "1080:960:0:0"), abs=0.3), n
        lower = "64:64:500:1400"  # bildrutan bredvid i bakgrunden skiljer 3
        assert _luma(png, lower) == pytest.approx(_luma(same, lower), abs=1.4), n
    real = finish._background_chain
    for wrong in (-1, 1):  # provar provet: en bildruta fel åt något håll syns
        monkeypatch.setattr(finish, "_background_chain", lambda at, fps, by=wrong: real(at + by / fps, fps))
        for n in (30, 119, 150):
            png, same = tmp_path / f"{n}-fel.png", tmp_path / f"{n}-klar.png"
            recipe_render.frame(r, {"id": 1, "title": ""}, profile, settings, n / FPS, png)
            assert _luma(png, lower) != pytest.approx(_luma(same, lower), abs=1.4), (n, wrong)


@needs_ffmpeg
@needs_subtitles
def test_zoom_stays_inside_the_picture_of_the_clip(settings, profile, library, tmp_path) -> None:
    r = _recipe(settings, keyframes=[{"t": 0, "zoom": 2}])
    _lavfi(settings.work_dir / "123" / "123.mp4",  # vit ruta mitt i källans förvalda ruta, resten grått
           f"color=0x606060:s=1920x1080:r={FPS},drawbox=x=810:y=420:w=300:h=240:color=white:t=fill", 440, 6)
    r["tracks"][0]["words"] = []
    png = tmp_path / "zoom.png"
    recipe_render.frame(recipe.validate(r), {"id": 1, "title": ""}, profile, settings, 1.5, png)
    assert min(_luma(png, "480:380:300:290")) > 225  # mitten av klippets bild, dubbelt så stor
    assert max(_luma(png, "100:900:0:20")) < 130
    r["layout"]["keyframes"], plain = [], tmp_path / "plain.png"
    recipe_render.frame(recipe.validate(r), {"id": 1, "title": ""}, profile, settings, 1.5, plain)
    lower = "64:64:500:1400"
    assert _luma(plain, lower) == pytest.approx([155], abs=2)  # bildruta 45; PNG sänker ljusheten lite
    assert _luma(png, lower) == pytest.approx(_luma(plain, lower), abs=0.3)  # bakgrunden rörs inte


def _shown(path: Path) -> dict[float, tuple[float, int]]:
    """Per bildrutas tid: ljusheten i klippets bild och numret på bakgrundens bildruta."""
    times = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "frame=pts_time",
                            "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.split()
    seen = zip(_luma(path, "64:64:500:450"), _numbers(path), strict=True)
    return dict(zip((round(float(t.strip(",")), 3) for t in times), seen, strict=True))


@needs_ffmpeg
@pytest.mark.parametrize(("start", "keep"), [(0.5, "1"), (0.503, "not(eq(n,40))")])  # hel, och med en lucka
def test_zoom_keeps_every_frame_at_its_time(settings, profile, library, tmp_path, start, keep) -> None:
    r = _recipe(settings)
    source = settings.work_dir / "123" / "123.mp4"  # bildruta n har ljusheten 20 + 2 * (n % 100)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"nullsrc=s=192x108:r={FPS}:d=6,format=yuv420p,geq=lum='20+mod(2*N,200)':cb=128:cr=128,"
         f"scale=1920:1080,select='{keep}'", "-fps_mode", "vfr", "-c:v", "libx264", "-threads", "4",
         "-preset", "ultrafast", "-crf", "4", str(source)], check=True)
    r["source"]["in"], r["source"]["out"], r["cold_open"] = start, start + 5, None
    r["tracks"][0]["words"] = []
    done = {}
    for name, keys in (("plain", []), ("zoom", [{"t": 0.5, "zoom": 1}, {"t": 3, "zoom": 1.5}])):
        r["layout"]["keyframes"] = keys
        done[name] = tmp_path / f"{name}.mp4"
        recipe_render.render(recipe.validate(r), {"id": 1, "title": ""}, profile, settings, done[name])
    plain, zoomed = _shown(done["plain"]), _shown(done["zoom"])
    assert len(plain) >= 118  # 4 s
    for t, (light, number) in plain.items():
        near = min(zoomed, key=lambda other: abs(other - t))
        assert near == pytest.approx(t, abs=0.002)
        assert zoomed[near] == (pytest.approx(light, abs=1), number), t  # bildrutan bredvid skiljer 2 och 1
    if keep == "1":  # Exact frame: delens första bildruta ligger en halv bildruta efter noll
        for n in (0, 29, 30, 60, 118):
            png, same = tmp_path / f"{n}.png", tmp_path / f"{n}-klar.png"
            recipe_render.frame(recipe.validate(r), {"id": 1, "title": ""}, profile, settings, n / FPS, png)
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(done["zoom"]), "-vf", f"select=eq(n\\,{n})",
                            "-frames:v", "1", str(same)], check=True)
            assert _luma(png, "64:64:500:450") == pytest.approx(_luma(same, "64:64:500:450"), abs=1), n
            assert _numbers(png) == _numbers(same), n


# ---------- K2: undertexten, ett stort ord i taget ----------


def _white(path: Path, box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Ramen runt det vita inom box (x0, y0, x1, y1), i hela bildens pixlar."""
    with Image.open(path) as image:
        found = image.convert("L").crop(box).point(lambda v: 255 if v > 200 else 0).getbbox()
    assert found is not None
    return found[0] + box[0], found[1] + box[1], found[2] + box[0], found[3] + box[1]


def _still(video: Path, n: int, png: Path) -> Path:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1",
                    str(png)], check=True)
    return png


@needs_ffmpeg
@needs_subtitles
@pytest.mark.parametrize("style", ["box", "outline"])
def test_the_subtitles_of_a_run_are_one_big_word_above_the_box(settings, profile, library, tmp_path, style) -> None:
    raw = _split_raw(settings, 2, "0x303030")
    words = [{"start": 0.0, "end": 0.5, "word": "like"}, {"start": 0.5, "end": 1.0, "word": "HHH"}]
    data = {"words": words, "caption": CaptionConfig(enabled=True, style=style).model_dump(),
            "reframe": {"mode": "split", "split_ratio": 0.4}}
    ass, out = tmp_path / "t.ass", tmp_path / "text.mp4"
    subtitles.write_ass(data, 0.0, 2.0, ass)
    text = ass.read_text(encoding="utf-8-sig")
    assert "Anton" in text and "LIKE" in text and not any("LIKE" in x and "HHH" in x for x in text.splitlines())
    finish_clip(raw, out, profile, settings.root, frame="split", subtitles=ass)
    for n in (5, 20):
        x0, y0, x1, y1 = _white(_still(out, n, tmp_path / f"{n}.png"), (0, 0, 1080, 960))
        assert y1 - y0 == pytest.approx(73, abs=2)
        assert (y0 + y1) / 2 == pytest.approx(0.395 * 1920, abs=12) and (x0 + x1) / 2 == pytest.approx(540, abs=4)


def test_the_words_of_a_part_get_times_from_its_start(tmp_path) -> None:
    words = [{"start": 0.5, "end": 0.9, "word": "before"}, {"start": 2.5, "end": 3.0, "word": "{inside}"},
             {"start": 9.0, "end": 9.5, "word": "after"}]
    data = {"words": words, "caption": CaptionConfig(enabled=True).model_dump(),
            "reframe": {"mode": "split", "split_ratio": 0.4}}
    subtitles.write_ass(data, 2.0, 5.0, tmp_path / "t.ass")
    line, *more = [x for x in (tmp_path / "t.ass").read_text(encoding="utf-8-sig").splitlines() if "Dialogue" in x]
    assert "0:00:00.50" in line and line.endswith("INSIDE")
    assert all("BEFORE" not in x and "AFTER" not in x for x in more)


def _checked(r: dict, profile, settings) -> dict:
    return recipe.check(r, {"id": 1, "title": "t"}, profile, settings)


def _bare(mode: str = "split", y: float = 0.395, headline: str | None = None, **captions) -> dict:
    preset = json.loads(json.dumps(recipe.PRESETS["gul-aktiv"]))
    return {"source": {"in": 0.0, "out": 5.0, "fps": 30}, "cuts": [], "cold_open": None,
            "layout": {"mode": mode, "split": 0.4},
            "tracks": [{"id": "captions", "type": "captions", "enabled": True, "preset": "gul-aktiv", **preset,
                        "position": {"x": 0.5, "y": y}, "words": [{"text": "a", "start": 0, "end": 1}], **captions},
                       *([] if headline is None else [{"id": "h", "type": "text", "role": "headline", "text": headline}])]}


@pytest.mark.parametrize(("body", "red"), [
    (_bare(), False),
    (_bare(y=0.445), False),  # slutar precis på skarven
    (_bare(y=0.5), True),
    (_bare(y=0.6), False),  # helt på bakgrunden
    (_bare(y=0.47, max_lines=1), False),
    (_bare(y=0.47), True),
    (_bare(y=0.5, enabled=False), False),
    (_bare(mode="square", y=0.5), False),
    (_bare(keyframes=[{"t": 0, "y": 0.44, "scale": 1.5}]), True),
    (_bare(headline=HEADLINES[1], y=0.395), False),  # slutar på 0.45, rutan för två rader börjar på 0.4531
    (_bare(headline=HEADLINES[1], y=0.4), True),
    (_bare(headline=HEADLINES[2], y=0.395), True),  # rutan för tre rader börjar på 0.4458
    (_bare(headline=HEADLINES[2], y=0.39), False),
    (_bare(headline=HEADLINES[1], y=0.61), False),  # helt under rutan, som slutar på 0.5469
    (_bare(headline=HEADLINES[1], y=0.6), True),
    (_bare(headline=HEADLINES[1], y=0.6, enabled=False), False),
    (_bare(mode="square", headline="He said no way", y=0.5), False),
    (_bare(keyframes=[{"t": 0, "y": 0.3}, {"t": 2, "y": 0.7}]), True),  # åker över skarven
])
def test_subtitles_across_the_seam_or_the_box_are_a_red_rule(settings, profile, body, red) -> None:
    result = _checked(body, dataclasses.replace(profile, hook_text=True), settings)
    seam = [rule for rule in result["rules"] if rule["id"] == "seam"]
    assert [rule["level"] for rule in seam] == (["red"] if red else [])
    assert result["ok"] is not red


def test_without_a_headline_only_the_seam_counts(settings, profile) -> None:
    body = _bare(headline=HEADLINES[2], y=0.445)
    assert _checked(body, profile, settings)["ok"]  # kampanjen visar ingen rubrik
    assert not _checked(body, dataclasses.replace(profile, hook_text=True), settings)["ok"]


@pytest.mark.parametrize("title", HEADLINES)
def test_the_default_subtitles_never_touch_the_box(settings, profile, title) -> None:
    body = _bare(headline=title, preset="ett-ord", **json.loads(json.dumps(recipe.PRESETS["ett-ord"])))
    assert _checked(body, dataclasses.replace(profile, hook_text=True), settings)["ok"]


# ---------- K3: rubriken i en vit ruta på skarven ----------


@pytest.fixture
def titled(profile):
    return dataclasses.replace(profile, hook_text=True)


@pytest.mark.parametrize(("title", "size", "lines"), BOXES)
def test_the_size_and_the_lines_of_the_headline(title, size, lines) -> None:
    assert finish.seam_layout(title)[:2] == (size, lines)


def test_no_text_gives_no_box() -> None:
    assert finish.seam_layout("").lines == [] == finish.seam_layout("😳").lines
    assert finish.seam_height("") == 0


@needs_ffmpeg
@pytest.mark.parametrize(("title", "height"), list(zip([title for title, *_ in BOXES], (110, 180, 172, 152, 180, 208, 208))))
def test_the_headline_is_a_white_box_on_the_seam(settings, titled, library, tmp_path, title, height) -> None:
    titled = dataclasses.replace(titled, hook_style="serif")  # stilen gäller inte i rutan: inga versaler
    raw, out = _split_raw(settings, 1, "0x303030"), tmp_path / "x.mp4"
    finish_clip(raw, out, titled, settings.root, frame="split", title=title)
    png = _still(out, 10, tmp_path / "x.png")
    x0, y0, x1, y1 = _white(png, (0, 0, 1080, 1920))
    assert finish.seam_height(title) == height
    assert (y0, y1) == (pytest.approx(960 - height / 2, abs=1), pytest.approx(960 + height / 2, abs=1))
    assert x1 - x0 <= 734 and (x0 + x1) / 2 == pytest.approx(540, abs=1)
    with Image.open(png) as image:
        inside = image.convert("RGB").crop((x0 + 2, y0 + 18, x1 - 2, y1 - 18))
        assert image.convert("L").getpixel((x0 + 1, y0 + 1)) < 200  # rundade hörn
        edge = image.convert("L").crop((x0 + 2, y0 + 18, x0 + 20, y1 - 18))
        assert min(edge.getdata()) > 200  # luft åt sidan
        colours = [colour for _, colour in inside.getcolors(1 << 20)]
    assert min(sum(colour) for colour in colours) < 60  # svart text
    assert any(max(colour) - min(colour) > 90 for colour in colours) is ("😳" in title)  # emojin i färg


def test_the_headline_must_fit_on_three_lines(settings, titled) -> None:
    long = " ".join(["WWWWWWWW"] * 8)  # 71 tecken, men för breda för tre rader
    assert hook_fits(titled, settings.root, HEADLINES[2], frame="split")
    assert not hook_fits(titled, settings.root, long, frame="split")
    size, lines, _ = finish.seam_layout(long)
    assert (size, len(lines)) == (48, 3) and lines[-1].endswith("…")
    red = [x for x in _checked(_bare(y=0.3, headline=long), titled, settings)["rules"] if x["level"] == "red"]
    assert [x["id"] for x in red] == ["headline"]


def test_the_box_is_not_text_at_the_top(settings, titled) -> None:
    assert top_text_end(titled, settings.root, HEADLINES[1], frame="split") == 0
    texted = dataclasses.replace(titled, text="twitch.tv/x", text_position="top")
    assert 0 < top_text_end(texted, settings.root, HEADLINES[1], frame="split") < 400


def test_a_sticker_in_the_middle_does_not_cover_the_box(settings, titled, tmp_path) -> None:
    file = settings.root / "stickers" / "s.png"
    file.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (100, 100), "red").save(file)
    pick = {"file": "s.png", "position": "center", "start_s": 0, "duration_s": 2}
    placed = versions._sticker(settings, titled, pick, 9.0, HEADLINES[1], None, "split")
    assert placed["y"] + placed["h"] <= 870  # ovanför rutan
    old = versions._sticker(settings, titled, pick, 9.0, HEADLINES[1], None, "square")
    assert old["y"] == 800


def test_a_headline_of_a_sentence_is_allowed_only_in_split(settings, titled) -> None:
    title = "TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳"
    assert _checked(_bare(y=0.3, headline=title), titled, settings)["ok"]
    old = _checked(_bare(mode="square", y=0.5, headline=title), titled, settings)
    assert [x["id"] for x in old["rules"] if x["level"] == "red"] == ["headline"]


@needs_ffmpeg
def test_the_campaigns_text_and_overlay_stand_on_the_clip_under_the_box(settings, titled, library, tmp_path) -> None:
    overlay = tmp_path / "ov.png"
    Image.new("RGBA", (1080, 1920), (255, 0, 0, 255)).save(overlay)
    full = dataclasses.replace(titled, overlay_mode="full")
    raw, out = _split_raw(settings, 1), tmp_path / "x.mp4"
    finish_clip(raw, out, full, settings.root, frame="split", title=HEADLINES[1], overlay=overlay)
    _, y0, _, y1 = _white(_still(out, 5, tmp_path / "o.png"), (0, 0, 1080, 1920))
    assert (y0, y1) == (pytest.approx(870, abs=1), pytest.approx(1050, abs=1))  # rubriken ligger överst
    texted = dataclasses.replace(titled, text="twitch.tv/x", text_position="top")
    finish_clip(raw, out, texted, settings.root, frame="split")
    with Image.open(_still(out, 5, tmp_path / "t.png")) as image:
        assert min(image.convert("L").crop((0, 100, 1080, 250)).getdata()) < 60  # svart kant runt vit text på vitt


# ---------- den förvalda rutan med ansiktet i mitten ----------


@pytest.fixture
def faces(monkeypatch):
    """Ett stort ansikte (hela höjden) vid 0.7 av bredden, och en lista över tiderna det söks på."""
    asked: list[tuple[float, float]] = []

    def find(video, spans, step=0.2):
        asked.extend(spans)
        # var tredje är fel: medianen gäller
        return [(a, (0.7, 0.5, 0.5) if (i + 1) % 3 else (0.1, 0.1, 0.1)) for i, (a, _) in enumerate(spans)]

    face._typical.cache_clear()
    monkeypatch.setattr(face, "_faces", find)
    yield asked
    face._typical.cache_clear()


RIGHT, RIGHT_SHARE = [706, 0, 1214, 1080], [0.3677, 0.0, 0.6323, 1.0]  # vid kanten: 0.7 * 1920 + 607 är utanför
MIDDLE_SHARE = [0.1833, 0.0, 0.6323, 1.0]


@needs_ffmpeg
def test_a_run_centres_the_box_on_the_face_and_saves_it(settings, campaign, library, faces) -> None:
    from types import SimpleNamespace

    from clipsmith.models.transcript import Transcript

    vod = _lavfi(settings.work_dir / "123" / "123.mp4", f"color=white:s=1920x1080:r={FPS}", 440, 6)
    cfg = pipeline.clipsmith_config(campaign, settings)
    pick = SimpleNamespace(title_es="x", start_offset_s=0.0, end_offset_s=5.0, payoff_start_s=None, payoff_end_s=None)
    raw, = pipeline.cut_picks(vod, Transcript("", "", []), [SimpleNamespace(pick=pick, webcam_rect=None)],
                              settings.out_dir / "123", cfg)
    once = len(faces)
    assert 0 < once <= 20 and all(0 <= a == b <= 5 for a, b in faces)
    assert subtitles.load_words(raw, raw)["reframe"]["gameplay_rect"] == RIGHT
    layout = recipe.default_recipe(_logged(settings, campaign, raw), campaign, settings)["layout"]
    assert layout["game"] == RIGHT_SHARE and len(faces) == once  # läses ur ordfilen
    data = subtitles.load_words(raw, raw)
    subtitles.save_words(raw, [], CaptionConfig(**data["caption"]), ReframeConfig(**data["reframe"]), raw)
    assert subtitles.load_words(raw, raw)["reframe"]["gameplay_rect"] == RIGHT  # kvar när orden sparas om


@needs_ffmpeg
def test_the_server_fills_in_the_box_once(settings, profile, library, faces) -> None:
    _split_raw(settings)
    for how in ("put", "template"):
        face._typical.cache_clear()
        saved = _recipe(settings, mode="square")
        first = _change(how, saved, {"mode": "split"}, profile, settings)
        assert first["layout"]["game"] == RIGHT_SHARE
        once = len(faces)
        again = _change(how, first, {"mode": "split"}, profile, settings)
        assert again["layout"]["game"] == first["layout"]["game"] and len(faces) == once
        assert _change(how, saved, {"mode": "center"}, profile, settings)["layout"]["game"] is None
        assert len(faces) == once  # andra lägen letar inte


@needs_ffmpeg
def test_without_a_face_the_box_is_in_the_middle(settings, profile, library, faces, monkeypatch) -> None:
    monkeypatch.setattr(face, "_faces", lambda *a, **k: [])
    out = _change("put", _recipe(settings, mode="square"), {"mode": "split"}, profile, settings)
    assert out["layout"]["game"] == MIDDLE_SHARE


# ---------- samma bild i körningen, editorn och en version ----------


@needs_ffmpeg
@needs_subtitles
def test_the_run_the_editor_and_a_version_give_the_same_picture(settings, campaign, library, tmp_path) -> None:
    campaign = dataclasses.replace(campaign, hook_text=True)
    log, results = _run(settings, campaign)
    title = HEADLINES[1]
    editor.edit_clip(log.get(results[0]["id"]), campaign, settings, log, title=title, headline=title)
    clip = log.get(results[0]["id"])
    ready = versions._ready(settings, log, clip) | {"profile": campaign}
    version = log.get(versions._render(settings, log, ready, ready["in_s"], ready["out_s"], trim=False, new_start=False))
    r, made = recipe.default_recipe(clip, campaign, settings), tmp_path / "editor.mp4"
    recipe_render.render(recipe.validate(r), clip, campaign, settings, made)
    stills = [_still(Path(f), 40, tmp_path / f"{i}.png") for i, f in enumerate((clip["file"], version["file"], made))]
    images = [Image.open(png).convert("L") for png in stills]
    assert _white(stills[0], (173, 1000, 907, 1200))[3] == pytest.approx(1050, abs=1)  # rutan finns
    assert min(images[0].crop((100, 700, 980, 820)).getdata()) < 60  # och ordets svarta kant
    for other in images[1:]:
        for box in ((100, 650, 980, 860), (173, 866, 907, 1054), (300, 1200, 780, 1700)):  # ordet, rutan, bakgrunden
            a, b = (list(image.crop(box).getdata()) for image in (images[0], other))
            assert sum(abs(x - y) for x, y in zip(a, b)) / len(a) < 1.5, box


@needs_ffmpeg
@needs_subtitles
def test_the_exact_frame_shows_the_same_word_as_the_file(settings, profile, library, tmp_path) -> None:
    """ASS-tider har hundradelar. Avrundas de en gång till för den korta biten byter ordet en bildruta fel."""
    r = _recipe(settings, mode="center") | {"cuts": [], "cold_open": None}
    r["tracks"][0]["words"] = [{"text": "MMMM", "start": 0.2, "end": 1.705}, {"text": "I", "start": 1.705, "end": 3.33},
                               {"text": "MMMM", "start": 3.33, "end": 4.0}]
    r, out = recipe.validate(r), tmp_path / "ut.mp4"
    recipe_render.render(r, {"id": 1, "title": ""}, profile, settings, out)
    for n in (50, 51, 52, 99, 100, 101):
        png = tmp_path / f"{n}.png"
        recipe_render.frame(r, {"id": 1, "title": ""}, profile, settings, n / FPS, png)
        a, b = (Image.open(f).convert("L").crop((240, 690, 840, 830)) for f in (png, _still(out, n, tmp_path / "f.png")))
        assert sum(abs(x - y) for x, y in zip(a.getdata(), b.getdata())) / (600 * 140) < 1.5, n


# ---------- varningen om rubriken ----------


@needs_ffmpeg
@needs_subtitles
def test_a_headline_warning_is_shown_but_stops_nothing(settings, campaign, library) -> None:
    raw = _split_raw(settings)
    subtitles.save_words(raw, WORDS, CaptionConfig(enabled=True), ReframeConfig(mode="split"), raw)
    pick = {"title": "One", "start_offset_s": 0.0, "end_offset_s": 6.0, "headline": "He won $70K",
            "headline_warning": "The headline gives away the answer."}
    (settings.work_dir / "123" / "picks.json").write_text(json.dumps([{"pick": pick}]), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    result, = finish_vod("123", campaign, settings, log, review=False)
    clip = log.get(result["id"])
    assert "The headline gives away the answer." in clip["warnings"] and "gives away" not in str(clip["problems"])


@needs_ffmpeg
@needs_subtitles
@pytest.mark.parametrize(("mode", "shown", "warned"), [("split", True, 1), ("split", False, 0), ("square", True, 0)])
def test_a_clip_without_a_headline_gets_the_warning_only_in_split(settings, campaign, library, mode, shown,
                                                                 warned) -> None:
    """Klipp ur chatten, sökningen och egna ögonblick har bara en titel. Den är inte kontrollerad."""
    from campaign import fraga

    raw = _split_raw(settings)
    subtitles.save_words(raw, WORDS, CaptionConfig(enabled=True), ReframeConfig(mode=mode), raw)
    pick = {"title": "One", "start_offset_s": 0.0, "end_offset_s": 6.0}
    (settings.work_dir / "123" / "picks.json").write_text(json.dumps([{"pick": pick}]), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    result, = finish_vod("123", dataclasses.replace(campaign, hook_text=shown), settings, log, review=False)
    assert log.get(result["id"])["warnings"].count(fraga.WARNING) == warned


def _split_run(settings, monkeypatch, *options: dict, brain=None, **pick) -> dict:
    """En hel körning i split där Claude, nedladdningen och urvalet är påhittade. Returnerar körningens rad."""
    from campaign import fraga
    from clipsmith.db.models import Run
    from clipsmith.db.session import get_session

    from .test_fas1_ogonblick import VOD, _make_clips_setup, _pick
    from .test_fraga import FakeBrain
    from .test_natt_lage import _run as new_run

    cut, done = pipeline.cut_picks, pipeline.finish
    result = _pick(0.0, 6.0, "One")
    result.pick.headlines = list(options)
    for key, value in pick.items():
        setattr(result.pick, key, value)
    _make_clips_setup(settings, monkeypatch, [result])
    monkeypatch.setattr(pipeline, "cut_picks", cut)
    monkeypatch.setattr(pipeline, "finish", done)
    monkeypatch.setattr(pipeline, "Brain", lambda *a, **k: FakeBrain(available=False))
    monkeypatch.setattr(fraga, "Brain", lambda *a, **k: brain or FakeBrain(available=False))
    config = settings.root / "config.timmy.yaml"
    config.write_text(re.sub(r"(?m)^  mode: \w+", "  mode: split", config.read_text(encoding="utf-8")), encoding="utf-8")
    set_profile(settings, on_screen_text={"text": "", "required": False, "hook_text": True})  # Timmy visar den inte
    said = "he looked and found an old car".split()
    words = [{"start": t * 0.7, "end": t * 0.7 + 0.5, "word": word, "probability": 1.0}
             for t, word in enumerate(said)]
    transcript = {"video_id": VOD, "language": "en",
                  "segments": [{"start": 0.0, "end": 5.0, "text": " ".join(said), "words": words}]}
    (settings.work_dir / VOD / "transcript.json").write_text(json.dumps(transcript), encoding="utf-8")
    _lavfi(settings.work_dir / VOD / f"{VOD}.mp4", f"color=white:s=1920x1080:r={FPS}", 440, 6)
    run_id = new_run("pending", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(run_id, VOD, "skiimasktimmy", None)
    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings)
    db = get_session()
    run = db.get(Run, run_id)
    state = {"status": run.status.value, "error": run.error}
    db.close()
    return state


@needs_ffmpeg
@needs_subtitles
def test_the_headline_of_the_run_reaches_the_clip(client, settings, library, monkeypatch) -> None:  # noqa: F811
    good = {"headline": "What he found under the FLOOR 😳", "question": "What was there?", "answer": "an old car"}
    early = {"headline": "What he said to his BROTHER 😳", "question": "What did he say?", "answer": "he looked"}
    frames, build = [], pipeline.build_stream_context
    monkeypatch.setattr(pipeline, "build_stream_context",
                        lambda *a, **k: frames.append(k.get("frame")) or build(*a, **k))
    state = _split_run(settings, monkeypatch, early, good)
    assert frames == ["split"]  # Claude får veta att rubriken är en mening på skarven
    clip, = ClipLog(settings.data_dir / "klipp.db").list()
    assert state["status"] == "done" and clip["headline"] == good["headline"]
    assert not [w for w in clip["warnings"] if "open a question" in w]


@needs_ffmpeg
@needs_subtitles
def test_the_picks_of_an_old_run_still_work(client, settings, library, monkeypatch) -> None:  # noqa: F811
    """Ett gammalt svar har en rubrik men inga förslag. Rubriken är kvar, också när klippen görs klara igen."""
    old = "What he found under the FLOOR 😳"
    assert _split_run(settings, monkeypatch, headline=old)["status"] == "done"
    log = ClipLog(settings.data_dir / "klipp.db")
    clip, = log.list()
    assert clip["headline"] == old
    folder = Path(clip["file"]).parent.parent
    picks = json.loads((folder / "picks.json").read_text(encoding="utf-8"))
    for item in picks:  # som filen såg ut före den här ändringen
        item["pick"].pop("headline_warning", None), item["pick"].pop("headlines", None)
    (folder / "picks.json").write_text(json.dumps(picks), encoding="utf-8")
    log.update(clip["id"], status="underkand")
    result, = finish_vod(clip["vod_id"], load_profile("skiimasktimmy", settings.profiles_dir), settings, log,
                         review=False, subdir=folder.name)
    assert log.get(result["id"])["headline"] == old


def test_cancel_stops_before_a_new_try_for_the_headline(client, settings, library, monkeypatch) -> None:  # noqa: F811
    from campaign import berattelse, fraga

    from .test_fraga import FakeBrain

    brain, cut, stopped, settle = FakeBrain(), [], [], fraga.settle_picks

    def watched(*args, **kwargs) -> None:
        try:
            settle(*args, **kwargs)
        except pipeline.RunCancelled:
            stopped.append(1)
            raise

    monkeypatch.setattr(fraga, "settle_picks", watched)
    monkeypatch.setattr(pipeline, "cut_picks", lambda *a, **k: cut.append(1))
    # Robin trycker på Avbryt precis när valet är klart
    monkeypatch.setattr(berattelse, "weak_start", lambda *a: pipeline.cancel(max(pipeline._cancel_flags)))
    state = _split_run(settings, monkeypatch, {"headline": "x", "question": "", "answer": ""}, brain=brain)
    assert state["error"] == pipeline.CANCELLED
    assert brain.calls == [] and cut == []
    assert stopped == [1]  # rubrikens steg stoppade, inte ett senare


def test_a_variant_keeps_the_warning_about_its_hook(settings, monkeypatch) -> None:
    from campaign import variant

    root = {"id": 1, "title": "t", "reason": "", "start_s": None, "end_s": None}
    ready = {"root": root, "profile": None, "in_s": 0.0, "out_s": 9.0, "duration_s": 9.0,
             "data": {"words": [], "reframe": {"mode": "split"}}}

    class Log:
        def get(self, clip_id):
            return root

        def family(self, clip_id):
            return [1]

    got = []
    monkeypatch.setattr(versions, "_ready", lambda *a: ready)
    monkeypatch.setattr(versions, "hooks_used", lambda *a: [])
    monkeypatch.setattr(versions, "_render", lambda *a, **k: got.append(k["warnings"]) or 2)
    for extra, shown in (({}, []), ({"hook_warning": "No open question."}, ["No open question."])):
        cut = {"start": 0.0, "end": 9.0, "cuts": [], "hook": "h", "title": "t", **extra}
        monkeypatch.setattr(variant, "suggest_cut", lambda *a, cut=cut, **k: cut)
        assert versions.variant(settings, Log(), 1) == 2 and got[-1] == shown


@pytest.mark.parametrize("mode, kept", [("split", True), ("square", False)])
def test_a_variant_in_split_may_have_a_headline_of_14_words(settings, monkeypatch, mode, kept) -> None:
    """versions.variant skickar läget vidare, så att hooken får vara en mening bara i split."""
    from .test_variant import _claude

    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})

    hook = "Why he told his own dad to go and sell the old car 😳"  # 13 ord och emojin
    words = [{"start": float(t), "end": t + 0.5, "word": f"w{t}"} for t in range(10)]
    root = {"id": 1, "title": "t", "reason": "", "start_s": None, "end_s": None, "headline": "h"}
    ready = {"root": root, "profile": load_profile("skiimasktimmy", settings.profiles_dir), "in_s": 0.0, "out_s": 9.5,
             "duration_s": 9.5, "data": {"words": words, "reframe": {"mode": mode}}}
    got = []
    monkeypatch.setattr(versions, "_ready", lambda *a: ready)
    monkeypatch.setattr(versions, "hooks_used", lambda *a: [])
    monkeypatch.setattr(versions, "_render", lambda *a, **k: got.append(k["hook"]) or 2)
    _claude(monkeypatch, {"start": 1.0, "end": 9.5, "cuts": [], "title": "A title",
                          "headlines": [{"headline": hook, "question": "Why?", "answer": "w7"}]})
    log = type("Log", (), {"get": lambda *a: root, "family": lambda *a: [1]})()
    versions.variant(settings, log, 1)
    assert (got == [hook]) is kept


# ---------- K7: turordningen, och klippet behåller sin bakgrund ----------


@pytest.fixture
def campaign(settings):
    """Kampanjen med läget split i sin config."""
    config = (PAKET / "config.timmy.yaml").read_text(encoding="utf-8")
    config, n = re.subn(r"(?m)^  mode: \w+", "  mode: split", config)
    assert n == 1
    (settings.root / "config.timmy.yaml").write_text(config, encoding="utf-8")
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    path.write_text(re.sub(r"min_seconds: \d+", "min_seconds: 3", path.read_text(encoding="utf-8")),
                    encoding="utf-8")
    return load_profile("skiimasktimmy", settings.profiles_dir)


def _run(settings, campaign, words=WORDS, picks=None) -> tuple[ClipLog, list[dict]]:
    """Två råklipp ur en körning, gjorda färdiga. picks: valen i appens format, annars får klippen varken titel eller tider."""
    first = _split_raw(settings)
    second = first.with_name("clip_02_again.mp4")
    shutil.copy2(first, second)
    for raw in (first, second):
        subtitles.save_words(raw, words, CaptionConfig(enabled=True), ReframeConfig(mode="split"), raw)
    (settings.work_dir / "123" / "picks.json").write_text(json.dumps(picks or [
        {"title": "One", "start": 0.0, "end": 6.0}, {"title": "Two", "start": 100.0, "end": 106.0}]),
        encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    return log, finish_vod("123", campaign, settings, log, review=False)


def _background(raw: Path) -> str | None:
    return json.loads(subtitles.words_path(raw).read_text(encoding="utf-8"))["reframe"].get("background")


@needs_ffmpeg
@needs_subtitles
def test_clips_in_a_row_get_different_backgrounds_and_keep_them(settings, campaign, library, monkeypatch) -> None:
    log, results = _run(settings, campaign)
    raws = sorted((settings.out_dir / "123").glob("clip_*.mp4"))
    assert [_background(raw) for raw in raws] == ["a.mp4", "b.mp4"]
    clip = log.get(results[1]["id"])
    used: list = []
    for module in (editor, versions):
        real = module.finish_clip
        monkeypatch.setattr(module, "finish_clip", lambda *a, real=real, **k: used.append(k["background"]) or real(*a, **k))
    editor.edit_clip(clip, campaign, settings, log, words=[WORDS[0]])
    assert used == ["b.mp4"] and _background(raws[1]) == "b.mp4"
    ready = versions._ready(settings, log, log.get(clip["id"]))
    versions._render(settings, log, ready, ready["in_s"], ready["out_s"], trim=False, new_start=False)
    assert used == ["b.mp4", "b.mp4"]
    r = recipe.default_recipe(log.get(clip["id"]), campaign, settings)
    assert (r["layout"]["mode"], r["layout"]["background"]) == ("split", "b.mp4")
    track = r["tracks"][0]
    assert (track["preset"], track["position"]["y"]) == ("ett-ord", 0.395)
    assert recipe.validate(r) == r


@needs_ffmpeg
@needs_subtitles
def test_reframe_clip_gives_an_old_clip_a_background(settings, campaign, library) -> None:
    raw = _split_raw(settings)
    subtitles.save_words(raw, WORDS, CaptionConfig(enabled=True), ReframeConfig(mode="square"), raw)
    assert "background" not in json.loads(subtitles.words_path(raw).read_text(encoding="utf-8"))["reframe"]
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id="123", profile=campaign.name, file=str(raw.parent / "klara" / raw.name), title="T",
                      caption="c", start_s=0.0, end_s=6.0, status="renderad")
    for _ in range(2):  # andra gången behåller klippet sin bakgrund
        editor.reframe_clip(log.get(clip_id), campaign, settings, log)
        assert _background(raw) == "a.mp4"
    assert _numbers(raw.parent / "klara" / raw.name)[:LOOP] == list(range(LOOP))


@needs_ffmpeg
def test_a_campaign_without_subtitles_still_knows_the_mode(settings, campaign, library) -> None:
    from types import SimpleNamespace

    from clipsmith.models.transcript import Transcript

    vod = _lavfi(settings.work_dir / "123" / "123.mp4", f"color=white:s=1920x1080:r={FPS}", 440, 6)
    cfg = pipeline.clipsmith_config(campaign, settings)
    cfg = cfg.model_copy(update={"caption": cfg.caption.model_copy(update={"enabled": False})})
    pick = SimpleNamespace(title_es="x", start_offset_s=0.0, end_offset_s=5.0, payoff_start_s=None, payoff_end_s=None)
    result = SimpleNamespace(pick=pick, webcam_rect=None)
    raw, = pipeline.cut_picks(vod, Transcript("", "", []), [result], settings.out_dir / "123", cfg)
    data = subtitles.load_words(raw, raw)
    assert data is not None and data["reframe"]["mode"] == "split" and data["words"] == []


# ---------- fixrunda 1: klippets eget läge, rutan, undertexten och varningen utan ordfil ----------


def _logged(settings, campaign, raw: Path) -> dict:
    log = ClipLog(settings.data_dir / "klipp.db")
    return log.get(log.add(vod_id="123", profile=campaign.name, file=str(raw), title="T", caption="c", start_s=0.0,
                           end_s=6.0, status="renderad"))


@needs_ffmpeg
def test_a_finished_9_16_clip_is_split_only_when_its_own_word_file_says_so(settings, campaign, library) -> None:
    raw = _lavfi(settings.out_dir / "123" / "clip_01_own.mp4", f"color=white:s=1080x1920:r={FPS}", 440, 6)
    clip = _logged(settings, campaign, raw)
    layout = recipe.default_recipe(clip, campaign, settings)["layout"]
    assert (layout["mode"], layout["background"]) == ("center", None)
    subtitles.save_words(raw, WORDS, CaptionConfig(enabled=True), ReframeConfig(mode="split"), raw)
    assert recipe.default_recipe(clip, campaign, settings)["layout"]["mode"] == "split"


@needs_ffmpeg
def test_the_recipe_takes_only_a_9_to_8_box_from_the_config(settings, campaign, library) -> None:
    raw = _split_raw(settings)
    clip = _logged(settings, campaign, raw)
    path = settings.root / "config.timmy.yaml"
    text = path.read_text(encoding="utf-8")
    for rect, game in (("[0, 0, 1080, 1152]", MIDDLE_SHARE), ("[0, 0, 960, 480]", MIDDLE_SHARE),
                       ("[0, 0, 900, 800]", [0.0, 0.0, 0.4688, 0.7407])):
        changed, n = re.subn(r"(?m)^  gameplay_rect:.*$", f"  gameplay_rect: {rect}", text)
        assert n == 1
        path.write_text(changed, encoding="utf-8")
        assert recipe.default_recipe(clip, campaign, settings)["layout"]["game"] == game


@needs_ffmpeg
@needs_subtitles
@pytest.mark.parametrize("enabled", [False, True])
def test_the_subtitles_follow_the_campaigns_choice(settings, campaign, library, enabled) -> None:
    path = settings.root / "config.timmy.yaml"
    text, n = re.subn(r"(?m)^(caption:\n(?:  .*\n)*?  enabled:) \w+", rf"\1 {str(enabled).lower()}",
                      path.read_text(encoding="utf-8"))
    assert n == 1
    path.write_text(text, encoding="utf-8")
    raw = _split_raw(settings)  # utan ordfil, som när kampanjen inte har undertext
    clip = _logged(settings, campaign, raw)
    log = ClipLog(settings.data_dir / "klipp.db")
    editor.reframe_clip(clip, campaign, settings, log)
    r = recipe.default_recipe(log.get(clip["id"]), campaign, settings)
    assert r["layout"]["mode"] == "split" and r["tracks"][0]["enabled"] is enabled


@needs_ffmpeg
def test_a_split_clip_without_a_word_file_gets_a_problem(settings, campaign, library) -> None:
    raw = _split_raw(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    result, = finish_vod("123", campaign, settings, log, review=False)
    assert any("bottom half is black" in p for p in result["problems"])
    assert log.get(result["id"])["status"] == "underkand"
    subtitles.save_words(raw, WORDS, CaptionConfig(enabled=True), ReframeConfig(mode="split"), raw)
    result, = finish_vod("123", campaign, settings, log, review=False)
    assert not any("bottom half" in p for p in result["problems"])


# ---------- fixrunda 1: byte av läge i ett sparat recept ----------


def _saved(mode: str = "square", kind: str = "vod", **layout) -> dict:
    r = _bare(mode, y=0.7) | {"version": 1, "clip_id": 1, "format": {"width": 1080, "height": 1920, "fps": 30}}
    r["source"] = {"kind": kind, "in": 0.0, "out": 5.0, "min": 0.0, "max": 5.0, "fps": 30, "width": 1920,
                   "height": 1080}
    r["layout"].update({"game": None, **layout})
    return r


@pytest.fixture
def turns(monkeypatch) -> list[str]:
    """Bakgrunderna i tur och ordning, utan filer."""
    left = ["a.mp4", "b.mp4"]
    monkeypatch.setattr(bakgrunder, "next_file", lambda root: left.pop(0) if left else None)
    return left


def _change(how: str, saved: dict, layout: dict, profile, settings, captions: dict | None = None) -> dict:
    """Samma ändring av layouten som PUT (webben, MCP) eller som en mall."""
    if how == "template":
        part = {"layout": layout, **({"captions": captions} if captions else {})}
        return edit_templates.apply({"part": part}, saved, settings)
    new = {**saved, "layout": {**saved["layout"], **layout}}
    return recipe.update(saved, new, {"id": 1, "title": "t"}, profile, settings)


both_ways = pytest.mark.parametrize("how", ["put", "template"])


@both_ways
def test_a_change_to_split_takes_the_next_background_once(settings, profile, turns, how) -> None:
    first = _change(how, _saved(), {"mode": "split"}, profile, settings)
    assert first["layout"]["background"] == "a.mp4"
    again = _change(how, first, {"mode": "split", "background": None}, profile, settings)
    assert again["layout"]["background"] == "a.mp4" and turns == ["b.mp4"]  # valet ändras aldrig
    own = _change("put", _saved(), {"mode": "split", "background": "z.mp4"}, profile, settings)
    assert own["layout"]["background"] == "z.mp4" and turns == ["b.mp4"]
    assert not _change(how, _saved(), {"mode": "center"}, profile, settings)["layout"].get("background")
    turns.clear()  # tomt bibliotek: receptet går att spara, renderingen säger felet
    assert _change(how, _saved(), {"mode": "split"}, profile, settings)["layout"]["background"] is None


@both_ways
@pytest.mark.parametrize(("old", "new", "kept"), [
    ("center", "split", "center"), ("split", "square", "split"), ("center", "fit", "fit")])
def test_a_finished_9_16_clip_cannot_change_to_or_from_split(settings, profile, turns, how, old, new, kept) -> None:
    saved = _saved(old, kind="raw", background="z.mp4" if old == "split" else None)
    out = _change(how, saved, {"mode": new}, profile, settings)
    assert out["layout"]["mode"] == kept and turns == ["a.mp4", "b.mp4"]
    rest = _change(how, saved, {"mode": new, "background": "rest.mp4"}, profile, settings)["layout"]
    assert rest["background"] == (saved["layout"]["background"] if kept == old else "rest.mp4")
    assert out["tracks"][0]["position"]["y"] == 0.7


def test_a_finished_split_clip_can_change_its_background(settings, profile, turns) -> None:
    saved = _saved("split", kind="raw", background="z.mp4")
    out = _change("put", saved, {"mode": "split", "background": "y.mp4"}, profile, settings)
    assert out["layout"]["background"] == "y.mp4"


@both_ways
def test_a_box_of_another_shape_is_not_used_in_split(settings, profile, turns, how) -> None:
    tall = _saved("stacked", game=[0.2, 0.0, 0.5, 0.9])
    assert _change(how, tall, {"mode": "split"}, profile, settings)["layout"]["game"] == MIDDLE_SHARE
    old = _change(how, tall, {"mode": "split", "game": [0.1, 0.1, 0.5, 0.4444]}, profile, settings)  # 2:1
    assert old["layout"]["game"] == MIDDLE_SHARE
    wide = [0.0, 0.0, 0.4688, 0.7407]
    assert _change("put", tall, {"mode": "split", "game": wide}, profile, settings)["layout"]["game"] == wide


STACKED_SHARE = [0.2363, 0.0, 0.5273, 1.0]  # defaultGame i webben: mitten av källan i spelpanelens form, 1080:1152


@both_ways
@pytest.mark.parametrize("sent", [{}, {"game": None}])
def test_out_of_split_the_box_gets_the_shape_of_the_new_layout(settings, profile, turns, how, sent) -> None:
    """MCP och en mall byter bara läget. Servern drar ut bilden när rutan har en annan form än panelen."""
    split = _saved("split", game=[0.1, 0.1, 0.4688, 0.7407], background="a.mp4")
    out = {mode: _change(how, split, {"mode": mode, **sent}, profile, settings)["layout"]["game"]
           for mode in ("stacked", "zoom")}
    assert out["stacked"] == pytest.approx(STACKED_SHARE, abs=1e-4)
    assert out["zoom"] == pytest.approx([0.3418, 0.0, 0.3164, 1.0], abs=1e-4)
    own = [0.2, 0.0, 0.5, 0.9]
    assert _change(how, split, {"mode": "stacked", "game": own}, profile, settings)["layout"]["game"] == own
    old = _saved("stacked", game=None)
    assert _change(how, old, {"mode": "zoom"}, profile, settings)["layout"]["game"] is None  # gamla lägen: orört


def test_the_face_is_searched_between_the_clips_in_and_out(settings, profile, turns, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(face, "typical", lambda video, start, end: asked.append((start, end)))
    saved = _saved()
    saved["source"].update({"in": 1.5, "out": 4.0})
    _change("template", saved, {"mode": "split"}, profile, settings)
    assert asked == [(1.5, 4.0)]


def test_a_big_keyframe_is_moved_all_the_way_above_the_box(settings) -> None:
    """Skalan 1 går fritt på 0.36, men dubbelt så stort når blocket ner i rutan."""
    captions = {"max_lines": 1, "position": {"x": 0.5, "y": 0.36}, "style": {"size": 0.1},
                "keyframes": [{"t": 0, "y": 0.36}, {"t": 1, "y": 0.36, "scale": 2}]}
    edit_templates.delad.captions_off_seam(captions, 180)
    top = (960 - 180 / 2) / 1920
    assert captions["position"]["y"] == captions["keyframes"][0]["y"] == 0.36
    assert captions["keyframes"][1]["y"] + 0.1 <= top


def test_a_template_moves_the_subtitles_like_the_editor(settings, profile, turns) -> None:
    """Samma regel som moveCaptions i webben: ett orört förval byts, Robins egen stil flyttas bara när den krockar."""
    def place(saved: dict, mode: str = "split", captions: dict | None = None) -> dict:
        return _change("template", saved, {"mode": mode}, profile, settings, captions)["tracks"][0]

    def home(mode: str, preset: str, y: float) -> dict:
        saved = _saved(mode)
        saved["tracks"][0] |= {"preset": preset, "position": {"x": 0.5, "y": y}, **json.loads(json.dumps(recipe.PRESETS[preset]))}
        return saved

    for old in (home("square", "ord-for-ord", 0.5), home("center", "box", 0.75), home("center", "vit-klassisk", 0.75)):
        new = place(old)
        assert (new["preset"], new["position"]["y"], new["style"]["font"]) == ("ett-ord", 0.395, "Anton")
        assert new["words"] == old["tracks"][0]["words"]
    back = place(home("split", "ett-ord", 0.395), "square")
    assert (back["preset"], back["position"]["y"]) == ("ord-for-ord", 0.5)

    own = place(_saved())  # gul-aktiv på 0.7: Robins egen, och den ligger fritt under rutan
    assert (own["preset"], own["position"]["y"]) == ("gul-aktiv", 0.7)
    hit = _saved()
    hit["tracks"].append({"id": "h", "type": "text", "role": "headline", "text": ""})
    hit["tracks"][0]["position"]["y"] = 0.5
    hit["tracks"][0]["keyframes"] = [{"t": 0, "y": 0.5}, {"t": 1, "scale": 1}, {"t": 2, "y": 0.2}]
    moved = place(hit)  # rutan med okänd rubrik räknas som den högsta: överkant 0.4458
    assert moved["preset"] == "gul-aktiv" and moved["position"]["y"] == 0.39
    assert [k.get("y") for k in moved["keyframes"]] == [0.39, None, 0.2]
    assert place(_saved(), captions={"position": {"x": 0.5, "y": 0.5}})["position"]["y"] == 0.5  # mallens egen plats
    assert place(_saved("split", background="a.mp4"))["position"]["y"] == 0.7  # var redan split


@pytest.mark.parametrize(("old", "keys", "spots"), [  # samma tal som editorMath.test.ts
    ({"mode": "square"}, [{"zoom": 2, "x": 0.5, "y": 0.5}, {"zoom": 2, "x": 0.25, "y": 0.5}, {"zoom": 2}],
     [(0.5, 0.5), (0.2778, 0.5), (0.5, 0.5)]),
    ({"mode": "center"}, [{"zoom": 2, "y": 0.5}, {"zoom": 2, "y": 0.0}], [(0.5, 0.5), (0.5, 0.0)]),
    ({"mode": "fit"}, [{"zoom": 2}], [(0.5, 0.5)]),
    ({"mode": "stacked", "game": [0.2, 0.0, 0.6, 1.0], "webcam": [0.4, 0.5, 0.2, 0.2]},
     [{"zoom": 2, "y": 0.7}, {"zoom": 2, "y": 0.2}], [(0.5, 0.5), (0.5, 0.6)]),
    ({"mode": "webcam", "game": [0.2, 0.0, 0.6, 1.0], "webcam": [0.4, 0.5, 0.2, 0.2]},
     [{"zoom": 2, "y": 0.7}, {"zoom": 2, "x": 1.0, "y": 0.2}], [(0.5, 0.64), (0.55, 0.54)]),
])
def test_a_template_keeps_the_zoom_on_the_same_place(settings, profile, turns, old, keys, spots) -> None:
    keys = [{"t": float(i), **key} for i, key in enumerate(keys)]
    out = _change("template", _saved(**old, keyframes=keys), {"mode": "split", "game": None}, profile, settings)
    assert [(k["x"], k["y"]) for k in out["layout"]["keyframes"]] == [pytest.approx(s, abs=2e-3) for s in spots]  # jämna pixlar
    assert [(k["t"], k["zoom"]) for k in out["layout"]["keyframes"]] == [(k["t"], k["zoom"]) for k in keys]


@pytest.mark.parametrize("game", [None, [0.1833, 0.0, 0.6323, 1.0]])
def test_the_zoom_stays_on_the_same_place_when_the_server_fills_in_the_box(settings, profile, turns, monkeypatch,
                                                                           game) -> None:
    """Webben räknar zoompunkterna i mittrutan när rutan är tom. Servern flyttar rutan till ansiktet."""
    monkeypatch.setattr(face, "typical", lambda *a: (0.6, 0.5, 0.2224))  # rutan blir 80 procent av höjden
    keys = [{"t": 0.0, "zoom": 2, "x": 0.5, "y": 0.5, "ease": "linear"}]
    out = _change("put", _saved(), {"mode": "split", "game": game, "keyframes": keys}, profile, settings)
    x, y, w, h = out["layout"]["game"]
    key, = out["layout"]["keyframes"]
    assert (x + key["x"] * w, y + key["y"] * h) == pytest.approx((0.5, 0.5), abs=2e-3)
    assert (h == 1.0) is (game is not None)  # en egen ruta rörs inte
    again = _change("put", out, {}, profile, settings)
    assert again["layout"]["keyframes"] == out["layout"]["keyframes"]


def test_a_template_out_of_split_puts_the_zoom_back(settings, profile, turns) -> None:
    keys = [{"t": 0.0, "zoom": 1.5, "x": 0.4, "y": 0.45, "ease": "in"}]
    split = _change("template", _saved(keyframes=keys), {"mode": "split"}, profile, settings)
    key, = _change("template", split, {"mode": "square"}, profile, settings)["layout"]["keyframes"]
    assert (key["x"], key["y"], key["ease"]) == (pytest.approx(0.4), pytest.approx(0.45), "in")
    same = _change("template", _saved(keyframes=keys), {"mode": "center"}, profile, settings)
    assert same["layout"]["keyframes"] == keys  # byten mellan gamla lägen rör inget


# ---------- K10: varningen om material ----------


def test_the_material_warning_is_yellow_and_does_not_stop_the_clip(settings, profile) -> None:
    raw = {**profile.raw, "source": {"allowed": "Only the streamer's own streams."}}
    ruled = dataclasses.replace(profile, raw=raw)
    text = ("The campaign only allows this material: Only the streamer's own streams. The background video is not "
            "from there. Check with the campaign before you post.")
    result = _checked(_bare(), ruled, settings)
    yellow = [rule for rule in result["rules"] if rule["level"] == "yellow"]
    assert [(rule["id"], rule["text"]) for rule in yellow] == [("background_material", text)] and result["ok"]
    old = _checked(_bare(mode="square", y=0.5), ruled, settings)
    assert [rule for rule in result["rules"] if rule["level"] == "green"] == old["rules"]
    without = dataclasses.replace(profile, raw={**profile.raw, "source": {}})
    assert all(rule["level"] != "yellow" for rule in _checked(_bare(), without, settings)["rules"])

    info = {"width": 1080, "height": 1920, "duration": 9.0, "has_audio": True}
    manifest = {"text_applied": True, "overlay_applied": True}
    before = check_clip(info, manifest, ruled, "c")
    problems, warnings = check_clip(info, {**manifest, "background": "a.mp4"}, ruled, "c")
    assert problems == before[0] and [w for w in warnings if w not in before[1]] == [text]
    assert check_clip(info, {**manifest, "background": "a.mp4"}, without, "c") == check_clip(info, manifest, without, "c")


# ---------- K11: tomt bibliotek ----------


@needs_ffmpeg
@needs_subtitles
def test_an_empty_library_gives_a_readable_error_everywhere(settings, campaign, profile, tmp_path) -> None:
    with pytest.raises(ValueError, match=EMPTY):
        _run(settings, campaign)
    with pytest.raises(ValueError, match=EMPTY):  # före nedladdning och Claude
        pipeline.make_clips("123", campaign, settings, game=None, emit=lambda *a: None)
    r = _recipe(settings)
    clip = {"id": 1, "title": ""}
    with pytest.raises(ValueError, match=EMPTY):  # Done: 400 med texten
        recipe_render.render(r, clip, profile, settings, tmp_path / "x.mp4")
    with pytest.raises(RuntimeError, match=EMPTY):  # Exact frame: vägen visar RuntimeError
        recipe_render.frame(r, clip, profile, settings, 1.0, tmp_path / "x.png")


def test_an_empty_library_stops_before_download_claude_and_cutting(settings, campaign, monkeypatch) -> None:
    from campaign import chat, efterlikna

    def never(*a, **k):
        raise AssertionError("kom för långt")

    monkeypatch.setattr(chat.download, "download_part", never)
    monkeypatch.setattr(chat, "_transcript", never)
    monkeypatch.setattr(efterlikna, "headline", never)
    with pytest.raises(bakgrunder.NoBackground, match=EMPTY):
        chat.clip_picks(None, 1, "123", [], None, campaign, settings)
    with pytest.raises(bakgrunder.NoBackground, match=EMPTY):
        efterlikna._make("123", campaign, settings, None, None, None, [({}, 0.0, 1.0)], Path("x"), None, None)


def test_the_command_line_shows_the_missing_background_as_one_line(settings, monkeypatch, capsys) -> None:
    from campaign import cli

    def empty(*a, **k):
        raise bakgrunder.NoBackground(f"{EMPTY}.")

    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "finish_vod", empty)
    assert cli.main(["finish", "123", "--profile", "skiimasktimmy", "--no-review"]) == 1
    assert capsys.readouterr().err == f"{EMPTY}.\n"


@needs_ffmpeg
def test_a_missing_file_gives_another_background(settings, profile, library, tmp_path) -> None:
    manifest = finish_clip(_split_raw(settings, 2), tmp_path / "x.mp4", profile, settings.root, frame="split",
                           background="gone.mp4")
    assert manifest["background"] == "a.mp4"
    info = {"width": 1080, "height": 1920, "duration": 9.0, "has_audio": True}
    _, warnings = check_clip(info, manifest, profile, "c")
    assert [w for w in warnings if "gone.mp4" in w and "another one" in w]
    found = finish_clip(_split_raw(settings, 2), tmp_path / "y.mp4", profile, settings.root, frame="split",
                        background="b.mp4")
    assert not [w for w in check_clip(info, found, profile, "c")[1] if "b.mp4" in w]


@needs_ffmpeg
@needs_subtitles
def test_a_missing_background_is_shown_on_the_clip_also_after_a_new_cut(settings, campaign, library) -> None:
    raw = _split_raw(settings)
    subtitles.save_words(raw, WORDS, CaptionConfig(enabled=True), ReframeConfig(mode="split", background="gone.mp4"), raw)
    log = ClipLog(settings.data_dir / "klipp.db")
    result, = finish_vod("123", campaign, settings, log, review=False)

    def told() -> bool:
        return any("gone.mp4" in w for w in log.get(result["id"])["warnings"])

    assert told()
    log.update(result["id"], start_s=0.0, end_s=6.0)
    editor.reframe_clip(log.get(result["id"]), campaign, settings, log)
    assert told()
    editor.edit_clip(log.get(result["id"]), campaign, settings, log, title="Another title")
    assert told()


@needs_ffmpeg
def test_reframe_without_backgrounds_leaves_the_clip_as_it_was(settings, campaign) -> None:
    raw = _split_raw(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id="123", profile=campaign.name, file=str(raw), title="T", caption="c", start_s=0.0,
                      end_s=6.0, status="renderad")
    before = raw.read_bytes()
    with pytest.raises(ValueError, match=EMPTY):
        editor.reframe_clip(log.get(clip_id), campaign, settings, log)
    assert raw.read_bytes() == before


# ---------- receptet, mallarna och granskningen ----------


@pytest.mark.parametrize("name", ["../a.mp4", "x/a.mp4", "x\\a.mp4", ".a.mp4", "", 5, "a\n.mp4"])
def test_the_background_must_be_a_plain_file_name(settings, name) -> None:
    r = _bare() | {"version": 1, "clip_id": 1, "format": {"width": 1080, "height": 1920, "fps": 30}}
    r["source"] = {"kind": "vod", "in": 0.0, "out": 5.0, "min": 0.0, "max": 5.0, "fps": 30}
    recipe.validate(r)  # utan fältet: gamla recept
    for good in (None, "Subway run 1.mp4"):
        r["layout"]["background"] = good
        assert recipe.validate(r)["layout"]["background"] == good
    r["layout"]["background"] = name
    with pytest.raises(ValueError, match="layout.background"):
        recipe.validate(r)


def test_a_split_template_has_no_box_and_no_background(settings, profile, turns) -> None:
    """Rutan följer ansiktet i varje klipp, och bakgrunden går i tur. Gamla mallar med dem behandlas likadant."""
    layout = {"mode": "split", "game": [0.0, 0.0, 0.4688, 0.7407], "background": "z.mp4", "split": 0.4}
    saved = edit_templates.add("Split", {"layout": layout}, settings)["part"]
    assert saved == {"layout": {**layout, "game": None, "background": None}}
    other = {"layout": {**layout, "mode": "stacked"}}
    assert edit_templates.add("Stacked", other, settings)["part"] == other  # andra lägen sparas som förut
    for part, background in ((saved["layout"], "a.mp4"), (layout, "b.mp4")):
        out = _change("template", _saved(), part, profile, settings)["layout"]
        assert (out["game"], out["background"]) == (MIDDLE_SHARE, background)
    own = _saved("split", game=[0.1, 0.1, 0.4688, 0.7407], background="own.mp4")
    out = _change("template", own, layout, profile, settings)["layout"]  # var redan split: klippets egna är kvar
    assert (out["game"], out["background"]) == (own["layout"]["game"], "own.mp4")


def test_the_image_review_is_told_about_the_background(settings, monkeypatch, tmp_path) -> None:
    frame = tmp_path / "f.jpg"
    frame.write_bytes(b"x")
    monkeypatch.setattr(review, "grab_frames", lambda *a, **k: [frame])
    asked: list[str] = []

    class Brain:
        def ask(self, **k):
            asked.append(k["content"][-1]["text"])
            return {}

    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    for background in (True, False):
        review.review_clip(tmp_path / "c.mp4", profile, Brain(), "m", tmp_path, background=background)
    assert "bottom half" in asked[0] and "Judge the facecam only from the top half" in asked[0]
    assert "Layout:" not in asked[1]


# ---------- K12: de gamla lägena ----------


@pytest.mark.parametrize("frame", ["", "center", "stacked", "fit", "zoom", "square"])
def test_old_modes_get_the_same_command_as_before(settings, profile, monkeypatch, tmp_path, frame) -> None:
    got: list[list[str]] = []
    monkeypatch.setattr(finish, "run", got.append)
    monkeypatch.setattr(finish, "probe", lambda path: {"has_audio": True, "fps": 30.0})
    monkeypatch.setattr(finish, "need", lambda tool: tool)
    out = tmp_path / "ut.mp4"
    finish_clip(Path("in.mp4"), out, profile, settings.root, frame=frame, background="a.mp4")
    assert got == [[
        "ffmpeg", "-y", "-v", "error", "-i", "in.mp4", "-filter_complex",
        f"[0:v]setsar=1[base];[base]format=yuv420p[vout];[0:a]loudnorm=I={profile.lufs}:TP=-1.5:LRA=11[aout]",
        "-map", "[vout]", "-map", "[aout]", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        *finish.ENCODER_ARGS["libx264"], "-movflags", "+faststart", str(out)]]
