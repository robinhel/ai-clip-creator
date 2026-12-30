"""Effekterna i delad skärm (läget split): klippet ligger i övre halvan, rubriken i en ruta på skarven."""

from __future__ import annotations

import copy
import subprocess
from pathlib import Path

import numpy as np
import pytest

from campaign import (
    edit_templates,
    effektansikte,
    effekter,
    effektfinish,
    effekttakt,
    recipe,
    recipe_render,
)
from campaign.config import Settings
from campaign.profile import load_profile

from clipsmith.config.models import ReframeConfig

from . import test_delad_skarm
from .conftest import needs_ffmpeg, needs_subtitles, set_profile
from .test_delad_skarm import (  # fixturer; clean_profile är Timmys utan text i bilden
    _fast,  # noqa: F401
    _run,
    campaign,  # noqa: F401
    library,  # noqa: F401
)
from .test_delad_skarm import profile as clean_profile  # noqa: F401
from .test_effektansikte import _bare, _big_word, _covered, _layout, _union, face  # noqa: F401
from .test_effekter import _money
from .test_effekttakt import _fx_text, _real

P = "skiimasktimmy"
HEADLINE = "Would you bet fifty thousand dollars on this?"
CLIPS = ("insats", "tva-dagar-2")
HALF = (0.0, 0.0, 1.0, 0.5)
SEAM_BOX = (0.0, 0.4458, 1.0, 0.5542)  # den högsta rubrikrutan: tre rader
WHOLE = [0.1833, 0.0, 0.6323, 1.0]  # rutan i mitten av en källa i 16:9


def _split(r: dict, headline: str | None = "Would you panic?") -> dict:
    """Receptet i split, med lägets undertext och rubriken i rutan på skarven."""
    r = copy.deepcopy(r)
    r["layout"] |= {"mode": "split", "background": "a.mp4"}
    words = r["tracks"][0]["words"]
    r["tracks"] = [recipe.caption_track("split", words)]
    if headline is not None:
        r["tracks"].append({"id": "rubrik", "type": "text", "role": "headline", "text": headline})
    return r


# ---------- E3: orden ----------


@pytest.mark.parametrize("name", CLIPS)
def test_the_words_stay_off_the_box_the_subtitles_and_the_face(tmp_path, face, name) -> None:  # noqa: F811
    settings = Settings(root=tmp_path)
    face((0.4, 0.1, 0.6, 0.35))
    r, _ = effekter.add(_split(_real(name)), settings)
    texts = [effekttakt._box(t) for t in _fx_text(r)]
    assert texts and not _covered(r, settings)
    captions = effekttakt._caption_box(r["tracks"][0])
    for box in texts:
        assert box[3] <= 0.5, "orden hör till klippets bild, inte till bakgrunden"
        assert not effekttakt._meet(box, SEAM_BOX) and not effekttakt._meet(box, captions)
    recipe.validate(r)
    assert effekttakt.gaps(r)["longest"] <= 4.0


@pytest.mark.parametrize("name", CLIPS)
def test_a_face_over_the_whole_clip_gives_big_words_in_the_subtitles(tmp_path, face, name) -> None:  # noqa: F811
    """Ansiktet fyller klippets halva. Det finns ingen plats, så orden blir stora i undertexten."""
    settings = Settings(root=tmp_path)
    face((0.02, 0.02, 0.98, 0.42))
    r, found = effekter.add(_split(_real(name)), settings)
    assert not _fx_text(r)
    assert found and all(_big_word(r, m["t"]) for m in found)
    assert effekter.remove(r) == _split(_real(name))


def test_the_face_is_in_the_upper_half(tmp_path, face, monkeypatch) -> None:  # noqa: F811
    _bare(monkeypatch)
    settings = Settings(root=tmp_path)
    face((0.4, 0.2, 0.5, 0.6))
    vod = _layout("split", game=[0.3, 0.0, 0.4, 0.8])
    assert _union(vod, settings, 1.0, 1.0, []) == pytest.approx((0.25, 0.125, 0.5, 0.375))
    # zoomen gäller bara klippets bild: mitten är 0,25 av hela höjden
    keys = [{"t": 0.0, "zoom": 2.0}]
    assert _union(vod, settings, 1.0, 1.0, keys) == pytest.approx((0.0, 0.0, 0.5, 0.5))
    face((0.4, 0.1, 0.6, 0.3))  # ett färdigskuret klipp har redan klippet i övre halvan
    raw = _layout("split", kind="raw")
    assert _union(raw, settings, 1.0, 1.0, []) == pytest.approx((0.4, 0.1, 0.6, 0.3))
    assert _union(raw, settings, 1.0, 1.0, keys) == pytest.approx((0.3, -0.05, 0.7, 0.35))


