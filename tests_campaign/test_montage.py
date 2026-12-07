"""Korta poängklipp med montage (campaign.montage) och receptets mute. Falska poänger, b-roll, takt och låt med
monkeypatch; syntetiska videor från ffmpeg lavfi i tmp_path. Inga anrop till Claude."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from campaign import editor_api, finish, montage, recipe, recipe_render
from campaign.cliplog import ClipLog
from campaign.media import probe
from campaign.profile import Profile

from .conftest import needs_ffmpeg

FPS = 30
VOD = "tjr1"
OTHER = "tjr2"
NOTE = "Förebild: https://www.tiktok.com/@tjr.moments.one/video/7714508187268844820"


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
    monkeypatch.setitem(
        finish.MELLANFIL_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12"]
    )


def _video(path: Path, seconds: float, silent_from: float | None = None) -> Path:
    """Liggande video med en ton; efter silent_from är ljudet helt tyst."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tone = (
        "sin(2*PI*440*t)" if silent_from is None else f"if(lt(t\\,{silent_from})\\,sin(2*PI*440*t)\\,0)"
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
            f"testsrc2=size=640x360:rate={FPS}",
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={tone}:s=48000",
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


def _mean_db(path: Path, start: float, length: float) -> float:
    out = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "info",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{length:.3f}",
            "-i",
            str(path),
            "-vn",
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    ).stderr
    return float(
        re.search(r"mean_volume: (-?[\d.]+|-inf) dB", out).group(1).replace("-inf", "-100")
    )


def _transcript(folder: Path, words: list[tuple[float, float, str]]) -> None:
    segment = {
        "start": words[0][0],
        "end": words[-1][1],
        "text": " ".join(w for *_, w in words),
        "words": [{"start": a, "end": b, "word": w, "probability": 1.0} for a, b, w in words],
    }
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": folder.name, "language": "en", "segments": [segment]}),
        encoding="utf-8",
    )


# ---------- receptets mute ----------


def _recipe(**over) -> dict:
    base = {
        "version": 1,
        "rendered_version": None,
        "clip_id": 1,
        "source": {
            "kind": "vod",
            "file": f"work/{VOD}/{VOD}.mp4",
            "in": 2.0,
            "out": 6.0,
            "min": 0.0,
            "max": 20.0,
            "offset": 0.0,
            "width": 640,
            "height": 360,
            "fps": FPS,
        },
        "format": {"width": 1080, "height": 1920, "fps": FPS},
        "layout": {"mode": "square", "webcam": None, "game": None, "split": 0.4},
        "cuts": [],
        "cold_open": None,
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "enabled": True,
                "preset": "ord-for-ord",
                **recipe.PRESETS["ord-for-ord"],
                "position": {"x": 0.5, "y": 0.5},
                "words": [
                    {"text": "one", "start": 0.2, "end": 0.6},
                    {"text": "two", "start": 1.0, "end": 1.4},
                    {"text": "three", "start": 2.5, "end": 2.9},
                ],
            }
        ],
    }
    return {**base, **over}


def test_mute_is_checked_like_the_other_fields() -> None:
    assert recipe.validate(_recipe(mute=[[2.0, 4.0]]))["mute"] == [[2.0, 4.0]]
    assert "mute" not in recipe.validate(_recipe())
    for bad in ([[3.0, 2.0]], [[-1.0, 2.0]], [[1.0]], "x", [["a", 2.0]]):
        with pytest.raises(ValueError, match="mute"):
            recipe.validate(_recipe(mute=bad))


def test_the_subtitles_end_where_the_sound_is_muted() -> None:
    words = recipe.output_words(_recipe(mute=[[2.0, 4.0]]))
    assert [w["text"] for w in words] == ["one", "two"]
    assert [w["text"] for w in recipe.output_words(_recipe())] == ["one", "two", "three"]


@needs_ffmpeg
def test_mute_makes_the_source_silent_in_the_interval(settings) -> None:
    _video(settings.work_dir / VOD / f"{VOD}.mp4", 10)
    profile = Profile(name="x", streamer="y", min_seconds=1, max_seconds=60)
    out = settings.root / "done.mp4"
    recipe_render.render(_recipe(mute=[[2.0, 4.0]]), {"id": 1}, profile, settings, out)
    assert _mean_db(out, 0.3, 1.4) > -40
    assert _mean_db(out, 2.2, 1.6) < -80
    recipe_render.render(_recipe(), {"id": 1}, profile, settings, out)
    assert _mean_db(out, 2.2, 1.6) > -40  # utan mute hörs källan som förut


# ---------- montaget ----------


def test_the_cuts_lie_on_the_beats_and_the_music_starts_on_a_beat() -> None:
    beats = {"bpm": 132.0, "beats": [0.3 + i * 0.454 for i in range(80)], "confidence": 0.6}
    cuts, offset = montage.cut_times(6.0, (8.0, 17.0), beats)
    assert offset == pytest.approx(0.3)
    assert cuts[0] == pytest.approx(6.0)
    gaps = [b - a for a, b in zip(cuts, cuts[1:])]
    assert all(g == pytest.approx(0.454) for g in gaps)
    assert 8.0 <= cuts[-1] <= 17.0


def test_no_song_or_an_unsure_beat_gives_half_seconds() -> None:
    for beats in (None, {"bpm": 120.0, "beats": [0.5 * i for i in range(40)], "confidence": 0.2}):
        cuts, offset = montage.cut_times(6.0, (8.0, 17.0), beats)
        assert offset == 0.0
        assert all(b - a == pytest.approx(0.5) for a, b in zip(cuts, cuts[1:]))


