"""Effekterna på nya klipp (campaign.effektfinish) och i editorns förvalda recept: K10, K11 och K12."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

import numpy as np
import pytest

from campaign import editor, effekter, recipe, recipe_render, subtitles, workflow
from campaign.finish import finish_clip
from campaign.media import probe
from campaign.profile import Profile, load_profile
from campaign.timemap import prepare

from clipsmith.settings import CaptionConfig, ReframeConfig

from .conftest import needs_ffmpeg, needs_subtitles, set_profile
from .test_recipe_api import RAW, WORDS, setup  # noqa: F401  (fixturen)

pytestmark = needs_ffmpeg

P = "skiimasktimmy"
HIT = 6.0  # "wow" i WORDS


def _profile(**changes) -> Profile:
    base = {"min_seconds": 3, "max_seconds": 12, "hook_text": False, "effects": "auto"}
    return Profile(name="x", streamer="y", **{**base, **changes})


def _raw(settings, quiet: bool = False, words: list[dict] = WORDS, mode: str = "center") -> Path:
    """Ett råklipp på 10 s i låg upplösning: en vit ruta mitt i bilden och en ton. quiet: tyst 3,5-5,5 s."""
    path = settings.out_dir / "123" / "clip_01_x.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    gate = "volume=0:enable='between(t,3.5,5.5)'" if quiet else "anull"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "color=black:s=270x480:r=30,drawbox=x=85:y=190:w=100:h=100:color=white:t=fill",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "10", "-af", gate,
         "-threads", "4", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        check=True,
    )  # fmt: skip
    subtitles.save_words(path, words, CaptionConfig(), ReframeConfig(mode=mode), path)
    return path


def _finish(raw: Path, profile: Profile, settings, name: str = "klar.mp4", **kw) -> dict:
    from campaign import effektfinish

    data = subtitles.load_words(raw, raw)
    ass = settings.root / "x.ass"
    plan = prepare(raw, data, 0.0, probe(raw)["duration"], profile, ass)
    return effektfinish.finish(
        finish_clip, raw, settings.root / name, profile, settings, data, 0.0,
        title="", subtitles=ass, plan=plan, frame="center", **kw,
    )  # fmt: skip


def _box_width(video: Path, t: float) -> int:
    """Den vita rutans bredd i pixlar, på raden mitt i bilden."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1", "-f", "rawvideo",
         "-pix_fmt", "gray", "-"], capture_output=True, check=True)  # fmt: skip
    return int((np.frombuffer(out.stdout, np.uint8).reshape(480, 270)[240] > 128).sum())


