"""Fas 5, A9: läget face följer ansiktet (track, smooth, crop_x_expr och clipper)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from clipsmith.rendering import clipper, face
from clipsmith.rendering.clipper import _build_ffmpeg_cmd
from clipsmith.settings import ReframeConfig

pytestmark = pytest.mark.unit

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg saknas")


def _x_at(expr: str, t: float) -> float:
    """Räknar ffmpeg-uttrycket i Python. Det använder bara lt, gte och räknesätt."""
    return float(
        eval(expr, {"lt": lambda a, b: float(a < b), "gte": lambda a, b: float(a >= b), "t": t})  # noqa: S307
    )


# ── smooth ────────────────────────────────────────────────────────────────────


def test_smooth_removes_a_single_outlier() -> None:
    points = [(i * 0.2, 0.5) for i in range(10)]
    points[5] = (1.0, 0.9)
    assert all(abs(x - 0.5) < 1e-9 for _, x in face.smooth(points))


def test_smooth_keeps_small_jitter_still() -> None:
    points = [(i * 0.2, 0.5 + (0.01 if i % 2 else -0.01)) for i in range(20)]
    xs = {round(x, 6) for _, x in face.smooth(points)}
    assert len(xs) == 1


def test_smooth_follows_a_real_move() -> None:
    points = [(i * 0.2, 0.3 if i < 15 else 0.7) for i in range(30)]
    out = face.smooth(points)
    assert len(out) == len(points)
    assert out[0][1] == pytest.approx(0.3)
    assert out[-1][1] == pytest.approx(0.7)


def test_smooth_empty() -> None:
    assert face.smooth([]) == []


# ── crop_x_expr ───────────────────────────────────────────────────────────────


def test_crop_x_expr_without_points_is_the_middle() -> None:
    assert _x_at(face.crop_x_expr([], 1920, 606, 0.0), 1.0) == (1920 - 606) // 2


def test_crop_x_expr_is_piecewise_linear_from_t0() -> None:
    # Källans tid 10-12 s, filtret börjar vid 10 s. Ansiktet går från 0.25 till 0.75.
    expr = face.crop_x_expr([(10.0, 0.25), (12.0, 0.75)], 1920, 606, 10.0)
    assert _x_at(expr, 0.0) == pytest.approx(0.25 * 1920 - 303)
    assert _x_at(expr, 1.0) == pytest.approx(0.5 * 1920 - 303)
    assert _x_at(expr, 2.0) == pytest.approx(0.75 * 1920 - 303)
    assert _x_at(expr, 5.0) == pytest.approx(0.75 * 1920 - 303)  # efter sista: den sista


def test_crop_x_expr_stays_inside_the_picture() -> None:
    expr = face.crop_x_expr([(0.0, 0.0), (1.0, 1.0)], 1920, 606, 0.0)
    assert _x_at(expr, 0.0) == 0
    assert _x_at(expr, 1.0) == 1920 - 606


# ── track (falsk detektor) ────────────────────────────────────────────────────


def _testvideo(path: Path, size: str = "640x360", seconds: float = 2.0) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=black:s={size}:r=25:d={seconds}",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "4",
            str(path),
        ],
        check=True,
    )
    return path


class _MovingFace:
    """Falsk Haar-detektor: varje anrop ger en ruta längre till höger, och en liten ruta till vänster."""

    def __init__(self) -> None:
        self.calls = 0

    def detectMultiScale(self, gray, **_kw):  # noqa: N802 — samma namn som cv2
        x = 40 + 20 * self.calls
        self.calls += 1
        return np.array([[x, 50, 60, 60], [0, 0, 10, 10]])


@needs_ffmpeg
def test_track_follows_the_biggest_face(tmp_path, monkeypatch) -> None:
    pytest.importorskip("cv2")
    video = _testvideo(tmp_path / "in.mp4")
    fake = _MovingFace()
    monkeypatch.setattr(face.detect, "_cascade", lambda: fake)
    points = face.track(video, 0.4, 1.4)
    assert len(points) == 6  # var 0,2 s
    assert points[0][0] == pytest.approx(0.4, abs=0.05)
    xs = [x for _, x in points]
    assert xs == sorted(xs) and xs[-1] > xs[0]  # följer rutan som flyttas
    assert all(0 < x < 1 for x in xs)


def test_track_without_cv2_is_empty(tmp_path, monkeypatch) -> None:
    def no_cv2():
        raise RuntimeError("opencv-python-headless is required")

    monkeypatch.setattr(face.detect, "_cascade", no_cv2)
    assert face.track(tmp_path / "saknas.mp4", 0.0, 1.0) == []


def test_track_on_a_missing_file_is_empty(tmp_path) -> None:
    pytest.importorskip("cv2")
    assert face.track(tmp_path / "saknas.mp4", 0.0, 1.0) == []


# ── clipper med läget face ────────────────────────────────────────────────────


def _vf(cmd: list[str]) -> str:
    return cmd[cmd.index("-vf") + 1]


def test_face_without_points_is_the_center_crop(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(clipper.face, "track", lambda *a, **k: [])
    cmd = _build_ffmpeg_cmd(
        tmp_path / "in.mp4", 1.0, 3.0, None, ReframeConfig(mode="face"), tmp_path / "o.mp4"
    )
    assert _vf(cmd).startswith("crop=ih*9/16:ih,scale=1080:1920")


def test_other_modes_never_track(tmp_path, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("track ska bara köras för face")

    monkeypatch.setattr(clipper.face, "track", boom)
    for mode in ("center", "fit", "zoom", "none", "stacked"):
        _build_ffmpeg_cmd(
            tmp_path / "in.mp4", 0.0, 1.0, None, ReframeConfig(mode=mode), tmp_path / "o.mp4"
        )  # type: ignore[arg-type]


@needs_ffmpeg
def test_face_crop_follows_the_face_and_ffmpeg_runs_it(tmp_path, monkeypatch) -> None:
    pytest.importorskip("cv2")
    # Svart video med en vit ruta vid x 440-520 (mitt 480 = 0.75 av 640).
    video = tmp_path / "in.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=640x360:r=25:d=3",
            "-vf",
            "drawbox=x=440:y=100:w=80:h=160:color=white:t=fill",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "4",
            str(video),
        ],
        check=True,
    )
    # Ansiktet rör sig: vänster i början, vid rutan från 1,5 s.
    monkeypatch.setattr(
        clipper.face, "track", lambda *a, **k: [(1.0, 0.3), (1.4, 0.3), (1.5, 0.75), (3.0, 0.75)]
    )
    monkeypatch.setattr(clipper.face, "smooth", lambda points, **_k: points)
    out = tmp_path / "o.mp4"
    cmd = _build_ffmpeg_cmd(video, 1.0, 3.0, None, ReframeConfig(mode="face"), out)
    assert "crop=" in _vf(cmd) and "lt(t," in _vf(cmd)
    subprocess.run(cmd, check=True, capture_output=True)
    png = tmp_path / "f.png"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", "1.5", "-i", str(out), "-frames:v", "1", str(png)],
        check=True,
    )
    import cv2

    frame = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    assert frame.shape == (1920, 1080)
    cols = np.where(frame[960] > 128)[0]
    assert len(cols) > 0
    assert abs((cols[0] + cols[-1]) / 2 - 540) < 30  # rutan står i mitten


# ── typical ───────────────────────────────────────────────────────────────────


@needs_ffmpeg
def test_typical_opens_the_video_once_and_sees_the_same_frames(tmp_path, monkeypatch) -> None:
    import cv2
    from statistics import median

    video = tmp_path / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6", "-g", "60",
         "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )  # fmt: skip
    times = [1 + 4 * (i + 0.5) / face.SAMPLES for i in range(face.SAMPLES)]
    expected = []
    for t in times:  # en egen öppning per stickprov
        cap = cv2.VideoCapture(str(video))
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        while cap.grab() and cap.get(cv2.CAP_PROP_POS_MSEC) / 1000 + 1e-3 < t:
            pass
        expected.append(float(cap.retrieve()[1].mean()))
        cap.release()
    opened, real = [], cv2.VideoCapture
    monkeypatch.setattr(cv2, "VideoCapture", lambda name: opened.append(name) or real(name))
    monkeypatch.setattr(face.detect, "_cascade", lambda: None)
    seen = []
    monkeypatch.setattr(
        face, "_face", lambda frame, _: seen.append(float(frame.mean())) or (seen[-1],) * 3
    )
    assert face.typical(video, 1.0, 5.0) == (median(expected),) * 3
    assert seen == expected and len(set(seen)) > 1
    assert len(opened) == 1


def test_every_search_has_its_own_detector() -> None:
    """Två sökningar samtidigt med samma CascadeClassifier ger fel ansikten."""
    assert face.detect._cascade() is not face.detect._cascade()
