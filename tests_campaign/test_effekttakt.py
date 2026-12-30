"""Effekter genom hela klippet (campaign.effekttakt och effekter.add med level full)."""

from __future__ import annotations

import copy
import subprocess
from types import SimpleNamespace

import pytest

from campaign import effekter, effekttakt, effektljud, recipe
from campaign.config import Settings
from campaign.recipe_ass import out_time
from campaign.recipe_render import _sound

from .conftest import needs_ffmpeg
from .test_effekter import CLIPS, _clip, _money, _recipe, _say

HEADLINES = {
    "insats": (("MAKE $100K", 0.135), ("OR LOSE $70K?", 0.1856)),
    "tva-dagar-2": (("+$96K, THEN -$56K", 0.137), ("WOULD YOU PANIC?", 0.194)),
}
PROFILE = SimpleNamespace(
    min_seconds=10,
    max_seconds=60,
    text="",
    music="allowed",
    hook_text=False,
    overlay_file=None,
    overlay_path=lambda _: None,
)


@pytest.fixture(scope="module")
def settings(tmp_path_factory) -> Settings:
    return Settings(root=tmp_path_factory.mktemp("takt"))


def _real(name: str, mode: str | None = None) -> dict:
    """Provreceptet: klippets ord och cuts, med rubriken som två fria textlager."""
    r = _clip(name)
    r["layout"]["mode"] = mode or r["layout"]["mode"]
    r["tracks"] += [
        {
            "id": f"r{i}",
            "type": "text",
            "text": text,
            "start": 0.0,
            "end": None,
            "transform": {"x": 0.5, "y": y},
            "style": {"font": "Montserrat", "size": 0.055},
        }
        for i, (text, y) in enumerate(HEADLINES.get(name, ()))
    ]
    return r


def _one_word(name: str, size: float = 0.07) -> dict:
    """Undertexten visar ett ord i taget, stort och vitt, som i delad skärm."""
    r = _real(name)
    r["tracks"][0] |= {"animation": "word-by-word", "words_per_page": 1, "max_lines": 1}
    r["tracks"][0]["style"] |= {"size": size, "active": "#FFFFFF"}
    return r


def _long(seconds: int, **more) -> dict:
    said = "we were talking about houses. but then somebody asked me why? fifty thousand dollars today "
    r = _recipe(_say((said * 40).strip(), step=0.4)[: int(seconds / 0.4)], seconds, **more)
    r["source"]["max"] = 200.0
    return r


VARIANTS = {
    "insats": lambda: _real("insats"),
    "tva-dagar-2": lambda: _real("tva-dagar-2"),
    "maybach-bil": lambda: _real("maybach-bil"),
    "rika": lambda: _real("rika"),
    "stranden": lambda: _real("stranden"),
    "zoom": lambda: _real("insats", "zoom"),
    "stacked": lambda: _real("tva-dagar-2", "stacked"),
    "cold_open": lambda: {**_real("tva-dagar-2"), "cold_open": [18.7, 20.0]},
    "mute": lambda: {**_real("tva-dagar-2"), "mute": [[9.0, 15.0]]},
    "nästan tyst": lambda: _recipe(_say("well this is it", 6.0), 20.0),
    "utan ord": lambda: _recipe([], 20.0),
    "många klippningar": lambda: _long(60, cuts=[(i + 0.3, i + 0.6) for i in range(1, 58)]),
    "ett ord i taget": lambda: _one_word("tva-dagar-2"),
    "tre minuter": lambda: _long(180),
}


@pytest.fixture(params=VARIANTS)
def made(request, settings) -> tuple[dict, dict]:
    """Receptet före och efter."""
    before = VARIANTS[request.param]()
    return before, effekter.add(before, settings)[0]


def _fx_text(r: dict) -> list[dict]:
    return [t for t in r["tracks"] if t["type"] == "text" and t.get("group") == "effects"]


def _at(r: dict, t: float) -> float:
    return out_time(t, recipe.kept_pieces(r), bool(r.get("cold_open")))


# ---------- takten ----------


