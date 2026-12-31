"""Renderingen ur receptet (campaign.recipe_render) och ljudövertoningen i finish. Testvideor görs med
ffmpeg lavfi i tmp_path."""

from __future__ import annotations

import array
import json
import math
import subprocess
import time
from fractions import Fraction
from pathlib import Path

import pytest

from campaign import finish, recipe, recipe_render
from campaign.media import probe
from campaign.profile import Profile

from .conftest import make_overlay, needs_ffmpeg, needs_subtitles
from .test_delad_skarm import _luma, library  # noqa: F401  (library: fixturen med bakgrunden i split)

pytestmark = needs_ffmpeg
FPS = 30


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
    monkeypatch.setitem(
        finish.MELLANFIL_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12"]
    )


def _video(path: Path, size: str, seconds: float, source: str = "testsrc2") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    picture = (
        f"{source}=size={size}:rate={FPS}"
        if source == "testsrc2"
        else f"color=c={source}:s={size}:r={FPS}"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            picture,
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    return path


def _recipe(
    file: str,
    kind: str = "raw",
    in_s: float = 0.0,
    out_s: float = 4.0,
    size=(1080, 1920),
    words: list[dict] | None = None,
) -> dict:
    return {
        "version": 7,
        "rendered_version": None,
        "clip_id": 1,
        "source": {
            "kind": kind,
            "file": file,
            "in": in_s,
            "out": out_s,
            "min": 0.0,
            "max": 100.0,
            "offset": 0.0,
            "width": size[0],
            "height": size[1],
            "fps": FPS,
        },
        "format": {"width": 1080, "height": 1920, "fps": FPS},
        "layout": {"mode": "center", "webcam": None, "game": None, "split": 0.4},
        "cuts": [],
        "cold_open": None,
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "enabled": True,
                "preset": "box",
                "words_per_page": 3,
                "max_lines": 2,
                "animation": "word-highlight",
                "position": {"x": 0.5, "y": 0.5},
                "style": {
                    "font": "Montserrat",
                    "size": 0.08,
                    "spoken": "#FFFFFF",
                    "active": "#FFFFFF",
                    "upcoming": "#FFFFFF",
                    "stroke": "#000000",
                    "stroke_width": 0.002,
                    "shadow": False,
                    "box": None,
                    "uppercase": True,
                },
                "words": words or [],
            },
            {"id": "rubrik", "type": "text", "role": "headline", "text": "Hej"},
            {"id": "kampanjtext", "type": "text", "role": "campaign_text", "text": "#ad"},
            {"id": "overlay", "type": "image", "role": "campaign_overlay", "src": "overlays/o.png"},
        ],
    }


@pytest.fixture
def profile(settings) -> Profile:
    make_overlay(settings.root / "overlays" / "o.png")
    return Profile(
        name="x",
        streamer="y",
        text="#ad",
        overlay_file="overlays/o.png",
        min_seconds=1,
        max_seconds=60,
    )


def _rgb(path: Path, t: float | None = None) -> tuple[bytes, int, int]:
    info = probe(path)
    seek = ["-ss", f"{t:.3f}"] if t is not None else []
    data = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            *seek,
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return data, info["width"], info["height"]


# ---------- render ----------


def test_render_a_raw_clip_with_cuts_gives_the_kept_length_atomically(settings, profile) -> None:
    _video(settings.root / "out" / "1" / "clip_01.mp4", "1080x1920", 4)
    recipe = _recipe("out/1/clip_01.mp4", words=[{"text": "hej", "start": 0.2, "end": 0.6}])
    recipe["cuts"] = [{"start": 1.0, "end": 2.0, "why": "paus"}]
    out = settings.root / "out" / "1" / "klara" / "clip_01.mp4"
    manifest = recipe_render.render(recipe, {"id": 1}, profile, settings, out)
    assert abs(probe(out)["duration"] - 3.0) <= 1 / FPS + 0.03
    assert (probe(out)["width"], probe(out)["height"]) == (1080, 1920)
    assert manifest["recipe_version"] == 7 and manifest["subtitles_applied"]
    assert (
        manifest["overlay_applied"] and manifest["text_applied"] and manifest["hook_text"] == "Hej"
    )
    assert manifest["silence_cut_s"] == 1.0
    assert sorted(p.name for p in out.parent.iterdir()) == ["clip_01.mp4"]  # inga tmp-filer kvar
    assert sorted(p.name for p in (settings.root / "out" / "1").iterdir()) == [
        "clip_01.mp4",
        "klara",
    ]


def test_render_shows_the_cut_start_as_head_cut_s(settings, profile) -> None:
    """En borttagen början (cut från 0, tystnad) visas som head_cut_s, inte som silence_cut_s."""
    _video(settings.root / "out" / "1" / "clip_01.mp4", "1080x1920", 4)
    recipe = _recipe("out/1/clip_01.mp4", words=[{"text": "hej", "start": 1.2, "end": 1.6}])
    recipe["cuts"] = [
        {"start": 0.0, "end": 1.0, "why": "tystnad"},
        {"start": 2.0, "end": 2.5, "why": "tystnad"},
    ]
    out = settings.root / "out" / "1" / "klara" / "clip_01.mp4"
    manifest = recipe_render.render(recipe, {"id": 1}, profile, settings, out)
    assert (manifest["head_cut_s"], manifest["silence_cut_s"]) == (1.0, 0.5)