@pytest.fixture
def made(settings, monkeypatch):
    """Ett kort klipp ur en falsk poäng: VOD:en är tyst efter 8 s, b-roll ur samma och en annan TJR-video."""
    _video(settings.work_dir / VOD / f"{VOD}.mp4", 30, silent_from=8.0)
    _video(settings.work_dir / OTHER / f"{OTHER}.mp4", 20)
    _transcript(
        settings.work_dir / VOD,
        [(2.1, 2.5, "money"), (3.0, 3.6, "never"), (4.0, 4.5, "sleeps"), (9.0, 9.5, "after")],
    )
    (settings.work_dir / OTHER / "broll.json").write_text(
        json.dumps(
            [
                {"vod_id": OTHER, "t_s": 1.0 + i, "dur_s": 1.0, "score": 50, "label": "car"}
                for i in range(15)
            ]
        )
    )
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(1, VOD, "tjr", None)
    log.add_run(2, OTHER, "tjr", None)
    points = [
        {
            "vod_id": VOD,
            "start_s": 2.0,
            "end_s": 5.0,
            "text": "money never sleeps",
            "kind": "claim",
            "score": 80,
            "reason": "short and strong",
        }
    ]
    monkeypatch.setattr(montage, "_points", lambda vod_id, brain: points)
    monkeypatch.setattr(
        montage,
        "_own_broll",
        lambda vod_id, brain, settings: [
            {"vod_id": VOD, "t_s": 14.0 + i, "dur_s": 1.0, "score": 70, "label": "jet"}
            for i in range(15)
        ],
    )
    monkeypatch.setattr(montage, "_song", lambda profile, settings: None)
    profile = Profile(name="tjr", streamer="TJR", min_seconds=8, max_seconds=60, hook_text=True)
    results = montage.make(VOD, profile, settings, brain=object())
    return settings, log, results


@needs_ffmpeg
def test_a_point_becomes_a_short_square_clip_in_to_review(made) -> None:
    settings, log, results = made
    (result,) = results
    clip = log.get(result["id"])
    assert clip["status"] == "renderad" and clip["problems"] == []
    assert clip["note"] == NOTE and clip["viral_format"] is None
    assert (clip["vod_id"], clip["start_s"], clip["score"]) == (VOD, 2.0, 80)
    info = probe(Path(clip["file"]))
    assert (info["width"], info["height"]) == (1080, 1920)
    assert 8.0 <= info["duration"] <= 17.0
    # Tystnaden i VOD:en efter 8 s klipps inte bort: filen är lika lång som receptet.
    saved = recipe.load(clip["id"], settings)
    assert info["duration"] == pytest.approx(recipe.length(saved), abs=0.1)
    assert saved["layout"]["mode"] == "square"
    assert not any(t.get("role") == "headline" for t in saved["tracks"])
    caps = recipe._captions(saved)
    assert (caps["words_per_page"], caps["position"]["y"], caps["style"]["font"]) == (
        1,
        0.5,
        "Montserrat",
    )
    assert caps["style"]["active"] == "#2A9AA0" and caps["style"]["uppercase"]
    assert [w["text"] for w in recipe.output_words(saved)] == ["money", "never", "sleeps"]
    media = [t for t in saved["tracks"] if t.get("type") == "media"]
    assert media and all(t["group"] == "montage" and t["kind"] == "video" for t in media)
    assert media[0]["start"] == pytest.approx(3.0)  # poängen är 3 s, montaget börjar där
    assert all(b["start"] == pytest.approx(a["end"]) for a, b in zip(media, media[1:]))
    assert all(t["end"] - t["start"] == pytest.approx(0.5) for t in media)  # ingen låt: 0,5 s
    assert saved["mute"] == [[pytest.approx(3.0), pytest.approx(recipe.length(saved))]]
    assert not any(t.get("type") == "music" for t in saved["tracks"])
    files = sorted(p.name for p in (settings.data_dir / "editor_media" / str(clip["id"])).iterdir())
    assert len(files) >= 25  # de som används och reserver
    assert {Path(t["src"]).name for t in media} <= set(files)
    assert any(OTHER in name for name in files)  # fyllt på ur den andra videon
    piece = probe(settings.data_dir / "editor_media" / str(clip["id"]) / files[0])
    assert (piece["width"], piece["height"]) == (1080, 1080)


@needs_ffmpeg
def test_the_montage_square_covers_the_middle_of_the_picture(made) -> None:
    settings, log, results = made
    clip = log.get(results[0]["id"])
    assert _mean_db(Path(clip["file"]), 3.5, 1.0) < -80  # källan är tyst under montaget


@needs_ffmpeg
def test_the_same_point_is_not_made_twice(made, monkeypatch) -> None:
    settings, log, _ = made
    profile = Profile(name="tjr", streamer="TJR", min_seconds=8, max_seconds=60)
    again = montage.make(VOD, profile, settings, brain=object())
    assert again[0].get("skipped") and len(log.list()) == 1


@needs_ffmpeg
def test_the_editor_opens_the_clip_with_its_montage(made, monkeypatch) -> None:
    settings, log, results = made
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from campaign.api import get_settings

    monkeypatch.setattr(
        editor_api,
        "_profile",
        lambda name, settings: Profile(name="tjr", streamer="TJR", min_seconds=8, max_seconds=60),
    )
    app = FastAPI()
    app.include_router(editor_api.router)
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)
    answer = client.post(f"/campaign/clips/{results[0]['id']}/editing")
    assert answer.status_code == 200, answer.text
    opened = answer.json()["recipe"]
    assert any(t.get("group") == "montage" for t in opened["tracks"]) and opened["mute"]
