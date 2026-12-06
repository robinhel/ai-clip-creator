"""Fas 5, fixrunda 2: felen från granskning 1 (G1, G2 och G3)."""
# ruff: noqa: F811  (fixturerna importeras från andra testfiler)

from __future__ import annotations

import json
import random

import pytest

from campaign import audio, editor_api, music_library, recipe, recipe_render
from clipsmith.rendering import clipper, face

from .conftest import needs_ffmpeg, needs_subtitles
from .test_fas5_music import P, _add
from .test_fas5_recipe import _recipe as _plain_recipe
from .test_fas5_recipe import _text, tone
from .test_fas5_render import (
    _db,
    _frame,
    _music,
    _plain,
    _red,
    _samples,
    _silent_clip,
    _song,
    _text_layer,
    profile,  # noqa: F401  (fixturen)
)
from .test_profiles_api import client, twitch  # noqa: F401  (fixturerna)
from .test_recipe_api import _open, setup  # noqa: F401  (fixturen)
from .test_recipe_render import _recipe, _video

# ---------- 1: Exact frame mitt mellan två nyckelbilder ----------


@needs_ffmpeg
@needs_subtitles
def test_frame_between_two_keyframes_shows_the_text_where_value_at_says(
    settings, profile, tmp_path
) -> None:
    _video(settings.root / "raw.mp4", "1080x1920", 3, source="gray")
    r = _plain(_recipe("raw.mp4", out_s=3.0))
    keys = [{"t": 0.5, "x": 0.25, "y": 0.3}, {"t": 2.5, "x": 0.75, "y": 0.7}]
    r["tracks"].append(_text_layer(keyframes=keys))
    assert recipe.value_at(keys, {}, 1.5) == {"x": 0.5, "y": 0.5}
    data = _frame(r, profile, settings, 1.5, tmp_path / "mitt.png")
    middle, near_first = (0.35, 0.44, 0.65, 0.56), (0.1, 0.22, 0.4, 0.42)
    assert _red(data, middle) > 100 and _red(data, near_first) == 0


# ---------- 2: okända nycklar i nyckelbilder ----------


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["tracks"].append(_text(keyframes=[{"t": 1, "foo": "a"}, {"t": 2, "foo": "b"}])),
        lambda r: r["tracks"][0].update(
            keyframes=[{"t": 1, "rotate": 10}]
        ),  # undertexten vrids inte
        lambda r: r["layout"].update(keyframes=[{"t": 1, "scale": 2}]),
    ],
)
def test_unknown_keyframe_keys_give_a_value_error(change) -> None:
    r = _plain_recipe()
    change(r)
    with pytest.raises(ValueError, match="keyframe"):
        recipe.validate(r)


# ---------- 3: musikspår utan volume ----------


@needs_ffmpeg
def test_a_music_track_without_volume_renders_with_the_default(
    settings, profile, tmp_path, monkeypatch
) -> None:
    song = _song(tmp_path)
    monkeypatch.setattr(music_library, "path", lambda root, song_id: song)
    _video(settings.root / "raw.mp4", "1080x1920", 2)
    r = _recipe("raw.mp4", out_s=2.0)
    r["tracks"].append({"id": "m1", "type": "music", "src": "skiimasktimmy/ton.wav", "start": 0.0})
    r = recipe.validate(r)
    seen = []
    real = recipe_render.mix_tracks
    monkeypatch.setattr(
        recipe_render,
        "mix_tracks",
        lambda out, tracks, *a: (seen.append(tracks), real(out, tracks, *a))[1],
    )
    manifest = recipe_render.render(r, {"id": 1}, profile, settings, settings.root / "d.mp4")
    assert manifest["music_tracks"] == 1 and "volume" not in seen[0][0]


@needs_ffmpeg
def test_music_without_duck_field_is_ducked_like_the_recipe_default(
    settings, tmp_path, monkeypatch
) -> None:
    song = _song(tmp_path)
    monkeypatch.setattr(music_library, "path", lambda root, song_id: song)
    out = _silent_clip(tmp_path / "klipp.mp4", 5)
    track = {k: v for k, v in _music().items() if k != "duck"}
    audio.mix_tracks(out, [track], [(1.0, 2.5)], settings.root, -14.0)
    samples = _samples(out)
    assert _db(samples, 3.0, 4.5) - _db(samples, 1.1, 2.4) >= 12


# ---------- 4: face i Exact frame över hela klippet ----------


def _x_at(expr: str, t: float) -> float:
    return float(
        eval(expr, {"lt": lambda a, b: float(a < b), "gte": lambda a, b: float(a >= b), "t": t})
    )  # noqa: S307