def test_a_removed_campaign_text_and_overlay_are_not_drawn(settings, profile) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 2)
    recipe = _recipe("raw.mp4", out_s=2.0)
    recipe["tracks"] = [
        t for t in recipe["tracks"] if t.get("role") not in ("campaign_text", "campaign_overlay")
    ]
    manifest = recipe_render.render(
        recipe, {"id": 1}, profile, settings, settings.root / "done.mp4"
    )
    assert not manifest["overlay_applied"] and not manifest["text_applied"]
    assert (
        profile.text == "#ad" and profile.overlay_file == "overlays/o.png"
    )  # profilen ändras inte


def test_render_from_the_vod_cuts_the_source_with_the_layout(settings, profile) -> None:
    _video(settings.work_dir / "123" / "123.mp4", "640x360", 6)
    recipe = _recipe("work/123/123.mp4", kind="vod", in_s=2.0, out_s=4.5, size=(640, 360))
    recipe["layout"] = {
        "mode": "stacked",
        "webcam": [0.0, 0.0, 0.25, 0.25],
        "game": [0.25, 0.0, 0.5, 1.0],
        "split": 0.4,
    }
    out = settings.root / "done.mp4"
    recipe_render.render(recipe, {"id": 1}, profile, settings, out)
    info = probe(out)
    assert (info["width"], info["height"]) == (1080, 1920)
    assert abs(info["duration"] - 2.5) <= 1 / FPS + 0.03 and info["has_audio"]


def test_reframe_turns_shares_into_pixels_of_the_source() -> None:
    recipe = _recipe("x.mp4", kind="vod", size=(1920, 1080))
    recipe["layout"] = {
        "mode": "stacked",
        "webcam": [0.5, 0.0, 0.25, 0.5],
        "game": None,
        "split": 0.35,
    }
    reframe = recipe_render._reframe(recipe, "libx264")
    assert reframe.mode == "stacked" and reframe.webcam_rect == [960, 0, 480, 540]
    assert reframe.gameplay_rect is None and reframe.split_ratio == 0.35
    assert reframe.video_args == finish.mellanfil_args("libx264")


def test_a_failed_render_leaves_nothing(settings, profile, monkeypatch) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 2)
    out = settings.root / "done.mp4"

    def broken(*args, **kwargs):
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(recipe_render, "finish_clip", broken)
    with pytest.raises(RuntimeError):
        recipe_render.render(_recipe("raw.mp4", out_s=2.0), {"id": 1}, profile, settings, out)
    assert not out.exists()
    assert not any(p.name.startswith(".recipe") for p in settings.root.iterdir())


# ---------- A6: egen färg i bildrutan ----------


def _red_pixels(data: bytes, width: int, box: tuple[float, float, float, float]) -> int:
    x0, y0, x1, y1 = box
    height = len(data) // 3 // width
    count = 0
    for y in range(int(y0 * height), int(y1 * height)):
        for x in range(int(x0 * width), int(x1 * width)):
            r, g, b = data[3 * (y * width + x) : 3 * (y * width + x) + 3]
            count += r > 200 and g < 70 and b < 70
    return count


@needs_subtitles
def test_a_word_with_its_own_colour_has_that_colour_in_the_frame(
    settings, profile, tmp_path
) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3, source="gray")
    words = [{"text": "NEJ", "start": 0.5, "end": 1.5, "style": {"color": "#FF0000", "scale": 1.5}}]
    recipe = _recipe("raw.mp4", out_s=3.0, words=words)
    recipe["tracks"] = [t for t in recipe["tracks"] if t.get("role") != "campaign_overlay"]
    png = tmp_path / "f.png"
    recipe_render.frame(recipe, {"id": 1}, profile, settings, 1.0, png)
    data, width, _ = _rgb(png)
    assert _red_pixels(data, width, (0.25, 0.4, 0.75, 0.6)) > 500
    recipe["tracks"][0]["words"] = [{"text": "NEJ", "start": 0.5, "end": 1.5}]
    recipe_render.frame(recipe, {"id": 1}, profile, settings, 1.0, png)
    data, width, _ = _rgb(png)
    assert _red_pixels(data, width, (0.25, 0.4, 0.75, 0.6)) < 20


# ---------- frame och peaks ----------


def test_frame_gives_a_png_in_the_recipe_format_or_the_given_size(
    settings, profile, tmp_path
) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3)
    recipe = _recipe("raw.mp4", out_s=3.0)
    png = tmp_path / "f.png"
    recipe_render.frame(recipe, {"id": 1}, profile, settings, 1.0, png)
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert (probe(png)["width"], probe(png)["height"]) == (1080, 1920)
    recipe_render.frame(
        recipe, {"id": 1}, profile, settings, 99.0, png, size=(270, 480)
    )  # efter slutet: sista rutan
    assert (probe(png)["width"], probe(png)["height"]) == (270, 480)
    assert not any(p.name.startswith(".recipe") for p in settings.root.iterdir())


