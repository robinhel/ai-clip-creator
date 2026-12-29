"""Riser, smäll och zoom vid klippets starkaste ögonblick (campaign.effekter): K3, K4, K5, K7, K8 och K10."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from campaign import effekter, effektljud, recipe
from campaign.config import Settings
from campaign.recipe_ass import out_time
from campaign.recipe_render import _sound

# Fem riktiga klipp: längd, layout, cuts och orden som text|start|slut.
CLIPS: dict[str, tuple[float, str, list[tuple[float, float]], str]] = {
    "insats": (
        24.426,
        "square",
        [(6.662, 7.694), (16.577, 17.62)],
        """
we|0.1|0.24 either|0.26|0.48 make|0.6|0.86 fifty|0.92|1.2 k|1.24|1.641 or|2.221|2.341
even|2.441|2.621 a|2.681|2.721 hundred|2.781|3.081 k|3.121|3.441 or|3.581|3.661 we|3.701|3.841
lose|3.881|4.221 seventy|4.301|5.082 k|5.102|5.122 which|5.562|5.742 one|5.842|5.922
will|5.962|6.142 it|6.162|6.222 be|6.262|6.562 I|7.734|7.774 was|7.794|7.894 just|7.914|8.094
up|8.174|8.254 eighty|8.474|8.694 thousand|8.734|9.054 dollars,|9.074|9.394 but|9.434|9.554
now|9.615|9.915 I'm|10.815|11.015 literally|11.535|12.135 what?|12.535|12.715 How|12.755|12.855
much|12.895|13.016 am|13.056|13.116 I|13.176|13.236 up|13.316|13.396 right|13.456|13.616
now?|13.636|13.796 But|14.576|14.676 now|14.716|14.856 I'm|14.916|15.036 only|15.096|15.256
up|15.316|15.396 twenty|15.476|15.756 thousand|15.796|16.116 dollars.|16.156|16.477
unfortunately|17.72|18.841 stop|19.201|19.541 loss|19.581|19.941 got|20.242|20.502
hit|20.542|20.862 so|20.902|21.062 i|21.102|21.162 lost|21.202|21.442 around|21.482|21.763
fifty|21.783|22.223 three|22.283|22.643 thousand|22.944|23.404 dollars|23.444|23.844
today|23.884|24.325
""",
    ),
    "maybach-bil": (
        57.978,
        "square",
        [
            (3.63, 4.697),
            (7.547, 8.593),
            (12.913, 13.929),
            (31.729, 32.738),
            (43.788, 44.829),
            (49.332, 50.379),
        ],
        """
Here's|0.101|0.262 your|0.282|0.602 birthday|0.682|1.002 gift|1.022|1.182 that|1.222|1.342
I|1.362|1.502 forgot|1.522|1.743 to|1.763|1.803 give|1.843|1.943 you.|1.983|2.283
Bro,|4.941|5.221 what?|5.242|5.422 You're|8.89|9.15 lying.|9.19|9.51 Let's|9.53|10.131
go|10.191|10.331 get|10.351|10.451 it.|10.491|10.551 Bro,|10.571|11.111 you're|11.152|12.092
lying.|12.132|12.312 Dog,|14.256|14.836 what?|15.157|15.357 Let's|15.397|15.797
go.|15.837|16.097 Where?|17.238|17.559 It's|17.579|18.039 here.|18.079|18.399 Bro,|18.82|19.04
I'm|19.1|19.18 not,|19.22|19.46 I'm|19.6|19.72 not|19.76|19.92 taking|19.94|20.241
this|20.261|20.341 s***.|20.361|20.461 Yeah,|20.481|20.601 let's|20.621|20.721 go.|20.821|20.861
I'm|20.881|20.981 not|21.041|21.241 accepting|21.302|21.802 this.|21.822|22.122 I|22.142|22.162
already|22.202|22.422 paid|22.462|22.623 for|22.643|22.843 it.|22.863|22.923 Let's|23.123|23.503
go.|24.204|24.384 Oh,|24.504|25.545 holy|25.705|26.165 s***,|26.446|26.706 dude.|26.746|27.046
Let's|27.226|27.426 go.|27.466|27.647 Oh|27.707|27.887 my|27.927|28.147 gosh,|28.227|28.747
dude.|28.847|29.268 Are|29.788|29.868 you|29.888|30.028 serious?|30.048|30.569
Yeah,|30.589|30.729 let's|30.729|30.829 go.|30.829|31.029 what?|35.001|35.381 I'm|36.082|36.222
like|36.242|36.382 a|36.422|36.502 chilled|36.622|36.863 dog.|36.883|36.963 I|36.983|37.003
don't|37.023|37.243 even|37.343|37.463 know|37.503|37.643 how|37.683|37.743 to|37.783|37.843
react.|37.903|38.364 Oh|39.605|39.765 my|39.825|40.065 gosh,|40.185|40.746 bro.|40.886|41.306
A|41.927|42.187 Maybach?|42.247|43.228 Yeah.|43.368|43.608 I'm|44.919|45.019 like|45.039|45.179
lowkey|45.219|45.519 emotional|45.559|46.18 dog.|46.2|47.441 You|47.461|47.601
suck,|47.721|48.441 bro.|48.881|49.642 What?|53.774|54.254 Yeah,|56.136|56.756
that|56.936|57.136 is|57.176|57.277 crazy.|57.477|57.977
""",
    ),
    "rika": (
        22.206,
        "center",
        [],
        """
