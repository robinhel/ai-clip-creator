"""Var ansiktet är i den färdiga bilden, så att inget ord som poppar upp täcker det.

Ansiktet söks bara i de bildrutor där ett ord ska stå, med samma Haar-detektering som clipsmiths ansiktsföljning.
Rutan räknas sedan om från källan genom layoutens beskärning och effekternas zoom.
"""

from __future__ import annotations

import functools
from pathlib import Path

from clipsmith.rendering import detect
from clipsmith.rendering.clipper import SQUARE_TOP, ZOOM_TOP

from . import effekter, recipe
from .config import Settings

# ---------- talen att finjustera ----------

STEP_S = 0.2  # så tätt letas ansiktet
# Haar-rutan slutar ofta vid munnen. I tio ord i två klipp gick skägget högst 0,17 av höjden nedanför den.
SIDE, DOWN = 0.05, 0.18
DETECT_SIDE = (
    360  # bildens kortaste sida vid sökningen: en mindre bild går fortare och hittar samma ansikten
)
SEEK_S = 1.0  # så långt mellan två bildrutor är det snabbare att söka än att läsa vidare
FACE_DRIFT = (
    0.04  # läget face följer ansiktet med den döda zonen i face.smooth, andel av källans bredd
)

Box = tuple[float, float, float, float]  # vänster, topp, höger, botten i andelar


# ---------- ansiktet i källan ----------


def _largest(frame, cascade) -> Box | None:  # type: ignore[no-untyped-def]
    """Det största ansiktet i en BGR-bild, i andelar av bilden."""
    import cv2  # type: ignore[import-untyped]

    h, w = frame.shape[:2]
    scale = min(1.0, DETECT_SIDE / min(h, w))
    gray = cv2.cvtColor(cv2.resize(frame, None, fx=scale, fy=scale), cv2.COLOR_BGR2GRAY)
    high, wide = gray.shape
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
    if len(faces) == 0:
        return None
    x, y, fw, fh = (float(v) for v in max(faces, key=lambda f: int(f[2]) * int(f[3])))
    return x / wide, y / high, (x + fw) / wide, (y + fh) / high


@functools.lru_cache(maxsize=256)
def _read(path: str, mtime: float, times: tuple[float, ...]) -> tuple[Box | None, ...]:
    """Ansiktet vid varje tid i källan, i stigande ordning. Tomt utan cv2 eller fil. mtime: en ny fil läses om."""
    try:
        import cv2

        cascade = detect._cascade()
    except (ImportError, RuntimeError):
        return ()
    cap, found, at = cv2.VideoCapture(path), [], -SEEK_S
    try:
        for t in times:
            if not 0 <= t - at < SEEK_S:
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            while cap.grab():
                at = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                if at + 1e-3 >= t:
                    break
            ok, frame = cap.retrieve()
            found.append(_largest(frame, cascade) if ok else None)
    finally:
        cap.release()
    return tuple(found)


def _faces(r: dict, settings: Settings, times: list[float]) -> list[tuple[float, Box]]:
    """Ansiktet i källan vid tiderna från source.in. Bara bildrutorna där det finns ett."""
    path = recipe.source_path(r, settings)
    if path is None:
        return []
    begin = r["source"]["in"]
    found = _read(str(path), Path(path).stat().st_mtime, tuple(round(begin + t, 3) for t in times))
    return [(t, face) for t, face in zip(times, found) if face]


# ---------- från källan till den färdiga bilden ----------


def _middle(aspect: float, wanted: float) -> Box:
    """Mitten av källan med proportionen wanted (bredd genom höjd), i andelar av källan."""
    wide, high = min(1.0, wanted / aspect), min(1.0, aspect / wanted)
    return (1 - wide) / 2, (1 - high) / 2, (1 + wide) / 2, (1 + high) / 2


