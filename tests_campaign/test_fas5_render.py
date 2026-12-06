"""Fas 5: renderingen med nyckelbilder, zoom, media, övergångar och musik med ducking (campaign.recipe_render,
campaign.finish, campaign.audio). Testvideor, bilder och toner görs med ffmpeg i tmp_path. Bildrutorna tas med
frame() i liten storlek, så att pixelräkningen går fort."""

from __future__ import annotations

import array
import math
import subprocess
import sys
from pathlib import Path

import pytest

from campaign import audio, finish, music_library, recipe_render
from campaign.media import probe
from campaign.profile import Profile

from .conftest import make_overlay, needs_ffmpeg, needs_subtitles
from .test_recipe_render import FPS, _fast, _recipe, _red_pixels, _rgb, _video  # noqa: F401

pytestmark = needs_ffmpeg
SMALL = (270, 480)


@pytest.fixture
def profile(settings) -> Profile:
    """Som i test_recipe_render.py."""
    make_overlay(settings.root / "overlays" / "o.png")
    return Profile(
        name="x",
        streamer="y",
        text="#ad",
        overlay_file="overlays/o.png",
        min_seconds=1,
        max_seconds=60,
    )


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


def _box_video(path: Path, seconds: float) -> Path:
    """Grå bild 1080x1920 med en röd ruta 200x200 i mitten, och en ton."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _ff(
        "-f", "lavfi", "-i", f"color=c=gray:s=1080x1920:r={FPS},drawbox=x=440:y=860:w=200:h=200:color=red:t=fill",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(path),
    )  # fmt: skip
    return path


def _plain(recipe: dict) -> dict:
    """Utan overlay (lila) och utan undertext, så att bara det provade syns."""
    recipe["tracks"] = [
        t
        for t in recipe["tracks"]
        if t.get("role") not in ("campaign_overlay",) and t["type"] != "captions"
    ]
    return recipe


def _frame(recipe: dict, profile, settings, t: float, png: Path) -> bytes:
    recipe_render.frame(recipe, {"id": 1}, profile, settings, t, png, size=SMALL)
    return _rgb(png)[0]


def _red(data: bytes, box=(0.0, 0.0, 1.0, 1.0)) -> int:
    return _red_pixels(data, SMALL[0], box)


def _light(data: bytes, box=(0.3, 0.4, 0.7, 0.6)) -> float:
    """Medelljusheten i rutan, 0-255."""
    width, height = SMALL
    x0, y0, x1, y1 = (
        int(box[0] * width),
        int(box[1] * height),
        int(box[2] * width),
        int(box[3] * height),
    )
    total = n = 0
    for y in range(y0, y1):
        row = data[3 * (y * width + x0) : 3 * (y * width + x1)]
        total += sum(row)
        n += len(row)
    return total / n


def _text_layer(**extra) -> dict:
    layer = {
        "id": "t1",
        "type": "text",
        "text": "XX",
        "start": 0.0,
        "end": 3.0,
        "transform": {"x": 0.5, "y": 0.5, "scale": 1, "rotate": 0},
        "style": {"font": "Montserrat", "size": 0.08, "color": "#FF0000", "stroke": "#FF0000"},
    }
    layer.update(extra)
    return layer


# ---------- A4 och A6: textens nyckelbilder och genomskinlighet i bildrutan ----------


@needs_subtitles
def test_a4_text_is_at_each_keyframes_place(settings, profile, tmp_path) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3, source="gray")
    recipe = _plain(_recipe("raw.mp4", out_s=3.0))
    recipe["tracks"].append(
        _text_layer(keyframes=[{"t": 0.5, "x": 0.25, "y": 0.3}, {"t": 2.5, "x": 0.75, "y": 0.7}])
    )
    first = _frame(recipe, profile, settings, 0.5, tmp_path / "a.png")
    second = _frame(recipe, profile, settings, 2.5, tmp_path / "b.png")
    at_first, at_second = (0.1, 0.22, 0.4, 0.38), (0.6, 0.62, 0.9, 0.78)
    assert _red(first, at_first) > 100 and _red(first, at_second) == 0
    assert _red(second, at_second) > 100 and _red(second, at_first) == 0


@needs_subtitles
def test_a6_opacity_0_makes_the_text_invisible(settings, profile, tmp_path) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 2, source="gray")
    recipe = _plain(_recipe("raw.mp4", out_s=2.0))
    recipe["tracks"].append(_text_layer())
    assert _red(_frame(recipe, profile, settings, 1.0, tmp_path / "a.png")) > 100
    recipe["tracks"][-1]["transform"]["opacity"] = 0
    assert _red(_frame(recipe, profile, settings, 1.0, tmp_path / "b.png")) == 0


# ---------- A5: zoom och panorering ----------


def test_a5_zoom_2_makes_the_middle_bigger(settings, profile, tmp_path) -> None:
    _box_video(settings.root / "raw.mp4", 3)
    recipe = _plain(_recipe("raw.mp4", out_s=3.0))
    plain = _red(_frame(recipe, profile, settings, 2.5, tmp_path / "a.png"))
    recipe["layout"]["keyframes"] = [
        {"t": 0.0, "zoom": 1},
        {"t": 2.0, "zoom": 2, "x": 0.5, "y": 0.5},
    ]
    early = _red(_frame(recipe, profile, settings, 0.1, tmp_path / "b.png"))
    zoomed = _red(_frame(recipe, profile, settings, 2.5, tmp_path / "c.png"))
    assert plain > 500 and abs(early - plain) < plain * 0.2
    assert zoomed > 3 * plain


def test_pan_moves_what_is_shown(settings, profile, tmp_path) -> None:
    _box_video(settings.root / "raw.mp4", 2)
    recipe = _plain(_recipe("raw.mp4", out_s=2.0))
    recipe["layout"]["keyframes"] = [{"t": 0.0, "zoom": 2, "x": 0.25, "y": 0.5}]
    data = _frame(recipe, profile, settings, 1.0, tmp_path / "a.png")
    assert _red(data, (0.5, 0.0, 1.0, 1.0)) > 500 and _red(data, (0.0, 0.0, 0.5, 1.0)) == 0


# ---------- A7: media ----------


def _image(settings, name: str = "bild.png") -> str:
    folder = settings.data_dir / "editor_media" / "1"
    folder.mkdir(parents=True, exist_ok=True)
    _ff("-f", "lavfi", "-i", "color=c=red:s=200x200", "-frames:v", "1", str(folder / name))
    return f"editor_media/1/{name}"


def test_a7_an_image_shows_only_between_start_and_end(settings, profile, tmp_path) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3, source="gray")
    recipe = _plain(_recipe("raw.mp4", out_s=3.0))
    recipe["tracks"].append(
        {
            "id": "b1",
            "type": "media",
            "kind": "image",
            "src": _image(settings),
            "start": 1.0,
            "end": 2.0,
            "transform": {"x": 0.5, "y": 0.5, "scale": 0.3, "rotate": 0, "opacity": 1},
        }
    )
    assert _red(_frame(recipe, profile, settings, 0.5, tmp_path / "a.png")) == 0
    shown = _red(_frame(recipe, profile, settings, 1.5, tmp_path / "b.png"), (0.3, 0.4, 0.7, 0.6))
    assert shown > 2000  # 0,3 av bredden: 81 px i 270
    assert _red(_frame(recipe, profile, settings, 2.5, tmp_path / "c.png")) == 0


def test_media_keyframes_move_the_image_and_opacity_hides_it(settings, profile, tmp_path) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3, source="gray")
    recipe = _plain(_recipe("raw.mp4", out_s=3.0))
    track = {
        "id": "b1",
        "type": "media",
        "kind": "image",
        "src": _image(settings),
        "start": 0.0,
        "end": 3.0,
        "transform": {"x": 0.5, "y": 0.5, "scale": 0.2, "rotate": 0, "opacity": 1},
        "keyframes": [{"t": 0.5, "x": 0.25}, {"t": 2.5, "x": 0.75, "scale": 0.4}],
    }
    recipe["tracks"].append(track)
    first = _frame(recipe, profile, settings, 0.5, tmp_path / "a.png")
    second = _frame(recipe, profile, settings, 2.5, tmp_path / "b.png")
    assert _red(first, (0.0, 0.0, 0.4, 1.0)) > 500 and _red(first, (0.6, 0.0, 1.0, 1.0)) == 0
    assert _red(second, (0.5, 0.0, 1.0, 1.0)) > 3 * _red(first)
    track["transform"]["opacity"] = 0
    track["keyframes"] = []
    assert _red(_frame(recipe, profile, settings, 1.0, tmp_path / "c.png")) == 0


def test_video_b_roll_is_shown_silently_from_its_start(settings, profile, tmp_path) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3, source="gray")
    broll = settings.data_dir / "editor_media" / "1" / "b.mp4"
    _video(broll, "320x240", 2, source="red")
    recipe = _plain(_recipe("raw.mp4", out_s=3.0))
    recipe["tracks"].append(
        {"id": "b1", "type": "media", "kind": "video", "src": "editor_media/1/b.mp4", "start": 1.0,
         "end": 2.5, "transform": {"x": 0.5, "y": 0.5, "scale": 0.5}}
    )  # fmt: skip
    assert _red(_frame(recipe, profile, settings, 0.5, tmp_path / "a.png")) == 0
    assert _red(_frame(recipe, profile, settings, 1.5, tmp_path / "b.png")) > 2000
    out = settings.root / "done.mp4"
    recipe_render.render(recipe, {"id": 1}, profile, settings, out)
    assert abs(probe(out)["duration"] - 3.0) <= 1 / FPS + 0.03


def test_a_missing_media_file_stops_the_render(settings, profile) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 2)
    recipe = _plain(_recipe("raw.mp4", out_s=2.0))
    recipe["tracks"].append(
        {"id": "b1", "type": "media", "kind": "image", "src": "editor_media/1/finns-inte.png", "start": 0.0,
         "end": 1.0, "transform": {"x": 0.5, "y": 0.5, "scale": 0.5}}
    )  # fmt: skip
    with pytest.raises(ValueError, match="finns-inte.png"):
        recipe_render.render(recipe, {"id": 1}, profile, settings, settings.root / "done.mp4")


# ---------- A8: övergångar på skarvarna ----------


@pytest.mark.parametrize("kind", ["fade", "flash"])
def test_a8_a_transition_changes_the_picture_at_the_join(settings, profile, tmp_path, kind) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 4, source="gray")
    recipe = _plain(_recipe("raw.mp4", out_s=4.0))
    recipe["cuts"] = [{"start": 1.0, "end": 2.0, "why": "hand", "transition": kind}]
    t = 0.98 if kind == "fade" else 0.99  # strax före skarven vid 1,0 s
    before = _light(_frame(recipe, profile, settings, t, tmp_path / "a.png"))
    after = _light(_frame(recipe, profile, settings, 1.01, tmp_path / "b.png"))
    far = _light(_frame(recipe, profile, settings, 2.0, tmp_path / "c.png"))
    if kind == "fade":
        assert before < far - 40 and after < far - 40
    else:
        assert before > far + 40 and after > far + 40
    # Hela renderingen: samma längd och samma bild vid skarven som frame()
    out = settings.root / "done.mp4"
    recipe_render.render(recipe, {"id": 1}, profile, settings, out)
    assert abs(probe(out)["duration"] - 3.0) <= 1 / FPS + 0.03
    data = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{math.floor(t * FPS) / FPS - 0.005:.3f}", "-i", str(out), "-frames:v", "1", "-vf",
         f"scale={SMALL[0]}:{SMALL[1]}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    assert abs(_light(data) - before) < 25


def test_no_transition_adds_no_fade_to_the_filter() -> None:
    profile = Profile(name="x", streamer="y", hook_text=False)
    graph = finish.build_filter(profile, False, True, None, pieces=[(0.0, 2.0), (2.4, 5.0)])
    assert "fade=" not in graph.replace("afade=", "")


def test_the_transition_fades_are_in_the_pieces() -> None:
    profile = Profile(name="x", streamer="y", hook_text=False)
    fades = [[("out", "fade", 1.9)], [("in", "fade", 0.0)]]
    graph = finish.build_filter(
        profile, False, True, None, pieces=[(0.0, 2.0), (2.4, 5.0)], fades=fades
    )
    assert (
        "trim=start=0.000000:end=2.000000,setpts=PTS-STARTPTS,fade=t=out:st=1.900000:d=0.1:c=black[v0]"
        in graph
    )
    assert "fade=t=in:st=0.000000:d=0.1:c=black[v1]" in graph


# ---------- face ----------


def test_layout_face_reaches_the_clipper_command(settings, profile, monkeypatch) -> None:
    _video(settings.work_dir / "123" / "123.mp4", "640x360", 4)
    recipe = _plain(_recipe("work/123/123.mp4", kind="vod", in_s=1.0, out_s=3.0, size=(640, 360)))
    recipe["layout"]["mode"] = "face"
    seen = []

    def fake(path, a, b, ass, reframe, out, **_k):
        seen.append(reframe.mode)
        raise RuntimeError("stop")

    monkeypatch.setattr(recipe_render, "_build_ffmpeg_cmd", fake)
    with pytest.raises(RuntimeError):
        recipe_render.render(recipe, {"id": 1}, profile, settings, settings.root / "d.mp4")
    assert seen == ["face"]


# ---------- samma som förut utan nya fält ----------


def test_a_recipe_without_new_fields_gives_the_same_commands(
    settings, profile, monkeypatch
) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3)
    recipe = _recipe("raw.mp4", out_s=3.0, words=[{"text": "hej", "start": 0.2, "end": 0.6}])
    recipe["cuts"] = [{"start": 1.0, "end": 1.5, "why": "paus"}]
    commands: list[list[str]] = []
    real_run = recipe_render.run
    monkeypatch.setattr(recipe_render, "run", lambda cmd: (commands.append(cmd), real_run(cmd))[1])
    plans = []
    real_finish = recipe_render.finish_clip

    def spy(*args, **kwargs):
        plans.append(kwargs["plan"])
        return real_finish(*args, **kwargs)

    monkeypatch.setattr(recipe_render, "finish_clip", spy)
    monkeypatch.setattr(
        recipe_render, "mix_tracks", lambda *a, **k: pytest.fail("no music, no extra pass")
    )
    recipe_render.render(recipe, {"id": 1}, profile, settings, settings.root / "d.mp4")
    assert commands == []  # råklippet skärs av editor._trim; inget pass till för zoom eller media
    assert set(plans[0]) == {"pieces", "cold_open", "silence_cut_s", "fillers_cut", "cold_open_s", "head_cut_s"}


# ---------- A1: musik med ducking ----------


def _song(tmp_path: Path, seconds: float = 8.0) -> Path:
    path = tmp_path / "ton.wav"
    _ff("-f", "lavfi", "-i", f"sine=frequency=330:sample_rate=48000:duration={seconds}", str(path))
    return path


def _silent_clip(path: Path, seconds: float) -> Path:
    _ff(
        "-f", "lavfi", "-i", f"color=c=gray:s=320x240:r={FPS}", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
    )  # fmt: skip
    return path


def _samples(path: Path) -> array.array:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    samples = array.array("h", raw[: len(raw) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def _db(samples: array.array, a: float, b: float) -> float:
    part = samples[int(a * 8000) : int(b * 8000)]
    rms = math.sqrt(sum(s * s for s in part) / len(part))
    return 20 * math.log10(max(rms, 1e-3))


def _music(**extra) -> dict:
    track = {"type": "music", "src": "song", "start": 0.0, "end": 5.0, "offset": 0.0, "volume": 0.5,
             "duck": True, "fade_in": 0.0, "fade_out": 0.0}  # fmt: skip
    track.update(extra)
    return track


def test_a1_ducked_music_is_at_least_12_db_lower_while_words_are_said(
    settings, tmp_path, monkeypatch
) -> None:
    song = _song(tmp_path)
    monkeypatch.setattr(
        music_library, "path", lambda root, song_id: song if song_id == "song" else None
    )
    out = _silent_clip(tmp_path / "klipp.mp4", 5)
    frames_before = probe(out)
    audio.mix_tracks(out, [_music()], [(1.0, 2.5)], settings.root, -14.0)
    samples = _samples(out)
    talk, quiet = _db(samples, 1.1, 2.4), _db(samples, 3.0, 4.5)
    assert quiet - talk >= 12, (quiet, talk)
    assert quiet > 20  # musiken hörs
    info = probe(out)
    assert info["has_audio"] and abs(info["duration"] - frames_before["duration"]) < 0.1


def test_music_without_duck_stays_at_the_same_level(settings, tmp_path, monkeypatch) -> None:
    song = _song(tmp_path)
    monkeypatch.setattr(music_library, "path", lambda root, song_id: song)
    out = _silent_clip(tmp_path / "klipp.mp4", 5)
    audio.mix_tracks(out, [_music(duck=False)], [(1.0, 2.5)], settings.root, -14.0)
    samples = _samples(out)
    assert abs(_db(samples, 3.0, 4.5) - _db(samples, 1.1, 2.4)) < 2


def test_a_sound_effect_starts_at_its_time(settings, tmp_path, monkeypatch) -> None:
    song = _song(tmp_path, 1.0)
    monkeypatch.setattr(music_library, "path", lambda root, song_id: song)
    out = _silent_clip(tmp_path / "klipp.mp4", 4)
    audio.mix_tracks(
        out, [{"type": "sfx", "src": "pip", "start": 2.0, "volume": 0.8}], [], settings.root, -14.0
    )
    samples = _samples(out)
    assert _db(samples, 0.5, 1.8) < 5 and _db(samples, 2.1, 2.8) > 30


def test_a_missing_song_stops_the_mix(settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(music_library, "path", lambda root, song_id: None)
    out = _silent_clip(tmp_path / "klipp.mp4", 2)
    with pytest.raises(ValueError, match="song"):
        audio.mix_tracks(out, [_music(src="song")], [], settings.root, -14.0)


def test_render_moves_music_to_the_clips_time_and_gives_the_speech(
    settings, profile, monkeypatch
) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 6)
    words = [
        {"text": "a", "start": 0.2, "end": 0.5},
        {"text": "b", "start": 0.7, "end": 1.0},
        {"text": "c", "start": 2.5, "end": 2.8},
    ]
    recipe = _recipe("raw.mp4", out_s=6.0, words=words)
    recipe["cuts"] = [{"start": 1.2, "end": 2.2, "why": "hand"}]
    recipe["tracks"] += [
        {"id": "m1", "type": "music", "src": "song", "start": 0.5, "end": None, "offset": 3.0, "volume": 0.25,
         "duck": True, "fade_in": 0.5, "fade_out": 1.0},
        {"id": "s1", "type": "sfx", "src": "pip", "start": 3.0, "volume": 0.8},
    ]  # fmt: skip
    seen = {}

    def fake(out, tracks, speech, root, lufs):
        seen.update(tracks=tracks, speech=speech, lufs=lufs, out=out)
        return {"music_tracks": 1}

    monkeypatch.setattr(recipe_render, "mix_tracks", fake)
    out = settings.root / "d.mp4"
    manifest = recipe_render.render(recipe, {"id": 1}, profile, settings, out)
    music, sfx = seen["tracks"]
    assert music["start"] == pytest.approx(0.5) and music["end"] == pytest.approx(5.0)
    assert music["offset"] == 3.0 and music["volume"] == 0.25 and music["duck"] is True
    assert sfx["start"] == pytest.approx(2.0)
    assert seen["speech"] == [(0.2, 1.0), (1.5, 1.8)]
    assert (
        seen["out"].suffix == ".mp4"
        and seen["lufs"] == profile.lufs
        and manifest["music_tracks"] == 1
    )


def test_frame_does_not_mix_music(settings, profile, monkeypatch, tmp_path) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 2)
    recipe = _recipe("raw.mp4", out_s=2.0)
    recipe["tracks"].append(_music(id="m1", end=None))
    monkeypatch.setattr(
        recipe_render, "mix_tracks", lambda *a, **k: pytest.fail("frame needs no sound")
    )
    recipe_render.frame(recipe, {"id": 1}, profile, settings, 1.0, tmp_path / "f.png", size=SMALL)
