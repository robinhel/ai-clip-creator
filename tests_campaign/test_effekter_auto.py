"""Effekterna på nya klipp (campaign.effektfinish) och i editorns förvalda recept: K10, K11 och K12."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

import numpy as np
import pytest

from campaign import editor, effekter, effekttakt, recipe, recipe_render, subtitles, workflow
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


def _clip(raw: Path, start_s: float | None = None) -> dict:
    return {"id": 9, "vod_id": "123", "start_s": start_s, "end_s": None, "file": str(raw), "title": "",
            "headline": None, "status": "renderad", "profile": "x"}  # fmt: skip


def _finish(raw: Path, profile: Profile, settings, start_s: float | None = None, **kw) -> dict:
    """Som finish_vod: råklippet, ordfilen och trimningen som de ligger på disken."""
    from campaign import effektfinish

    data, in_s = (
        subtitles.load_words(raw, editor.source_path(raw)),
        (editor.edit_meta(raw) or {}).get("in_s", 0.0),
    )
    assert data is not None
    ass = settings.root / "x.ass"
    plan = prepare(raw, data, in_s, in_s + probe(raw)["duration"], profile, ass)
    out = settings.root / f"{profile.effects}.mp4"
    return effektfinish.finish(finish_clip, raw, out, profile, settings, _clip(raw, start_s),
                               title="", subtitles=ass, plan=plan, frame="center", **kw)  # fmt: skip


@pytest.fixture
def rendered(monkeypatch) -> list[dict]:
    """Recepten som körningen skulle rendera. Inget renderas."""
    seen: list[dict] = []
    monkeypatch.setattr(recipe_render, "render", lambda r, *a: seen.append(r) or {})
    return seen


def _same(run: dict, opened: dict) -> None:
    """Körningens recept är editorns, utom musiken och källan: körningen läser det färdigskurna råklippet."""
    tracks = [t for t in opened["tracks"] if t["type"] != "music"]
    skip = {"source", "clip_id", "tracks"}
    assert run["tracks"] == tracks
    assert {k: v for k, v in run.items() if k not in skip} == {
        k: v for k, v in opened.items() if k not in skip
    }
    assert run["source"]["out"] == pytest.approx(opened["source"]["out"] - opened["source"]["in"])
    assert recipe.kept_pieces(run) == recipe.kept_pieces(opened)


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
def test_moments_zooms_the_picture_and_adds_the_hit(settings) -> None:
    """En riktig rendering: "uh" (0,4 s) är borttaget före smällen, så i det färdiga klippet kommer den vid 5,6."""
    raw = _raw(settings)
    before = (raw.read_bytes(), raw.stat().st_mtime_ns)
    plain = _finish(raw, _profile(effects="off"), settings)
    made = _finish(raw, _profile(effects="moments"), settings)
    without, video = Path(plain["file"]), Path(made["file"])
    at = HIT - 0.4
    assert _box_width(video, 3.0) == _box_width(without, 3.0) == pytest.approx(100, abs=2)
    assert _box_width(video, at + 0.3) == pytest.approx(114, abs=3)
    assert _box_width(without, at + 0.3) == pytest.approx(100, abs=2)
    assert _box_width(video, 8.5) == pytest.approx(100, abs=2)
    assert _bass(video, at) > 10 * _bass(without, at)
    assert probe(video)["duration"] == pytest.approx(probe(without)["duration"], abs=0.05)
    assert made["source"] == str(raw) and made["sfx_tracks"] == 2
    # fälten som regelkontrollen och klipploggen läser är desamma som utan effekter
    same = ("overlay_applied", "text_applied", "text", "hook_text", "fillers_cut", "cold_open_s")
    assert [made[k] for k in same] == [plain[k] for k in same]
    assert (raw.read_bytes(), raw.stat().st_mtime_ns) == before
    assert sorted(p.name for p in raw.parent.iterdir()) == ["clip_01_x.mp4", "clip_01_x.words.json"]


def _picture(video: Path, nr: int) -> np.ndarray:
    """Bildruta nr i filen, eller PNG:ens enda, i gråskala."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"select=eq(n\\,{nr}),scale=270:480",
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True)  # fmt: skip
    return np.frombuffer(out.stdout, np.uint8).reshape(480, 270).astype(float)


