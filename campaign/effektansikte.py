"""Var ansiktet är i den färdiga bilden, så att inget ord som poppar upp täcker det.

Ansiktet söks bara i de bildrutor där ett ord ska stå, med samma Haar-detektering som clipsmiths ansiktsföljning.
Rutan räknas sedan om från källan genom layoutens beskärning och effekternas zoom.
"""

from __future__ import annotations

import functools
import logging

from clipsmith.rendering import detect
from clipsmith.rendering.clipper import SQUARE_TOP, ZOOM_TOP

from . import delad, effekter, recipe
from .config import Settings

logger = logging.getLogger(__name__)

# ---------- talen att finjustera ----------

STEP_S = 0.2  # så tätt letas ansiktet
# Haar-rutan slutar ofta vid munnen. I tio ord i två klipp gick skägget högst 0,17 av höjden nedanför den.
SIDE, DOWN = 0.05, 0.18
DETECT_SIDE = (
    360  # bildens kortaste sida vid sökningen: en mindre bild går fortare och hittar samma ansikten
)
SEEK_S = 1.0  # så långt mellan två bildrutor är det snabbare att söka än att läsa vidare
GRABS_MAX = 240  # så många bildrutor läses högst fram till en tid: en sekund i 240 rutor per sekund
FACE_DRIFT = (
    0.04  # läget face följer ansiktet med den döda zonen i face.smooth, andel av källans bredd
)

Box = tuple[float, float, float, float]  # vänster, topp, höger, botten i andelar
WHOLE: Box = (0.0, 0.0, 1.0, 1.0)
UPPER: Box = (0.0, 0.0, 1.0, recipe.SEAM)  # split: klippets bild


# ---------- ansiktet i källan ----------


def _found(frame, cascade, part: Box) -> list[Box]:  # type: ignore[no-untyped-def]
    """Ansiktena i en del av en BGR-bild, det största först, i andelar av hela bilden."""
    import cv2  # type: ignore[import-untyped]

    h, w = frame.shape[:2]
    x0, y0, x1, y1 = (round(p * size) for p, size in zip(part, (w, h, w, h)))
    crop = frame[y0:y1, x0:x1]
    scale = min(1.0, DETECT_SIDE / max(1, min(crop.shape[:2])))
    gray = cv2.cvtColor(cv2.resize(crop, None, fx=scale, fy=scale), cv2.COLOR_BGR2GRAY)
    hits = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
    faces: list[Box] = []
    for hit in sorted(hits, key=lambda f: -int(f[2]) * int(f[3])):
        x, y, fw, fh = (float(v) / scale for v in hit)
        box = ((x0 + x) / w, (y0 + y) / h, (x0 + x + fw) / w, (y0 + y + fh) / h)
        middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        # en träff med mitten inne i ett större ansikte är samma ansikte, ofta munnen och hakan
        if not any(f[0] < middle[0] < f[2] and f[1] < middle[1] < f[3] for f in faces):
            faces.append(box)
    return faces


@functools.lru_cache(maxsize=256)
def _read(
    path: str, mtime: float, times: tuple[float, ...], parts: tuple[Box, ...]
) -> tuple[tuple[Box, ...], ...]:
    """Ansiktena i källans delar vid varje tid, i stigande ordning. Tomt utan cv2 eller fil, och slut i förtid när
    filen inte går att läsa. mtime: en ny fil läses om."""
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
            for _ in range(GRABS_MAX):
                if not cap.grab():
                    break
                at = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                if at + 1e-3 >= t:
                    break
            else:  # filen har inga tider
                break
            ok, frame = cap.retrieve()
            found.append(tuple(f for p in parts for f in _found(frame, cascade, p)) if ok else ())
    except cv2.error:
        logger.warning("OpenCV could not look for faces in %s", path, exc_info=True)
    finally:
        cap.release()
    return tuple(found)


def _faces(r: dict, settings: Settings, times: list[float]) -> list[tuple[float, list[Box]]]:
    """Ansiktena i källan vid tiderna från source.in. Bara bildrutorna där det finns något."""
    src = r["source"]
    file, begin = (src["cut_file"], 0.0) if "cut_file" in src else (src["file"], src["in"])
    path = recipe.source_path({"source": {"file": file}}, settings)
    if path is None:
        return []
    # kamerans ansikte är ofta för litet att hitta i hela bilden, så varje del söks för sig
    alone = r["layout"]["mode"] in ("stacked", "webcam", "split")
    parts = tuple(shown for shown, _ in _panels(r, WHOLE)) if alone else (WHOLE,)
    exact = tuple(round(begin + t, 3) for t in times)
    found = _read(str(path), path.stat().st_mtime, exact, parts)
    return [(t, list(faces)) for t, faces in zip(times, found) if faces]


