"""Ansiktsföljande beskärning (reframe.mode face): var ansiktet står över tid, som crop x för ffmpeg."""

from __future__ import annotations

import logging
from bisect import bisect_left, bisect_right
from functools import lru_cache
from pathlib import Path
from statistics import fmean, median
from typing import Any

from . import detect

log = logging.getLogger(__name__)

Points = list[tuple[float, float]]
Face = tuple[float, float, float]  # ansiktsrutans mitt x, mitt y och höjd, 0-1 av bilden

# Haar på en mindre bild går mycket fortare och hittar samma ansikten.
_DETECT_WIDTH = 640
SAMPLES = 15  # färre flyttar rutan mer än 0,01 av bilden på fyra av fem uppmätta klipp


def _face(frame: Any, cascade: Any) -> Face | None:
    """Det största ansiktet i en BGR-bild, eller None."""
    import cv2  # type: ignore[import-untyped]

    h, w = frame.shape[:2]
    if w > _DETECT_WIDTH:
        frame = cv2.resize(frame, (_DETECT_WIDTH, round(h * _DETECT_WIDTH / w)))
        w = _DETECT_WIDTH
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
    if len(faces) == 0:
        return None
    x, y, fw, fh = max(faces, key=lambda f: int(f[2]) * int(f[3]))
    h = frame.shape[0]
    return float((x + fw / 2) / w), float((y + fh / 2) / h), float(fh / h)


def track(video: Path, start: float, end: float, step: float = 0.2) -> Points:
    """(källans tid, ansiktets mitt x 0-1) var step sekund. Tom lista utan cv2 eller ansikte."""
    return [(t, x) for t, (x, _, _) in _faces(video, [(start, end)], step)]


def _faces(
    video: Path, spans: list[tuple[float, float]], step: float = 0.2
) -> list[tuple[float, Face]]:
    """(källans tid, ansiktet) var step sekund i varje bit (start, slut). Tom lista utan cv2 eller ansikte.
    Videon öppnas en gång."""
    try:
        import cv2  # type: ignore[import-untyped]

        cascade = detect._cascade()
    except (ImportError, RuntimeError) as exc:
        log.info("face: ingen ansiktsföljning (%s)", exc)
        return []
    cap = cv2.VideoCapture(str(video))
    points: list[tuple[float, Face]] = []
    try:
        if not cap.isOpened():
            return []
        # En sökning per bit, sedan läses rutorna i följd: snabbare än en sökning per stickprov.
        for start, end in spans:
            cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
            due = start
            while due <= end + 1e-6 and cap.grab():
                t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                if t + 1e-3 < due:
                    continue
                ok, frame = cap.retrieve()
                if not ok:
                    break
                found = _face(frame, cascade)
                if found is not None:
                    points.append((round(due, 3), found))
                due += step
    finally:
        cap.release()
    return points


def typical(video: Path, start: float, end: float) -> Face | None:
    """Ansiktets plats och storlek mellan start och end: medianen av stickprov. None utan cv2 eller ansikte."""
    return _typical(video, start, end, video.stat().st_mtime) if video.is_file() else None


@lru_cache(maxsize=64)
def _typical(video: Path, start: float, end: float, mtime: float) -> Face | None:
    """mtime: en ny fil söks om. Varje stickprov är en egen sökning: snabbare än att läsa hela klippet."""
    times = [start + (end - start) * (i + 0.5) / SAMPLES for i in range(SAMPLES)]
    found = [face for _, face in _faces(video, [(t, t) for t in times])]
    if not found:
        return None
    x, y, height = zip(*found)
    return median(x), median(y), median(height)


def size(video: Path) -> tuple[int, int] | None:
    """Videons bredd och höjd, eller None utan cv2 eller fil."""
    try:
        import cv2  # type: ignore[import-untyped]
    except ImportError:
        return None
    cap = cv2.VideoCapture(str(video))
    try:
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        cap.release()
    return (w, h) if w and h else None


def _window(times: list[float], values: list[float], i: int, half: float) -> list[float]:
    """Värdena med en tid inom half från punkt i. times är sorterade (track ger dem i följd)."""
    t = times[i]
    return values[bisect_left(times, t - half) : bisect_right(times, t + half)]


def smooth(points: Points, window_s: float = 1.0, dead_zone: float = 0.04) -> Points:
    """Median (tar bort enstaka fel), död zon (små skakningar står still), sedan medel (mjuk panorering).
    Punkterna i tidsordning, som track ger dem."""
    if not points:
        return []
    half = window_s / 2
    times, xs = [t for t, _ in points], [x for _, x in points]
    med = [median(_window(times, xs, i, half)) for i in range(len(points))]
    held: list[float] = []
    for m in med:
        held.append(m if not held or abs(m - held[-1]) > dead_zone else held[-1])
    return [(t, fmean(_window(times, held, i, half))) for i, t in enumerate(times)]


def crop_x_expr(points: Points, src_w: int, crop_w: int, t0: float) -> str:
    """ffmpeg-uttryck för crop x över t, styckvis linjärt. t0 är källans tid när filtret börjar."""
    top = src_w - crop_w
    if not points:
        return str(top // 2)
    keys = [(t - t0, min(max(round(x * src_w - crop_w / 2), 0), top)) for t, x in points]
    # Mittpunkter i en rad med samma x behövs inte: kortare uttryck.
    keys = [
        k
        for i, k in enumerate(keys)
        if i in (0, len(keys) - 1) or not keys[i - 1][1] == k[1] == keys[i + 1][1]
    ]
    if len(keys) == 1:
        return str(keys[0][1])
    (first_t, first_x), (last_t, last_x) = keys[0], keys[-1]
    # Summa av delar i stället för nästlade if: ffmpeg har en gräns för hur djupt ett uttryck får gå.
    terms = [f"lt(t,{first_t:.3f})*{first_x}"]
    for (a, xa), (b, xb) in zip(keys, keys[1:]):
        if b <= a:
            continue
        terms.append(f"gte(t,{a:.3f})*lt(t,{b:.3f})*({xa}+({xb - xa})*(t-{a:.3f})/{b - a:.3f})")
    terms.append(f"gte(t,{last_t:.3f})*{last_x}")
    return "+".join(terms)