def test_frame_is_the_same_picture_as_the_full_render_at_that_time(
    settings, profile, tmp_path
) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 4)
    recipe = _recipe("raw.mp4", words=[{"text": "hej", "start": 2.2, "end": 2.8}])
    recipe["cuts"] = [{"start": 0.5, "end": 1.5, "why": "hand"}]
    full = settings.root / "full.mp4"
    recipe_render.render(recipe, {"id": 1}, profile, settings, full)
    png = tmp_path / "f.png"
    t = 1.5  # källans 2,5 s: ordet syns
    recipe_render.frame(recipe, {"id": 1}, profile, settings, t, png)
    a, _, _ = _rgb(png)
    b, _, _ = _rgb(full, t)
    diff = sum(abs(x - y) for x, y in zip(a[::97], b[::97])) / len(a[::97])
    assert diff < 6, diff


def _source_video(path: Path, picture: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", picture]
        + ["-f", "lavfi", "-i", "sine=sample_rate=48000", "-t", "4", "-c:v", "libx264"]
        + ["-threads", "2", "-preset", "ultrafast", "-crf", "4", "-c:a", "aac", str(path)],
        check=True,
    )


def _frame_and_file(r: dict, profile, settings, tmp_path, numbers=()) -> tuple[dict, dict]:
    """Ljusheten i Exact frame och i samma bildruta i den färdiga filen (efter slutet: filens sista). Utan
    numbers: klippets början, strax efter den, mitt i, på skarven (1 s) och mitt i biten efter den."""
    fps, full, png = r["source"]["fps"], tmp_path / "full.mp4", tmp_path / "f.png"
    recipe_render.render(r, {"id": 1}, profile, settings, full)
    want = _luma(full, "1080:64:0:200")
    shown = {}
    for n in numbers or (0, 2, fps // 2 + 2, fps, 2 * fps - 3):
        png.unlink(missing_ok=True)  # ffmpeg kan lyckas utan att skriva någon bild
        recipe_render.frame(r, {"id": 1}, profile, settings, n / fps, png)
        shown[n] = _luma(png, "1080:64:0:200")[0]
    return shown, {n: want[min(n, len(want) - 1)] for n in shown}


def _numbered(path: Path, fps: int) -> None:
    """Bildruta n har ljusheten 20 + 6 * (n mod 30)."""
    number = f"color=black:s=108x192:r={fps},format=yuv420p,geq=lum='20+6*mod(N,30)':cb=128:cr=128"
    _source_video(path, f"{number},scale=1080:1920")


def _cut_recipe(file: str, kind: str, in_s: float, fps: int) -> dict:
    size = (1080, 1920) if kind == "raw" else (1920, 1080)
    r = _recipe(file, kind=kind, in_s=in_s, out_s=in_s + 3.0, size=size)
    r["source"]["fps"] = r["format"]["fps"] = fps
    r["tracks"] = []
    r["cuts"] = [{"start": 1.0, "end": 1.6, "why": "hand"}]
    return r


@pytest.mark.parametrize(
    ("mode", "kind", "in_s", "fps"),
    [
        ("center", "raw", 0.0, 30),
        ("split", "vod", 0.0, 30),
        ("center", "raw", 0.51, 30),  # 0,51 ligger mellan två bildrutor i källan
        ("split", "vod", 0.51, 25),  # halva fönstret är 2,5 bildrutor
    ],
)
def test_frame_has_the_zoom_of_the_finished_file(
    settings,
    profile,
    library,  # noqa: F811
    tmp_path,
    mode,
    kind,
    in_s,
    fps,
) -> None:
    file, size = ("raw.mp4", "1080x1920") if kind == "raw" else ("work/1/1.mp4", "1920x1080")
    # en stilla bild som blir ljusare åt höger: ljusheten visar vart panoreringen har kommit
    ramp = f"color=black:s={size}:r={fps},format=yuv420p,trim=end_frame=1,geq=lum='16+219*X/W':cb=128:cr=128"
    _source_video(settings.root / file, f"{ramp},loop=-1:1,setpts=N/{fps}/TB")
    r = _cut_recipe(file, kind, in_s, fps)
    r["layout"] |= {
        "mode": mode,
        # fram och tillbaka på 0,4 s, som en skakning
        "keyframes": [{"t": n / 5, "zoom": 2, "x": 0.3 + 0.4 * (n % 2)} for n in range(16)],
    }
    shown, want = _frame_and_file(r, profile, settings, tmp_path)
    # en halv bildruta fel är 4,6 i split och 7 i helskärm; PNG:n skiljer upp till 1,5 av sig själv
    assert shown == pytest.approx(want, abs=3.0)


def _white(
    path: Path, t: float = 0.0, top: int = 0, end: int | None = None
) -> tuple[int, int, int, int]:
    """Den vita ytan i bildrutan mellan höjderna top och end: vänster, topp, bredd och höjd i pixlar."""
    raw, w, h = _rgb(path, t)
    h = end or h
    raw = raw[: h * w * 3]
    rows = [y for y in range(top, h) if max(raw[y * w * 3 : (y + 1) * w * 3 : 3]) > 200]
    columns = [x for x in range(w) if max(raw[top * w * 3 + x * 3 :: w * 3]) > 200]
    return columns[0], rows[0], len(columns), len(rows)


def test_webcam_fills_the_picture_without_stretching_the_camera(
    settings, profile, tmp_path
) -> None:
    """En kvadrat mitt i kamerarutan (600x400) är en kvadrat i Exact frame och i filen, och bara kameran syns."""
    picture = (
        f"color=black:s=1920x1080:r={FPS},drawbox=100:100:600:400:gray:fill,"
        "drawbox=350:250:100:100:white:fill"
    )
    _source_video(settings.root / "work/1/1.mp4", picture)
    r = _recipe("work/1/1.mp4", kind="vod", out_s=2.0, size=(1920, 1080))
    r["tracks"] = []
    r["layout"] |= {"mode": "webcam", "webcam": [100 / 1920, 100 / 1080, 600 / 1920, 400 / 1080]}
    full, png = tmp_path / "full.mp4", tmp_path / "f.png"
    recipe_render.render(r, {"id": 1}, profile, settings, full)
    recipe_render.frame(r, {"id": 1}, profile, settings, 1.0, png)
    for shown in (_white(full, 1.0), _white(png)):
        assert shown == pytest.approx((300, 720, 480, 480), abs=8)  # 1920 / 400 = 4,8 gånger
    for path in (full, png):
        assert min(_luma(path, "1080:8:0:0")[0], _luma(path, "1080:8:0:1912")[0]) > 60


@pytest.mark.parametrize(
    ("split", "box", "sides"),
    [
        (0.4, None, (85, 128)),  # hela källan täcker panelerna: 768 / 1080 och 1152 / 1080 gånger
        (0.41, None, (87, 126)),  # 787 är udda, så skarven hamnar på 786
        (0.4, [838 / 1920, 324 / 1080, 244 / 1920, 434 / 1080], (531, 531)),  # en 9:16-ruta
    ],
)
def test_stacked_covers_both_panels_without_stretching(
    settings, profile, tmp_path, split, box, sides
) -> None:
    """En kvadrat mitt i källan är en kvadrat mitt i båda panelerna, i Exact frame och i filen."""
    picture = f"color=gray:s=1920x1080:r={FPS},drawbox=900:480:120:120:white:fill"
    _source_video(settings.root / "work/1/1.mp4", picture)
    r = _recipe("work/1/1.mp4", kind="vod", out_s=2.0, size=(1920, 1080))
    r["tracks"] = []
    r["layout"] |= {"mode": "stacked", "webcam": box, "game": box, "split": split}
    full, png, seam = tmp_path / "full.mp4", tmp_path / "f.png", int(1920 * split) // 2 * 2
    recipe_render.render(r, {"id": 1}, profile, settings, full)
    recipe_render.frame(r, {"id": 1}, profile, settings, 1.0, png)
    for path, t in ((full, 1.0), (png, 0.0)):
        assert _rgb(path, t)[1:] == (1080, 1920)
        for side, top, end in zip(sides, (0, seam), (seam, 1920)):
            want = (540 - side / 2, (top + end) / 2 - side / 2, side, side)
            assert _white(path, t, top, end) == pytest.approx(want, abs=5)


@pytest.mark.parametrize(("in_s", "fps"), [(0.51, 30), (0.0, 25)])
def test_frame_has_the_source_picture_of_the_finished_file(
    settings, profile, tmp_path, in_s, fps
) -> None:
    _numbered(settings.root / "raw.mp4", fps)
    r = _cut_recipe("raw.mp4", "raw", in_s, fps)
    shown, want = _frame_and_file(r, profile, settings, tmp_path)
    assert shown == pytest.approx(want, abs=2.5)


@pytest.mark.parametrize("kind", ["raw", "vod"])
@pytest.mark.parametrize("fps", [30, 25])
@pytest.mark.parametrize(
    ("in_s", "late"),
    # late: källans första bildruta ligger så långt efter ljudets början, som i många VOD:er
    [(0.0, 0.0), (0.51, 0.0), (0.52, 0.0), (0.55, 0.0), (0.51, 0.012)],
)
def test_the_file_has_every_frame_of_the_recipe(
    settings, profile, tmp_path, kind, fps, in_s, late
) -> None:
    """Klippets första ruta är källans första från source.in, och ingen ruta försvinner före skarven."""
    file = settings.root / ("raw.mp4" if kind == "raw" else "work/1/1.mp4")
    _numbered(file, fps)
    if late:
        moved = file.with_name("sen.mp4")
        streams = ["-i", str(file), "-itsoffset", str(late), "-i", str(file), "-map", "1:v"]
        copy = ["-map", "0:a", "-c", "copy", str(moved)]
        subprocess.run(["ffmpeg", "-y", "-v", "error", *streams, *copy], check=True)
        moved.replace(file)
    r = _cut_recipe(str(file.relative_to(settings.root)), kind, in_s, fps)
    full, png = tmp_path / "full.mp4", tmp_path / "f.png"
    recipe_render.render(r, {"id": 1}, profile, settings, full)
    first = math.ceil((in_s - late) * fps - 0.001)
    kept = [*range(fps), *range(round(1.6 * fps), 3 * fps)]
    want = [20 + 6 * ((first + n) % 30) for n in kept]
    assert _luma(full, "1080:64:0:200") == pytest.approx(want, abs=2.5)
    recipe_render.frame(r, {"id": 1}, profile, settings, (fps - 1) / fps, png)  # före skarven
    assert _luma(png, "1080:64:0:200")[0] == pytest.approx(want[fps - 1], abs=2.5)


@pytest.mark.parametrize("in_s", [0.5, 0.51, 0.52])
def test_the_sound_follows_the_picture(settings, profile, tmp_path, in_s) -> None:
    """Källan blir vit och piper samtidigt vid 2,5 s, och det gör den färdiga filen också."""
    white = "color=black:s=1080x1920:r=30,drawbox=c=white:t=fill:enable='gte(t,2.499)'"
    beep = "aevalsrc='0.5*sin(2*PI*1000*t)*gte(t,2.5)':s=48000"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", white, "-f", "lavfi", "-i", beep]
        + ["-t", "4", "-c:v", "libx264", "-threads", "4", "-preset", "ultrafast", "-c:a", "aac"]
        + [str(settings.root / "raw.mp4")],
        check=True,
    )
    full = tmp_path / "full.mp4"
    r = _cut_recipe("raw.mp4", "raw", in_s, 30)
    recipe_render.render(r, {"id": 1}, profile, settings, full)
    picture = next(n for n, y in enumerate(_luma(full, "1080:64:0:200")) if y > 128) / 30
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(full), "-ac", "1", "-ar", "48000", "-f", "s16le", "-"]
    )
    sound = next(n for n, v in enumerate(array.array("h", pcm)) if abs(v) > 3000) / 48000
    assert sound == pytest.approx(picture, abs=0.005)


