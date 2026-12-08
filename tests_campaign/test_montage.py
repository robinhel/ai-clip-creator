"""Korta poängklipp med montage (campaign.montage) och receptets mute. Falska poänger, b-roll, takt och låt med
monkeypatch; syntetiska videor från ffmpeg lavfi i tmp_path. Inga anrop till Claude."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from campaign import editor_api, finish, montage, music_library, recipe, recipe_render
from campaign.cliplog import ClipLog
from campaign.config import Settings
from campaign.media import probe
from campaign.profile import Profile

from .conftest import PAKET, needs_ffmpeg
from .test_fas5_recipe import tone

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
        "sin(2*PI*440*t)"
        if silent_from is None
        else f"if(lt(t\\,{silent_from})\\,sin(2*PI*440*t)\\,0)"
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


def test_a_mute_past_the_end_is_clamped_when_the_clip_is_shortened() -> None:
    assert recipe.validate(_recipe(mute=[[2.0, 30.0]]))["mute"] == [[2.0, 4.0]]  # längden är 4 s
    assert recipe.validate(_recipe(mute=[[5.0, 9.0]]))["mute"] == []  # helt utanför: borta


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


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """Två korta klipp ur två falska poänger, byggda en gång för modulen: VOD:en är tyst efter 8 s, b-roll ur
    samma och en annan TJR-video. Andra poängen börjar 3 s efter första poängens slut och får en låt (testton)
    med fast takt var 0,5 s."""
    root = tmp_path_factory.mktemp("korta")
    shutil.copy(PAKET / "priser.yaml", root / "priser.yaml")
    (root / "profiles").mkdir()
    settings = Settings(root=root, anthropic_api_key="test-nyckel")
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(finish.ENCODER_ARGS, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
        mp.setitem(
            finish.MELLANFIL_ARGS,
            "libx264",
            ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12"],
        )
        _video(settings.work_dir / VOD / f"{VOD}.mp4", 30, silent_from=8.0)
        _video(settings.work_dir / OTHER / f"{OTHER}.mp4", 20)
        _transcript(
            settings.work_dir / VOD,
            [
                (2.1, 2.5, "money"),
                (3.0, 3.6, "never"),
                (4.0, 4.5, "sleeps"),
                (8.2, 8.6, "time"),
                (9.0, 9.5, "after"),
                (10.0, 10.4, "time"),
            ],
        )
        (settings.work_dir / OTHER / "broll.json").write_text(
            json.dumps(
                [
                    {"vod_id": OTHER, "t_s": 1.0 + i, "dur_s": 0.6, "score": 50, "label": "car"}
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
            },
            {
                "vod_id": VOD,
                "start_s": 8.0,
                "end_s": 11.0,
                "text": "time after time",
                "kind": "claim",
                "score": 70,
                "reason": "right after the first",
            },
        ]
        with tone(root / "ton.wav", 20).open("rb") as f:
            song = music_library.add(
                root, "tjr", f, "ton.wav", "Test tone", "hype", 120, "CC0, testton", None
            )
        songs, real_song = iter([None, song]), montage._song
        grid = {"bpm": 120.0, "beats": [0.25 + 0.5 * i for i in range(60)], "confidence": 0.6}
        mp.setattr(montage, "_points", lambda vod_id, brain, settings: points)
        mp.setattr(
            montage,
            "_own_broll",
            lambda vod_id, brain, settings: [
                {"vod_id": VOD, "t_s": 14.0 + i, "dur_s": 0.6, "score": 70, "label": "jet"}
                for i in range(15)
            ],
        )
        mp.setattr(montage, "_song", lambda profile, settings: next(songs))
        mp.setattr(montage, "_beats", lambda song, settings: grid if song else None)
        profile = Profile(name="tjr", streamer="TJR", min_seconds=8, max_seconds=60, hook_text=True)
        results = montage.make(VOD, profile, settings, brain=object())
        mp.setattr(montage, "_song", real_song)
        yield settings, log, results, mp


def _clips(log: ClipLog) -> list[dict]:
    return [c for c in log.list() if c["status"] != "nekad"]


@needs_ffmpeg
def test_a_point_becomes_a_short_square_clip_in_to_review(made) -> None:
    settings, log, results, _ = made
    result = results[0]
    clip = log.get(result["id"])
    assert clip["status"] == "renderad" and clip["problems"] == []
    assert clip["note"] == NOTE and clip["viral_format"] is None
    assert (clip["vod_id"], clip["start_s"], clip["score"]) == (VOD, 2.0, 80)
    assert clip["end_s"] == 5.0  # poängens eget slut, inte montagets
    assert any("montage" in w for w in clip["warnings"])  # bilderna är inte granskade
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
    # Orden under montaget ("after") är inte med i receptet, så auto-cuts ser dem inte.
    assert [w["text"] for w in caps["words"]] == ["money", "never", "sleeps"]
    assert [w["text"] for w in recipe.output_words(saved)] == ["money", "never", "sleeps"]
    media = [t for t in saved["tracks"] if t.get("type") == "media"]
    assert media and all(t["group"] == "montage" and t["kind"] == "video" for t in media)
    assert media[0]["start"] == pytest.approx(3.0)  # poängen är 3 s, montaget börjar där
    assert all(b["start"] == pytest.approx(a["end"]) for a, b in zip(media, media[1:]))
    assert all(t["end"] - t["start"] == pytest.approx(0.5) for t in media)  # ingen låt: 0,5 s
    assert saved["mute"] == [[pytest.approx(3.0), pytest.approx(recipe.length(saved))]]
    assert not any(t.get("type") == "music" for t in saved["tracks"])
    files = sorted(p.name for p in (settings.data_dir / "editor_media" / str(clip["id"])).iterdir())
    assert len(files) == len(media) + montage.RESERVE  # de som används och 4 reserver
    assert {Path(t["src"]).name for t in media} <= set(files)
    assert any(OTHER in name for name in files)  # fyllt på ur den andra videon
    piece = probe(settings.data_dir / "editor_media" / str(clip["id"]) / files[0])
    assert (piece["width"], piece["height"]) == (1080, 1080)


@needs_ffmpeg
def test_the_source_is_silent_under_the_montage(made) -> None:
    settings, log, results, _ = made
    clip = log.get(results[0]["id"])
    assert _mean_db(Path(clip["file"]), 3.5, 1.0) < -80  # källan är tyst under montaget


@needs_ffmpeg
def test_a_point_right_after_the_last_one_is_made_with_music_on_the_beat(made) -> None:
    settings, log, results, _ = made
    assert "id" in results[1], results[1]
    clip = log.get(results[1]["id"])
    assert (clip["start_s"], clip["end_s"]) == (8.0, 11.0)
    saved = recipe.load(clip["id"], settings)
    (music,) = [t for t in saved["tracks"] if t.get("type") == "music"]
    assert music["start"] == pytest.approx(3.0) and music["offset"] == pytest.approx(0.25)
    media = [t for t in saved["tracks"] if t.get("type") == "media"]
    assert media[0]["start"] == pytest.approx(3.0)
    assert (
        _mean_db(Path(clip["file"]), 4.0, 1.0) > -40
    )  # låten hörs under montaget, källan är tyst där


@needs_ffmpeg
def test_the_same_point_is_not_made_twice(made) -> None:
    settings, log, _, _ = made
    before = len(_clips(log))
    profile = Profile(name="tjr", streamer="TJR", min_seconds=8, max_seconds=60)
    again = montage.make(VOD, profile, settings, brain=object())
    assert all(r.get("skipped") for r in again) and len(_clips(log)) == before


@needs_ffmpeg
def test_a_clip_whose_recipe_cannot_be_saved_is_not_left_in_to_review(made) -> None:
    settings, log, _, mp = made
    before = len(_clips(log))
    point = {"vod_id": VOD, "start_s": 20.0, "end_s": 23.0, "text": "late point", "score": 60}

    def broken(*args):
        raise OSError("disk full")

    with pytest.MonkeyPatch.context() as local:
        local.setattr(montage, "_points", lambda vod_id, brain, settings: [point])
        local.setattr(montage, "_song", lambda profile, settings: None)
        local.setattr(montage, "_keep", broken)
        profile = Profile(name="tjr", streamer="TJR", min_seconds=8, max_seconds=60)
        (result,) = montage.make(VOD, profile, settings, brain=object())
    assert "disk full" in result["skipped"]
    assert len(_clips(log)) == before  # inget klipp utan recept i To review
    assert not (settings.data_dir / "editor_media" / str(montage.STAGING)).exists()


@needs_ffmpeg
def test_the_editor_opens_the_clip_with_its_montage_again_after_closing(made, monkeypatch) -> None:
    settings, log, results, _ = made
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
    clip_id = results[0]["id"]
    for _ in range(2):  # stäng och öppna igen: receptet med montaget finns kvar
        answer = client.post(f"/campaign/clips/{clip_id}/editing")
        assert answer.status_code == 200, answer.text
        opened = answer.json()["recipe"]
        assert any(t.get("group") == "montage" for t in opened["tracks"]) and opened["mute"]
        assert client.delete(f"/campaign/clips/{clip_id}/editing").status_code == 200
    assert log.get(clip_id)["status"] == "renderad"


# ---------- urval, gränser och musik utan klipp ----------


def _piece(t: float, dur: float = 0.6, vod: str = VOD, score: int = 50) -> dict:
    return {"vod_id": vod, "t_s": t, "dur_s": dur, "score": score, "label": "x"}


def test_the_montage_pictures_are_spread_over_the_video() -> None:
    long_shot = [_piece(105.0 + 10 * i, dur=10.0, score=90) for i in range(4)]  # ett skott på 40 s
    near = [_piece(1.0 + 2 * i, score=80) for i in range(20)]  # tätt i början
    late = [_piece(200.0 + 20 * i) for i in range(10)]
    chosen = montage._spread(long_shot + near + late, 8)
    assert len(chosen) == 8 + montage.RESERVE
    used = chosen[:8]
    assert sum(1 for p in used if p["dur_s"] == 10.0) == 1  # aldrig två bitar ur samma skott
    times = sorted(p["t_s"] for p in used)
    assert all(b - a >= montage.GAP_S for a, b in zip(times, times[1:]))


def test_the_same_shot_is_never_used_twice_even_when_the_pool_is_small() -> None:
    shot = [_piece(5.0 + 10 * i, dur=10.0) for i in range(6)]
    with pytest.raises(ValueError, match="too little b-roll"):
        montage._spread(shot + [_piece(100.0)], 3)


def test_a_point_longer_than_the_campaign_allows_is_skipped() -> None:
    with pytest.raises(ValueError, match="longer"):
        montage.cut_times(20.0, (8.0, 17.0), None)


def test_no_music_when_the_campaign_forbids_it(settings, monkeypatch) -> None:
    monkeypatch.setattr(montage.music_library, "next_track", lambda *a: pytest.fail("no song"))
    assert montage._song(Profile(name="x", streamer="y", music="forbidden"), settings) is None


def test_the_montage_gets_music_when_the_campaign_has_music_off_or_auto(
    settings, monkeypatch
) -> None:
    """K1: korta klipp får musik ur biblioteket, också när profilen har förvalet off."""
    monkeypatch.setattr(montage.music_library, "next_track", lambda *a: {"id": "song"})
    for mode in ("off", "auto"):
        assert montage._song(Profile(name="x", streamer="y", music=mode), settings) == {
            "id": "song"
        }


def test_no_points_means_no_b_roll(settings, monkeypatch) -> None:
    (settings.work_dir / VOD).mkdir(parents=True)
    (settings.work_dir / VOD / f"{VOD}.mp4").write_bytes(b"")
    monkeypatch.setattr(montage, "_points", lambda vod_id, brain, settings: [])
    monkeypatch.setattr(montage, "_pool", lambda *a: pytest.fail("no b-roll without points"))
    assert montage.make(VOD, Profile(name="x", streamer="y"), settings, brain=object()) == []


# Fixrunda 3


def test_the_title_is_the_points_own_hook_title() -> None:
    """D3: klippets titel är poängens title från Claude, inte texten avkortad mitt i en mening."""
    long = "The race to get rich has already begun. That's why you need to start today and not wait any longer."
    assert (
        montage._title({"text": long, "title": "  The race has   begun "}) == "The race has begun"
    )


def test_without_a_title_the_text_is_cut_after_a_whole_sentence() -> None:
    long = "The race to get rich has already begun. That's why you need to start today and not wait any longer."
    assert montage._title({"text": long}) == "The race to get rich has already begun."
    assert montage._title({"text": "Money never sleeps"}) == "Money never sleeps"


# ---------- fixrunda 4: omväxling ----------


def _job(pool: list[dict]) -> montage._Job:
    return montage._Job(VOD, None, None, None, None, pool)  # type: ignore[arg-type]


def _wide_pool() -> list[dict]:
    long_shot = [_piece(105.0 + 10 * i, dur=10.0, score=99) for i in range(4)]
    return long_shot + [_piece(200.0 + 20 * i, score=90 - i) for i in range(40)]


def test_two_clips_in_a_row_share_no_shot() -> None:
    """F1: used gäller skott. Nästa klipp tar inte en annan bit ur ett skott som förra klippet använde."""
    pool = _wide_pool()
    job = _job(pool)
    shot = montage._shots(pool)
    first = {shot[montage._key(b)] for b in montage._choose(job, 8, 1.0)[:8]}
    second = {shot[montage._key(b)] for b in montage._choose(job, 8, 2.0)[:8]}
    assert not first & second


def test_two_points_with_the_same_pool_get_different_order() -> None:
    """F2: ordningen blandas med poängens start som frö. Samma poäng ger samma ordning, bästa biten först."""
    pool = _wide_pool()
    a = montage._choose(_job(pool), 8, 10.0)[:8]
    b = montage._choose(_job(pool), 8, 55.0)[:8]
    assert a != b and sorted(map(montage._key, a)) == sorted(map(montage._key, b))
    assert a == montage._choose(_job(pool), 8, 10.0)[:8]
    assert a[0]["score"] == 99 and b[0]["score"] == 99


def test_other_videos_are_mixed_in_every_other_piece() -> None:
    """F3: egna och andras bitar varannan, resten sist."""
    own = [_piece(t) for t in (1.0, 2.0, 3.0)]
    others = [_piece(9.0, vod="other")]
    assert montage._mix(own, others) == [own[0], others[0], own[1], own[2]]
    assert montage._mix(own, []) == own


# ---------- fixrunda 5: ingen bildruta av källan mellan montagets bitar ----------


def _color(path: Path, color: str, size: str, rate: str, seconds: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s={size}:r={rate}",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", str(seconds), "-c:v", "libx264",
         "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _middle_pixels(path: Path, start: float, length: float) -> list[tuple[int, int, int]]:
    """Mittens pixel i varje bildruta mellan start och start + length."""
    data = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf",
         f"select='between(t\\,{start}\\,{start + length})',scale=9:16", "-fps_mode", "passthrough",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    size, mid = 9 * 16 * 3, (8 * 9 + 4) * 3
    return [tuple(data[i + mid : i + mid + 3]) for i in range(0, len(data), size)]  # type: ignore[misc]


@needs_ffmpeg
def test_no_frame_of_the_source_shows_between_montage_pieces(settings) -> None:
    """G1: källan (grön, 24000/1001 fps som TJR:s videor) syns aldrig mellan bitar kant i kant (30 fps, 0,4 s)."""
    _color(settings.work_dir / VOD / f"{VOD}.mp4", "green", "640x360", "24000/1001", 10)
    folder = settings.data_dir / "editor_media" / "1"
    cuts = [1.0, 1.4, 1.8, 2.2, 2.6]
    tracks = []
    for i, (color, a, b) in enumerate(zip(("red", "blue", "yellow", "white"), cuts, cuts[1:]), 1):
        _color(folder / f"b{i}.mp4", color, "1080x1080", "30", 1.2)
        tracks.append(
            {"id": f"b{i}", "type": "media", "kind": "video", "group": "montage",
             "src": f"editor_media/1/b{i}.mp4", "start": a, "end": b,
             "transform": {"x": 0.5, "y": 0.5, "scale": 1, "rotate": 0, "opacity": 1}}
        )  # fmt: skip
    r = _recipe(tracks=tracks)
    r["source"]["fps"] = 24000 / 1001
    out = settings.root / "done.mp4"
    recipe_render.render(r, {"id": 1}, Profile(name="x", streamer="y"), settings, out)
    pixels = _middle_pixels(out, 1.05, 1.5)
    assert len(pixels) >= 30
    green = [p for p in pixels if p[1] > 90 and p[0] < 80 and p[2] < 80]
    assert green == []
    assert any(p[1] > 90 and p[0] < 80 and p[2] < 80 for p in _middle_pixels(out, 0.2, 0.5))


def test_when_every_shot_is_used_the_least_used_come_first() -> None:
    """G3: när alla skott i poolen är använda tas de minst använda först, inte samma skott i varje klipp."""
    pool = [_piece(100.0 * i, score=90 - i) for i in range(10)]
    job = _job(pool)
    uses: dict[float, int] = {}
    for clip in range(6):  # 6 klipp x 3 bitar = 18 användningar av 10 skott
        for b in montage._choose(job, 3, float(clip))[:3]:
            uses[b["t_s"]] = uses.get(b["t_s"], 0) + 1
    assert len(uses) == 10 and max(uses.values()) - min(uses.values()) <= 1