I|0.1|0.16 cannot|0.22|0.5 tell|0.56|0.72 you|0.74|0.84 the|0.88|0.98 amount|1.02|1.24
of|1.26|1.3 time|1.36|1.56 that|1.6|1.701 I|1.781|1.841 have|1.881|1.981 been|2.001|2.141
hit|2.201|2.341 up|2.481|2.541 by|2.861|3.001 other|3.121|3.301 successful|3.561|4.041
people|4.081|4.361 or|4.441|4.501 other|4.601|4.801 rich|5.121|5.302 people|5.342|5.622
or|5.702|5.762 other|5.862|6.042 famous|6.382|6.702 people|6.742|7.002 online|7.162|7.542
asking|7.762|8.022 for|8.062|8.182 a|8.222|8.262 handout|8.302|8.622 or|8.662|8.742
asking|8.843|9.083 for|9.123|9.223 me|9.263|9.363 to|9.383|9.443 help|9.503|9.683
them|9.723|9.843 make|9.883|10.043 money.|10.103|10.323 And|10.503|10.583 then|10.603|10.743
it|10.783|10.843 raises|10.903|11.203 a|11.243|11.283 red|11.323|11.463 flag|11.503|11.743
in|11.763|11.823 my|11.843|11.963 brain|11.983|12.183 because|12.223|12.404 I'm|12.444|12.524
like,|12.544|12.684 wait|12.724|12.844 a|12.884|12.924 second,|12.944|13.184 I|13.284|13.324
thought|13.364|13.524 you|13.544|13.644 had|13.684|13.844 it|13.864|13.924 like|13.964|14.104
that.|14.124|14.284 I|14.364|14.424 thought|14.444|14.624 you|14.644|14.784 had|14.864|15.004
money|15.064|15.244 yourself.|15.504|15.945 Why|16.325|16.505 would|16.545|16.685
you|16.725|16.805 need|16.865|17.025 me?|17.065|17.245 Why|17.525|17.645 would|17.665|17.805
you|17.825|17.905 need|17.925|18.085 my|18.125|18.305 following?|18.365|18.745 Why|18.785|18.905
would|18.925|19.045 you|19.065|19.145 need|19.185|19.365 me|19.726|19.906 to|19.966|20.066
help|20.146|20.306 you|20.366|20.506 make|20.546|20.706 money|20.746|20.946 if|21.026|21.086
you're|21.146|21.346 already|21.386|21.646 crushing|21.686|22.026 it?|22.066|22.106
""",
    ),
    "stranden": (
        32.554,
        "square",
        [],
        """
