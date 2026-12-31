"""Clip cutter: ffmpeg trim → 9:16 reframe → burned ASS captions."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess  # nosec B403
import sys
import unicodedata
from pathlib import Path

from . import detect, face
from .captions import _write_ass
from ..models.transcript import Transcript
from ..selection.selector import PickResult
from ..settings import AppConfig, ReframeConfig

log = logging.getLogger(__name__)


def _find_ffmpeg() -> str:
    """Return path to ffmpeg: bundled copy next to exe, or fall back to PATH."""
    bundled = Path(sys.executable).parent / "ffmpeg.exe"
    if bundled.exists():
        return str(bundled)
    path = shutil.which("ffmpeg")
    if path is None:
        raise RuntimeError("ffmpeg not found on PATH")
    return path


def cut_all_clips(
    mp4_path: Path,
    transcript: Transcript,
    picks: list[PickResult],
    out_dir: Path,
    config: AppConfig,
) -> list[Path]:
    """Cut, reframe, and caption every accepted pick. Returns paths of created files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Path] = []
    rects = config.reframe.webcam_rects or []
    for i, pr in enumerate(picks, 1):
        slug = _title_slug(pr.pick.title_es)
        out_path = out_dir / f"clip_{i:02d}_{slug}.mp4"
        clip_config = config
        if len(rects) > 1 and config.reframe.mode != "none":
            pr.webcam_rect = _choose_rect(mp4_path, pr, i, rects)
            reframe = config.reframe.model_copy(update={"webcam_rect": pr.webcam_rect})
            clip_config = config.model_copy(update={"reframe": reframe})
        results.append(_cut_one(mp4_path, transcript, pr, i, out_path, clip_config))
    return results


def _choose_rect(mp4_path: Path, pr: PickResult, index: int, rects: list[list[int]]) -> list[int]:
    try:
        rect, hits = detect.choose_webcam_rect(
            mp4_path, pr.pick.start_offset_s, pr.pick.end_offset_s, rects
        )
    except (ImportError, RuntimeError) as exc:  # no OpenCV or no cascade: keep the default
        log.warning("clip %d: webcam choice skipped (%s), using %s", index, exc, rects[0])
        return list(rects[0])
    log.info("clip %d: webcam rect %s  (faces per rect %s)", index, rect, hits)
    return rect


def _cut_one(
    mp4_path: Path,
    transcript: Transcript,
    pr: PickResult,
    index: int,
    out_path: Path,
    config: AppConfig,
) -> Path:
    start = pr.pick.start_offset_s
    end = pr.pick.end_offset_s

    ass_path: Path | None = None
    if config.caption.enabled:
        ass_path = out_path.with_suffix(".ass")
        _write_ass(transcript, start, end, config.caption, ass_path, config.reframe)

    reframe = split_reframe(config.reframe, mp4_path, start, end)
    cmd = _build_ffmpeg_cmd(mp4_path, start, end, ass_path, reframe, out_path)
    log.info("clip %d  [%.1f-%.1fs]  ->  %s", index, start, end, out_path.name)
    log.debug("ffmpeg: %s", " ".join(cmd))

    try:
        result = subprocess.run(cmd, capture_output=True, text=True)  # nosec B603 — cmd built internally by _build_ffmpeg_cmd
    except FileNotFoundError:
        raise RuntimeError(
            "ffmpeg not found. Place ffmpeg.exe next to clipsmith.exe or add it to PATH."
        )
    if result.returncode != 0:
        log.error("ffmpeg stderr:\n%s", result.stderr[-2000:])
        raise RuntimeError(f"ffmpeg failed for clip {index} ({out_path.name})")
    return out_path


def _build_ffmpeg_cmd(
    mp4_path: Path,
    start: float,
    end: float,
    ass_path: Path | None,
    reframe: ReframeConfig,
    out_path: Path,
    face_points: face.Points | None = None,
) -> list[str]:
    cmd = [
        _find_ffmpeg(),
        "-y",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(mp4_path),
        "-t",
        f"{end - start:.3f}",
    ]
    if reframe.mode == "none" and ass_path is None:
        cmd += ["-c:v", "copy", "-c:a", "copy"]
    elif reframe.mode == "stacked":
        cmd += _stacked_encode_args(reframe, ass_path)
    else:
        face_crop = (
            _face_crop(mp4_path, start, end, face_points) if reframe.mode == "face" else None
        )
        vf = _video_filter(reframe, ass_path, face_crop)
        cmd += [
            "-vf",
            vf,
            *_video_encode_args(reframe),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
        ]
    cmd += ["-movflags", "+faststart", str(out_path)]
    return cmd