def _sound(video: Path) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le",
                          "-"], capture_output=True, check=True)  # fmt: skip
    return np.frombuffer(out.stdout, np.int16) / 32768


@needs_subtitles
def test_full_looks_and_sounds_the_same_in_the_file_and_in_the_editor(settings, tmp_path) -> None:
    """Kravet: den färdiga filen från körningen och editorns bildruta (Exact frame) är samma bild, och ljudet är
    editorns färdiga ljud. Effekterna syns och hörs: båda skiljer sig från klippet utan effekter."""
    raw, profile = _raw(settings), _profile()
    video = Path(_finish(raw, profile, settings)["file"])
    clip = _clip(raw)
    opened = recipe.default_recipe(clip, profile, settings)
    bare = effekter.remove(opened)
    assert opened["effects_level"] == "full" and effekttakt.gaps(opened)["longest"] <= 4.0
    changed = 0
    for start in effekttakt.gaps(opened)["times"]:
        nr = round((start + 0.2) * 30)
        pictures = []
        for name, r in (("med", opened), ("utan", bare)):
            png = tmp_path / f"{name}{nr}.png"
            recipe_render.frame(r, clip, profile, settings, nr / 30 + 0.001, png, (270, 480))
            pictures.append(_picture(png, 0))
        seen = _picture(video, nr)
        near, far = (np.abs(seen - p).mean() for p in pictures)
        assert near < 2.0, (start, near, far)
        changed += far > 2 * near + 0.2
    assert changed >= 3
    recipe_render.render(opened, clip, profile, settings, tmp_path / "editor.mp4")
    plain = Path(_finish(raw, _profile(effects="off"), settings)["file"])
    run, editor_made, without = (_sound(v) for v in (video, tmp_path / "editor.mp4", plain))
    n = min(map(len, (run, editor_made, without)))
    near, far = (np.abs(run[:n] - x[:n]).mean() for x in (editor_made, without))
    assert near < 0.1 * far, (near, far)


@pytest.mark.parametrize("effects", ["auto", "moments"])
@pytest.mark.parametrize("quiet", [False, True])
@pytest.mark.parametrize("hook", [None, [6.0, 7.5]])
@pytest.mark.parametrize("music", ["off", "auto"])
def test_the_editor_opens_with_the_same_recipe(
    settings, monkeypatch, rendered, effects, quiet, hook, music
) -> None:
    """K12: samma recept i körningen och i default_recipe, med alla effekter. Editorns musik (music auto) kommer
    inte med i körningen och flyttar inte smällen till ett taktslag."""
    raw = _raw(settings, quiet, mode="square")
    subtitles.save_words(raw, WORDS, CaptionConfig(), ReframeConfig(mode="square"), raw, hook=hook)
    if music == "auto":
        from campaign import beats, music_library

        song = {"id": "x/song.wav"}
        monkeypatch.setattr(music_library, "pick", lambda *a: song)
        monkeypatch.setattr(music_library, "path", lambda *a: raw)
        monkeypatch.setattr(
            beats, "find", lambda f: {"confidence": 1.0, "beats": [i * 0.13 for i in range(90)]}
        )
    profile = _profile(music=music, effects=effects)
    _finish(raw, profile, settings)
    opened = recipe.default_recipe(_clip(raw), profile, settings)
    _same(rendered[0], opened)
    assert opened["effects_level"] == ("full" if effects == "auto" else "moments")
    own = [t for t in opened["tracks"] if t.get("group") == effekter.GROUP]
    assert len(own) == 2 if effects == "moments" else len(own) > 2
    assert bool(opened["cold_open"]) == bool(hook)
    assert any(t["type"] == "music" for t in opened["tracks"]) == (music == "auto")
    assert recipe.validate(opened)["tracks"] == opened["tracks"]
    if quiet:
        assert "tystnad" in [c["why"] for c in opened["cuts"]]


