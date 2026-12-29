"""Inget ord som poppar upp täcker ansiktet (campaign.effektansikte och effekttakt)."""

from __future__ import annotations

import copy

import pytest

from campaign import effektansikte, effekter, effekttakt, recipe
from campaign.config import Settings

from .test_effekter import _recipe, _say
from .test_effekttakt import _at, _fx_text, _real

LEFT, RIGHT = (0.05, 0.3, 0.45, 0.6), (0.55, 0.3, 0.95, 0.6)
CLIPS = ("insats", "tva-dagar-2")


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(root=tmp_path)


@pytest.fixture
def face(monkeypatch):
    """Sätter ansiktets ruta i källan, i alla bildrutor."""

    def put(box) -> None:
        monkeypatch.setattr(
            effektansikte, "_faces", lambda r, settings, times: [(t, box) for t in times if box]
        )

    return put


def _big_word(r: dict, start: float) -> bool:
    words = r["tracks"][0]["words"]
    return any(w["start"] == start and (w.get("style") or {}).get("fx") for w in words)


def _covered(r: dict, settings: Settings) -> list[str]:
    """Orden som ligger på ansiktet när det färdiga receptets alla rörelser är med."""
    keys, found = r["layout"].get("keyframes") or [], []
    for t in _fx_text(r):
        at = _at(r, t["start"])
        box = effektansikte.box(r, settings, at, _at(r, t["end"]) - at, keys)
        if box and effekttakt._meet(effekttakt._box(t), box):
            found.append(t["text"])
    return found


# ---------- orden ----------


@pytest.mark.parametrize("name", CLIPS)
def test_the_words_go_to_the_other_side(settings, face, name):
    for box, side in ((LEFT, 1), (RIGHT, -1)):
        face(box)
        r, _ = effekter.add(_real(name), settings)
        assert _fx_text(r) and not _covered(r, settings)
        low = [t["transform"] for t in _fx_text(r) if t["transform"]["y"] > 0.55]
        assert low and all((tr["x"] - 0.5) * side > 0 for tr in low)


@pytest.mark.parametrize("name", CLIPS)
def test_a_face_everywhere_gives_big_words_in_the_subtitles(settings, face, name):
    before, hits = effekter.add(_real(name), settings)
    face((0.02, 0.05, 0.98, 0.7))
    r, found = effekter.add(_real(name), settings)
    assert not _fx_text(r)
    assert found == hits and all(_big_word(r, m["t"]) for m in found)  # smällen ligger kvar
    for kind in ("riser", "small"):  # och dess ljud

        def sounds(x: dict) -> list:
            return [t["start"] for t in x["tracks"] if f"/{kind}-" in str(t.get("src"))]

        assert sounds(r) == sounds(before) != []
    events = effekttakt.choose(_real(name), settings)
    kinds = [e["kind"] for e in events]
    assert all("move" in e for e in events if e["kind"] == "hit")
    assert all(a != b for a, b in zip(kinds, kinds[1:])), kinds
    shown = [0.0, *(e["at"] for e in events if e.get("styles")), recipe.length(r)]
    assert max(b - a for a, b in zip(shown, shown[1:])) <= 8.0, shown
    assert effekttakt.gaps(r)["longest"] <= 4.0
    assert effekter.remove(r) == _real(name)
    recipe.validate(r)


def test_how_much_is_two_big_words_in_the_subtitles(settings, face):
    face((0.02, 0.05, 0.98, 0.7))
    r = _recipe(_say("so how much money did you make today?", 1.0), 12.0)
    words = effekter._spoken(r)
    places = effekttakt._word_places(words)
    place = next(p for p in places if p["reason"] == "question")
    event = effekttakt._Chooser(r, settings, words, places, [])._try("pop", place)
    assert event["kind"] == "word" and "pop" not in event
    assert [words[i]["text"] for i in range(len(words)) if words[i]["nr"] in event["styles"]] == [
        "how",
        "much",
    ]


@pytest.mark.parametrize("name", CLIPS)
def test_the_words_are_beside_a_face_in_the_middle(settings, face, name):
    face((0.38, 0.25, 0.62, 0.5))
    r, _ = effekter.add(_real(name), settings)
    assert _fx_text(r) and not _covered(r, settings)


def test_without_a_face_the_answer_is_the_same(settings, face):
    for name in CLIPS:
        plain = effekter.add(_real(name), settings)  # källan saknas
        face(None)
        assert effekter.add(_real(name), settings) == plain


