"""Receptet för editorn: cuts, bitar, ord på färdiga tidslinjen, regelpanelen och kontrollen av receptet."""

from __future__ import annotations

import copy

import pytest

from campaign import recipe
from campaign.profile import load_profile
from campaign.rubrik import headline_problems

WORDS = [
    {"text": "Bro,", "start": 0.5, "end": 0.9},
    {"text": "no", "start": 1.0, "end": 1.5},
    {"text": "way", "start": 2.0, "end": 2.6},
    {"text": "wow", "start": 6.0, "end": 6.5},
]


def _recipe() -> dict:
    return {
        "version": 1,
        "rendered_version": None,
        "clip_id": 1,
        "source": {
            "kind": "raw",
            "file": "out/123/clip_01.mp4",
            "in": 0.0,
            "out": 10.0,
            "min": 0.0,
            "max": 10.0,
            "offset": 100.0,
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
        },
        "format": {"width": 1080, "height": 1920, "fps": 30},
        "layout": {"mode": "center", "webcam": None, "game": None, "split": 0.4},
        "cuts": [],
        "cold_open": None,
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "enabled": True,
                **copy.deepcopy(recipe.PRESETS["box"]),
                "preset": "box",
                "position": {"x": 0.5, "y": 0.7},
                "words": copy.deepcopy(WORDS),
            },
            {
                "id": "rubrik",
                "type": "text",
                "role": "headline",
                "text": "He did not see it coming",
            },
            {
                "id": "kampanjtext",
                "type": "text",
                "role": "campaign_text",
                "text": "twitch.tv/skiimasktimmy",
            },
            {
                "id": "overlay",
                "type": "image",
                "role": "campaign_overlay",
                "src": "overlays/skiimasktimmy.png",
            },
        ],
    }


def _track(r: dict, track_id: str) -> dict:
    return next(t for t in r["tracks"] if t["id"] == track_id)


@pytest.fixture
def profile(settings):
    overlay = settings.root / "overlays" / "skiimasktimmy.png"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_bytes(b"png")  # regeln ser bara att filen finns
    p = load_profile("skiimasktimmy", settings.profiles_dir)
    p.min_seconds, p.max_seconds = 3, 60
    return p


CLIP = {"id": 1, "title": "No way", "headline": "", "vod_id": "123"}


