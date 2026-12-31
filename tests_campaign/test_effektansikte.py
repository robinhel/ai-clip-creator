"""Inget ord som poppar upp täcker ansiktet (campaign.effektansikte och effekttakt)."""

from __future__ import annotations

import copy
import math
import sys

import cv2
import numpy as np
import pytest

from campaign import effektansikte, effekter, effektfinish, effekttakt, recipe
from campaign.config import Settings
from campaign.profile import Profile

from clipsmith.config.models import ReframeConfig
from clipsmith.rendering import detect

from .test_effekter import _recipe, _say
from .test_effekttakt import _at, _fx_text, _real

LEFT, RIGHT = (0.05, 0.3, 0.45, 0.6), (0.55, 0.3, 0.95, 0.6)
CLIPS = ("insats", "tva-dagar-2")


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(root=tmp_path)


@pytest.fixture
def face(monkeypatch):
    """Sätter ansiktenas rutor i källan, i alla bildrutor."""

    def put(*boxes) -> None:
        monkeypatch.setattr(
            effektansikte,
            "_faces",
            lambda r, settings, times: [(t, list(boxes)) for t in times if boxes],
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
        boxes = effektansikte.boxes(r, settings, at, _at(r, t["end"]) - at, keys)
        if any(effekttakt._meet(effekttakt._box(t), box) for box in boxes):
            found.append(t["text"])
    return found


def _union(*args) -> tuple[float, ...]:
    lefts, tops, rights, bottoms = zip(*effektansikte.boxes(*args))
    return min(lefts), min(tops), max(rights), max(bottoms)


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


@pytest.mark.parametrize("name", CLIPS)
def test_the_words_go_between_two_faces(settings, face, name):
    """En enda ruta runt båda hade täckt platsen nere till vänster."""
    face((0.05, 0.1, 0.45, 0.4), (0.6, 0.45, 0.95, 0.65))
    r, _ = effekter.add(_real(name), settings)
    assert _fx_text(r) and not _covered(r, settings)
    assert any(t["transform"]["y"] > 0.55 for t in _fx_text(r))


def test_without_a_face_the_answer_is_the_same(settings, face):
    for name in CLIPS:
        plain = effekter.add(_real(name), settings)  # källan saknas
        face()
        assert effekter.add(_real(name), settings) == plain


def test_a_source_that_cannot_be_read_gives_no_face(settings, tmp_path):
    (tmp_path / "ra").mkdir()
    (tmp_path / "ra" / "saknas.mp4").write_bytes(b"ingen video")
    r = _recipe(_say("hello there"), 10.0)
    assert effektansikte.boxes(r, settings, 1.0, 1.2, []) == []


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
    assert _union(r, settings, 1.0, 1.0, []) == pytest.approx((0.4, 0.3, 0.6, 0.6))
    keys = [{"t": 0.0, "zoom": 2.0, "x": 0.5, "y": 0.3}]
    assert _union(r, settings, 1.0, 1.0, keys) == pytest.approx((0.3, 0.5, 0.7, 1.1))
    # panoreringen stannar vid bildens kant, som i renderingen
    keys = [{"t": 0.0, "zoom": 2.0, "x": 0.0, "y": 0.3}]
    assert _union(r, settings, 1.0, 1.0, keys)[0] == pytest.approx(0.8)
    # zoomen växer: rutan täcker både början och slutet
    keys = [{"t": 1.0, "zoom": 1.0}, {"t": 2.0, "zoom": 2.0}]
    assert _union(r, settings, 1.0, 1.0, keys) == pytest.approx((0.3, 0.1, 0.7, 0.7))


@pytest.mark.parametrize(
    ("mode", "more", "wanted"),
    [
        ("center", {}, (0.342, 0.25, 0.658, 0.5)),
        ("face", {}, (0.342, 0.25, 0.658, 0.5)),
        ("fit", {}, (0.45, 0.421, 0.55, 0.5)),
        ("square", {}, (0.411, 0.359, 0.589, 0.5)),
        ("zoom", {}, (0.418, 0.347, 0.582, 0.477)),
        # rutan är 384x432 och täcker 9:16: bara 243 av bredden syns
        ("webcam", {"webcam": [0.4, 0.2, 0.2, 0.4]}, (0.105, 0.125, 0.895, 0.75)),
        ("webcam", {}, (0.342, 0.25, 0.658, 0.5)),  # utan ruta: mitten, som center
    ],
)
def test_the_crop_of_the_layout(settings, face, monkeypatch, mode, more, wanted):
    _bare(monkeypatch)
    face((0.45, 0.25, 0.55, 0.5))
    found = _union(_layout(mode, **more), settings, 1.0, 1.0, [])
    assert found == pytest.approx(wanted, abs=0.002)


def test_the_split_screen_shows_the_face_where_the_camera_is(settings, face, monkeypatch):
    _bare(monkeypatch)
    face((0.05, 0.1, 0.15, 0.3))
    r = _layout("stacked", webcam=[0.0, 0.0, 0.2, 0.4], game=[0.4, 0.0, 0.6, 1.0], split=0.4)
    # rutan är 384x432 och panelen visar 273 av höjden, från 79,5
    wanted = (0.25, 0.042, 0.75, 0.358)
    assert _union(r, settings, 1.0, 1.0, []) == pytest.approx(wanted, abs=0.001)


def test_the_split_screen_counts_only_what_the_panel_shows(settings, face, monkeypatch):
    """Panelen täcks av rutan: utan ruta av hela källan (1518,75 av bredden), och av 243x432 syns 172,8 av höjden."""
    _bare(monkeypatch)
    face((0.45, 0.45, 0.55, 0.55))
    whole = _union(_layout("stacked", game=[0.0, 0.0, 0.1, 0.1], split=0.4), settings, 1.0, 1.0, [])
    assert whole == pytest.approx((0.437, 0.18, 0.563, 0.22), abs=0.002)
    box = [0.5 - 243 / 3840, 0.3, 243 / 1920, 0.4]
    tall = _layout("stacked", webcam=box, game=[0.0, 0.0, 0.1, 0.1], split=0.4)
    assert _union(tall, settings, 1.0, 1.0, []) == pytest.approx(
        (0.105, 0.075, 0.895, 0.325), abs=0.002
    )


def test_the_box_has_room_for_the_chin(settings, face):
    face((0.4, 0.3, 0.6, 0.5))
    r = _layout("center", kind="raw")
    left, top, right, bottom = _union(r, settings, 1.0, 1.0, [])
    assert left < 0.4 and right > 0.6 and bottom >= 0.5 + 0.2 * 0.15


def test_a_face_in_some_of_the_frames_is_enough(settings, monkeypatch):
    seen = []
    monkeypatch.setattr(
        effektansikte, "_faces", lambda r, s, times: seen.extend(times) or [(times[2], [LEFT])]
    )
    r = copy.deepcopy(_layout("center", kind="raw"))
    assert effektansikte.boxes(r, settings, 1.0, 1.2, [])
    assert len(seen) == 7 and max(seen) - min(seen) == pytest.approx(1.2)  # bara där ordet står


# ---------- sökningen i källan ----------


class _Squares:
    """En låtsas-detektering: varje vit fyrkant är ett ansikte, från samma minsta storlek som den riktiga."""

    def detectMultiScale(self, gray, scaleFactor, minNeighbors, minSize):
        _, _, stats, _ = cv2.connectedComponentsWithStats((gray > 128).astype(np.uint8))
        return [s[:4] for s in stats[1:] if s[2] >= minSize[0] and s[3] >= minSize[1]]


class _Video:
    """En låtsas-VideoCapture i 30 rutor per sekund. squares(t) ger fyrkanterna (x, y, sida) i pixlar."""

    size, frames, clock = (1920, 1080), 3000, True
    seeks: list[float]
    grabs = 0

    def __init__(self, squares) -> None:
        self.squares, self.nr, self.seeks = squares, -1, []

    def set(self, _, ms: float) -> None:
        self.nr = math.ceil(ms / 1000 * 30 - 1e-6) - 1
        self.seeks.append(ms / 1000)

    def grab(self) -> bool:
        self.grabs += 1
        self.nr += 1
        return self.nr < self.frames

    def get(self, _) -> float:
        return self.nr / 30 * 1000 if self.clock else 0.0

    def retrieve(self):
        if self.nr >= self.frames:
            return False, None
        frame = np.zeros((self.size[1], self.size[0], 3), np.uint8)
        for x, y, side in self.squares(self.nr / 30):
            frame[y : y + side, x : x + side] = 255
        return True, frame

    def release(self) -> None:
        pass


@pytest.fixture
def video(monkeypatch, settings):
    """En källa på disken som läses med _Video och _Squares."""
    path = settings.root / "ra" / "saknas.mp4"
    path.parent.mkdir()
    path.write_bytes(b"x")

    def make(squares) -> _Video:
        fake = _Video(squares)
        monkeypatch.setattr(cv2, "VideoCapture", lambda _: fake)
        monkeypatch.setattr(detect, "_cascade", _Squares)
        return fake

    return make


def test_every_face_in_the_picture_is_found(settings, video, monkeypatch):
    """Det största ansiktet ligger utanför utsnittet. De två i bilden finns kvar, var för sig."""
    _bare(monkeypatch)
    video(lambda t: [(0, 300, 500), (700, 300, 160), (1000, 500, 200)])
    found = effektansikte.boxes(_layout("center"), settings, 1.0, 0.2, [])
    crop, left = 1080 * 9 / 16, (1920 - 1080 * 9 / 16) / 2
    wanted = {
        tuple(
            round(v, 1)
            for v in ((x - left) / crop, y / 1080, (x + n - left) / crop, (y + n) / 1080)
        )
        for x, y, n in ((700, 300, 160), (1000, 500, 200))
    }
    assert {tuple(round(v, 1) for v in box) for box in found} == wanted


def test_a_hit_inside_a_face_is_the_same_face():
    class Twice:
        def detectMultiScale(self, *args, **kw):
            return [
                (110, 160, 80, 80),
                (100, 100, 120, 120),
                (250, 100, 60, 60),
            ]  # munnen, ansiktet, en till

    found = effektansikte._found(np.zeros((640, 360, 3), np.uint8), Twice(), (0.0, 0.0, 1.0, 1.0))
    assert [round(f[0] * 360) for f in found] == [100, 250]


def test_the_small_face_of_the_webcam_is_found(settings, video, monkeypatch):
    """Kamerans ansikte är för litet i hela bilden, men inte när kamerans ruta söks för sig."""
    _bare(monkeypatch)
    video(lambda t: [(100, 100, 40)])
    r = _layout("stacked", webcam=[0.0, 0.0, 0.2, 0.4], game=[0.4, 0.0, 0.6, 1.0], split=0.4)
    # panelen visar 273 av rutans 432 pixlar, från 79,5
    wanted = (100 / 384, 20.5 / 273 * 0.4, 140 / 384, 60.5 / 273 * 0.4)
    assert _union(r, settings, 1.0, 0.2, []) == pytest.approx(wanted, abs=0.01)


def test_the_face_is_read_at_the_time_of_the_word_in_the_source(settings, video, monkeypatch):
    """Tiden 1,0 i klippet är 13,0 i källan. Tätt efter läses filen vidare utan att söka igen."""
    _bare(monkeypatch)
    fake = video(lambda t: [(900, 300, 120)] if 12.95 <= t <= 13.25 else [])
    r = _layout("center")
    r["source"] |= {"in": 12.0, "out": 22.0}
    assert len(effektansikte.boxes(r, settings, 1.0, 1.2, [])) == 2  # 13,0 och 13,2
    assert fake.seeks == [13.0]


def test_a_file_without_times_is_not_read_to_the_end(settings, video):
    fake = video(lambda t: [(900, 300, 120)])
    fake.clock, fake.frames = False, 100_000
    assert effektansikte.boxes(_layout("center"), settings, 1.0, 1.2, []) == []
    assert fake.grabs <= 300


def test_an_error_in_opencv_is_no_face(settings, video, monkeypatch):
    def broken():
        raise cv2.error("trasig")

    video(lambda t: [(900, 300, 120)])
    monkeypatch.setattr(_Squares, "detectMultiScale", lambda *a, **k: broken())
    assert effektansikte.boxes(_layout("center"), settings, 1.0, 1.2, []) == []


def test_without_opencv_there_is_no_face(settings, video, monkeypatch):
    video(lambda t: [(900, 300, 120)])
    monkeypatch.setitem(sys.modules, "cv2", None)
    assert effektansikte.boxes(_layout("center"), settings, 1.0, 1.2, []) == []


# ---------- körningen ----------


@pytest.mark.parametrize("cameras", [1, 2])
def test_the_run_looks_for_the_face_where_the_picture_comes_from(settings, monkeypatch, cameras):
    """Med flera kameror kan råklippet vara skuret med en annan än receptets: då söks ansiktet i råklippet."""
    files = {name: settings.root / name for name in ("vod.mp4", "clip.mp4")}
    for file in files.values():
        file.write_bytes(b"x")
    r = _real("tva-dagar-2", "stacked")
    length = r["source"]["out"] - r["source"]["in"]
    r["source"] |= {"kind": "vod", "file": "vod.mp4", "in": 100.0, "out": 100.0 + length}
    r["source"] |= {"max": 500.0, "width": 1920, "height": 1080}
    r["layout"] |= {"webcam": [0.0, 0.0, 0.2, 0.4], "game": [0.4, 0.0, 0.6, 1.0]}
    rects = [[0, 0, 384, 432], [1536, 0, 384, 432]][:cameras]
    monkeypatch.setattr(recipe, "default_recipe", lambda *a: copy.deepcopy(r))
    monkeypatch.setattr(recipe, "_reframe", lambda *a: ReframeConfig(webcam_rects=rects))
    seen = []
    monkeypatch.setattr(effektansikte, "_read", lambda path, *a: seen.append((path, a[1])) or ())
    profile = Profile(name="x", streamer="y", effects="auto")
    made = effektfinish._recipe({}, None, files["clip.mp4"], profile, settings)
    used = "vod.mp4" if cameras == 1 else "clip.mp4"
    assert {path for path, _ in seen} == {str(files[used].resolve())}
    begin = 100.0 if cameras == 1 else 0.0
    assert all(begin <= t <= begin + length for _, times in seen for t in times)
    assert made["source"] == {
        **r["source"],
        "kind": "raw",
        "file": "clip.mp4",
        "in": 0.0,
        "out": length,
    }


def test_the_face_in_the_cut_clip_is_where_it_is_shown(settings, monkeypatch):
    """Råklippet är redan skuret: hela bilden är hela bilden, också med delad skärm."""
    _bare(monkeypatch)
    (settings.root / "clip.mp4").write_bytes(b"x")
    monkeypatch.setattr(
        effektansikte, "_read", lambda *a: tuple(((0.3, 0.1, 0.7, 0.3),) for _ in a[2])
    )
    r = _layout("stacked", webcam=[0.8, 0.0, 0.2, 0.4], game=[0.4, 0.0, 0.6, 1.0], split=0.4)
    r["source"]["cut_file"] = "clip.mp4"
    assert _union(r, settings, 1.0, 0.2, []) == pytest.approx((0.3, 0.1, 0.7, 0.3))