def test_a_source_that_cannot_be_read_gives_no_face(settings, tmp_path):
    (tmp_path / "ra").mkdir()
    (tmp_path / "ra" / "saknas.mp4").write_bytes(b"ingen video")
    r = _recipe(_say("hello there"), 10.0)
    assert effektansikte.box(r, settings, 1.0, 1.2, []) is None


# ---------- rutan ----------


def _layout(mode: str, kind: str = "vod", **more) -> dict:
    r = _recipe(_say("hello there"), 10.0, mode=mode)
    r["source"] |= {"kind": kind, "width": 1920, "height": 1080}
    r["layout"] |= more
    return r


def _bare(monkeypatch) -> None:
    monkeypatch.setattr(effektansikte, "SIDE", 0.0)
    monkeypatch.setattr(effektansikte, "DOWN", 0.0)
    monkeypatch.setattr(effektansikte, "FACE_DRIFT", 0.0)


def test_the_zoom_moves_the_box(settings, face, monkeypatch):
    _bare(monkeypatch)
    face((0.4, 0.3, 0.6, 0.6))
    r = _layout("center", kind="raw")
    assert effektansikte.box(r, settings, 1.0, 1.0, []) == pytest.approx((0.4, 0.3, 0.6, 0.6))
    keys = [{"t": 0.0, "zoom": 2.0, "x": 0.5, "y": 0.3}]
    assert effektansikte.box(r, settings, 1.0, 1.0, keys) == pytest.approx((0.3, 0.5, 0.7, 1.1))
    # panoreringen stannar vid bildens kant, som i renderingen
    keys = [{"t": 0.0, "zoom": 2.0, "x": 0.0, "y": 0.3}]
    assert effektansikte.box(r, settings, 1.0, 1.0, keys)[0] == pytest.approx(0.8)
    # zoomen växer: rutan täcker både början och slutet
    keys = [{"t": 1.0, "zoom": 1.0}, {"t": 2.0, "zoom": 2.0}]
    assert effektansikte.box(r, settings, 1.0, 1.0, keys) == pytest.approx((0.3, 0.1, 0.7, 0.7))


@pytest.mark.parametrize(
    ("mode", "more", "wanted"),
    [
        ("center", {}, (0.342, 0.25, 0.658, 0.5)),
        ("face", {}, (0.342, 0.25, 0.658, 0.5)),
        ("fit", {}, (0.45, 0.421, 0.55, 0.5)),
        ("square", {}, (0.411, 0.359, 0.589, 0.5)),
        ("zoom", {}, (0.418, 0.347, 0.582, 0.477)),
        ("webcam", {"webcam": [0.4, 0.2, 0.2, 0.4]}, (0.25, 0.125, 0.75, 0.75)),
    ],
)
def test_the_crop_of_the_layout(settings, face, monkeypatch, mode, more, wanted):
    _bare(monkeypatch)
    face((0.45, 0.25, 0.55, 0.5))
    found = effektansikte.box(_layout(mode, **more), settings, 1.0, 1.0, [])
    assert found == pytest.approx(wanted, abs=0.002)


def test_the_split_screen_shows_the_face_where_the_camera_is(settings, face, monkeypatch):
    _bare(monkeypatch)
    face((0.05, 0.1, 0.15, 0.3))
    r = _layout("stacked", webcam=[0.0, 0.0, 0.2, 0.4], game=[0.4, 0.0, 0.6, 1.0], split=0.4)
    wanted = (0.25, 0.1, 0.75, 0.3)
    assert effektansikte.box(r, settings, 1.0, 1.0, []) == pytest.approx(wanted)


def test_the_box_has_room_for_the_chin(settings, face):
    face((0.4, 0.3, 0.6, 0.5))
    r = _layout("center", kind="raw")
    left, top, right, bottom = effektansikte.box(r, settings, 1.0, 1.0, [])
    assert left < 0.4 and right > 0.6 and bottom >= 0.5 + 0.2 * 0.15


def test_a_face_in_some_of_the_frames_is_enough(settings, monkeypatch):
    seen = []
    monkeypatch.setattr(
        effektansikte, "_faces", lambda r, s, times: seen.extend(times) or [(times[2], LEFT)]
    )
    r = copy.deepcopy(_layout("center", kind="raw"))
    assert effektansikte.box(r, settings, 1.0, 1.2, [])
    assert len(seen) == 7 and max(seen) - min(seen) == pytest.approx(1.2)  # bara där ordet står