def test_a_muted_word_is_silent_when_the_clip_starts_between_two_frames(
    settings, profile, tmp_path, monkeypatch
) -> None:
    """Källan hörs bara mellan 2,0 och 2,2 s. Klippet börjar på 0,51 s och tystar den delen, och en ljudram
    (21 ms) före, eftersom ffmpeg tystar hela ljudramar."""
    tone = ["-f", "lavfi", "-i", "aevalsrc='0.8*sin(2*PI*1000*t)*between(t,2,2.2)':s=48000"]
    black = ["-f", "lavfi", "-i", "color=black:s=1080x1920:r=30"]
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *black, *tone, "-t", "4", "-c:v", "libx264", "-threads"]
        + ["4", "-preset", "ultrafast", "-c:a", "aac", str(settings.root / "raw.mp4")],
        check=True,
    )
    silence, heard = recipe_render._silence, []

    def listen(recipe: dict, base: Path, shift: float) -> None:
        silence(recipe, base, shift)
        heard.append(max(recipe_render.peaks(base, 0.0, 3.0, 300)))

    monkeypatch.setattr(recipe_render, "_silence", listen)
    r = _recipe("raw.mp4", in_s=0.51, out_s=3.51)
    r["tracks"] = []
    for mute in ([], [[1.468, 1.695]]):
        recipe_render.render(r | {"mute": mute}, {"id": 1}, profile, settings, tmp_path / "f.mp4")
    assert heard[0] > 0.5 and heard[1] < 0.1, heard