def test_face_in_frame_uses_the_track_over_the_whole_clip(
    settings, profile, monkeypatch, tmp_path
) -> None:
    _video(settings.work_dir / "123" / "123.mp4", "640x360", 4)
    r = _plain(_recipe("work/123/123.mp4", kind="vod", in_s=1.0, out_s=3.0, size=(640, 360)))
    r["layout"]["mode"] = "face"
    calls = []

    def fake_track(video, start, end, step=0.2):
        calls.append((start, end))
        n = round((end - start) / step)
        return [(round(start + i * step, 3), 0.2 + 0.2 * (start + i * step)) for i in range(n + 1)]

    monkeypatch.setattr(face, "track", fake_track)
    monkeypatch.setattr(face, "size", lambda video: (640, 360))
    seen = []

    def spy(path, a, b, ass, reframe, out, **kw):
        seen.append((a, clipper._build_ffmpeg_cmd(path, a, b, ass, reframe, out, **kw)))
        raise RuntimeError("stop")

    monkeypatch.setattr(recipe_render, "_build_ffmpeg_cmd", spy)
    with pytest.raises(RuntimeError):
        recipe_render.render(r, {"id": 1}, profile, settings, tmp_path / "d.mp4")
    for _ in range(2):
        with pytest.raises(RuntimeError):
            recipe_render.frame(r, {"id": 1}, profile, settings, 1.0, tmp_path / "f.png")
    assert calls == [(1.0, 3.0)]  # en gång över hela klippet, sedan ur cachen

    def crop_x(a: float, cmd: list[str], source_t: float) -> float:
        vf = cmd[cmd.index("-vf") + 1]
        return _x_at(vf.split("'")[1], source_t - a)

    (a0, render_cmd), (a1, frame_cmd) = seen[0], seen[1]
    assert a1 > a0
    assert crop_x(a1, frame_cmd, 2.0) == pytest.approx(crop_x(a0, render_cmd, 2.0), abs=1)


# ---------- 5: get_face har en gräns och smooth är linjär ----------


def test_get_face_refuses_a_long_span(setup, settings, monkeypatch) -> None:
    client, _, clip_id = setup
    _open(client, clip_id)
    monkeypatch.setattr(face, "track", lambda *a, **k: pytest.fail("no tracking for a long span"))

    monkeypatch.setattr(editor_api, "FACE_MAX_S", 2.0)
    answer = client.get(f"/campaign/clips/{clip_id}/edit/face", params={"start": 1, "end": 4})
    assert answer.status_code == 400 and "at most" in answer.json()["detail"]


def _old_smooth(points, window_s=1.0, dead_zone=0.04):
    from statistics import fmean, median

    def window(values, i, half):
        t = points[i][0]
        return [v for (u, _), v in zip(points, values) if abs(u - t) <= half]

    half = window_s / 2
    xs = [x for _, x in points]
    med = [median(window(xs, i, half)) for i in range(len(points))]
    held: list[float] = []
    for m in med:
        held.append(m if not held or abs(m - held[-1]) > dead_zone else held[-1])
    return [(t, fmean(window(held, i, half))) for i, (t, _) in enumerate(points)]


def test_smooth_gives_the_same_result_as_before() -> None:
    rng = random.Random(5)
    points = [(round(10 + i * 0.2, 3), rng.random()) for i in range(300) if rng.random() > 0.2]
    assert face.smooth(points) == _old_smooth(points)


# ---------- 6 och 7: musik/index.json ----------


@needs_ffmpeg
def test_a_broken_index_is_moved_away_not_overwritten(settings, tmp_path) -> None:
    index = settings.root / "musik" / "index.json"
    index.parent.mkdir(parents=True)
    index.write_text('{"skiimasktimmy/gammal.wav": {"license": "CC0"', encoding="utf-8")
    _add(settings.root, tmp_path)
    assert (
        (index.parent / "index.json.bad")
        .read_text(encoding="utf-8")
        .startswith('{"skiimasktimmy/gammal')
    )
    assert list(json.loads(index.read_text(encoding="utf-8"))) == [f"{P}/ton.wav"]
    index.write_text("trasig", encoding="utf-8")
    _add(settings.root, tmp_path, name="b.wav")
    bad = sorted(p.name for p in index.parent.glob("index.json.bad*"))
    assert len(bad) == 2 and "index.json.bad" in bad


@needs_ffmpeg
def test_a_new_file_without_license_drops_an_old_license_row(setup, settings, tmp_path) -> None:
    client, _, _ = setup
    index = settings.root / "musik" / "index.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    old = {"title": "Old", "mood": "hype", "bpm": None, "license": "CC0", "source_url": None}
    index.write_text(json.dumps({f"{P}/ton.wav": old, f"{P}/annan.wav": old}), encoding="utf-8")
    file = tone(tmp_path / "ton.wav").read_bytes()
    answer = client.post(
        "/campaign/uploads/music", data={"profile": P}, files={"file": ("ton.wav", file)}
    )
    assert answer.status_code == 201, answer.text
    assert answer.json()["file"] == "ton.wav"
    assert list(json.loads(index.read_text(encoding="utf-8"))) == [f"{P}/annan.wav"]
    assert music_library.get(settings.root, f"{P}/ton.wav")["license"] is None


# ---------- 8: limiter efter musikmixen ----------


@needs_ffmpeg
def test_loud_music_never_goes_over_0_dbfs(settings, tmp_path, monkeypatch) -> None:
    song = _song(tmp_path)
    monkeypatch.setattr(music_library, "path", lambda root, song_id: song)
    out = _silent_clip(tmp_path / "klipp.mp4", 3)
    loud = [_music(src=f"s{i}", volume=2, duck=False, end=3.0) for i in range(3)]
    audio.mix_tracks(out, loud, [], settings.root, -14.0)
    samples = _samples(out)
    assert max(max(samples), -min(samples)) < 32000


# ---------- 9: music_mood ----------


def test_settings_refuse_an_unknown_music_mood(client, settings) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    before = path.read_bytes()
    url = "/campaign/profiles/skiimasktimmy/settings"
    assert client.put(url, json={"music_mood": "energetic"}).status_code == 422
    assert path.read_bytes() == before
    assert client.put(url, json={"music_mood": "chaos"}).status_code == 200