def test_something_happens_all_the_time(made):
    _, r = made
    found = effekttakt.gaps(r)
    assert found["longest"] <= 4.0, found
    assert found["mean"] <= 3.0, found
    assert found["times"][0] - effekter._begin(r) <= 1.0


def test_the_gaps_are_measured_to_the_end_and_without_mute(settings):
    r = _money()
    assert effekttakt.gaps(r) == {"times": [], "longest": 30.0, "mean": 30.0}
    r["layout"]["keyframes"] = [
        {"t": 5.0, "zoom": 1.0, "fx": True},
        {"t": 6.0, "zoom": 1.1, "fx": True},
        {"t": 8.0, "zoom": 1.0, "fx": True},
    ]
    assert effekttakt.gaps(r) == {"times": [5.0], "longest": 25.0, "mean": 15.0}
    r["mute"] = [[10.0, 20.0]]  # där syns en annan bild
    assert effekttakt.gaps(r)["longest"] == 10.0


def test_never_the_same_kind_twice_in_a_row(settings):
    for name, make in VARIANTS.items():
        kinds = [e["kind"] for e in effekttakt.choose(make(), settings)]
        assert all(a != b for a, b in zip(kinds, kinds[1:])), (name, kinds)
        assert len(set(kinds)) >= min(4, len(kinds)), (name, kinds)


def test_the_same_recipe_gives_the_same_answer(settings):
    for name in ("insats", "tva-dagar-2"):
        assert effekter.add(_real(name), settings) == effekter.add(_real(name), settings)


# ---------- in och ut ----------


def test_remove_gives_the_recipe_back(made):
    before, r = made
    assert r["effects_level"] == "full"
    assert effekter.remove(r) == before


def test_a_second_press_replaces(settings):
    once, found = effekter.add(_real("insats"), settings)
    assert effekter.add(once, settings) == (once, found)
    small, _ = effekter.add(once, settings, level="moments")
    assert small == effekter.add(_real("insats"), settings, level="moments")[0]
    assert small["effects_level"] == "moments"
    assert effekter.remove(small) == _real("insats")


def test_an_unknown_level_is_refused(settings):
    with pytest.raises(ValueError):
        effekter.add(_money(), settings, level="loud")


def test_the_moments_are_the_big_hits(settings):
    r, found = effekter.add(_real("insats"), settings)
    hits = [t["start"] for t in r["tracks"] if "/small-" in str(t.get("src"))]
    assert found and hits == [m["t"] for m in found]
    many = effekter.add(_long(60), settings)[1]
    assert len(many) == 3 and all(b["t"] - a["t"] >= 8 for a, b in zip(many, many[1:]))


def test_the_recipe_is_valid_without_new_red_rules(made, settings):
    before, r = made
    valid = recipe.validate(r)
    assert valid["layout"] == r["layout"] and valid["tracks"] == r["tracks"]

    def red(x: dict) -> list[str]:
        rules = recipe.check(x, {"title": "x"}, PROFILE, settings)["rules"]
        return [rule["text"] for rule in rules if rule["level"] == "red"]

    assert set(red(r)) <= set(red(before))


# ---------- vad som aldrig får hända ----------


def test_nothing_in_the_removed_parts(made):
    """cold_open visar samma ögonblick som i klippet. Zoomen och de stora orden får synas där också, men ljud och ord
    som poppar upp ligger bara i själva klippet."""
    _, r = made
    main = recipe.kept_pieces(r)[1:] if r["cold_open"] else recipe.kept_pieces(r)
    own = [t for t in r["tracks"] if t.get("group") == "effects"]
    words = [w for w in r["tracks"][0]["words"] if (w.get("style") or {}).get("fx")]
    for t in own:
        assert any(a - 0.05 <= t["start"] <= b + 0.05 for a, b in main)
        assert not recipe.muted(r, t["start"])
    for w in words:  # ett ord kan börja i klippningen och ändå synas
        assert any(a < w["end"] and w["start"] < b for a, b in main)
        assert not recipe.muted(r, w["start"])


def test_without_music_there_are_no_sounds(settings):
    r, found = effekter.add(_real("insats"), settings, sounds=False)
    assert found and not [t for t in r["tracks"] if t["type"] == "sfx"]
    assert effekttakt.gaps(r)["longest"] <= 4.0 and _fx_text(r)