# ---------- från källan till den färdiga bilden ----------


def _middle(aspect: float, wanted: float) -> Box:
    """Mitten av källan med proportionen wanted (bredd genom höjd), i andelar av källan."""
    wide, high = min(1.0, wanted / aspect), min(1.0, aspect / wanted)
    return (1 - wide) / 2, (1 - high) / 2, (1 + wide) / 2, (1 + high) / 2


def _panels(r: dict, face: Box) -> list[tuple[Box, Box]]:
    """Källans delar som syns, och var de ligger i den färdiga bilden (clipper._video_filter). face: ansiktet som
    läget face följer."""
    src, layout = r["source"], r["layout"]
    aspect, mode = src["width"] / src["height"], layout["mode"]
    tall = _middle(aspect, 9 / 16)

    def rect(name: str) -> Box:
        x, y, w, h = layout.get(name) or (tall[0], tall[1], tall[2] - tall[0], tall[3] - tall[1])
        return x, y, x + w, y + h

    def cover(name: str, height: float) -> Box:
        """Det av rutan (utan ruta: källan) som syns i ett fält med hela bredden och höjden height."""
        size = src["width"], src["height"]
        (x, y, w, h), _, _ = delad._cover(layout.get(name), size, 0, height)
        return x / size[0], y / size[1], (x + w) / size[0], (y + h) / size[1]

    if src["kind"] != "vod" or "cut_file" in src:  # redan 9:16, beskärs inte
        return [(UPPER, UPPER) if mode == "split" else (WHOLE, WHOLE)]
    if mode == "stacked":
        seam = layout["split"]
        return [
            (cover("webcam", seam), (0, 0, 1, seam)),
            (cover("game", 1 - seam), (0, seam, 1, 1)),
        ]
    if mode == "webcam":
        return [(cover("webcam", 1), WHOLE)]
    if mode == "face":
        wide = tall[2] - tall[0]
        left = min(max((face[0] + face[2] - wide) / 2, 0.0), 1 - wide)
        return [((left, 0.0, left + wide, 1.0), WHOLE)]
    half = min(1.0, 9 / 16 / aspect) / 2
    return [
        {
            "split": (rect("game") if layout.get("game") else _middle(aspect, 9 / 8), UPPER),
            "fit": (WHOLE, (0.0, 0.5 - half, 1.0, 0.5 + half)),
            "zoom": (_middle(aspect, 1.08), (0.0, ZOOM_TOP / 1920, 1.0, (ZOOM_TOP + 1000) / 1920)),
            "square": (
                _middle(aspect, 1),
                (0.0, SQUARE_TOP / 1920, 1.0, (SQUARE_TOP + 1080) / 1920),
            ),
        }.get(mode, (tall, WHOLE))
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


def _zoomed(box: Box, keys: list[dict], t: float, height: float) -> Box:
    """box efter layoutens zoom och panorering vid t (recipe_render._layout_zoom). height: den zoomade bildens höjd,
    från överkanten."""
    v = recipe.value_at(keys, {"zoom": 1.0, "x": 0.5, "y": 0.5}, t)
    zoom = max(1.0, v["zoom"])
    x, y = (min(max(v[name], 0.5 / zoom), 1 - 0.5 / zoom) for name in ("x", "y"))
    left, top, right, bottom = box
    left, right = ((p - x) * zoom + 0.5 for p in (left, right))
    top, bottom = (((p / height - y) * zoom + 0.5) * height for p in (top, bottom))
    return left, top, right, bottom


def boxes(r: dict, settings: Settings, at: float, span: float, keys: list[dict]) -> list[Box]:
    """Rutorna som ansiktena täcker från at och span sekunder framåt (färdig tid), med haka och skägg: en per
    ansikte och bildruta. keys: bildens alla nyckelbilder då. Tomt utan ansikte, cv2 eller källa."""
    last = min(at + span, recipe.length(r) - 0.05)
    outs = [at + STEP_S * i for i in range(round(span / STEP_S) + 1) if at + STEP_S * i <= last]
    times = sorted({effekter._source_time(r, t) for t in outs})
    drift = FACE_DRIFT if r["layout"]["mode"] == "face" else 0.0
    height = recipe.SEAM if r["layout"]["mode"] == "split" else 1.0
    found = []
    for t, faces in _faces(r, settings, times):
        panels = _panels(r, faces[0])
        for left, top, right, bottom in faces:
            side, down = SIDE * (right - left) + drift, DOWN * (bottom - top)
            wide = (left - side, top, right + side, bottom + down)
            parts = (_moved(wide, shown, onto) for shown, onto in panels)
            found += [_zoomed(part, keys, t, height) for part in parts if part]
    return found