@pytest.mark.parametrize(("fps", "last"), [(30, 104), (60, 208)])
def test_the_last_frame_is_the_last_picture_of_the_file(
    settings, profile, tmp_path, fps, last
) -> None:
    """Från 0,51 till 4,0 s räknar receptet 105 bildrutor vid 30 fps, men källan har bara 104. Vid 60 fps är
    receptets längd avrundad nedåt."""
    _numbered(settings.root / "raw.mp4", fps)
    r = _recipe("raw.mp4", in_s=0.51, out_s=4.0)
    r["source"]["fps"] = r["format"]["fps"] = fps
    r["tracks"] = []
    shown, want = _frame_and_file(r, profile, settings, tmp_path, (last - 1, last))
    assert shown == pytest.approx(want, abs=2.5)


@pytest.mark.parametrize("zoom", [True, False])
@pytest.mark.parametrize(
    ("in_s", "start", "end"), [(0.0, 1.0, 1.5), (0.0, 1.0333, 1.5333), (0.51, 1.0, 1.5)]
)
def test_frame_has_the_media_of_the_finished_file(
    settings, profile, tmp_path, in_s, start, end, zoom
) -> None:
    _source_video(settings.root / "raw.mp4", "color=black:s=1080x1920:r=30")
    image = settings.data_dir / "editor_media" / "1" / "vit.png"
    image.parent.mkdir(parents=True)
    white = ["-f", "lavfi", "-i", "color=white:s=1080x1920", "-frames:v", "1"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", *white, str(image)], check=True)
    r = _recipe("raw.mp4", in_s=in_s, out_s=in_s + 2.0)
    src = "editor_media/1/vit.png"
    r["tracks"] = [
        {"id": "m", "type": "media", "kind": "image", "src": src, "start": start, "end": end}
    ]
    if zoom:
        r["layout"]["keyframes"] = [{"t": 0.0, "zoom": 1.0}, {"t": 2.0, "zoom": 1.1}]
    # Runt mediets start och slut. Inte 45 och 46: en bild som börjar mellan två tiondelar slutar en ruta för
    # tidigt i den färdiga filen.
    shown, want = _frame_and_file(r, profile, settings, tmp_path, (29, 30, 31, 44, 47))
    assert shown == pytest.approx(want, abs=3)


@pytest.mark.parametrize(
    ("fps", "media_fps", "start", "cuts"),
    [
        (30, 30, 0.0, []),
        (30, 30, 0.5, []),
        (25, 25, 0.0, []),
        (25, 25, 0.5, []),
        (30, 25, 0.0, []),
        # början är borttagen, så videon börjar före filens första bildruta; en skarv till på 1 s i filen
        (30, 25, 0.0, [(0.0, 0.35), (1.35, 1.7)]),
    ],
)
def test_frame_has_the_picture_of_the_video_on_top(
    settings, profile, tmp_path, fps, media_fps, start, cuts
) -> None:
    _source_video(settings.root / "raw.mp4", f"color=black:s=1080x1920:r={fps}")
    _numbered(settings.data_dir / "editor_media" / "1" / "v.mp4", media_fps)
    r = _recipe("raw.mp4", out_s=3.0)
    r["source"]["fps"] = r["format"]["fps"] = fps
    r["cuts"] = [{"start": a, "end": b, "why": "hand"} for a, b in cuts]
    src = "editor_media/1/v.mp4"
    r["tracks"] = [
        {"id": "m", "type": "media", "kind": "video", "src": src, "start": start, "end": 2.5}
    ]
    # början, mediets första rutor, mitt i, runt skarven och efter mediets slut
    numbers = (0, 1, 5, 8, 15, 16, fps - 1, fps, fps + 1, 40, 2 * fps + 20)
    shown, want = _frame_and_file(r, profile, settings, tmp_path, numbers)
    assert shown == pytest.approx(want, abs=2.5)


def test_frame_has_the_transition_and_the_moving_media_of_the_file(
    settings, profile, tmp_path
) -> None:
    _source_video(settings.root / "raw.mp4", "color=gray:s=1080x1920:r=30")
    image = settings.data_dir / "editor_media" / "1" / "vit.png"
    image.parent.mkdir(parents=True)
    white = ["-f", "lavfi", "-i", "color=white:s=1080x200", "-frames:v", "1"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", *white, str(image)], check=True)
    r = _cut_recipe("raw.mp4", "raw", 0.0, 30)
    r["cuts"][0]["transition"] = "fade"
    moves = [{"t": n / 5, "x": 0.5, "y": 0.05 + 0.1 * (n % 2)} for n in range(16)]
    src = "editor_media/1/vit.png"
    track = {"id": "m", "type": "media", "kind": "image", "src": src, "start": 0.0, "end": None}
    r["tracks"] = [track | {"keyframes": moves}]
    # mediet på väg över mätrutan, och tonen före och efter skarven (ruta 30)
    shown, want = _frame_and_file(r, profile, settings, tmp_path, (3, 9, 27, 28, 29, 30, 31, 32))
    assert len({round(y) for y in want.values()}) > 4  # provar provet: rutorna är olika
    assert shown == pytest.approx(want, abs=3)


def test_peaks_are_between_0_and_1_and_as_many_as_buckets(settings) -> None:
    video = _video(settings.root / "raw.mp4", "320x240", 3)
    peaks = recipe_render.peaks(video, 0.5, 2.5, 50)
    assert len(peaks) == 50 and all(0.0 <= p <= 1.0 for p in peaks) and max(peaks) > 0.05


def test_peaks_of_a_file_without_sound_are_zero(settings) -> None:
    path = settings.root / "tyst.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:rate=10",
            "-t",
            "1",
            str(path),
        ],
        check=True,
    )
    assert recipe_render.peaks(path, 0, 1, 10) == [0.0] * 10