def test_own_things_are_never_touched(settings):
    r = _real("insats")
    keys = [{"t": 1.0, "zoom": 1.2, "x": 0.5, "y": 0.5}, {"t": 9.0, "zoom": 1.0}]
    r["layout"]["keyframes"] = copy.deepcopy(keys)
    for w in r["tracks"][0]["words"][::5]:
        w["style"] = {"color": "#112233"}
    r["cuts"][0]["transition"] = "fade"
    before = copy.deepcopy(r)
    out, _ = effekter.add(r, settings)
    assert r == before and out["layout"]["keyframes"] == keys
    assert out["cuts"][0] == before["cuts"][0]
    assert out["tracks"][0]["words"][::5] == before["tracks"][0]["words"][::5]
    assert effekttakt.gaps(out)["longest"] <= 4.0
    assert effekter.remove(out) == before


def test_own_moves_stay_and_the_rest_is_filled(settings):
    """Robin har ändrat en zoom. Den ligger kvar, och våra rörelser läggs runt den, utan att överlappa."""
    r = _real("tva-dagar-2")
    own = [
        {"t": 10.0, "zoom": 1.0, "ease": "out"},
        {"t": 10.5, "zoom": 1.3, "x": 0.4, "y": 0.5},
        {"t": 12.0, "zoom": 1.0},
        {"t": 25.0, "zoom": 1},
        {"t": 25.5, "zoom": 1.2},
        {"t": 27.0, "zoom": 1.0},
    ]
    r["layout"]["keyframes"] = copy.deepcopy(own)
    out, _ = effekter.add(r, settings)
    keys = out["layout"]["keyframes"]
    assert [k for k in keys if not k.get("fx")] == own
    ours = [k["t"] for k in keys if k.get("fx")]
    assert len(ours) > 20 and not [t for t in ours if 9.96 < t < 12.04 or 24.96 < t < 27.04]
    assert effekttakt.gaps(out)["longest"] <= 4.0
    assert effekter.remove(out) == r
    small, _ = effekter.add(r, settings, level="moments")
    assert small["layout"]["keyframes"] == own  # moments som i etapp 1


@pytest.mark.parametrize("own", [140, 170, 185, 195, 200])
def test_never_more_keyframes_than_the_recipe_can_hold(settings, own):
    """Robin har många egna nyckelbilder de första 4 s. De stora smällarnas rörelser får plats först."""
    r = _real("tva-dagar-2")
    keys = [
        {"t": round(i * 0.02, 3), "zoom": 1.0 if i in (0, own - 1) else 1.2} for i in range(own)
    ]
    r["layout"]["keyframes"] = copy.deepcopy(keys)
    out, _ = effekter.add(r, settings)
    recipe.validate(out)
    assert len(out["layout"]["keyframes"]) <= recipe.KEYFRAMES_MAX
    assert [k for k in out["layout"]["keyframes"] if not k.get("fx")] == keys
    events = effekttakt.choose(r, settings)
    moved = [e["kind"] for e in events if "move" in e]
    assert "hit" in moved if own <= 185 else True
    assert effekter.remove(out) == r


def test_the_loudness_is_measured_once(settings, monkeypatch):
    measured = []
    monkeypatch.setattr(effekter, "_loudness", lambda *_: measured.append(1) or ([], 0.0))
    for level in effekter.LEVELS:
        measured.clear()
        effekter.add(_real("insats"), settings, level=level)
        assert measured == [1], level


def test_every_move_begins_and_ends_at_zoom_1(made):
    """Webben räknar och flyttar en rörelse från zoom 1 till zoom 1."""
    _, r = made
    keys = r["layout"].get("keyframes") or []
    assert not keys or keys[0]["zoom"] == keys[-1]["zoom"] == 1
    long = [k["t"] for k in keys if k["zoom"] == 1]
    assert all(
        b - a < 4.5 or _at(r, b) - _at(r, a) < 4.5
        for a, b in zip(long, long[1:])
        if any(a < k["t"] < b for k in keys)
    )