Seventy-two|0.08|0.64 thousand|0.74|1.22 dollars|1.32|1.72 in|1.78|1.84 profit.|1.94|2.381
Holy|2.801|3.181 f***.|3.241|3.501 Yeah,|3.541|3.721 it's|3.781|3.881 a|3.901|3.921
six|3.981|4.161 million|4.201|4.461 dollar|4.481|4.701 market|4.741|5.001 cap.|5.042|5.282
It's|5.382|5.502 going|5.522|5.822 ridiculous|6.362|6.902 right|6.942|7.102 now.|7.142|7.342
So,|7.622|7.903 again,|8.423|8.763 all|10.223|10.384 of|10.424|10.464 this|10.524|10.804
is...|11.264|11.364 pretty|12.578|12.838 insane|12.878|13.299 to|13.319|13.379 be|13.419|13.499
able|13.539|13.699 to|13.719|13.779 do|13.819|13.919 this|13.959|14.099 just|14.119|14.299
on|14.359|14.44 vacation|14.48|14.98 you|15.02|15.1 know|15.14|15.3 it|15.36|15.44
took|15.46|15.64 like|15.921|16.121 maybe|16.201|16.661 three|16.881|17.142 days|17.182|17.562
for|17.642|18.162 this|18.423|18.563 entire|18.603|18.903 position|18.943|19.303
to|19.323|19.484 like|19.504|19.644 properly|19.744|20.204 play|20.264|20.484 out|20.644|20.825
what|22.186|22.366 other|22.506|22.706 industry|22.806|23.287 can|23.367|23.487
you|23.507|23.647 be|23.687|23.907 sitting|24.187|24.448 on|24.468|24.528 the|24.568|24.628
freaking|24.668|24.968 beach|25.008|25.328 getting|25.989|26.269 lunch|26.329|26.669
drinking|26.869|27.19 a|27.23|27.29 hugo|27.33|27.73 spritz|27.75|28.19 up|29.311|29.411
seventy|29.692|30.032 thousand|30.072|30.392 dollars|30.432|30.853 on|31.253|31.333
a|31.373|31.393 freaking|31.433|31.733 meme|31.773|31.994 coin|32.054|32.454
""",
    ),
    "tva-dagar-2": (
        36.28,
        "center",
        [(20.196, 21.239)],
        """
