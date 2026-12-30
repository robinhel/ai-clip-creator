"""Fas 5: receptet version 2. Nyckelbilder, nya spår, övergångar, regelpanelen och profilfälten."""
# ruff: noqa: F811  (fixturerna importeras från andra testfiler)

from __future__ import annotations

import copy
import json
import subprocess

import pytest

from campaign import edit_templates, music_library, recipe
from campaign.profile import load_profile

from .conftest import set_profile
from .test_recipe import CLIP, _recipe, profile  # noqa: F401  (fixturen)


def tone(path, seconds: float = 2.0):
    """En testton (sinus), aldrig en riktig låt."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            str(seconds),
            str(path),
        ],
        check=True,
    )
    return path


def add_song(settings, tmp_path, mood="hype", license="CC0, testton"):
    file = tone(tmp_path / "ton.wav")
    with file.open("rb") as f:
        return music_library.add(
            settings.root, "skiimasktimmy", f, "ton.wav", "Test tone", mood, 120, license, None
        )


def _music(src: str) -> dict:
    return {
        "id": "m1",
        "type": "music",
        "src": src,
        "start": 0.0,
        "end": None,
        "offset": 0.0,
        "volume": 0.25,
        "duck": True,
        "fade_in": 0.5,
        "fade_out": 1.0,
    }


def _text(**over) -> dict:
    return {
        "id": "t1",
        "type": "text",
        "text": "hello",
        "start": 0,
        "end": 3.0,
        "transform": {"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0},
        **over,
    }


def _red(result: dict) -> set[str]:
    return {r["id"] for r in result["rules"] if r["level"] == "red"}


# ---------- ease och value_at ----------


@pytest.mark.parametrize(
    ("kind", "u", "want"),
    [
        ("linear", 0.5, 0.5),
        ("in", 0.5, 0.25),
        ("out", 0.5, 0.75),
        ("in-out", 0.25, 0.15625),
        ("in-out", 0.5, 0.5),
        ("in", 0.0, 0.0),
        ("out", 1.0, 1.0),
        ("linear", 2.0, 1.0),
        ("linear", -1.0, 0.0),
    ],
)
def test_ease_follows_the_formulas(kind, u, want) -> None:
    assert recipe.ease(kind, u) == pytest.approx(want)


def test_value_at_interpolates_with_the_first_keyframes_curve() -> None:
    base = {"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0}
    keys = [{"t": 3.0, "x": 0.8, "ease": "in"}, {"t": 1.0, "x": 0.2, "ease": "out"}]  # osorterade
    assert recipe.value_at(keys, base, 0.0)["x"] == pytest.approx(0.2)  # före första: den första
    assert recipe.value_at(keys, base, 5.0)["x"] == pytest.approx(0.8)  # efter sista: den sista
    assert recipe.value_at(keys, base, 2.0)["x"] == pytest.approx(0.2 + 0.6 * 0.75)  # out från t 1
    assert recipe.value_at(keys, base, 2.0)["y"] == pytest.approx(0.3)  # saknas: från transform
    assert recipe.value_at([], base, 1.0) == base


def test_value_at_same_time_the_last_wins() -> None:
    keys = [{"t": 1.0, "x": 0.1}, {"t": 1.0, "x": 0.9}]
    assert recipe.value_at(keys, {"x": 0.5}, 1.0)["x"] == pytest.approx(0.9)


# ---------- validate och spåren ----------


def test_a_version_2_recipe_with_all_new_fields_is_valid() -> None:
    r = _recipe()
    r["layout"].update(
        mode="face", keyframes=[{"t": 1, "zoom": 2, "x": 0.5, "y": 0.5, "ease": "in-out"}]
    )
    r["cuts"] = [{"start": 2.0, "end": 3.0, "why": "hand", "transition": "fade"}]
    r["tracks"][0]["keyframes"] = [{"t": 0, "x": 0.5, "y": 0.6, "scale": 1.1, "opacity": 0.8}]
    r["tracks"] += [
        _text(
            transform={"x": 0.5, "y": 0.3, "scale": 1, "rotate": 0, "opacity": 0.5},
            keyframes=[
                {
                    "t": 2.0,
                    "x": 0.4,
                    "y": 0.3,
                    "scale": 1.2,
                    "rotate": 0,
                    "opacity": 1,
                    "ease": "linear",
                }
            ],
            animation={"in": "pop", "out": "slide-down", "duration": 0.3},
        ),
        _music("skiimasktimmy/ton.wav"),
        {"id": "s1", "type": "sfx", "src": "skiimasktimmy/pip.wav", "start": 4.2, "volume": 0.8},
        {
            "id": "b1",
            "type": "media",
            "kind": "image",
            "src": "editor_media/1/bild.png",
            "start": 2.0,
            "end": 5.0,
            "transform": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotate": 0, "opacity": 1},
            "keyframes": [{"t": 3.0, "scale": 1.5}],
        },
    ]
    assert recipe.validate(r)["tracks"][-1]["kind"] == "image"


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["layout"].update(mode="spin"),
        lambda r: r["layout"].update(keyframes=[{"t": 1, "zoom": 5}]),
        lambda r: r["cuts"].append({"start": 1, "end": 2, "why": "hand", "transition": "wipe"}),
        lambda r: r["tracks"].append(_text(transform={"x": 0.5, "y": 0.5, "opacity": 2})),
        lambda r: r["tracks"].append(_text(keyframes=[{"t": 1, "x": 0.5, "ease": "bounce"}])),
        lambda r: r["tracks"].append(_text(keyframes=[{"t": 1, "x": 0.5}] * 201)),
        lambda r: r["tracks"].append(
            _text(animation={"in": "spin", "out": "none", "duration": 0.3})
        ),
        lambda r: r["tracks"].append({**_music("t/x.wav"), "volume": -1}),
        lambda r: r["tracks"].append({**_music("../../etc")}),
        lambda r: r["tracks"].append({**_music("t/../../etc")}),
        lambda r: r["tracks"].append({**_music("abc123")}),  # det gamla bibliotekets id
        lambda r: r["tracks"].extend({**_music("t/a.wav"), "id": f"m{i}"} for i in range(4)),
        lambda r: r["tracks"].extend(
            {"id": f"s{i}", "type": "sfx", "src": "t/a.wav", "start": 1} for i in range(61)
        ),
        lambda r: r["tracks"].append(
            {
                "id": "b1",
                "type": "media",
                "kind": "gif",
                "src": "editor_media/1/a.png",
                "start": 0,
                "end": 1,
            }
        ),
        lambda r: r["tracks"].append(
            {
                "id": "b1",
                "type": "media",
                "kind": "image",
                "src": "../../hemlig.png",
                "start": 0,
                "end": 1,
            }
        ),
    ],
)
def test_bad_new_fields_give_a_value_error(change) -> None:
    r = _recipe()
    change(r)
    with pytest.raises(ValueError):
        recipe.validate(r)


def test_keyframes_are_sorted_and_the_last_of_the_same_time_wins() -> None:
    r = _recipe()
    r["tracks"].append(
        _text(keyframes=[{"t": 2, "x": 0.1}, {"t": 1, "x": 0.2}, {"t": 2, "x": 0.3}])
    )
    keys = recipe.validate(r)["tracks"][-1]["keyframes"]
    assert keys == [{"t": 1, "x": 0.2}, {"t": 2, "x": 0.3}]


def test_normalize_cuts_keeps_the_first_transition() -> None:
    cuts = [
        {"start": 1.0, "end": 2.0, "why": "hand", "transition": "flash"},
        {"start": 1.5, "end": 3.0, "why": "paus", "transition": "fade"},
        {"start": 5.0, "end": 6.0, "why": "ord"},
    ]
    assert recipe.normalize_cuts(cuts) == [
        {"start": 1.0, "end": 3.0, "why": "hand", "transition": "flash"},
        {"start": 5.0, "end": 6.0, "why": "ord"},
    ]


def test_new_tracks_do_not_change_pieces_or_words() -> None:
    r = _recipe()
    r["cuts"] = [{"start": 0.95, "end": 1.6, "why": "hand", "transition": "fade"}]
    before = (recipe.kept_pieces(r), recipe.output_words(r))
    r["tracks"] += [
        _music("t/a.wav"),
        {"id": "s1", "type": "sfx", "src": "t/a.wav", "start": 1.0, "volume": 0.8},
    ]
    assert (recipe.kept_pieces(r), recipe.output_words(r)) == before


def test_a_version_1_recipe_is_saved_unchanged_with_schema_2(settings) -> None:
    old = _recipe()
    file = recipe.path(1, settings)
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps(old))
    loaded = recipe.load(1, settings)
    recipe.save(recipe.validate(loaded), settings)
    saved = json.loads(file.read_text())
    assert saved.pop("schema") == 2
    assert saved == old


# ---------- regelpanelen ----------


def test_a2_a_song_without_license_is_red(settings, profile, tmp_path) -> None:  # noqa: F811
    song = add_song(settings, tmp_path)
    r = _recipe()
    r["tracks"].append(_music(song["id"]))
    assert "music_license" not in _red(recipe.check(r, CLIP, profile, settings))
    index = settings.root / "musik" / "index.json"
    data = json.loads(index.read_text())
    data[song["id"]]["license"] = ""
    index.write_text(json.dumps(data))
    result = recipe.check(r, CLIP, profile, settings)
    assert not result["ok"] and "music_license" in _red(result)
    assert "The song Test tone has no saved license." in [x["text"] for x in result["rules"]]
    r["tracks"][-1]["src"] = "finnsinte"
    assert "music_license" in _red(recipe.check(r, CLIP, profile, settings))
    data[song["id"]]["license"] = "CC0"  # licens men ingen fil: också rött
    index.write_text(json.dumps(data))
    (settings.root / "musik" / song["id"]).unlink()
    r["tracks"][-1]["src"] = song["id"]
    assert "music_license" in _red(recipe.check(r, CLIP, profile, settings))


def test_a3_forbidden_music_is_red(settings, profile, tmp_path) -> None:  # noqa: F811
    song = add_song(settings, tmp_path)
    profile.music = "forbidden"
    r = _recipe()
    assert "music" not in _red(recipe.check(r, CLIP, profile, settings))
    r["tracks"].append({"id": "s1", "type": "sfx", "src": song["id"], "start": 1.0, "volume": 0.8})
    result = recipe.check(r, CLIP, profile, settings)
    assert "music" in _red(result) and not result["ok"]
    assert "The campaign does not allow music." in [x["text"] for x in result["rules"]]


def test_a_missing_media_file_is_red(settings, profile) -> None:  # noqa: F811
    r = _recipe()
    r["tracks"].append(
        {
            "id": "b1",
            "type": "media",
            "kind": "image",
            "src": "editor_media/1/bild.png",
            "start": 0,
            "end": 1,
        }
    )
    result = recipe.check(r, CLIP, profile, settings)
    assert "The file bild.png is missing." in [
        x["text"] for x in result["rules"] if x["level"] == "red"
    ]
    file = settings.data_dir / "editor_media" / "1" / "bild.png"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"png")
    assert "media" not in _red(recipe.check(r, CLIP, profile, settings))


def test_safe_zone_checks_the_text_keyframes(settings, profile) -> None:  # noqa: F811
    r = _recipe()
    r["tracks"].append(_text(keyframes=[{"t": 1, "x": 0.5, "y": 0.5}]))
    assert "safe_zone" not in _red(recipe.check(r, CLIP, profile, settings))
    r["tracks"][-1]["keyframes"].append({"t": 2, "y": 0.95})
    assert "safe_zone" in _red(recipe.check(r, CLIP, profile, settings))


# ---------- mallar ----------


def test_a_template_keeps_the_new_tracks(settings) -> None:
    r = _recipe()
    r["layout"]["keyframes"] = [{"t": 1, "zoom": 2}]
    r["tracks"] += [
        _music("t/a.wav"),
        {
            "id": "b1",
            "type": "media",
            "kind": "video",
            "src": "editor_media/1/a.mp4",
            "start": 0,
            "end": 1,
        },
    ]
    template = {
        "part": {
            "captions": {"preset": "karaoke", **copy.deepcopy(recipe.PRESETS["karaoke"])},
            "layout": {"mode": "face"},
        }
    }
    out = edit_templates.apply(template, r, settings)
    assert out["tracks"][-2:] == r["tracks"][-2:]
    assert out["layout"]["mode"] == "face" and out["layout"]["keyframes"] == [{"t": 1, "zoom": 2}]


# ---------- profilen ----------


def test_profile_has_the_new_fields_with_defaults(settings) -> None:
    p = load_profile("skiimasktimmy", settings.profiles_dir)
    assert (p.frames, p.music, p.music_mood) == (0, "off", "hype")
    set_profile(settings, frames=4, music="auto", music_mood="calm")
    p = load_profile("skiimasktimmy", settings.profiles_dir)
    assert (p.frames, p.music, p.music_mood) == (4, "auto", "calm")


def test_profile_music_off_in_yaml_is_off(settings) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    path.write_text(path.read_text() + "\nmusic: off\n")  # YAML läser off som false
    assert load_profile("skiimasktimmy", settings.profiles_dir).music == "off"


@pytest.mark.parametrize(
    "change",
    [{"frames": 9}, {"frames": -1}, {"frames": "many"}, {"music": "loud"}, {"music_mood": 5}],
)
def test_profile_bad_values_give_a_clear_error(settings, change) -> None:
    set_profile(settings, **change)
    with pytest.raises(SystemExit, match=next(iter(change))):
        load_profile("skiimasktimmy", settings.profiles_dir)