def test_two_effect_sounds_never_overlap(made):
    """Volymerna är mätta för ett ljud i taget (effektljud.VOLUMES)."""
    _, r = made
    sounds = sorted((t for t in _sound(r)), key=lambda t: t["start"])
    for a, b in zip(sounds, sounds[1:]):
        assert a["start"] + effektljud.LENGTHS[a["src"].split("/")[1]] <= b["start"] + 0.003


def test_the_flashes_are_4_s_apart(made):
    _, r = made
    ends = [_at(r, c["end"]) for c in r["cuts"] if c.get("transition") == "flash"]
    assert all(b - a >= 4 for a, b in zip(ends, ends[1:]))


def test_a_flash_keeps_away_from_robins_flash(settings):
    r = _recipe([], 20.0, cuts=[(5.0, 5.5), (7.0, 7.5), (15.0, 15.5)])
    r["cuts"][1]["transition"] = "flash"
    out, _ = effekter.add(r, settings)
    assert "transition" not in out["cuts"][0]


def test_a_transition_robin_has_chosen_stays(settings):
    """Väljer Robin None sparar webben transition none utan fx. Update effects lägger inte tillbaka blixten."""
    r = _recipe([], 20.0, cuts=[(5.0, 5.5), (15.0, 15.5)])
    once, _ = effekter.add(r, settings)
    flashed = [c for c in once["cuts"] if c.get("transition") == "flash"]
    assert flashed
    for c in flashed:
        del c["fx"]
        c["transition"] = "none"
    again, _ = effekter.add(once, settings)
    assert all(c in again["cuts"] and c in effekter.remove(again)["cuts"] for c in flashed)


def _own(track: dict, **more) -> dict:
    """Spåret som Robin har ändrat: webben tar bort group."""
    return {k: v for k, v in track.items() if k != "group"} | more


@pytest.mark.parametrize("name", ["insats", "tva-dagar-2"])
def test_a_text_robin_has_changed_gives_no_copy(settings, name):
    r, _ = effekter.add(_real(name), settings)
    pops = _fx_text(r)
    for i in range(len(pops)):
        own = _own(pops[i], text="MINE")
        changed = {**r, "tracks": [own if t["id"] == pops[i]["id"] else t for t in r["tracks"]]}
        again, _ = effekter.add(changed, settings)
        assert own in again["tracks"] and own in effekter.remove(again)["tracks"]
        a, b = _at(r, own["start"]), _at(r, own["end"])
        for t in _fx_text(again):
            assert _at(r, t["end"]) <= a + 1e-3 or _at(r, t["start"]) >= b - 1e-3, t["text"]
        assert _fx_text(again)  # de andra orden poppar fortfarande upp
        assert effekttakt.gaps(again)["longest"] <= 4.0


def test_a_headline_does_not_stop_the_words(settings):
    r = _real("insats")
    r["tracks"][-1] |= {"start": 0.0, "end": recipe.length(r) + 5.0}
    assert _fx_text(effekter.add(r, settings)[0])


@pytest.mark.parametrize("level", effekter.LEVELS)
def test_a_sound_robin_has_changed_gives_no_copy(settings, level):
    r, _ = effekter.add(_real("insats"), settings, level=level)
    ours = [t for t in r["tracks"] if t["type"] == "sfx"]
    for sound in ours:
        own = _own(sound, start=round(sound["start"] + 0.2, 3), volume=0.9)
        changed = {**r, "tracks": [own if t["id"] == sound["id"] else t for t in r["tracks"]]}
        again, _ = effekter.add(changed, settings, level=level)
        assert own in again["tracks"]
        at = _at(r, own["start"])
        new = [t for t in again["tracks"] if t["type"] == "sfx" and t.get("group") == "effects"]
        assert new and all(abs(_at(r, t["start"]) - at) > 0.5 for t in new), sound["src"]