@pytest.mark.parametrize(("kind", "part"), [("vod", (0.3, 0.0, 0.7, 0.8)), ("raw", HALF)])
def test_the_face_is_searched_in_the_picture_of_the_clip(tmp_path, monkeypatch, kind, part) -> None:
    r = _layout("split", kind=kind, game=[0.3, 0.0, 0.4, 0.8] if kind == "vod" else None)
    file = tmp_path / r["source"]["file"]
    file.parent.mkdir(parents=True)
    file.write_bytes(b"x")
    asked: list = []
    monkeypatch.setattr(effektansikte, "_read", lambda *a: asked.append(a[3]) or ())
    effektansikte.boxes(r, Settings(root=tmp_path), 1.0, 1.0, [])
    assert [pytest.approx(p) for p in asked[0]] == [part]


# ---------- E4: byte av läge ----------


def _template(r: dict, mode: str, settings: Settings) -> dict:
    layout = {
        "mode": mode,
        "webcam": None,
        "game": WHOLE if mode == "split" else None,
        "split": 0.4,
    }
    return edit_templates.apply({"part": {"layout": layout}}, r, settings)


@pytest.fixture
def switching(tmp_path, monkeypatch) -> Settings:
    monkeypatch.setattr("campaign.bakgrunder.next_file", lambda root: "a.mp4")
    return Settings(root=tmp_path)


@pytest.mark.parametrize("level", ["full", "moments"])
@pytest.mark.parametrize("mode", ["square", "stacked", "center"])
def test_remove_takes_everything_after_a_change_of_layout(switching, level, mode) -> None:
    r = _money(mode=mode)
    r["source"] |= {"kind": "vod", "width": 1920, "height": 1080}
    made, _ = effekter.add(r, switching, level=level)
    for key in made["layout"]["keyframes"]:
        if level == "moments":
            assert "fx" not in key  # etapp 1:s märke är x
    inside = _template(made, "split", switching)
    back = _template(inside, mode, switching)
    for now in (inside, back):
        # den fasta punkten i det nya läget står still, så att zoomen inte glider åt sidan eller in i rubriken
        anchor = effekter._spot(now["layout"]).anchor
        for k in now["layout"]["keyframes"]:
            assert k["y"] == pytest.approx(anchor + (0.5 - anchor) / k["zoom"], abs=2e-6)
        clean = effekter.remove(now)
        assert "keyframes" not in clean["layout"] and "effects_level" not in clean
        assert not [t for t in clean["tracks"] if t.get("group") == effekter.GROUP]
    assert [k["x"] for k in back["layout"]["keyframes"]] == [
        k["x"] for k in made["layout"]["keyframes"]
    ]


def test_robins_own_keyframes_stay_after_a_change_of_layout(switching) -> None:
    r = _money(mode="square")
    r["source"] |= {"kind": "vod", "width": 1920, "height": 1080}
    own = [{"t": 3.0, "zoom": 1.0, "x": 0.5, "y": 0.5, "ease": "linear"},
           {"t": 3.5, "zoom": 1.5, "x": 0.4, "y": 0.45, "ease": "linear"},
           {"t": 4.0, "zoom": 1.0, "x": 0.5, "y": 0.5, "ease": "linear"}]  # fmt: skip
    r["layout"]["keyframes"] = copy.deepcopy(own)
    made, _ = effekter.add(r, switching)
    assert len(made["layout"]["keyframes"]) > 3
    clean = effekter.remove(_template(_template(made, "split", switching), "square", switching))
    kept = clean["layout"]["keyframes"]
    assert [(k["t"], k["zoom"]) for k in kept] == [(k["t"], k["zoom"]) for k in own]
    assert [k[a] for k in kept for a in "xy"] == pytest.approx(
        [k[a] for k in own for a in "xy"], abs=2e-3
    )


# ---------- E2, E5 och E6: samma klipp i körningen, editorn och Exact frame ----------

SPOKEN = "we won fifty thousand dollars today but then I lost it all".split()
WORDS = [{"start": 0.3 + i * 0.45, "end": 0.7 + i * 0.45, "word": w} for i, w in enumerate(SPOKEN)]


def _gray(path: Path, n: int = 0) -> np.ndarray:
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1", "-f",
         "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True)  # fmt: skip
    return np.frombuffer(out.stdout, np.uint8).reshape(1920, 1080).astype(float)


def _frame(r: dict, clip: dict, profile, settings: Settings, t: float, png: Path) -> np.ndarray:
    recipe_render.frame(r, clip, profile, settings, t, png)
    return _gray(png)