def _bass(video: Path, t: float) -> float:
    """Ljudets styrka i 40-200 Hz under 0,3 s från t."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(t), "-t", "0.3", "-i", str(video), "-vn", "-ac", "1", "-ar", "8000",
         "-f", "s16le", "-"], capture_output=True, check=True)  # fmt: skip
    x = np.frombuffer(out.stdout, np.int16) / 32768
    freq = np.fft.rfftfreq(len(x), 1 / 8000)
    power = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    return float(power[(freq > 40) & (freq < 200)].sum())


@needs_subtitles
def test_auto_zooms_the_picture_and_adds_the_hit(settings) -> None:
    """En riktig rendering: "uh" (0,4 s) är borttaget före smällen, så i det färdiga klippet kommer den vid 5,6."""
    raw = _raw(settings)
    before = (raw.read_bytes(), raw.stat().st_mtime_ns)
    plain = _finish(raw, _profile(effects="off"), settings, "utan.mp4")
    made = _finish(raw, _profile(), settings, "med.mp4")
    without, video = Path(plain["file"]), Path(made["file"])
    at = HIT - 0.4
    assert _box_width(video, 3.0) == _box_width(without, 3.0) == pytest.approx(100, abs=2)
    assert _box_width(video, at + 0.3) == pytest.approx(114, abs=3)
    assert _box_width(without, at + 0.3) == pytest.approx(100, abs=2)
    assert _box_width(video, 8.5) == pytest.approx(100, abs=2)
    assert _bass(video, at) > 10 * _bass(without, at)
    assert probe(video)["duration"] == pytest.approx(probe(without)["duration"], abs=0.05)
    assert made["source"] == str(raw) and made["sfx_tracks"] == 2
    assert (raw.read_bytes(), raw.stat().st_mtime_ns) == before
    assert sorted(p.name for p in raw.parent.iterdir()) == ["clip_01_x.mp4", "clip_01_x.words.json"]


@pytest.mark.parametrize("quiet", [False, True])
@pytest.mark.parametrize("hook", [None, [6.0, 7.5]])
@pytest.mark.parametrize("music", ["off", "auto"])
def test_the_editor_opens_with_the_same_effects(settings, monkeypatch, quiet, hook, music) -> None:
    """K12: samma ljud, samma starttider och samma zoom i körningen och i default_recipe. Editorns musik (music
    auto) flyttar inte smällen till ett taktslag."""
    raw = _raw(settings, quiet, mode="square")
    data = subtitles.load_words(raw, raw)
    subtitles.save_words(raw, WORDS, CaptionConfig(), ReframeConfig(mode="square"), raw, hook=hook)
    assert data is not None
    if music == "auto":
        from campaign import beats, music_library

        song = {"id": "x/song.wav"}
        monkeypatch.setattr(music_library, "pick", lambda *a: song)
        monkeypatch.setattr(music_library, "path", lambda *a: raw)
        monkeypatch.setattr(
            beats, "find", lambda f: {"confidence": 1.0, "beats": [i * 0.13 for i in range(90)]}
        )
    profile = _profile(music=music)
    seen: list = []
    mixed: list = []
    monkeypatch.setattr(recipe_render, "_effects", lambda r, *a: seen.append(r))
    from campaign import effektfinish

    monkeypatch.setattr(
        effektfinish, "mix_tracks", lambda out, tracks, *a: mixed.append(tracks) or {}
    )
    _finish(raw, profile, settings)
    clip = {"id": 9, "vod_id": "123", "start_s": None, "end_s": None, "file": str(raw), "title": "Hej",
            "headline": None, "status": "renderad", "profile": "x"}  # fmt: skip
    opened = recipe.default_recipe(clip, profile, settings)

    def own(r: dict) -> list:
        return [
            (t["src"], t["start"], t["volume"])
            for t in r["tracks"]
            if t.get("group") == effekter.GROUP
        ]

    assert len(own(opened)) == 2 and own(seen[0]) == own(opened)
    assert seen[0]["layout"]["keyframes"] == opened["layout"]["keyframes"]
    assert recipe.kept_pieces(seen[0]) == recipe.kept_pieces(opened)
    assert bool(opened["cold_open"]) == bool(hook)
    assert mixed == [[t for t in recipe_render._sound(opened) if t.get("group") == effekter.GROUP]]
    assert any(t["type"] == "music" for t in opened["tracks"]) == (music == "auto")
    assert recipe.validate(opened)["tracks"] == opened["tracks"]
    if quiet:
        assert "tystnad" in [c["why"] for c in opened["cuts"]]


def _clip(raw: Path, start_s: float | None = None) -> dict:
    return {"id": 9, "vod_id": "123", "start_s": start_s, "end_s": None, "file": str(raw), "title": "Hej",
            "headline": None, "status": "renderad", "profile": "x"}  # fmt: skip


@pytest.mark.parametrize("in_s", [0.0, 0.7])
def test_the_vod_as_source_gives_the_same_effects_as_the_run(settings, in_s) -> None:
    """K12 när hela VOD:en finns: receptet räknas från VOD:en, körningen från råklippet. in_s: klippet är trimmat i
    den gamla redigeringen, så ordfilen har ord före och efter klippet. Utan rendering."""
    from campaign import effektfinish

    raw = _raw(settings)
    vod = settings.work_dir / "123" / "123.mp4"
    vod.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(in_s), "-i", str(raw), "-t", "8", "-threads", "4",
                    "-c:v", "libx264", "-preset", "ultrafast", str(raw.with_name("kort.mp4"))], check=True)  # fmt: skip
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=270x480:r=30", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=48000", "-t", "30", "-threads", "4", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(vod)], check=True)  # fmt: skip
    words = [*WORDS, {"start": 9.5, "end": 9.9, "word": "after"}]
    if in_s:
        original = raw.parent / "original" / raw.name
        original.parent.mkdir()
        raw.rename(original)
        raw.with_name("kort.mp4").rename(raw)
        stat = raw.stat()
        meta = {"raw_size": stat.st_size, "raw_mtime_ns": stat.st_mtime_ns, "in_s": in_s, "start_s": 12.0}
        original.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
        assert editor.edit_meta(raw) == meta
    subtitles.save_words(
        raw, words, CaptionConfig(), ReframeConfig(mode="center"), editor.source_path(raw)
    )
    profile = _profile()
    data = subtitles.load_words(raw, editor.source_path(raw))
    assert data is not None
    duration = probe(raw)["duration"]
    plan = prepare(raw, data, in_s, in_s + duration, profile, settings.root / "x.ass")
    run, found = effekter.add(
        effektfinish._recipe(raw, data, in_s, plan, profile, settings), settings
    )
    opened = recipe.default_recipe(_clip(raw, 12.0), profile, settings)
    assert opened["source"]["kind"] == "vod" and opened["source"]["in"] == 12.0 + in_s
    assert found == [{"t": round(HIT - in_s, 3), "text": "wow"}]
    own = [[t for t in r["tracks"] if t.get("group") == effekter.GROUP] for r in (run, opened)]
    assert len(own[0]) == 2 and own[0] == own[1]
    assert run["layout"]["keyframes"] == opened["layout"]["keyframes"]
    assert recipe._captions(run)["words"] == recipe._captions(opened)["words"]
    assert recipe.validate(opened)["tracks"] == opened["tracks"]


def test_the_editor_logs_why_the_effects_are_missing(settings, monkeypatch, caplog) -> None:
    def broken(*args, **kw):
        raise OSError("disken är full")

    monkeypatch.setattr(effekter, "add", broken)
    raw = _raw(settings)
    with caplog.at_level(logging.WARNING):
        opened = recipe.default_recipe(_clip(raw), _profile(), settings)
    assert not [t for t in opened["tracks"] if t.get("group") == effekter.GROUP]
    assert "disken är full" in caplog.text


def test_default_recipe_without_auto_has_no_effects(settings) -> None:
    raw = _raw(settings)
    clip = {"id": 9, "vod_id": "123", "start_s": None, "end_s": None, "file": str(raw), "title": "Hej",
            "headline": None, "status": "renderad", "profile": "x"}  # fmt: skip
    r = recipe.default_recipe(clip, _profile(effects="off"), settings)
    assert r["tracks"][-1].get("group") is None and "keyframes" not in r["layout"]


def test_a_campaign_without_music_gets_only_the_zoom(settings, monkeypatch) -> None:
    """K10 i automatiken."""
    from campaign import effektfinish

    raw = _raw(settings)
    seen: list = []
    monkeypatch.setattr(recipe_render, "_effects", lambda r, *a: seen.append(r))
    monkeypatch.setattr(effektfinish, "mix_tracks", lambda *a: pytest.fail("ljud"))
    _finish(raw, _profile(music="forbidden"), settings)
    assert seen[0]["layout"]["keyframes"] and not recipe_render._sound(seen[0])


@pytest.mark.parametrize(
    ("changes", "words", "kw"),
    [
        ({"effects": "off"}, WORDS, {}),
        ({}, WORDS, {"speed": 1.1}),
        ({}, WORDS, {"audio": {"mode": "keep"}}),
        ({}, WORDS[:3], {}),  # inget ögonblick
        ({}, None, {}),
    ],
)
def test_without_effects_finish_clip_gets_the_same_call(settings, changes, words, kw) -> None:
    """K11."""
    from campaign import effektfinish

    raw = _raw(settings)
    data = words and {
        "words": words,
        "reframe": {"mode": "center", "split_ratio": 0.4},
        "caption": {},
    }
    calls: list = []
    profile, out = _profile(**changes), settings.root / "ut.mp4"
    kw = {"title": "T", "subtitles": None, "plan": None, "frame": "center", **kw}
    answer = effektfinish.finish(
        lambda *a, **k: calls.append((a, k)) or {"source": "s"},
        raw,
        out,
        profile,
        settings,
        data,
        0.0,
        **kw,
    )
    assert calls == [((raw, out, profile, settings.root, settings.encoder), kw)]
    assert answer == {"source": "s"}


@pytest.mark.parametrize("effects", ["off", "auto"])
def test_the_run_and_the_old_editor_use_the_campaign_choice(
    setup, settings, monkeypatch, effects  # noqa: F811
) -> None:
    """finish_vod och edit_clip: med off samma anrop som förut, med auto en zoomad kopia av råklippet."""
    _, log, clip_id = setup
    set_profile(settings, effects=effects)
    profile = load_profile(P, settings.profiles_dir)
    calls: list = []
    real = {m: m.finish_clip for m in (workflow, editor)}
    for module in real:
        monkeypatch.setattr(
            module,
            "finish_clip",
            lambda *a, m=module, **k: calls.append((a, k)) or real[m](*a, **k),
        )
    raw = settings.out_dir / "123" / RAW
    log.update(clip_id, status="underkand")
    workflow.finish_vod("123", profile, settings, log, review=False)
    warnings = list(log.get(clip_id)["warnings"])
    editor.edit_clip(log.get(clip_id), profile, settings, log, in_s=0.4, out_s=9.0)
    warnings += log.get(clip_id)["warnings"]
    assert "without riser, hit and zoom" not in " ".join(warnings)
    assert len(calls) == 2
    for args, kw in calls:
        assert args[2:] == (profile, settings.root, settings.encoder)
        assert set(kw) == {"title", "subtitles", "plan", "frame"}
    if effects == "off":
        assert calls[0][0][0] == raw and calls[1][0][0] == editor._tmp(raw, "trim")
    else:
        assert all(".effekter-" in str(args[0]) for args, _ in calls)
    assert not [p for p in raw.parent.rglob(".*")]


def test_a_failure_makes_the_clip_without_effects_and_warns(setup, settings, monkeypatch) -> None:  # noqa: F811
    _, log, clip_id = setup
    set_profile(settings, effects="auto")
    profile = load_profile(P, settings.profiles_dir)

    def broken(*args):
        raise RuntimeError("ffmpeg föll")

    monkeypatch.setattr(recipe_render, "_effects", broken)
    log.update(clip_id, status="underkand")
    workflow.finish_vod("123", profile, settings, log, review=False)
    assert "without riser, hit and zoom" in " ".join(log.get(clip_id)["warnings"])
    editor.edit_clip(log.get(clip_id), profile, settings, log, in_s=0.4, out_s=9.0)
    clip = log.get(clip_id)
    assert (
        "without riser, hit and zoom" in " ".join(clip["warnings"]) and clip["status"] == "renderad"
    )
    raw = settings.out_dir / "123" / RAW
    assert probe(Path(clip["file"]))["duration"] > 5 and not [p for p in raw.parent.rglob(".*")]