def test_own_layers_count_as_something_that_happens():
    r = _money()
    text = {"type": "text", "text": "MINE", "start": 5.0, "end": 6.0}
    r["tracks"] += [
        {"id": "a", **text},
        {"id": "b", **text, "start": 0.0, "end": None},  # en rubrik
        {"id": "c", "type": "sfx", "src": "_effekter/tick.wav", "start": 9.0, "volume": 0.2},
        {"id": "d", "type": "sfx", "src": "timmy/skratt.mp3", "start": 15.0, "volume": 0.2},
    ]
    assert effekttakt.gaps(r)["times"] == [5.0, 9.0]


def _boxes(r: dict) -> list[tuple[float, float, tuple[float, float, float, float]]]:
    """Alla textlager: från, till och rutan."""
    total = recipe.length(r)
    return [
        (_at(r, t["start"]), total if t["end"] is None else _at(r, t["end"]), effekttakt._box(t))
        for t in r["tracks"]
        if t["type"] == "text"
    ]


def test_the_texts_never_collide(made):
    _, r = made
    boxes, caption = _boxes(r), effekttakt._caption_box(r["tracks"][0])
    for i, (a, b, box) in enumerate(boxes):
        for c, d, other in boxes[i + 1 :]:
            if a < d and c < b:
                assert not effekttakt._meet(box, other) or not _fx_text(r), (box, other)
    for t in _fx_text(r):
        x0, y0, x1, y1 = effekttakt._box(t)
        assert not effekttakt._meet((x0, y0, x1, y1), caption)
        assert x0 >= recipe.SAFE["x"][0] and x1 <= recipe.SAFE["x"][1]
        assert y0 >= recipe.SAFE["y"][0] and y1 <= recipe.SAFE["y"][1]
        assert t["end"] > t["start"]


def test_the_words_pop_up_far_out_and_just_above_the_subtitles(settings):
    """Ansiktet är mitt i bilden och störst i den stora zoomen: då når hakan nästan ner till undertexten."""
    for name in ("insats", "tva-dagar-2", "maybach-bil", "rika", "stranden"):
        r, _ = effekter.add(_real(name), settings)
        top = effekttakt._caption_box(r["tracks"][0])[1]
        for t in _fx_text(r):
            x0, _, x1, y1 = effekttakt._box(t)
            left, right = recipe.SAFE["x"]
            assert min(x0 - left, right - x1) <= 0.005, (name, t["text"])
            assert x1 - x0 <= 0.44, (name, t["text"], x0, x1)
            assert top - y1 <= 0.015, (name, t["text"], top - y1)


def _spoken_between(r: dict, a: float, b: float) -> float:
    """Sekunderna mellan a och b (färdig tid) när någon talar. En lucka på högst 1 s räknas som tal."""
    words = [w for w in effekter._spoken(r) if a <= w["at"] <= b]
    return sum(min(1.0, w["at"] - v["at"]) for v, w in zip(words, words[1:]))


def test_a_word_stands_out_every_6_s_when_someone_speaks(settings):
    for name in ("insats", "tva-dagar-2", "maybach-bil", "rika", "stranden", "ett ord i taget"):
        r = VARIANTS[name]()
        events = effekttakt.choose(r, settings)
        shown = [e["at"] for e in events if e.get("pop") or e.get("styles")]
        times = [effekter._begin(r), *shown, recipe.length(r)]
        found = [(a, b) for a, b in zip(times, times[1:]) if _spoken_between(r, a, b) > 6.5]
        assert not found, (name, found)


def _frames(r: dict) -> list[dict]:
    """Bildens zoom, x och y i varje bildruta av det färdiga klippet."""
    pieces = recipe.kept_pieces(r)[1:] if r["cold_open"] else recipe.kept_pieces(r)
    keys, base = r["layout"].get("keyframes") or [], {"zoom": 1.0, "x": 0.5, "y": 0.5}
    times = [a + i / 30 for a, b in pieces for i in range(round((b - a) * 30))]
    return [recipe.value_at(keys, base, t) for t in times]


def test_the_picture_never_grows_into_the_headline(made):
    _, r = made
    anchor = {"square": 420 / 1920, "zoom": 416 / 1920, "stacked": 0.4}.get(
        r["layout"]["mode"], 0.5
    )
    for v in _frames(r):
        shown = 0.5 + (anchor - v["y"]) * v["zoom"]
        assert shown == pytest.approx(anchor, abs=0.0025)  # under 5 px av 1920, rubriken har 24
        assert abs(v["x"] - 0.5) <= (1 - 1 / v["zoom"]) / 2 + 1e-4  # aldrig utanför bilden