@pytest.mark.parametrize("in_s", [0.0, 0.7])
def test_the_vod_as_source_gives_the_same_effects_as_the_run(settings, rendered, in_s) -> None:
    """K12 när hela VOD:en finns: effekterna väljs ur VOD:en som i editorn, men bilden kommer från råklippet, som
    har rätt webbkamera. in_s: klippet är trimmat i den gamla redigeringen, så ordfilen har ord före och efter
    klippet."""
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
        meta = {
            "raw_size": stat.st_size,
            "raw_mtime_ns": stat.st_mtime_ns,
            "in_s": in_s,
            "start_s": 12.0,
        }
        original.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
        assert editor.edit_meta(raw) == meta
    subtitles.save_words(
        raw, words, CaptionConfig(), ReframeConfig(mode="center"), editor.source_path(raw)
    )
    profile = _profile()
    _finish(raw, profile, settings, 12.0)
    opened = recipe.default_recipe(_clip(raw, 12.0), profile, settings)
    assert opened["source"]["kind"] == "vod" and opened["source"]["in"] == 12.0 + in_s
    _same(rendered[0], opened)
    source = rendered[0]["source"]
    assert source["kind"] == "raw" and source["in"] == 0.0
    assert recipe.source_path(rendered[0], settings) == raw.resolve()
    assert recipe.validate(opened)["tracks"] == opened["tracks"]


def test_the_source_is_found_when_out_and_work_are_links_to_another_disk(
    settings, tmp_path_factory
) -> None:
    """På Robins dator ligger out/ och work/ på SSD:n. En fil någon annanstans är ändå ingen källa."""
    disk = tmp_path_factory.mktemp("ssd")
    for link in (settings.out_dir, settings.work_dir):
        (disk / link.name).mkdir()
        link.symlink_to(disk / link.name)
        (link / "a.mp4").write_bytes(b"x")
        found = recipe.source_path({"source": {"file": f"{link.name}/a.mp4"}}, settings)
        assert found == (disk / link.name / "a.mp4").resolve()
    (disk / "b.mp4").write_bytes(b"x")
    assert recipe.source_path({"source": {"file": "out/../b.mp4"}}, settings) is None
    assert recipe.source_path({"source": {"file": str(disk / "b.mp4")}}, settings) is None


def test_the_editor_logs_why_the_effects_are_missing(settings, monkeypatch, caplog) -> None:
    def broken(*args, **kw):
        raise OSError("disken är full")

    monkeypatch.setattr(effekter, "add", broken)
    raw = _raw(settings)
    with caplog.at_level(logging.WARNING):
        opened = recipe.default_recipe(_clip(raw), _profile(), settings)
    assert not [t for t in opened["tracks"] if t.get("group") == effekter.GROUP]
    assert "disken är full" in caplog.text


@pytest.mark.parametrize("error", [IndexError("ett fel"), KeyError("words"), OSError("full")])
def test_any_error_in_the_effects_still_opens_the_clip(
    settings, monkeypatch, caplog, error
) -> None:
    """Samma fel som effektfinish fångar: klippet från körningen ska alltid gå att öppna. Utan rendering."""

    def broken(*args, **kw):
        raise error

    monkeypatch.setattr(effekter, "add", broken)
    r = {"clip_id": 9, "tracks": [{"id": "captions", "type": "captions", "enabled": True}]}
    with caplog.at_level(logging.WARNING):
        assert recipe._extras(r, _profile(), settings) == r
    assert "Clip 9 opens without effects" in caplog.text and str(error) in caplog.text