def _red(check: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in check["rules"]:
        if r["level"] == "red":
            out.setdefault(r["id"], []).append(r)
    return out


# ---------- cuts och bitar ----------


def test_touching_cuts_become_one() -> None:
    """A3: två intervall som rör vid varandra blir ett."""
    cuts = recipe.normalize_cuts(
        [{"start": 2.0, "end": 3.0, "why": "ord"}, {"start": 1.0, "end": 2.0005, "why": "paus"}]
    )
    assert [(c["start"], c["end"]) for c in cuts] == [(1.0, 3.0)]


def test_cuts_are_sorted_clipped_and_short_ones_dropped() -> None:
    cuts = recipe.normalize_cuts(
        [
            {"start": 8.0, "end": 12.0, "why": "hand"},
            {"start": 4.0, "end": 4.01, "why": "ord"},
            {"start": -1.0, "end": 0.5, "why": "ord"},
            {"start": 5.0, "end": 6.0, "why": "ord"},
            {"start": 5.5, "end": 6.5, "why": "ord"},
        ],
        duration=10.0,
    )
    assert [(c["start"], c["end"]) for c in cuts] == [(0.0, 0.5), (5.0, 6.5), (8.0, 10.0)]


def test_cutting_a_word_removes_just_that_interval_and_moves_later_words() -> None:
    """A2: att stryka ett ord tar bort intervallet, klippet blir så mycket kortare och senare ord flyttas fram."""
    r = _recipe()
    before = recipe.length(r)
    r["cuts"] = [{"start": 1.0, "end": 1.5, "why": "ord"}]
    assert recipe.length(r) == pytest.approx(before - 0.5)
    assert recipe.kept_pieces(r) == [(0.0, 1.0), (1.5, 10.0)]
    words = recipe.output_words(r)
    assert [w["text"] for w in words] == ["Bro,", "way", "wow"]
    assert (words[1]["start"], words[1]["end"]) == pytest.approx((1.5, 2.1))
    assert set(words[0]) >= {"text", "start", "end", "style"}


def test_a_word_counts_as_cut_when_more_than_half_is_in_cuts() -> None:
    r = _recipe()
    r["cuts"] = [
        {"start": 0.0, "end": 0.8, "why": "hand"},
        {"start": 2.0, "end": 2.2, "why": "hand"},
    ]
    assert [w["text"] for w in recipe.output_words(r)] == ["no", "way", "wow"]


def test_pieces_are_whole_frames_and_the_cold_open_comes_first() -> None:
    r = _recipe()
    r["cuts"] = [{"start": 1.01, "end": 1.52, "why": "ord"}]
    r["cold_open"] = [3.0, 4.0]
    assert recipe.kept_pieces(r) == [
        (3.0, 4.0),
        (0.0, pytest.approx(1.0)),
        (pytest.approx(1.533333), 10.0),
    ]


# ---------- regelpanelen ----------


def test_a_clean_recipe_is_green(settings, profile) -> None:
    check = recipe.check(_recipe(), CLIP, profile, settings)
    assert check["ok"] is True, check
    assert {r["id"] for r in check["rules"]} >= {
        "length",
        "campaign_text",
        "overlay",
        "safe_zone",
        "words",
        "swear",
    }


def test_text_outside_the_safe_zone_is_red(settings, profile) -> None:
    """A8: text utanför säker zon ger rött."""
    r = _recipe()
    _track(r, "captions")["position"]["y"] = 0.9
    r["tracks"].append(
        {
            "id": "t1",
            "type": "text",
            "text": "hej",
            "start": 0,
            "end": 3.0,
            "transform": {"x": 0.95, "y": 0.3, "scale": 1, "rotate": 0},
        }
    )
    check = recipe.check(r, CLIP, profile, settings)
    assert check["ok"] is False
    assert sorted(x["target"] for x in _red(check)["safe_zone"]) == ["captions", "t1"]


@pytest.mark.parametrize("change", ["remove", "edit"])
def test_a_removed_or_changed_campaign_text_is_red(settings, profile, change) -> None:
    """A9: en borttagen obligatorisk kampanjtext ger rött."""
    r = _recipe()
    if change == "remove":
        r["tracks"] = [t for t in r["tracks"] if t["id"] != "kampanjtext"]
    else:
        _track(r, "kampanjtext")["text"] = "something else"
    check = recipe.check(r, CLIP, profile, settings)
    assert check["ok"] is False and "campaign_text" in _red(check)


def test_a_removed_overlay_is_red(settings, profile) -> None:
    r = _recipe()
    r["tracks"] = [t for t in r["tracks"] if t["id"] != "overlay"]
    assert "overlay" in _red(recipe.check(r, CLIP, profile, settings))


def test_a_bad_headline_gives_the_same_errors_as_today(settings, profile) -> None:
    """A10: samma texter som rubrik.headline_problems."""
    profile.hook_text = True
    r = _recipe()
    _track(r, "rubrik")["text"] = '"Totally" wait for it #wow'
    said = " ".join(w["text"] for w in recipe.output_words(r))
    expected = headline_problems('"Totally" wait for it #wow', said, ())
    assert expected
    reds = _red(recipe.check(r, CLIP, profile, settings))["headline"]
    assert [x["text"] for x in reds] == expected
    assert {x["target"] for x in reds} == {"rubrik"}


def test_the_headline_rule_follows_whether_the_headline_is_shown(settings, profile) -> None:
    """Av: ingen rubrikregel. På och tom text: kontrollen kollar titeln, som renderingen ritar."""
    r = _recipe()
    _track(r, "rubrik")["text"] = '"Totally" wait for it #wow'
    profile.hook_text = False
    assert recipe.headline_shown(profile) is False
    assert "headline" not in _red(recipe.check(r, CLIP, profile, settings))
    profile.hook_text = True
    assert "headline" in _red(recipe.check(r, CLIP, profile, settings))
    _track(r, "rubrik")["text"] = " "
    assert recipe.headline(r, CLIP) == "No way"
    said = " ".join(w["text"] for w in recipe.output_words(r))
    reds = _red(recipe.check(r, CLIP, profile, settings))["headline"]
    assert [x["text"] for x in reds] == headline_problems("No way", said, ())


def test_a_swear_word_in_a_free_text_is_red(settings, profile) -> None:
    r = _recipe()
    r["tracks"].append(
        {"id": "t1", "type": "text", "text": "what the fuck", "transform": {"x": 0.5, "y": 0.4}}
    )
    assert _red(recipe.check(r, CLIP, profile, settings))["swear"][0]["target"] == "t1"


def test_length_outside_the_campaign_is_red(settings, profile) -> None:
    r = _recipe()
    r["cuts"] = [{"start": 1.0, "end": 9.0, "why": "hand"}]
    assert "length" in _red(recipe.check(r, CLIP, profile, settings))


def test_empty_or_long_words_are_red(settings, profile) -> None:
    r = _recipe()
    _track(r, "captions")["words"][1]["text"] = " "
    assert _red(recipe.check(r, CLIP, profile, settings))["words"][0]["target"] == "captions"


# ---------- kontrollen av receptet ----------


@pytest.mark.parametrize(
    "path, value",
    [
        (("layout", "mode"), "spin"),
        (("source", "in"), 11.0),
        (("source", "out"), float("nan")),
        (("cold_open",), [5.0, 4.0]),
    ],
)
def test_bad_recipes_are_refused(path, value) -> None:
    r = _recipe()
    target = r
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError):
        recipe.validate(r)