def _panels(r: dict, face: Box) -> list[tuple[Box, Box]]:
    """Källans delar som syns, och var de ligger i den färdiga bilden (clipper._video_filter)."""
    src, layout, whole = r["source"], r["layout"], (0.0, 0.0, 1.0, 1.0)
    aspect, mode = src["width"] / src["height"], layout["mode"]
    tall = _middle(aspect, 9 / 16)

    def rect(name: str) -> Box:
        x, y, w, h = layout.get(name) or (tall[0], tall[1], tall[2] - tall[0], tall[3] - tall[1])
        return x, y, x + w, y + h

    if src["kind"] != "vod":  # en egen video är redan 9:16 och beskärs inte
        return [(whole, whole)]
    if mode == "stacked":
        seam = layout["split"]
        return [(rect("webcam"), (0, 0, 1, seam)), (rect("game"), (0, seam, 1, 1))]
    if mode == "face":
        wide = tall[2] - tall[0]
        left = min(max((face[0] + face[2] - wide) / 2, 0.0), 1 - wide)
        return [((left, 0.0, left + wide, 1.0), whole)]
    half = min(1.0, 9 / 16 / aspect) / 2
    return [
        {
            "webcam": (rect("webcam"), whole),
            "fit": (whole, (0.0, 0.5 - half, 1.0, 0.5 + half)),
            "zoom": (_middle(aspect, 1.08), (0.0, ZOOM_TOP / 1920, 1.0, (ZOOM_TOP + 1000) / 1920)),
            "square": (
                _middle(aspect, 1),
                (0.0, SQUARE_TOP / 1920, 1.0, (SQUARE_TOP + 1080) / 1920),
            ),
        }.get(mode, (tall, whole))
    ]


def _moved(box: Box, shown: Box, onto: Box) -> Box | None:
    """box i källan när delen shown läggs på onto. None när den inte syns."""
    out = []
    for i in (0, 1):
        scale = (onto[i + 2] - onto[i]) / (shown[i + 2] - shown[i])
        low, high = (onto[i] + (box[k] - shown[i]) * scale for k in (i, i + 2))
        out.append((max(low, onto[i]), min(high, onto[i + 2])))
    (left, right), (top, bottom) = out
    return (left, top, right, bottom) if left < right and top < bottom else None


def _zoomed(box: Box, keys: list[dict], t: float) -> Box:
    """box efter layoutens zoom och panorering vid t (recipe_render._zoom)."""
    v = recipe.value_at(keys, {"zoom": 1.0, "x": 0.5, "y": 0.5}, t)
    zoom = max(1.0, v["zoom"])
    x, y = (min(max(v[name], 0.5 / zoom), 1 - 0.5 / zoom) for name in ("x", "y"))
    left, top, right, bottom = box
    return tuple((p - c) * zoom + 0.5 for p, c in ((left, x), (top, y), (right, x), (bottom, y)))  # type: ignore[return-value]


def box(r: dict, settings: Settings, at: float, span: float, keys: list[dict]) -> Box | None:
    """Rutan som ansiktet täcker från at och span sekunder framåt (färdig tid), med haka och skägg. keys: bildens
    alla nyckelbilder då. None utan ansikte, cv2 eller källa."""
    last = min(at + span, recipe.length(r) - 0.05)
    outs = [at + STEP_S * i for i in range(round(span / STEP_S) + 1) if at + STEP_S * i <= last]
    times = sorted({effekter._source_time(r, t) for t in outs})
    drift = FACE_DRIFT if r["layout"]["mode"] == "face" else 0.0
    found = []
    for t, face in _faces(r, settings, times):
        left, top, right, bottom = face
        side, down = SIDE * (right - left) + drift, DOWN * (bottom - top)
        wide = (left - side, top, right + side, bottom + down)
        for shown, onto in _panels(r, face):
            if part := _moved(wide, shown, onto):
                found.append(_zoomed(part, keys, t))
    if not found:
        return None
    lefts, tops, rights, bottoms = zip(*found)
    return min(lefts), min(tops), max(rights), max(bottoms)