def test_default_recipe_without_effects_or_words_has_none(settings) -> None:
    raw = _raw(settings)
    r = recipe.default_recipe(_clip(raw), _profile(effects="off"), settings)
    assert r["tracks"][-1].get("group") is None and "keyframes" not in r["layout"]
    subtitles.words_path(
        raw
    ).unlink()  # undertexten kan vara inbränd: körningen lägger inget, inte editorn heller
    r = recipe.default_recipe(_clip(raw), _profile(), settings)
    assert "effects_level" not in r and "keyframes" not in r["layout"]


@pytest.mark.parametrize("effects", ["auto", "moments"])
def test_a_campaign_without_music_gets_everything_but_the_sounds(
    settings, rendered, effects
) -> None:
    """K10 i automatiken."""
    raw, profile = _raw(settings), _profile(music="forbidden", effects=effects)
    _finish(raw, profile, settings)
    assert rendered[0]["layout"]["keyframes"] and not recipe_render._sound(rendered[0])
    _same(rendered[0], recipe.default_recipe(_clip(raw), profile, settings))


@pytest.mark.parametrize(
    ("changes", "words", "kw"),
    [
        ({"effects": "off"}, WORDS, {}),
        ({}, WORDS, {"speed": 1.1}),
        ({}, WORDS, {"audio": {"mode": "mute"}}),
        ({}, WORDS, {"look": ",hflip"}),
        ({"effects": "moments"}, WORDS[:3], {}),  # inget ögonblick
        ({}, WORDS, {"subtitles": None}),  # ingen ordfil
    ],
)
def test_without_effects_finish_clip_gets_the_same_call(
    settings, rendered, changes, words, kw
) -> None:
    """K11."""
    from campaign import effektfinish

    raw = _raw(settings, words=words)
    calls: list = []
    profile, out = _profile(**changes), settings.root / "ut.mp4"
    kw = {"title": "T", "subtitles": Path("x.ass"), "plan": None, "frame": "center", **kw}
    answer = effektfinish.finish(
        lambda *a, **k: calls.append((a, k)) or {"source": "s"},
        raw,
        out,
        profile,
        settings,
        _clip(raw),
        **kw,
    )
    assert calls == [((raw, out, profile, settings.root, settings.encoder), kw)]
    assert answer == {"source": "s"} and not rendered


@pytest.mark.parametrize(
    ("choices", "extra", "own"),
    [
        ({}, {}, False),
        ({"framing": "fill"}, {}, False),  # bildläget och trimningen finns redan i råklippet
        ({"mirror": True}, {}, True),
        ({"filter": "warm"}, {}, True),
        ({"brightness": 0.1}, {}, True),
        ({"saturation": -0.1}, {}, True),
        ({"speed": 1.1}, {}, True),
        ({"audio": "mute"}, {}, True),
        ({}, {"audio": {"mode": "music"}}, True),
        ({}, {"overlay": Path("egen.png")}, True),
        ({}, {"font_file": "egen.ttf"}, True),
        ({}, {"sticker": {"path": "s.png"}}, True),
        ({}, {"new_choice": None}, True),  # ett val som receptet inte känner till
    ],
)
def test_only_a_real_choice_of_an_own_video_stops_the_effects(
    settings, monkeypatch, rendered, choices, extra, own
) -> None:
    """Val-filen ger alltid alla val till finish_clip, också förvalen (drafts.EditLook). Utan rendering."""
    from campaign import drafts, effektfinish

    monkeypatch.setattr(effektfinish, "_recipe", lambda *a: {"effects_level": "full"})
    profile, look, plain = _profile(), drafts.EditLook({"profile": "x", **choices}), []
    kw = {**look.args(settings, profile, 10.0), **look.sound(settings), **extra}
    assert {"look", "speed", "overlay", "font_file", "sticker", "audio"} <= set(kw)
    raw = settings.root / "x.mp4"
    effektfinish.finish(lambda *a, **k: plain.append(k) or {}, raw, raw, profile, settings, _clip(raw),
                        title="", subtitles=Path("x.ass"), plan=None, frame="center", **kw)  # fmt: skip
    assert (len(plain), len(rendered)) == ((1, 0) if own else (0, 1))
    if own:  # valet följer med
        assert {k: plain[0][k] for k in kw} == kw