@pytest.mark.parametrize(
    "change",
    [
        lambda r: _track(r, "captions")["style"].update(active="red"),
        lambda r: _track(r, "captions")["style"].update(font="Comic Sans"),
        lambda r: _track(r, "captions").update(words_per_page=0),
        lambda r: r["cuts"].append({"start": 1.0, "end": 2.0, "why": "magic"}),
        lambda r: _track(r, "captions")["words"][0].update(style={"scale": 3}),
        lambda r: r["tracks"].append({"id": "img", "type": "image", "src": "/etc/passwd"}),
        lambda r: r["tracks"].append({"id": "captions", "type": "text", "text": "dubbel"}),
        lambda r: _track(r, "rubrik").update(text="rad\nbrytning"),
        lambda r: _track(r, "captions")["style"].update(font={"name": "Montserrat"}),
        lambda r: r["tracks"].append(
            {"id": "t1", "type": "text", "text": "x", "style": {"font": ["a"]}}
        ),
    ],
)
def test_bad_tracks_are_refused(change) -> None:
    r = _recipe()
    change(r)
    with pytest.raises(ValueError):
        recipe.validate(r)


def test_a_good_recipe_passes(settings) -> None:
    assert recipe.validate(_recipe()) == _recipe()


def test_save_and_load(settings) -> None:
    assert recipe.load(1, settings) is None
    recipe.save(_recipe(), settings)
    assert recipe.load(1, settings) == {
        **_recipe(),
        "schema": 2,
    }  # fas 5: schema sätts vid sparning
    assert (settings.data_dir / "recept" / "1.json").is_file()


# ---------- effekternas märken och gränser ----------


def test_many_effects_fit() -> None:
    r = _recipe()
    r["layout"]["keyframes"] = [{"t": i / 20, "zoom": 1.1, "fx": True} for i in range(200)]
    sound = {"type": "sfx", "src": "_effekter/tick.wav", "start": 1.0}
    r["tracks"] += [{"id": f"s{i}", **sound} for i in range(60)]
    r["tracks"] += [{"id": f"t{i}", "type": "text", "text": "x"} for i in range(56)]
    assert recipe.validate(r)["layout"]["keyframes"] == r["layout"]["keyframes"]
    for more in ({"id": "s60", **sound}, {"id": "t60", "type": "text", "text": "x"}):
        with pytest.raises(ValueError):
            recipe.validate({**r, "tracks": [*r["tracks"], more]})
    r["layout"]["keyframes"].append({"t": 11.0, "zoom": 1.0})
    with pytest.raises(ValueError):
        recipe.validate(r)


def test_the_mark_is_no_value_and_only_for_the_layout() -> None:
    keys = [{"t": 0, "zoom": 1.0, "fx": True}, {"t": 2, "zoom": 1.2, "fx": True}]
    assert recipe.value_at(keys, {"zoom": 1}, 1) == {"zoom": pytest.approx(1.1)}
    r = _recipe()
    r["layout"]["keyframes"] = [{"t": 0, "zoom": 1.0, "fx": 1}]
    with pytest.raises(ValueError):
        recipe.validate(r)
    r = _recipe()
    _track(r, "captions")["keyframes"] = [{"t": 0, "x": 0.5, "fx": True}]
    with pytest.raises(ValueError):
        recipe.validate(r)


def test_a_cut_keeps_the_mark_of_its_flash() -> None:
    cut = {"start": 1.0, "end": 2.0, "why": "hand", "transition": "flash", "fx": True}
    assert recipe.normalize_cuts([cut], 10) == [cut]
    assert "fx" not in recipe.normalize_cuts([{**cut, "fx": False}], 10)[0]