@pytest.mark.parametrize("args", [(1.0, 1.0, 10), (0.0, 1.0, 0)])
def test_peaks_refuse_a_bad_range(settings, args) -> None:
    with pytest.raises(ValueError):
        recipe_render.peaks(settings.root / "x.mp4", *args)


@needs_subtitles
def test_how_long_frame_takes_for_a_60_s_clip(settings, profile, tmp_path, capsys) -> None:
    """Mätning, inget krav: skrivs ut med -s."""
    _video(settings.root / "raw.mp4", "1080x1920", 60)
    recipe = _recipe(
        "raw.mp4",
        out_s=60.0,
        words=[{"text": "ord", "start": t, "end": t + 0.4} for t in range(0, 60)],
    )
    started = time.monotonic()
    recipe_render.frame(recipe, {"id": 1}, profile, settings, 45.0, tmp_path / "f.png")
    print(json.dumps({"frame_60s_seconds": round(time.monotonic() - started, 2)}))


# ---------- A1: dagens väg och förvalt recept ger samma längd ----------


def test_the_default_recipe_gives_the_same_length_as_todays_finish(settings, profile) -> None:
    from campaign import recipe as recipe_mod
    from campaign.timemap import prepare

    raw = _video(settings.out_dir / "123" / "clip_01_x.mp4", "1080x1920", 6)
    words = [
        {"start": 0.2, "end": 0.5, "word": "hej"},
        {"start": 0.6, "end": 0.8, "word": "um"},
        {"start": 4.0, "end": 4.4, "word": "då"},
    ]
    from clipsmith.settings import CaptionConfig, ReframeConfig

    from campaign.subtitles import save_words

    save_words(raw, words, CaptionConfig(), ReframeConfig(mode="center"))
    data = json.loads(raw.with_suffix(".words.json").read_text(encoding="utf-8"))
    today = settings.root / "today.mp4"
    ass = settings.root / "today.ass"
    plan = prepare(raw, data, 0.0, 6.0, profile, ass)
    finish.finish_clip(
        raw, today, profile, settings.root, title="Hej", subtitles=ass, plan=plan, frame="center"
    )
    clip = {
        "id": 1,
        "vod_id": "123",
        "start_s": None,
        "end_s": None,
        "file": str(raw),
        "title": "Hej",
        "headline": None,
        "status": "renderad",
        "profile": "x",
    }
    recipe = recipe_mod.default_recipe(clip, profile, settings)
    out = settings.root / "new.mp4"
    recipe_render.render(recipe, clip, profile, settings, out)
    assert abs(probe(out)["duration"] - probe(today)["duration"]) <= 1 / FPS + 0.03