@needs_ffmpeg
@needs_subtitles
def test_the_run_has_the_background_the_sounds_and_the_zoom_of_the_editor(
    settings,
    campaign,  # noqa: F811
    library,  # noqa: F811
    tmp_path,
    monkeypatch,
) -> None:
    set_profile(settings, effects="auto", music="off")
    profile = load_profile(P, settings.profiles_dir)
    lavfi = test_delad_skarm._lavfi  # ett rutnät i stället för en färg, så att zoomen syns
    grid = "color=white:s=1920x1080:r=30,drawgrid=w=90:h=90:t=20:color=black"
    monkeypatch.setattr(test_delad_skarm, "_lavfi", lambda path, _, *a: lavfi(path, grid, *a))
    # råklippet i _split_raw är skuret i mitten: ett falskt ansikte i rutnätet skulle flytta receptets ruta
    monkeypatch.setattr("clipsmith.rendering.face.typical", lambda *a: None)
    made: list[dict] = []
    real = recipe_render.render
    monkeypatch.setattr(recipe_render, "render", lambda r, *a: made.append(r) or real(r, *a))
    pick = {"title": "A big win", "headline": HEADLINE, "start_offset_s": 0.0, "end_offset_s": 6.0}
    log, results = _run(settings, profile, WORDS, [{"pick": pick}])
    clip = log.get(results[0]["id"])
    assert made and "without effects" not in " ".join(clip["warnings"])
    run, opened = made[0], recipe.default_recipe(clip, profile, settings)
    assert opened["source"]["kind"] == "vod"
    assert next(t["text"] for t in run["tracks"] if t.get("role") == "headline") == HEADLINE
    assert run["layout"] == opened["layout"]
    assert run["layout"]["mode"] == "split" and run["layout"]["background"] == "a.mp4"
    keys = run["layout"]["keyframes"]
    assert keys and any(t["type"] == "sfx" for t in run["tracks"])
    assert run["tracks"] == [t for t in opened["tracks"] if t["type"] != "music"]

    # Körningens fil (ur råklippet) och Dones fil (samma recept som editorn, ur VOD:en) är Exact frame.
    done, still = tmp_path / "done.mp4", copy.deepcopy(opened)
    real(opened, clip, profile, settings, done)
    del still["layout"]["keyframes"]
    peak = max(keys, key=lambda k: k["zoom"])
    n = round(effekttakt._out(opened, peak["t"]) * 30) + 1
    exact, plain = (
        _frame(r, clip, profile, settings, n / 30 + 0.001, tmp_path / f"{name}.png")
        for name, r in (("med", opened), ("utan", still))
    )
    zoomed = np.abs(exact - plain).mean()
    assert zoomed > 0.5
    for video in (Path(clip["file"]), done):
        assert np.abs(_gray(video, n) - exact).mean() < zoomed / 2, video


@needs_ffmpeg
@needs_subtitles
def test_the_subtitles_stand_still_when_the_picture_zooms(
    settings,
    clean_profile,  # noqa: F811
    library,  # noqa: F811
    tmp_path,
) -> None:
    r = test_delad_skarm._recipe(settings)  # ordet hello syns 1,2-1,8 s i det färdiga klippet
    vod = settings.work_dir / "123" / "123.mp4"
    test_delad_skarm._lavfi(vod, "color=0x606060:s=1920x1080:r=30", 440, 6)
    seen = []
    for zoom in (1, 2):
        r["layout"]["keyframes"] = [{"t": 0, "zoom": zoom, "fx": True}]
        png = tmp_path / f"{zoom}.png"
        seen.append(
            _frame(recipe.validate(r), {"id": 1, "title": ""}, clean_profile, settings, 1.5, png)
        )
    still, zoomed = (picture[680:840] for picture in seen)  # undertextens band, mitten på 758
    assert still.max() > 200, "ordet syns inte"
    assert np.abs(still - zoomed).mean() < 0.5


def test_a_campaign_without_subtitles_gets_no_effects_in_the_run_either(
    settings, monkeypatch
) -> None:
    """split har en ordfil också utan undertext. Editorn lägger då inga effekter, och körningen ska göra lika."""
    r = _split(_real("insats"))
    r["tracks"][0]["enabled"] = False
    monkeypatch.setattr(recipe, "default_recipe", lambda *a: copy.deepcopy(r))
    monkeypatch.setattr(recipe, "_reframe", lambda *a: ReframeConfig())
    set_profile(settings, effects="auto")
    profile = load_profile(P, settings.profiles_dir)
    made = effektfinish._recipe({}, None, settings.root / "x.mp4", profile, settings)
    assert "effects_level" not in made