def _face_crop(
    mp4_path: Path, start: float, end: float, points: face.Points | None = None
) -> str | None:
    """9:16-beskärning vars x följer ansiktet. None (mittbeskärning) utan cv2 eller ansikte. points: färdiga
    utjämnade punkter, till exempel över hela klippet när bara en del renderas; annars spåras start-end."""
    if points is None:
        points = face.smooth(face.track(mp4_path, start, end))
    dims = face.size(mp4_path) if points else None
    if dims is None:
        return None
    src_w, src_h = dims
    crop_w = src_h * 9 // 16 // 2 * 2
    if crop_w > src_w:
        return None
    x = face.crop_x_expr(points, src_w, crop_w, start)
    return f"crop={crop_w}:{src_h}:'{x}':0,scale=1080:1920:flags=lanczos"


# zoom: the picture's top edge. Its bottom (ZOOM_TOP + 1000) leaves one caption line (about 110 px)
# above the bottom safe zone (20 %, y 1536), where the captions stand.
ZOOM_TOP = 416
# square: the 1080x1080 picture's top edge, centred in 1920 (420 + 1080 + 420).
SQUARE_TOP = 420
# split: the picture is 1080x960 from the top edge and ends here. The background video stands below.
SPLIT_SEAM = 960
# split's default box: the detected face (forehead to chin) is this share of the box's height, measured
# on a clip where the box should be 74 % of the source. Its middle stands FACE_Y down in the box.
FACE_SHARE, FACE_Y = 0.278, 0.36
SPLIT_MIN = 0.6  # a smaller share of the source's height gives a blurry picture


def split_rect(rect: list[int] | None) -> list[int] | None:
    """split: the box, only when it is 9:8 (2 % and two rounded pixels off at most). A box drawn for
    another layout would cut away the face, so None gives the default box."""
    _, _, w, h = rect or (0, 0, 0, 0)
    nine_to_eight = abs(w - h * 9 / 8) <= 0.02 * w + 2
    return rect if h > 0 and nine_to_eight else None