# ---------- ljudövertoningen i finish ----------


def test_each_piece_fades_its_sound_in_and_out_when_the_clip_has_several_pieces() -> None:
    profile = Profile(name="x", streamer="y", hook_text=False)
    graph = finish.build_filter(profile, False, True, None, pieces=[(0.0, 2.0), (2.4, 5.0)])
    assert (
        "atrim=start=0.000000:end=2.000000,asetpts=PTS-STARTPTS,afade=t=in:d=0.005,"
        "afade=t=out:st=1.995000:d=0.005[a0]" in graph
    )
    assert "afade=t=out:st=2.595000:d=0.005[a1]" in graph
    one = finish.build_filter(profile, False, True, None, pieces=[(0.0, 2.0)])
    assert "afade" not in one


def test_the_subtitles_find_the_fonts_in_the_fonts_folder() -> None:
    graph = finish.build_filter(
        Profile(name="x", streamer="y"), False, True, None, subtitles=Path("/tmp/a.ass")
    )
    assert f"subtitles=filename='/tmp/a.ass':fontsdir='{finish._esc(str(finish.FONTS))}'" in graph


def test_an_empty_headline_draws_the_clip_title(settings, profile, monkeypatch) -> None:
    """Samma text som regelpanelen kollar (recipe.headline): tom rubrik ger klippets titel."""
    _video(settings.root / "raw.mp4", "1080x1920", 2)
    seen: list = []

    def fake(*args, **kwargs):
        seen.append(kwargs["title"])
        raise RuntimeError("stop")

    monkeypatch.setattr(recipe_render, "finish_clip", fake)
    r = _recipe("raw.mp4", out_s=2.0)
    next(t for t in r["tracks"] if t.get("role") == "headline")["text"] = " "
    with pytest.raises(RuntimeError):
        recipe_render.render(
            r, {"id": 1, "title": "No way"}, profile, settings, settings.root / "d.mp4"
        )
    assert seen == ["No way"]


# ---------- zoomens bildrutor ligger kvar i tiden ----------


def _frames(path: Path) -> dict[float, int]:
    """Bildrutornas tider, från filens början som ffmpeg räknar, och ljushet. Ljusheten säger vilken bildruta ur
    _counting det är."""
    ask = ["-select_streams", "v", "-show_entries", "frame=pts_time:format=start_time"]
    *times, zero = subprocess.check_output(
        ["ffprobe", "-v", "error", *ask, "-of", "csv=p=0", str(path)], text=True
    ).split()
    shown = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-fps_mode", "passthrough"]
        + ["-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-"]
    )
    return dict(zip((float(t.strip(",")) - float(zero) for t in times), shown, strict=True))


def _counting(path: Path, rate: str, keep: str, sound: bool) -> Path:
    """3 s video där varje bildruta är två steg ljusare än den förra. keep: rutorna som finns kvar."""
    light = f"color=black:s=270x480:r={rate},format=yuv420p,geq=lum='20+mod(2*N,200)':cb=128:cr=128"
    audio = ["-f", "lavfi", "-i", "sine=sample_rate=48000"] if sound else []
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{light},select='{keep}'", *audio]
        + ["-t", "3", "-fps_mode", "vfr", "-c:v", "libx264", "-threads", "4"]
        + ["-preset", "ultrafast", "-crf", "5", str(path)],
        check=True,
    )
    return path