def test_the_picture_does_not_jump_at_a_cut(made):
    _, r = made
    pieces = recipe.kept_pieces(r)[1:] if r["cold_open"] else recipe.kept_pieces(r)
    keys = r["layout"].get("keyframes") or []
    base = {"zoom": 1.0, "x": 0.5, "y": 0.5}
    for (_, end), (start, _) in zip(pieces, pieces[1:]):
        a, b = recipe.value_at(keys, base, end), recipe.value_at(keys, base, start)
        assert a["zoom"] == pytest.approx(b["zoom"], abs=0.01)
        assert a["x"] == pytest.approx(b["x"], abs=0.01)


def test_the_whip_and_the_shake_are_clear_but_calm(settings):
    """De ska synas, men skakningen är kort. Att bilden räcker till: test_the_picture_never_grows_into_the_headline."""
    r, _ = effekter.add(_real("tva-dagar-2"), settings)
    assert 0.055 <= max(abs(v["x"] - 0.5) for v in _frames(r)) <= 0.065
    for kind, least, most in (("whip", 0.055, 0.065), ("shake", 0.017, 0.02), ("hit", 0.017, 0.02)):
        side = max(abs(x) for _, _, x, _ in effekttakt._path(kind, 5.0, 9.0, 1.0))
        assert least <= side <= most, kind
    assert effekttakt.SHAKE_S <= 0.3


def test_the_small_moves_are_smaller_in_zoom(settings):
    """I läget zoom växer bilden ner mot undertexten på det svarta."""
    r, found = effekter.add(_real("insats", "zoom"), settings)
    hits = [_at(r, m["t"]) for m in found]
    for i, v in enumerate(_frames(r)):
        if all(not -0.3 <= i / 30 - h <= 1.7 for h in hits):
            assert v["zoom"] <= 1.05


# ---------- innehållet ----------


@pytest.mark.parametrize(
    ("said", "figure"),
    [
        ("eighty thousand dollars", "$80K"),
        ("fifty k", "50K"),
        ("hundred k", "100K"),
        ("fifty three thousand dollars", "$53K"),
        ("Seventy-two thousand dollars", "$72K"),
        ("six million dollar", "$6M"),
        ("forty something thousand dollars.", "$40K+"),
        ("two hundred fifty thousand", "250K"),
        ("one point five million", None),
        ("$80,000", "$80K"),
        ("$2.5m", "$2.5M"),
        ("ninety percent", "90%"),
        ("twenty twenty", None),
        ("five hundred bucks", "$500"),
        ("fifty euros", "€50"),
    ],
)
def test_the_number_as_figures(said, figure):
    assert effekttakt._figure(said.split()) == figure


@pytest.mark.parametrize(
    ("said", "colour"),
    [
        ("now I am only up twenty thousand dollars", effekttakt.YELLOW),
        ("we only made twenty thousand dollars", effekttakt.YELLOW),
        ("now I am up twenty thousand dollars", effekttakt.GREEN),
        ("the only one. I made twenty thousand dollars", effekttakt.GREEN),
        ("I lost twenty thousand dollars", effekttakt.RED),
    ],
)
def test_the_colour_of_an_amount(settings, said, colour):
    r = _recipe(_say(said, 1.0), 12.0)
    r["tracks"][0]["style"] = {**r["tracks"][0].get("style", {}), "active": effekttakt.YELLOW}
    words = effekter._spoken(r)
    place = next(p for p in effekttakt._word_places(words) if p["reason"] == "amount")
    assert place["color"] == colour
    chooser = effekttakt._Chooser(r, settings, words, effekttakt._word_places(words), [])
    assert chooser._word_colour(place) == colour  # också när ordet blir stort i undertexten