@pytest.mark.parametrize("effects", ["off", "moments", "auto"])
def test_the_run_and_the_old_editor_use_the_campaign_choice(
    setup,  # noqa: F811
    settings,
    monkeypatch,
    effects,
) -> None:
    """finish_vod och edit_clip, renderade på riktigt: med off samma anrop som förut, annars klippets recept, med
    samma effekter som när det öppnas i editorn efteråt."""
    _, log, clip_id = setup
    set_profile(settings, effects=effects)
    profile = load_profile(P, settings.profiles_dir)
    calls: list = []
    seen: list = []
    real = {m: m.finish_clip for m in (workflow, editor)}
    for module in real:
        monkeypatch.setattr(
            module,
            "finish_clip",
            lambda *a, m=module, **k: calls.append((a, k)) or real[m](*a, **k),
        )
    render = recipe_render.render
    monkeypatch.setattr(recipe_render, "render", lambda r, *a: seen.append(r) or render(r, *a))
    raw = settings.out_dir / "123" / RAW

    def check() -> None:
        clip = log.get(clip_id)
        assert clip["status"] == "renderad" and not clip["problems"], clip["problems"]
        assert "without effects" not in " ".join(clip["warnings"])
        if effects != "off":
            _same(seen[-1], recipe.default_recipe(clip, profile, settings))

    log.update(clip_id, status="underkand")
    workflow.finish_vod("123", profile, settings, log, review=False)
    check()
    words = [{**w, "word": "insane" if w["word"] == "wow" else w["word"]} for w in WORDS]
    editor.edit_clip(log.get(clip_id), profile, settings, log, in_s=0.4, out_s=9.0,
                     words=words, headline="Look at this")  # fmt: skip
    check()
    assert (len(calls), len(seen)) == ((2, 0) if effects == "off" else (0, 2))
    if effects == "off":
        for args, kw in calls:
            assert args[2:] == (profile, settings.root, settings.encoder)
            assert set(kw) == {"title", "subtitles", "plan", "frame", "background"}
        assert calls[0][0][0] == raw and calls[1][0][0] == editor._tmp(raw, "trim")
    else:
        assert "insane" in [w["text"] for t in seen[1]["tracks"] for w in t.get("words", [])]
        assert "Look at this" in [t.get("text") for t in seen[1]["tracks"]]
    assert not [p for p in raw.parent.rglob(".*")]


@pytest.mark.parametrize(
    ("where", "error"),
    [
        ((recipe_render, "_effects"), RuntimeError("ffmpeg föll")),
        ((effekter, "add"), IndexError("ett fel")),
    ],
)
def test_a_failure_makes_the_clip_without_effects_and_warns(
    setup,  # noqa: F811
    settings,
    monkeypatch,
    where,
    error,
) -> None:
    _, log, clip_id = setup
    set_profile(settings, effects="auto")
    profile = load_profile(P, settings.profiles_dir)

    def broken(*args, **kw):
        raise error

    monkeypatch.setattr(*where, broken)
    log.update(clip_id, status="underkand")
    workflow.finish_vod("123", profile, settings, log, review=False)
    assert "without effects" in " ".join(log.get(clip_id)["warnings"])
    editor.edit_clip(log.get(clip_id), profile, settings, log, in_s=0.4, out_s=9.0)
    clip = log.get(clip_id)
    assert "without effects" in " ".join(clip["warnings"]) and clip["status"] == "renderad"
    raw = settings.out_dir / "123" / RAW
    assert probe(Path(clip["file"]))["duration"] > 5 and not [p for p in raw.parent.rglob(".*")]