def split_box(width: int, height: int, found: face.Face | None) -> list[int]:
    """split: the default 9:8 box in the source, in proportion to the face. No face: as big as possible
    in the middle."""
    w, h = min(width, height * 9 // 8) // 2 * 2, min(height, width * 8 // 9) // 2 * 2
    if found is None:
        return [(width - w) // 4 * 2, (height - h) // 2, w, h]
    x, y, tall = found
    h = min(h, round(height * max(tall / FACE_SHARE, SPLIT_MIN))) // 2 * 2
    w = min(w, h * 9 // 8) // 2 * 2
    left, top = round(x * width - w / 2), round(y * height - FACE_Y * h)
    return [
        min(max(left, 0), width - w) // 2 * 2,
        min(max(top, 0), height - h) // 2 * 2,
        w,
        h,
    ]


def split_reframe(reframe: ReframeConfig, video: Path, start: float, end: float) -> ReframeConfig:
    """split without a 9:8 box: the default box around the face between start and end. Else unchanged."""
    if reframe.mode != "split" or split_rect(reframe.gameplay_rect):
        return reframe
    dims = face.size(video)
    box = split_box(*dims, face.typical(video, start, end)) if dims else None
    return reframe.model_copy(update={"gameplay_rect": box})


def _video_filter(
    reframe: ReframeConfig, ass_path: Path | None, face_crop: str | None = None
) -> str:
    parts: list[str] = []

    if reframe.mode == "fit":
        # The whole picture, 1080 wide and centred, over a blurred copy of itself that fills 9:16.
        # The copy is blurred at a quarter size, which is much faster and looks the same.
        parts.append(
            "split[fit_bg][fit_fg];"
            "[fit_bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
            "boxblur=10:2,scale=1080:1920:flags=bilinear[fit_blur];"
            "[fit_fg]scale=1080:-2:flags=lanczos[fit_pic];"
            "[fit_blur][fit_pic]overlay=(W-w)/2:(H-h)/2"
        )
    elif reframe.mode == "zoom":
        # The picture 1000 px high with the sides cut to 1080 (about 60 % of a 16:9 width), on black.
        # The title stands on the black above it, the captions on the black below it.
        parts.append(
            "scale=1080:1000:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1000,"
            f"pad=1080:1920:0:{ZOOM_TOP}:black"
        )
    elif reframe.mode == "square":
        # A centred square of the source, on black. The title stands above it, the captions in its middle.
        parts.append(
            "crop=min(iw\\,ih):min(iw\\,ih),scale=1080:1080:flags=lanczos,"
            f"pad=1080:1920:0:{SQUARE_TOP}:black"
        )
    elif reframe.mode == "split":
        # A 9:8 picture. The lower half stays black: campaign.finish puts the background there.
        # Without a box (split_reframe finds the face): as big as possible in the middle.
        crop = "min(iw\\,ih*9/8):min(ih\\,iw*8/9)"
        if rect := split_rect(reframe.gameplay_rect):
            x, y, w, h = rect
            crop = f"{w}:{h}:{x}:{y}"
        size = f"1080:{SPLIT_SEAM}"
        parts.append(
            f"crop={crop},scale={size}:force_original_aspect_ratio=increase:flags=lanczos,crop={size},"
            "pad=1080:1920:0:0:black"
        )
    elif reframe.mode == "webcam" and reframe.webcam_rect:
        # Only the camera, covering 9:16: the same is cut on both sides, and nothing is stretched.
        x, y, w, h = reframe.webcam_rect
        parts.append(
            f"crop={w}:{h}:{x}:{y},"
            "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920"
        )
    elif reframe.mode == "face" and face_crop:
        parts.append(face_crop)
    elif reframe.mode != "none":
        parts.append("crop=ih*9/16:ih,scale=1080:1920:flags=lanczos")

    if ass_path is not None:
        ass_str = str(ass_path).replace("\\", "/").replace(":", "\\:")
        parts.append(f"subtitles='{ass_str}'")

    return ",".join(parts)


def _stacked_filter_complex(reframe: ReframeConfig, ass_path: Path | None) -> str:
    # Even: two odd heights have one chroma row too many in yuv420p, and vstack writes outside the picture.
    top_h = int(1920 * reframe.split_ratio) // 2 * 2
    bot_h = 1920 - top_h

    if not reframe.webcam_rect:
        log.warning("reframe.webcam_rect not set — using the whole picture for the top panel")

    def panel(rect: list[int] | None, height: int) -> str:
        # Covers the panel: the same is cut on both sides, and nothing is stretched. No rect: the whole source.
        crop = "crop={2}:{3}:{0}:{1},".format(*rect) if rect else ""
        size = f"1080:{height}"
        cover = "force_original_aspect_ratio=increase:flags=lanczos"
        return f"[0:v]{crop}scale={size}:{cover},crop={size}"

    top = f"{panel(reframe.webcam_rect, top_h)}[top]"
    bot = f"{panel(reframe.gameplay_rect, bot_h)}[bot]"

    if ass_path is not None:
        ass_str = str(ass_path).replace("\\", "/").replace(":", "\\:")
        stack = f"[top][bot]vstack,subtitles='{ass_str}'[out]"
    else:
        stack = "[top][bot]vstack[out]"

    return ";".join([top, bot, stack])


def _video_encode_args(reframe: ReframeConfig) -> list[str]:
    """The video encoder's arguments: reframe.video_args, or libx264 crf 23 as clipsmith has it."""
    if reframe.video_args is not None:
        return list(reframe.video_args)
    return ["-c:v", "libx264", "-threads", "4", "-preset", "fast", "-crf", "23"]  # högst 4 kärnor


def _stacked_encode_args(reframe: ReframeConfig, ass_path: Path | None) -> list[str]:
    fc = _stacked_filter_complex(reframe, ass_path)
    return [
        "-filter_complex",
        fc,
        "-map",
        "[out]",
        "-map",
        "0:a",
        *_video_encode_args(reframe),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
    ]


def _title_slug(title: str) -> str:
    """Filesystem-safe ASCII slug from a Spanish clip title."""
    normalized = unicodedata.normalize("NFKD", title)
    ascii_only = "".join(c for c in normalized if not unicodedata.combining(c))
    slug = ascii_only.lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "_", slug)
    return slug.strip("_-")[:40] or "clip"