def test_the_words_have_every_field_the_editor_needs(made):
    """Transform i web/lib/recipe.ts: utan scale blir texten pytteliten i editorn."""
    _, r = made
    for t in _fx_text(r):
        assert {"x", "y", "scale", "rotate"} <= set(t["transform"]), t
        assert t["transform"]["scale"] == 1  # storleken ligger i style.size


def test_the_amount_pops_up(settings):
    r, _ = effekter.add(_real("insats"), settings)
    texts = [t["text"] for t in _fx_text(r)]
    assert any(t.startswith("$") for t in texts), texts
    r, _ = effekter.add(_real("tva-dagar-2"), settings)
    assert any("?" in t["text"] for t in _fx_text(r))


def test_no_swear_words_pop_up(settings):
    words = _say("holy shit fuck what the fuck? shit damn fuck this shit now", 0.0, 0.8)
    r, _ = effekter.add(_recipe(words, 12.0), settings)
    assert not [t for t in _fx_text(r) if recipe.SWEAR.search(t["text"])]


def test_the_big_words_fit_the_width(made):
    _, r = made
    track = r["tracks"][0]
    pages = effekttakt.recipe_ass.pages(
        recipe.output_words(r), track["words_per_page"], track["max_lines"]
    )
    for line in (line for page in pages for line in page):
        if any((w["style"] or {}).get("scale", 1) > 1 for w in line):
            assert effekttakt._line_width(line, track["style"]) <= effekttakt.LINE_MAX + 1e-6


@pytest.mark.parametrize(
    "size", [0.07, 0.15]
)  # 0.15: ordet fyller redan bredden, då syns bara färgen
def test_big_words_when_the_subtitles_show_one_word_at_a_time(settings, tmp_path, size):
    r, _ = effekter.add(_one_word("tva-dagar-2", size), settings)
    big = [w for w in r["tracks"][0]["words"] if (w.get("style") or {}).get("fx")]
    assert big and all(w["style"]["color"] != "#FFFFFF" for w in big)
    assert size > 0.1 or max(w["style"]["scale"] for w in big) >= effekttakt.WORD_SCALE_MIN
    out = tmp_path / "t.ass"
    effekttakt.recipe_ass.write_ass(r, recipe.output_words(r), out, (1080, 1920))
    shown = [line for line in out.read_text("utf-8-sig").splitlines() if ",Text," in line]
    look, word = big[0]["style"], big[0]["text"].upper()
    colour = effekttakt.recipe_ass._bgr(look["color"])
    tag = f"\\1c&H{colour}&\\fscx{round(100 * look['scale'])}"
    assert any(tag in line and line.endswith("}" + word) for line in shown)


def test_a_recipe_without_the_look_of_the_captions(settings):
    """effektfinish gör receptet utan undertextens stil, plats och textlager."""
    r = _money()
    r["tracks"] = [{"id": "captions", "type": "captions", "words": r["tracks"][0]["words"]}]
    out, _ = effekter.add(r, settings)
    assert effekttakt.gaps(out)["longest"] <= 4.0


def test_the_whoosh_peaks_on_the_cut(settings):
    r = _recipe([], 20.0, cuts=[(5.0, 5.5)])
    out, _ = effekter.add(r, settings)
    whoosh = [t for t in _sound(out) if "/whoosh-fast" in t["src"]]
    peak = effektljud.PEAK["whoosh-fast.wav"]
    assert any(t["start"] + peak == pytest.approx(5.0, abs=0.04) for t in whoosh)


@needs_ffmpeg
def test_a_picture_cut_in_the_source_is_found(tmp_path):
    video = tmp_path / "v.mp4"
    graph = "color=red:s=320x180:d=2:r=30[a];testsrc2=s=320x180:d=2:r=30[b];[a][b]concat"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-filter_complex", graph, "-threads", "4", str(video)], check=True
    )
    found = effekttakt._scenes(str(video), 0.5, 4.0, video.stat().st_mtime)
    assert found == (pytest.approx(1.5, abs=0.05),)
    assert effekttakt._scenes(str(tmp_path / "saknas.mp4"), 0.0, 1.0, 0.0) == ()


def test_all_clips_are_covered():
    assert set(CLIPS) <= set(VARIANTS)