@pytest.mark.parametrize("sound", [True, False])
@pytest.mark.parametrize("keep", ["1", "not(eq(n,40))"])  # hel, och med en lucka på en bildruta
@pytest.mark.parametrize("rate", ["30", "24000/1001", "60"])
@pytest.mark.parametrize("start", [0.0, 0.503])  # 0.503: filens första bildruta ligger efter 0
def test_the_zoom_keeps_every_frame_at_its_time(settings, tmp_path, start, rate, keep, sound):
    source, base = _counting(tmp_path / "in.mp4", rate, keep, sound), tmp_path / "base.mp4"
    recipe_render._trim(source, base, start, 2.9, "libx264")
    before = _frames(base)
    layout = {"keyframes": [{"t": 1.0, "zoom": 1.0}, {"t": 2.0, "zoom": 1.14}]}
    recipe_render._effects({"tracks": [], "layout": layout}, settings, base, 0.0)
    after = _frames(base)
    for t, light in before.items():
        near = min(after, key=lambda a: abs(a - t))
        assert near == pytest.approx(t, abs=0.001)
        assert after[near] == pytest.approx(light, abs=1)
    assert min(after) == pytest.approx(min(before), abs=0.001)
    assert max(after) == pytest.approx(max(before), abs=0.001)


@pytest.mark.parametrize(
    ("times", "most"),
    [
        ("N*3000+if(eq(N,40),777,0)", 60),  # 30 fps med en sned bildruta: ffprobe gissar 120
        ("(N+0.6*random(0))*750", 125),  # ojämna 120 fps: ffprobe gissar tusentals
        ("if(lt(N,20),N*1500,30000+(N-20)*20000)", 60),  # 60 fps som sedan nästan står still
    ],
)
def test_an_uneven_rate_does_not_fill_the_zoom_with_frames(settings, tmp_path, times, most):
    source, base = tmp_path / "in.mp4", tmp_path / "base.mp4"
    picture = f"testsrc2=s=270x480:r=30,settb=1/90000,setpts='{times}'"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", picture, "-frames:v", "90"]
        + ["-fps_mode", "passthrough", "-enc_time_base", "1/90000", "-video_track_timescale"]
        + ["90000", "-c:v", "libx264", "-threads", "4", "-preset", "ultrafast", str(source)],
        check=True,
    )
    recipe_render._trim(source, base, 0.0, 2.0, "libx264")
    assert Fraction(recipe_render._clock(base)[0]) <= most  # före zoomen, som annars tar minuter
    before = _frames(base)
    layout = {"keyframes": [{"t": 0.0, "zoom": 1.14}]}
    recipe_render._effects({"tracks": [], "layout": layout}, settings, base, 0.0)
    after = _frames(base)
    assert len(after) <= most * 2.25  # 2 s, och den sista bildrutan får stå kvar 0,22 s
    assert all(min(abs(a - t) for a in after) <= 0.5 / 60 + 0.001 for t in before)


def _many_keys(n: int = 200) -> list[dict]:
    eases = ("linear", "in", "out", "in-out")
    return [
        {"t": i * 0.02, "zoom": 1 + i % 7 / 20, "x": 0.45 + i % 5 / 50, "ease": eases[i % 4]}
        for i in range(n)
    ]


def test_ffmpeg_reads_200_keyframes_as_value_at() -> None:
    """Samma tolk som i zoompan, men svaret går att läsa: uttrycket som ljud."""
    keys, rate, shift = _many_keys(), 1000, 0.05
    for name, default in (("zoom", 1), ("x", 0.5)):
        expr = recipe_render._expr(keys, name, default, "t", shift)
        raw = subprocess.check_output(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc='{expr}':s={rate}:d=4.2"]
            + ["-f", "f64le", "-c:a", "pcm_f64le", "-"]
        )
        got = array.array("d", raw)
        assert len(got) == 4200
        for i, value in enumerate(got):
            want = recipe.value_at(keys, {name: default}, i / rate + shift)[name]
            assert value == pytest.approx(want, abs=1e-4), i


def test_the_zoom_renders_with_200_keyframes(settings, tmp_path) -> None:
    video = _video(tmp_path / "v.mp4", "180x320", 4.0)
    before = len(_frames(video))
    r = {"tracks": [], "layout": {"keyframes": _many_keys()}}
    recipe_render._effects(r, settings, video, 0.0)
    assert len(_frames(video)) == before


def test_a_slow_zoom_does_not_tremble(settings, tmp_path) -> None:
    """zoompan flyttar bilden i hela pixlar, två i taget. En kant ska ändå glida jämnt, på en pixel när."""
    video, size, edge = tmp_path / "v.mp4", 480, 100
    picture = f"color=black:s={size}x{size}:r=30,drawbox=x={edge}:w=280:h=ih:color=white:t=fill"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", picture, "-t", "2.5", "-threads", "4"]
        + ["-c:v", "libx264", "-crf", "5", str(video)],
        check=True,
    )
    keys = [{"t": 0.0, "zoom": 1.0}, {"t": 2.4, "zoom": 1.1}]
    recipe_render._effects({"tracks": [], "layout": {"keyframes": keys}}, settings, video, 0.0)
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"format=gray,crop=200:1:0:{size // 2}"]
        + ["-f", "rawvideo", "-pix_fmt", "gray", "-"]
    )
    off = []
    for n in range(72):
        row = raw[n * 200 : (n + 1) * 200]
        black, white = min(row), max(row)
        shown = sum(white - v for v in row) / (white - black)
        off.append(shown - ((edge - size / 2) * (1 + 0.1 * n / 72) + size / 2))
    assert max(abs(b - a) for a, b in zip(off, off[1:])) <= 1.2