yesterday|0.12|0.68 I|0.88|0.941 took|0.981|1.121 a|1.161|1.181 trade|1.241|1.521
and|1.701|1.781 I|1.821|1.901 made|1.941|2.101 ninety|2.321|2.622 six|2.662|2.862
thousand|2.902|3.242 dollars.|3.262|3.642 I|4.023|4.103 compare|4.123|4.423 that|4.463|4.603
to|4.843|4.983 today's|5.023|5.423 loss.|5.503|5.844 I|6.204|6.304 lost|6.344|6.604
fifty|6.904|7.185 six|7.265|7.485 thousand|7.525|7.865 dollars.|7.885|8.205 So|8.505|8.645
technically,|8.706|9.166 if|9.246|9.306 we|9.346|9.466 group|9.506|9.726 both|9.766|9.926
these|9.946|10.106 days|10.527|10.847 together,|10.947|11.367 I'm|11.667|11.808 up|12.068|12.148
forty|12.508|12.828 something|12.888|13.208 thousand|13.248|13.589 dollars.|13.629|13.949
But|14.309|14.469 a|14.569|14.629 lot|14.669|14.769 of|14.789|14.829 people|14.87|15.05
don't|15.09|15.23 see|15.25|15.39 it|15.41|15.45 like|15.47|15.61 that.|15.65|15.79
They|15.89|16.03 see|16.07|16.21 it|16.23|16.291 on|16.351|16.431 just|16.491|16.651
like,|16.691|16.851 God|16.951|17.171 damn|17.191|17.391 it.|17.431|17.511 Today|17.631|18.232
I|18.672|18.752 lost|18.792|18.992 fifty|19.012|19.253 six|19.293|19.453 thousand|19.473|19.773
dollars.|19.793|20.093 How|21.409|21.589 can|21.629|21.749 I|21.789|21.849 make|21.889|22.009
this|22.049|22.169 back|22.229|22.469 right|22.769|22.91 the|22.93|23.01 f***|23.03|23.25
now?|23.29|23.47 I'm|23.53|23.65 freaking|23.71|23.99 the|24.01|24.09 f***|24.11|24.331
out.|24.471|24.571 This|24.911|25.031 is|25.091|25.171 the|25.191|25.271 worst|25.311|25.491
day|25.511|25.631 of|25.651|25.712 my|25.752|25.832 life.|25.892|26.112 then|26.859|27.039
what's|27.099|27.259 that|27.279|27.38 going|27.42|27.56 to|27.58|27.62 cause|27.64|27.78
me|27.82|27.88 to|27.92|27.96 do?|28|28.14 It's|28.4|28.48 going|28.5|28.621 to|28.641|28.681
cause|28.701|28.861 me|28.881|28.961 to|28.981|29.041 take|29.081|29.241 more|29.281|29.421
trades,|29.461|29.761 it's|29.802|29.882 going|29.902|30.042 to|30.062|30.102
cause|30.142|30.302 me|30.342|30.402 to|30.442|30.502 over|30.662|30.822 leverage,|30.862|31.203
it's|31.243|31.323 going|31.343|31.483 to|31.503|31.563 cause|31.963|32.203 me|32.224|32.324
to|32.364|32.444 make|32.464|32.624 poor|32.724|32.944 decisions.|32.964|33.485
That|33.885|34.005 is|34.045|34.145 going|34.165|34.345 to|34.365|34.425 dig|34.485|34.666
me|34.706|34.826 deeper|34.926|35.266 into|35.566|35.786 a|35.826|35.887 hole.|35.947|36.187
""",
    ),
}


@pytest.fixture(scope="module")
def settings(tmp_path_factory) -> Settings:
    return Settings(root=tmp_path_factory.mktemp("effekter"))


def _words(text: str) -> list[dict]:
    rows = (w.rsplit("|", 2) for w in text.split())
    return [{"text": t, "start": float(a), "end": float(b)} for t, a, b in rows]


def _say(text: str, start: float = 0.0, step: float = 0.4) -> list[dict]:
    """Orden jämnt efter varandra, utan pauser."""
    return [
        {"text": w, "start": round(start + i * step, 3), "end": round(start + (i + 1) * step, 3)}
        for i, w in enumerate(text.split())
    ]


def _recipe(words: list[dict], duration: float, mode: str = "center", cuts=(), **more) -> dict:
    return {
        "version": 1,
        "rendered_version": None,
        "clip_id": 1,
        "source": {
            "kind": "raw",
            "file": "ra/saknas.mp4",
            "in": 0.5,
            "out": 0.5 + duration,
            "min": 0.0,
            "max": 100.0,
            "offset": 0.0,
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
        },
        "format": {"width": 1080, "height": 1920, "fps": 30},
        "layout": {"mode": mode, "webcam": None, "game": None, "split": 0.4},
        "cuts": [{"start": a, "end": b, "why": "tystnad"} for a, b in cuts],
        "cold_open": None,
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "preset": "gul-aktiv",
                **copy.deepcopy(recipe.PRESETS["gul-aktiv"]),
                "position": {"x": 0.5, "y": 0.72},
                "words": words,
            }
        ],
        **more,
    }


def _add(r: dict, settings: Settings, sounds: bool = True) -> tuple[dict, list[dict]]:
    return effekter.add(r, settings, sounds=sounds, level="moments")


def _clip(name: str) -> dict:
    duration, mode, cuts, text = CLIPS[name]
    return _recipe(_words(text), duration, mode, cuts)


def _money(duration: float = 30.0, **more) -> dict:
    """Ett tydligt ögonblick vid 12 s."""
    words = [*_say("we were just talking about lunch"), *_say("fifty thousand dollars", 12.0)]
    return _recipe(words, duration, **more)


def _fx(r: dict, kind: str) -> list[dict]:
    return [t for t in _sound(r) if t.get("group") == "effects" and f"/{kind}-" in t["src"]]


def _seconds(track: dict) -> float:
    return {**effektljud.RISERS, **effektljud.HITS}[track["src"].split("/")[1]]


def _at(r: dict, t: float) -> float:
    return out_time(t, recipe.kept_pieces(r), bool(r.get("cold_open")))


# ---------- K4 ögonblicket ----------


@pytest.mark.parametrize(
    ("name", "times"),
    [
        ("insats", {21.8, 15.5, 8.5}),
        ("tva-dagar-2", {19.0, 6.9}),
        ("stranden", {29.7, 4.0}),
        ("maybach-bil", {25.7, 27.7, 39.6, 42.2, 53.8}),
        ("rika", {12.7, 16.3}),
    ],
)
def test_the_strongest_moments_in_real_clips(settings, name, times):
    found = effekter.plan(_clip(name), settings)
    assert found
    assert all(min(abs(m["t"] - t) for t in times) <= 0.1 for m in found), found


def test_the_best_amount_is_the_whole_phrase(settings):
    found = effekter.plan(_clip("insats"), settings)
    assert "fifty three thousand dollars" in [m["text"] for m in found]


def test_a_game_clip(settings):
    words = [
        *_say("okay let me check this corner first and then we can go up to the roof"),
        *_say("oh my god no way he missed everything", 14.0),
        *_say("that was so close", 18.0),
    ]
    found = effekter.plan(_recipe(words, 24.0), settings)
    assert [m["t"] for m in found] == [14.0]


@pytest.mark.parametrize(
    ("said", "text"),
    [
        ("Oh, my God!", "Oh, my God!"),
        ("Oh. My. God.", "Oh. My. God"),
        ("“Oh my… gosh”", "“Oh my… gosh”"),
        ("No way,", "No way"),
        ("Let's gooo!", "Let's gooo!"),
        ("Holy, moly", "Holy, moly"),
    ],
)
def test_punctuation_does_not_hide_a_reaction(settings, said, text):
    found = effekter.plan(_recipe(_say(said, 12.0), 30.0), settings)
    assert [m["text"] for m in found] == [text]


@pytest.mark.parametrize(
    "said", ["let's go", "Let's go!", "Let's, go, over", "Oh no. Way too much"]
)
def test_everyday_talk_is_no_reaction(settings, said):
    assert effekter.plan(_recipe(_say(said, 12.0), 30.0), settings) == []


@pytest.mark.parametrize(
    ("said", "found"), [("What? The guy", 1), ("What! he", 1), ("What, he", 0)]
)
def test_what_needs_its_question_mark(settings, said, found):
    r = _recipe([*_say("but then", 11.2), *_say(said, 12.0)], 30.0)
    assert [m["text"] for m in effekter.plan(r, settings)] == [said.split()[0]] * found


@pytest.mark.parametrize(
    "text",
    [
        "so today we are going to build a small house next to the lake and plant some trees",
        "i am one hundred percent sure we need two more blocks for this wall and three doors",
        "what do you think we should do with this one because i like what you did over there",
    ],
)
def test_no_clear_moment_gives_nothing(settings, text):
    r = _recipe(_say(text, step=1.2), 25.0)
    assert effekter.plan(r, settings) == []
    assert _add(r, settings) == (r, [])


def test_no_captions_gives_nothing(settings):
    r = _money()
    r["tracks"] = []
    assert effekter.plan(r, settings) == []


def test_loudness_is_only_a_small_help(settings, monkeypatch):
    r = _recipe([*_say("lost fifty thousand dollars", 12.0), *_say("chair", 20.0)], 30.0)
    plain = effekter.plan(r, settings)
    monkeypatch.setattr(recipe, "source_path", lambda *_: "x.mp4")
    loud = [0.1] * 300
    loud[200:210] = [1.0] * 10
    monkeypatch.setattr(effekter.recipe_render, "peaks", lambda *_: loud)
    assert effekter.plan(r, settings) == plain

    def broken(*_):
        raise RuntimeError("no sound")

    monkeypatch.setattr(effekter.recipe_render, "peaks", broken)
    assert effekter.plan(r, settings) == plain


# ---------- K5 antal och plats ----------


def _many(duration: float, step: float) -> dict:
    words, t = [], 0.0
    while t + 2 < duration:
        words += _say("lost fifty thousand dollars", t)
        t += step
    return _recipe(words, duration)


def test_at_most_two_and_8_s_apart(settings):
    r = _many(60.0, 3.0)
    found = [m["t"] for m in effekter.plan(r, settings)]
    assert len(found) == 2 and found == sorted(found) and found[1] - found[0] >= 8


def test_the_distance_is_in_the_finished_clip(settings):
    words = [*_say("lost fifty thousand dollars", 8.0), *_say("lost fifty thousand dollars", 20.0)]
    assert len(effekter.plan(_recipe(words, 40.0), settings)) == 2
    assert len(effekter.plan(_recipe(words, 40.0, cuts=[(11.0, 19.0)]), settings)) == 1


def test_a_short_clip_gets_one(settings):
    assert len(effekter.plan(_many(19.0, 3.0), settings)) == 1
    # 30 s i källan men 19 s färdigt
    r = _many(30.0, 3.0)
    r["cuts"] = [{"start": 19.0, "end": 30.0, "why": "hand"}]
    assert len(effekter.plan(r, settings)) == 1


@pytest.mark.parametrize("start", [0.5, 29.4])
def test_nothing_at_the_edges(settings, start):
    assert effekter.plan(_recipe(_say("fifty thousand", start, 0.2), 30.0), settings) == []


def test_nothing_where_the_words_are_gone(settings):
    assert effekter.plan(_money(cuts=[(11.0, 15.0)]), settings) == []
    assert effekter.plan(_money(mute=[[11.0, 30.0]]), settings) == []


def test_a_weak_second_moment_is_left_out(settings):
    words = [*_say("that is crazy", 5.0), *_say("lost fifty thousand dollars", 20.0)]
    assert len(effekter.plan(_recipe(words, 30.0), settings)) == 1


# ---------- K3 risern ----------


@pytest.mark.parametrize(
    "more",
    [
        {},
        {"cuts": [(11.0, 11.8)]},
        {"cuts": [(9.0, 11.2), (11.6, 11.9)]},
        {"cold_open": [12.0, 14.0]},
        {"cold_open": [12.0, 14.0], "cuts": [(3.0, 11.5)]},
        {"mute": [[0.0, 11.0]]},
    ],
)
def test_the_riser_ends_when_the_hit_starts(settings, more):
    r, found = _add(_money(**more), settings)
    assert len(found) == 1
    (riser,), (hit,) = _fx(r, "riser"), _fx(r, "small")
    assert riser["start"] + _seconds(riser) == pytest.approx(hit["start"], abs=0.002)
    assert hit["start"] == pytest.approx(_at(r, 12.0), abs=0.002)
    start = next(t["start"] for t in r["tracks"] if t.get("src") == riser["src"])
    assert not recipe.muted(r, start)
    recipe.validate(r)


def test_the_longest_riser_that_fits(settings):
    def length(start: float, **more) -> list[float]:
        words = _say("fifty thousand dollars", start)
        r, _ = _add(_recipe(words, 30.0, **more), settings)
        return [_seconds(t) for t in _fx(r, "riser")]

    assert length(12.0) == [1.8]
    assert length(1.6) == [1.2]
    assert length(12.0, mute=[[0.0, 11.0]]) == [0.8]
    assert length(12.0, mute=[[0.0, 11.9]]) == []


# ---------- musik ----------


def test_the_hit_moves_to_the_beat(settings, monkeypatch):
    r = _money()
    r["tracks"].append({"id": "m1", "type": "music", "src": "a/b.mp3", "start": 2.0, "offset": 1.0})
    monkeypatch.setattr(effekter.music_library, "path", lambda *_: "b.mp3")
    grid = {"bpm": 120, "confidence": 0.5, "beats": [10.0, 11.1, 12.0]}
    monkeypatch.setattr(effekter.beats, "find", lambda _: grid)
    assert effekter.plan(r, settings)[0]["t"] == pytest.approx(
        12.1
    )  # 12 s i klippet är 11 s i låten
    grid["beats"] = [10.0, 11.2]
    assert effekter.plan(r, settings)[0]["t"] == 12.0
    grid.update(beats=[11.1], confidence=0.2)
    assert effekter.plan(r, settings)[0]["t"] == 12.0

    def broken(_):
        raise RuntimeError("no sound")

    monkeypatch.setattr(effekter.beats, "find", broken)
    assert effekter.plan(r, settings)[0]["t"] == 12.0


# ---------- K7 zoomen ----------


def _zoom(r: dict, t: float) -> dict:
    return recipe.value_at(r["layout"]["keyframes"], {"zoom": 1, "x": 0.5, "y": 0.5}, t)


def test_the_zoom_is_soft_and_goes_back(settings):
    r, _ = _add(_money(), settings)
    keys = r["layout"]["keyframes"]
    assert {k["ease"] for k in keys} == {"in-out"}
    assert _zoom(r, 11.5)["zoom"] == 1 and _zoom(r, 14.0)["zoom"] == 1
    assert _zoom(r, 12.0)["zoom"] == _zoom(r, 12.8)["zoom"] == pytest.approx(1.14)
    assert keys[-1]["t"] - keys[0]["t"] <= 2


def test_the_zoom_is_done_before_a_near_end(settings):
    r, _ = _add(_money(13.0), settings)
    assert r["layout"]["keyframes"][-1]["t"] <= 13.0 and _zoom(r, 13.0)["zoom"] == 1


@pytest.mark.parametrize(
    "more",
    [
        {},
        {"cuts": [(3.0, 11.9)]},  # strax före ordet
        {"cuts": [(3.0, 12.0)]},  # ordet först i biten
        {"cuts": [(3.0, 12.1)]},  # klippningen tar ordets början
        {"cuts": [(3.0, 11.9), (12.2, 12.7)]},  # biten kortare än insvängningen
        {"cuts": [(12.5, 16.0)]},  # i hållet
        {"cuts": [(12.9, 16.0)]},  # där utsvängningen börjar
        {"cuts": [(13.2, 16.0)]},  # i utsvängningen
        {"cuts": [(13.1, 14.0), (14.2, 17.0)]},
        {"cuts": [(13.6, 20.0)]},  # där zoomen är klar
        {"cuts": [(3.0, 11.9), (13.2, 29.9)]},  # klippet slutar i utsvängningen
        {"cuts": [(3.0, 11.9), (13.2, 16.0)], "cold_open": [20.0, 22.0]},
    ],
)
def test_the_zoom_never_jumps(settings, more):
    words = [*_say("we were just talking about lunch"), *_say("omg", 12.0, 0.25)]
    r, found = _add(_recipe(words, 30.0, **more), settings)
    keys, pieces = r["layout"]["keyframes"], recipe.kept_pieces(r)
    pieces = pieces[1:] if more.get("cold_open") else pieces
    times = [k["t"] for k in keys]
    assert found and times == sorted(set(times))
    zooms = [_zoom(r, a + i / 30)["zoom"] for a, b in pieces for i in range(round((b - a) * 30))]
    assert max(abs(b - a) for a, b in zip(zooms, zooms[1:])) <= 0.035
    assert max(zooms) == pytest.approx(1.14, abs=0.001)
    # sista bildrutan ligger 1/30 s före slutet, så där kan en liten rest vara kvar
    assert zooms[0] == keys[-1]["zoom"] == 1 and zooms[-1] == pytest.approx(1, abs=0.01)


@pytest.mark.parametrize(
    ("mode", "anchor"),
    [("stacked", 0.4), ("center", 0.5), ("square", 420 / 1920), ("zoom", 416 / 1920)],
)
def test_the_fixed_point_stands_still(settings, mode, anchor):
    r, _ = _add(_money(mode=mode), settings)
    for t in (11.8, 11.9, 12.0, 12.5, 13.2):
        v = _zoom(r, t)
        shown = 0.5 + (anchor - v["y"]) * v["zoom"]  # var punkten hamnar i bilden
        # zoom och y går var för sig mellan nyckelbilderna: mitt i rörelsen skiljer square drygt 2 px av 1920
        assert shown == pytest.approx(anchor, abs=0.0015)


def test_own_keyframes_are_never_touched(settings):
    own = [{"t": 1.0, "ease": "in-out", "zoom": 1.14, "x": 0.5, "y": 0.5}, {"t": 2.0, "zoom": 1.0}]
    r = _money()
    r["layout"]["keyframes"] = copy.deepcopy(own)
    out, found = _add(r, settings)
    assert out["layout"]["keyframes"] == own and found and _fx(out, "small")
    assert effekter.remove(out) == r


# ---------- K8 och K10 ----------


def test_a_second_press_replaces(settings):
    r = _clip("insats")
    before = copy.deepcopy(r)
    once, found = _add(r, settings)
    twice, again = _add(once, settings)
    assert r == before
    assert twice == once and again == found
    assert effekter.remove(once) == r
    recipe.validate(once)


def test_remove_after_moves(settings):
    """Webben kan flytta tiderna (in ändras) och Robin kan dra en nyckelbild och lägga egna."""
    once, _ = _add(_money(), settings)
    for k in once["layout"]["keyframes"]:
        k["t"] = round(k["t"] - 3.217, 3)
    once["layout"]["keyframes"][1]["t"] += 0.05
    # webbens egen nyckelbild mitt i vår zoom: samma värden, men kurvan linear
    own = {**once["layout"]["keyframes"][1], "t": 9.5, "ease": "linear"}
    once["layout"]["keyframes"].append(own)
    assert effekter.remove(once)["layout"]["keyframes"] == [own]


def test_without_sounds_only_the_zoom(settings):
    r, found = _add(_money(), settings, sounds=False)
    assert found and r["layout"]["keyframes"]
    assert r["tracks"] == _money()["tracks"]


def test_the_hit_varies_between_clips(settings):
    def hit(amount: str) -> str:
        r = _recipe(_say(f"{amount} thousand dollars", 12.0), 30.0)
        return _fx(_add(r, settings)[0], "small")[0]["src"]

    amounts = ("ten", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty")
    assert len({hit(a) for a in amounts}) == 3


def test_the_clip_id_does_not_change_the_tracks(settings):
    """Automatiken körs innan klippet har fått sitt id. Editorn ska ge samma spår."""
    for name in CLIPS:
        one, two = (_add({**_clip(name), "clip_id": i}, settings)[0] for i in (1, 2))
        assert one["tracks"] == two["tracks"] and one["layout"] == two["layout"]


def test_too_many_tracks_adds_nothing(settings):
    r = _money()
    r["tracks"] += [
        {"id": f"s{i}", "type": "sfx", "src": "a/b.wav", "start": 1.0} for i in range(59)
    ]
    assert _add(r, settings) == (r, [])


def test_the_ids_are_free(settings):
    r = _money()
    r["tracks"].append({"id": "fx1", "type": "sfx", "src": "a/b.wav", "start": 1.0})
    recipe.validate(_add(r, settings)[0])


def test_all_real_clips_stay_valid(settings):
    for name in CLIPS:
        out, found = _add(_clip(name), settings)
        recipe.validate(out)
        hits = [t["start"] for t in out["tracks"] if "/small-" in str(t.get("src"))]
        assert hits == [m["t"] for m in found]


# ---------- editorns förvalda recept ----------


@pytest.mark.parametrize("error", [ValueError, RuntimeError, OSError])
def test_the_clip_opens_when_the_effects_fail(settings, monkeypatch, error):
    def broken(*_, **__):
        raise error("full disk")

    monkeypatch.setattr(effekter, "add", broken)
    profile = SimpleNamespace(effects="auto", effects_level="full", music="off")
    assert recipe._extras(_money(), profile, settings) == _money()
