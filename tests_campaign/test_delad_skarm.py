"""Delad skärm (läget split): klippet i 2:1 på svart överst, en tyst bakgrundsvideo på nederhalvan.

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
from campaign.finish import HOOK_FONT_SIZE, build_filter, finish_clip, top_text_end
from campaign.media import probe
from campaign.profile import load_profile
from campaign.rules import check_clip
from campaign.workflow import finish_vod
from clipsmith.rendering.clipper import _build_ffmpeg_cmd
from clipsmith.settings import CaptionConfig, ReframeConfig

from .conftest import PAKET, needs_ffmpeg, needs_subtitles

FPS, LOOP = 30, 60
WORDS = [{"start": 0.5, "end": 3.5, "word": "MMMMMMMM"}, {"start": 3.6, "end": 4.5, "word": "gggg"}]
EMPTY = "There are no background videos"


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


def _split_raw(settings, seconds: float = 6) -> Path:
    vod = _lavfi(settings.work_dir / "123" / "123.mp4", f"color=white:s=1920x1080:r={FPS}", 440, seconds)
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
    assert max(_luma(done, "1080:418:0:0")) < 18  # svart 0-420
    assert min(_luma(done, "1080:4:0:422")) > 225 and min(_luma(done, "1080:4:0:954")) > 225  # klippet 420-960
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
        "tracks": [{"id": "captions", "type": "captions", "enabled": True, "preset": "gul-aktiv",
                    **json.loads(json.dumps(recipe.PRESETS["gul-aktiv"])), "position": {"x": 0.5, "y": 0.44},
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
           f"color=0x606060:s=1920x1080:r={FPS},drawbox=x=780:y=360:w=360:h=180:color=white:t=fill", 440, 6)
    r["tracks"][0]["words"] = []
    png = tmp_path / "zoom.png"
    recipe_render.frame(recipe.validate(r), {"id": 1, "title": ""}, profile, settings, 1.5, png)
    assert max(_luma(png, "1080:416:0:0")) < 18  # rubrikens svarta fält är orört
    assert min(_luma(png, "480:240:300:570")) > 225  # mitten av klippets bild, dubbelt så stor
    assert max(_luma(png, "100:500:0:440")) < 130
    r["layout"]["keyframes"], plain = [], tmp_path / "plain.png"
    recipe_render.frame(recipe.validate(r), {"id": 1, "title": ""}, profile, settings, 1.5, plain)
    lower = "64:64:500:1400"
    assert _luma(plain, lower) == pytest.approx([155], abs=2)  # bildruta 45; PNG sänker ljusheten lite
    assert _luma(png, lower) == pytest.approx(_luma(plain, lower), abs=0.3)  # bakgrunden rörs inte


def _shown(path: Path) -> dict[float, tuple[float, int]]:
    """Per bildrutas tid: ljusheten i klippets bild och numret på bakgrundens bildruta."""
    times = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "frame=pts_time",
                            "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.split()
    seen = zip(_luma(path, "64:64:500:650"), _numbers(path), strict=True)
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
            assert _luma(png, "64:64:500:650") == pytest.approx(_luma(same, "64:64:500:650"), abs=1), n
            assert _numbers(png) == _numbers(same), n


# ---------- K2: undertexten över skarven ----------


@needs_ffmpeg
@needs_subtitles
@pytest.mark.parametrize("style", ["box", "outline"])
def test_the_subtitles_of_a_run_end_above_the_seam(settings, profile, library, tmp_path, style) -> None:
    raw = _split_raw(settings)
    words = [{"start": 0.2 + i / 10, "end": 0.3 + i / 10, "word": "gjpqy" * 5} for i in range(5)]
    data = {"words": words, "caption": CaptionConfig(enabled=True, style=style).model_dump(),
            "reframe": {"mode": "split", "split_ratio": 0.4}}
    ass, plain, texted = tmp_path / "t.ass", tmp_path / "plain.mp4", tmp_path / "text.mp4"
    subtitles.write_ass(data, 0.0, 2.0, ass)
    plan = {"pieces": [(0.0, 1.0)], "cold_open": False, "silence_cut_s": 0, "head_cut_s": 0, "fillers_cut": 0,
            "cold_open_s": 0}
    finish_clip(raw, plain, profile, settings.root, plan=plan, frame="split")
    finish_clip(raw, texted, profile, settings.root, plan=plan, frame="split", subtitles=ass)
    assert _luma(texted, "1080:300:0:656")[15] < _luma(plain, "1080:300:0:656")[15] - 2  # texten syns i klippet
    assert _luma(texted, "1080:100:0:960")[15] == pytest.approx(_luma(plain, "1080:100:0:960")[15], abs=0.3)


def _checked(r: dict, profile, settings) -> dict:
    return recipe.check(r, {"id": 1, "title": "t"}, profile, settings)


def _bare(mode: str = "split", y: float = 0.44, **captions) -> dict:
    preset = json.loads(json.dumps(recipe.PRESETS["gul-aktiv"]))
    return {"source": {"in": 0.0, "out": 5.0, "fps": 30}, "cuts": [], "cold_open": None,
            "layout": {"mode": mode, "split": 0.4},
            "tracks": [{"id": "captions", "type": "captions", "enabled": True, **preset,
                        "position": {"x": 0.5, "y": y}, "words": [{"text": "a", "start": 0, "end": 1}], **captions}]}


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
    (_bare(keyframes=[{"t": 0, "y": 0.3}, {"t": 2, "y": 0.7}]), True),  # åker över skarven
])
def test_subtitles_across_the_seam_are_a_red_rule(settings, profile, body, red) -> None:
    result = _checked(body, profile, settings)
    seam = [rule for rule in result["rules"] if rule["id"] == "seam"]
    assert [rule["level"] for rule in seam] == (["red"] if red else [])
    assert result["ok"] is not red


# ---------- K3: rubriken på det svarta ----------


@pytest.mark.parametrize(("title", "lines"), [
    ("No way", 1), ("This boss fight went completely sideways", 2),
    ("This boss fight went completely sideways for everyone in the whole raid tonight", 3)])
def test_the_headline_stays_on_the_black(settings, title, lines) -> None:
    profile = dataclasses.replace(load_profile("skiimasktimmy", settings.profiles_dir), hook_text=True, text="")
    graph = build_filter(profile, False, True, None, title=title, frame="split")
    rows = _rows(graph)
    assert len(rows) == lines and "[hookbar]" not in graph
    assert rows[0] >= 0 and rows[-1] + HOOK_FONT_SIZE <= 420
    assert top_text_end(profile, settings.root, title, frame="split") <= 420
    assert rows == _rows(build_filter(profile, False, True, None, title=title, frame="square"))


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


def _run(settings, campaign, words=WORDS) -> tuple[ClipLog, list[dict]]:
    """Två råklipp ur en körning, gjorda färdiga."""
    first = _split_raw(settings)
    second = first.with_name("clip_02_again.mp4")
    shutil.copy2(first, second)
    for raw in (first, second):
        subtitles.save_words(raw, words, CaptionConfig(enabled=True), ReframeConfig(mode="split"), raw)
    (settings.work_dir / "123" / "picks.json").write_text(json.dumps([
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
    assert (track["preset"], track["position"]["y"]) == ("gul-aktiv", 0.44)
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
def test_the_recipe_takes_only_a_2_to_1_box_from_the_config(settings, campaign, library) -> None:
    raw = _split_raw(settings)
    clip = _logged(settings, campaign, raw)
    path = settings.root / "config.timmy.yaml"
    text = path.read_text(encoding="utf-8")
    for rect, game in (("[0, 0, 1080, 1152]", None), ("[0, 0, 960, 480]", [0.0, 0.0, 0.5, 0.4444])):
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
    own = _change(how, _saved(), {"mode": "split", "background": "z.mp4"}, profile, settings)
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


@both_ways
def test_a_finished_split_clip_can_change_its_background(settings, profile, turns, how) -> None:
    saved = _saved("split", kind="raw", background="z.mp4")
    out = _change(how, saved, {"mode": "split", "background": "y.mp4"}, profile, settings)
    assert out["layout"]["background"] == "y.mp4"


@both_ways
def test_a_box_of_another_shape_is_not_used_in_split(settings, profile, turns, how) -> None:
    tall = _saved("stacked", game=[0.2, 0.0, 0.5, 0.9])
    assert _change(how, tall, {"mode": "split"}, profile, settings)["layout"]["game"] is None
    wide = [0.1, 0.1, 0.5, 0.4444]
    assert _change(how, tall, {"mode": "split", "game": wide}, profile, settings)["layout"]["game"] == wide


def test_a_template_with_split_moves_the_subtitles_above_the_seam(settings, profile, turns) -> None:
    def place(saved: dict, captions: dict | None = None) -> dict:
        return _change("template", saved, {"mode": "split"}, profile, settings, captions)["tracks"][0]

    assert place(_saved())["position"] == {"x": 0.5, "y": 0.44}
    keyed = _saved()
    keyed["tracks"][0]["keyframes"] = [{"t": 0, "y": 0.7}, {"t": 1, "scale": 1}]
    assert [k.get("y") for k in place(keyed)["keyframes"]] == [0.44, None]
    assert place(_saved(), {"position": {"x": 0.5, "y": 0.3}})["position"]["y"] == 0.3  # mallens egen plats
    assert place(_saved("split", background="a.mp4"))["position"]["y"] == 0.7  # var redan split: Robins plats


@pytest.mark.parametrize(("old", "keys", "spots"), [  # samma tal som editorMath.test.ts
    ({"mode": "square"}, [{"zoom": 2, "x": 0.5, "y": 0.5}, {"zoom": 2, "x": 0.25, "y": 0.5}, {"zoom": 2}],
     [(0.5, 0.625), (0.3125, 0.625), (0.5, 0.625)]),
    ({"mode": "center"}, [{"zoom": 2, "y": 0.5}, {"zoom": 2, "y": 0.0}], [(0.5, 0.625), (0.5, 0.0)]),
    ({"mode": "fit"}, [{"zoom": 2}], [(0.5, 0.625)]),
    ({"mode": "stacked", "game": [0.2, 0.0, 0.6, 1.0], "webcam": [0.4, 0.5, 0.2, 0.2]},
     [{"zoom": 2, "y": 0.7}, {"zoom": 2, "y": 0.2}], [(0.5, 0.625), (0.5, 0.775)]),
])
def test_a_template_keeps_the_zoom_on_the_same_place(settings, profile, turns, old, keys, spots) -> None:
    keys = [{"t": float(i), **key} for i, key in enumerate(keys)]
    out = _change("template", _saved(**old, keyframes=keys), {"mode": "split", "game": None}, profile, settings)
    assert [(k["x"], k["y"]) for k in out["layout"]["keyframes"]] == [pytest.approx(s) for s in spots]
    assert [(k["t"], k["zoom"]) for k in out["layout"]["keyframes"]] == [(k["t"], k["zoom"]) for k in keys]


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


def test_a_template_keeps_the_background(settings) -> None:
    part = {"layout": {"mode": "split", "background": "a.mp4"}}
    assert edit_templates.add("Split", part, settings)["part"] == part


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
