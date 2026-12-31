"""Tests for rendering.clipper — slug generation and video filter construction."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from clipsmith.rendering import face
from clipsmith.rendering.clipper import (
    SQUARE_TOP,
    ZOOM_TOP,
    _build_ffmpeg_cmd,
    _stacked_filter_complex,
    _title_slug,
    _video_filter,
    split_box,
    split_rect,
    split_reframe,
)
from clipsmith.settings import ReframeConfig


# ── _title_slug ───────────────────────────────────────────────────────────────


def test_slug_strips_accents() -> None:
    assert _title_slug("Reacción épica") == "reaccion_epica"


def test_slug_removes_punctuation() -> None:
    assert _title_slug("¡Qué bueno!") == "que_bueno"


def test_slug_lowercases() -> None:
    assert _title_slug("MOMENTO") == "momento"


def test_slug_truncates_to_40() -> None:
    assert len(_title_slug("a" * 60)) == 40


def test_slug_fallback_empty() -> None:
    assert _title_slug("!!!") == "clip"


def test_slug_spaces_become_underscores() -> None:
    assert _title_slug("hola mundo") == "hola_mundo"


# ── _video_filter ─────────────────────────────────────────────────────────────


def test_video_filter_center(tmp_path: object) -> None:
    ass = Path(str(tmp_path)) / "sub.ass"  # type: ignore[arg-type]
    vf = _video_filter(ReframeConfig(mode="center"), ass)
    assert "crop=ih*9/16:ih" in vf
    assert "scale=1080:1920" in vf
    assert "subtitles=" in vf


def test_video_filter_webcam(tmp_path: object) -> None:
    ass = Path(str(tmp_path)) / "sub.ass"  # type: ignore[arg-type]
    reframe = ReframeConfig(mode="webcam", webcam_rect=[100, 200, 400, 711])
    vf = _video_filter(reframe, ass)
    assert "crop=400:711:100:200" in vf
    # covers 9:16 and cuts the same on both sides, so the picture is never stretched
    assert "scale=1080:1920:force_original_aspect_ratio=increase" in vf
    assert ",crop=1080:1920," in vf


def test_video_filter_webcam_no_rect_falls_back_to_center(tmp_path: object) -> None:
    ass = Path(str(tmp_path)) / "sub.ass"  # type: ignore[arg-type]
    vf = _video_filter(ReframeConfig(mode="webcam", webcam_rect=None), ass)
    assert "crop=ih*9/16:ih" in vf


def test_video_filter_escapes_windows_path(tmp_path: object) -> None:
    ass = Path(str(tmp_path)) / "sub.ass"  # type: ignore[arg-type]
    vf = _video_filter(ReframeConfig(mode="center"), ass)
    assert "\\" not in vf.split("subtitles=")[1].replace("\\:", "")


def test_video_filter_no_captions_center() -> None:
    vf = _video_filter(ReframeConfig(mode="center"), None)
    assert "crop=ih*9/16:ih" in vf
    assert "subtitles=" not in vf


def test_video_filter_captions_no_reframe(tmp_path: Path) -> None:
    ass = tmp_path / "sub.ass"
    vf = _video_filter(ReframeConfig(mode="none"), ass)
    assert "subtitles=" in vf
    assert "crop=" not in vf


def test_video_filter_none_mode_no_captions() -> None:
    vf = _video_filter(ReframeConfig(mode="none"), None)
    assert vf == ""


# ── _build_ffmpeg_cmd ─────────────────────────────────────────────────────────


def test_ffmpeg_cmd_stream_copy_when_no_reframe_no_captions(tmp_path: Path) -> None:
    mp4 = tmp_path / "v.mp4"
    out = tmp_path / "clip.mp4"
    cmd = _build_ffmpeg_cmd(mp4, 10.0, 40.0, None, ReframeConfig(mode="none"), out)
    assert "-c:v" in cmd
    assert "copy" in cmd
    assert "libx264" not in cmd


def test_ffmpeg_cmd_reencode_when_reframe_enabled(tmp_path: Path) -> None:
    mp4 = tmp_path / "v.mp4"
    out = tmp_path / "clip.mp4"
    cmd = _build_ffmpeg_cmd(mp4, 10.0, 40.0, None, ReframeConfig(mode="center"), out)
    assert "libx264" in cmd
    assert "-vf" in cmd


def test_ffmpeg_cmd_reencode_when_captions_enabled(tmp_path: Path) -> None:
    mp4 = tmp_path / "v.mp4"
    ass = tmp_path / "sub.ass"
    out = tmp_path / "clip.mp4"
    cmd = _build_ffmpeg_cmd(mp4, 10.0, 40.0, ass, ReframeConfig(mode="none"), out)
    assert "libx264" in cmd
    assert "-vf" in cmd


# ── _stacked_filter_complex ───────────────────────────────────────────────────


def _stacked_cfg(**kw) -> ReframeConfig:
    return ReframeConfig(mode="stacked", **kw)


def test_stacked_filter_both_rects() -> None:
    cfg = _stacked_cfg(webcam_rect=[100, 50, 400, 300], gameplay_rect=[0, 0, 1920, 1080])
    fc = _stacked_filter_complex(cfg, None)
    assert "crop=400:300:100:50" in fc
    assert "crop=1920:1080:0:0" in fc
    assert "vstack" in fc
    assert "[out]" in fc


def test_stacked_filter_without_rects_covers_the_panels_with_the_whole_source() -> None:
    top, bottom, _ = _stacked_filter_complex(_stacked_cfg(split_ratio=0.41), None).split(";")
    # increase and a centred crop: nothing is stretched
    cover = "[0:v]scale=1080:{0}:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:{0}"
    assert top == cover.format(786) + "[top]"
    assert bottom == cover.format(1134) + "[bot]"


@pytest.mark.parametrize("percent", range(25, 61))
def test_stacked_panels_have_even_heights_that_fill_the_picture(percent: int) -> None:
    # Two odd heights in yuv420p have 961 chroma rows together, and vstack writes outside the 960 it has.
    fc = _stacked_filter_complex(_stacked_cfg(split_ratio=percent / 100), None)
    heights = [int(h) for h in re.findall(r"scale=1080:(\d+)", fc)]
    assert sum(heights) == 1920 and [h % 2 for h in heights] == [0, 0]


def test_stacked_filter_covers_the_panel_with_the_rect() -> None:
    cfg = _stacked_cfg(webcam_rect=[0, 0, 400, 300], gameplay_rect=[10, 20, 243, 432])
    top, bottom, _ = _stacked_filter_complex(cfg, None).split(";")
    assert top.startswith(
        "[0:v]crop=400:300:0:0,scale=1080:768:force_original_aspect_ratio=increase"
    )
    assert bottom.startswith(
        "[0:v]crop=243:432:10:20,scale=1080:1152:force_original_aspect_ratio=increase"
    )


def test_stacked_filter_split_ratio_pixel_heights() -> None:
    cfg = _stacked_cfg(split_ratio=0.4)
    fc = _stacked_filter_complex(cfg, None)
    assert "scale=1080:768" in fc  # int(1920 * 0.4) = 768
    assert "scale=1080:1152" in fc  # 1920 - 768 = 1152


def test_stacked_filter_captions_after_vstack(tmp_path: Path) -> None:
    ass = tmp_path / "sub.ass"
    cfg = _stacked_cfg()
    fc = _stacked_filter_complex(cfg, ass)
    last_chain = fc.split(";")[-1]
    assert "vstack" in last_chain
    assert "subtitles=" in last_chain


def test_stacked_filter_no_captions() -> None:
    cfg = _stacked_cfg()
    fc = _stacked_filter_complex(cfg, None)
    assert "subtitles=" not in fc
    assert "[out]" in fc


def test_ffmpeg_cmd_stacked_uses_filter_complex(tmp_path: Path) -> None:
    mp4 = tmp_path / "v.mp4"
    out = tmp_path / "clip.mp4"
    cmd = _build_ffmpeg_cmd(mp4, 10.0, 40.0, None, _stacked_cfg(), out)
    assert "-filter_complex" in cmd
    assert "-vf" not in cmd
    assert "libx264" in cmd


def test_ffmpeg_cmd_stacked_maps_audio(tmp_path: Path) -> None:
    mp4 = tmp_path / "v.mp4"
    out = tmp_path / "clip.mp4"
    cmd = _build_ffmpeg_cmd(mp4, 10.0, 40.0, None, _stacked_cfg(), out)
    assert "0:a" in cmd
    assert cmd.count("-map") >= 2


def test_video_filter_fit_shows_the_whole_picture_on_a_blurred_background(tmp_path: object) -> None:
    # fit: the whole 16:9 picture, 1080 wide, centred over a blurred copy that fills 9:16. No centre crop.
    ass = Path(str(tmp_path)) / "sub.ass"  # type: ignore[arg-type]
    vf = _video_filter(ReframeConfig(mode="fit"), ass)
    assert "crop=ih*9/16:ih" not in vf
    assert "boxblur" in vf
    assert "scale=1080:-2" in vf
    assert "overlay=(W-w)/2:(H-h)/2" in vf
    assert vf.index("overlay") < vf.index("subtitles=")  # captions on top of the finished frame


def test_video_filter_fit_without_captions() -> None:
    vf = _video_filter(ReframeConfig(mode="fit"), None)
    assert "subtitles" not in vf and "overlay=(W-w)/2:(H-h)/2" in vf


def test_video_filter_zoom_crops_a_1000_high_picture_onto_black() -> None:
    # zoom: the picture 1000 px high with the sides cut to 1080, on black, with room for the
    # title above it and the captions below it. Any aspect ratio fills 1080x1000 (no too-narrow crop).
    vf = _video_filter(ReframeConfig(mode="zoom"), None)
    assert "scale=1080:1000:force_original_aspect_ratio=increase" in vf
    assert "crop=1080:1000" in vf
    assert f"pad=1080:1920:0:{ZOOM_TOP}:black" in vf
    assert "boxblur" not in vf and "crop=ih*9/16:ih" not in vf


def test_zoom_leaves_the_bottom_safe_zone_for_the_captions() -> None:
    # The captions stand on the black under the picture, above TikTok's bottom 20 %.
    assert 1920 * 0.07 < ZOOM_TOP and ZOOM_TOP + 1000 + 100 <= 1920 * 0.80


def test_video_filter_square_crops_a_centred_square_onto_black() -> None:
    # square: a centred square of side min(width, height), 1080x1080, from y 420 to 1500 on black.
    vf = _video_filter(ReframeConfig(mode="square"), None)
    assert vf.startswith("crop=min(iw\\,ih):min(iw\\,ih),scale=1080:1080:flags=lanczos,")
    assert f"pad=1080:1920:0:{SQUARE_TOP}:black" in vf
    assert SQUARE_TOP == 420 and SQUARE_TOP + 1080 == 1500


def test_video_filter_split_fills_the_upper_half_from_edge_to_edge() -> None:
    # split: 1080x960 from y 0 to 960. The lower half stays black, the background video comes later.
    end = (
        "scale=1080:960:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:960,"
        "pad=1080:1920:0:0:black"
    )
    default = _video_filter(ReframeConfig(mode="split"), None)
    assert default == f"crop=min(iw\\,ih*9/8):min(ih\\,iw*8/9),{end}"
    own = _video_filter(ReframeConfig(mode="split", gameplay_rect=[10, 20, 900, 800]), None)
    assert own == f"crop=900:800:10:20,{end}"
    for other in ([0, 0, 1080, 1152], [0, 0, 1920, 1080], [0, 0, 800, 400], [0, 0, 0, 0]):
        vf = _video_filter(ReframeConfig(mode="split", gameplay_rect=other), None)
        assert vf == default  # drawn for another layout


def test_split_rect_takes_a_9_to_8_box_with_a_small_tolerance() -> None:
    for good in ([0, 0, 1214, 1080], [5, 5, 1215, 1080], [0, 0, 901, 800]):
        assert split_rect(good) == good
    for bad in (None, [0, 0, 1440, 720], [0, 0, 720, 720], [0, 0, 0, 0]):
        assert split_rect(bad) is None


def test_split_box_without_a_face_is_as_big_as_possible_in_the_middle() -> None:
    assert split_box(1920, 1080, None) == [352, 0, 1214, 1080]
    assert split_box(1080, 1920, None) == [0, 480, 1080, 960]  # narrower than 9:8: the whole width


@pytest.mark.parametrize(
    ("found", "box"),
    [
        ((0.494, 0.2875, 0.2056), [500, 22, 896, 798]),  # the clip the share is measured on: 74 %
        ((0.5, 0.5, 0.05), [596, 306, 728, 648]),  # a small face: never below 60 %
        ((0.5, 0.5, 0.5), [352, 0, 1214, 1080]),  # a big face: the whole height
        ((0.02, 0.02, 0.2056), [0, 0, 896, 798]),  # near the edges: inside the source
        ((0.98, 0.98, 0.2056), [1024, 282, 896, 798]),
    ],
)
def test_split_box_follows_the_size_and_the_place_of_the_face(found, box) -> None:
    assert split_box(1920, 1080, found) == box
    assert split_rect(box) == box


def test_only_split_looks_for_a_face(monkeypatch, tmp_path: Path) -> None:
    asked = []
    monkeypatch.setattr(face, "size", lambda video: (1920, 1080))
    monkeypatch.setattr(face, "typical", lambda *a: asked.append(a) or (0.55, 0.5, 0.5))
    for mode in ("center", "stacked", "zoom", "square", "fit", "face", "none"):
        old = ReframeConfig(mode=mode)
        assert split_reframe(old, tmp_path / "v.mp4", 1.0, 5.0) is old
    own = ReframeConfig(mode="split", gameplay_rect=[10, 20, 900, 800])
    assert split_reframe(own, tmp_path / "v.mp4", 1.0, 5.0) is own and asked == []
    new = split_reframe(ReframeConfig(mode="split"), tmp_path / "v.mp4", 1.0, 5.0)
    assert new.gameplay_rect == [448, 0, 1214, 1080] and asked == [(tmp_path / "v.mp4", 1.0, 5.0)]


def test_ffmpeg_cmd_libx264_uses_at_most_4_threads(tmp_path: Path) -> None:
    # Högst 4 kärnor, så att datorn går att använda medan klippen görs.
    mp4 = tmp_path / "v.mp4"
    out = tmp_path / "clip.mp4"
    for reframe in (ReframeConfig(mode="center"), _stacked_cfg()):
        cmd = _build_ffmpeg_cmd(mp4, 10.0, 40.0, None, reframe, out)
        assert cmd[cmd.index("libx264") + 1 : cmd.index("libx264") + 3] == ["-threads", "4"]


TODAY_VIDEO_ARGS = ["-c:v", "libx264", "-threads", "4", "-preset", "fast", "-crf", "23"]


def _video_part(cmd: list[str]) -> list[str]:
    start = cmd.index("-c:v")
    return cmd[start : cmd.index("-c:a")]


def test_video_args_none_gives_todays_encoder(tmp_path: Path) -> None:
    for reframe in (ReframeConfig(mode="center"), _stacked_cfg()):
        cmd = _build_ffmpeg_cmd(tmp_path / "v.mp4", 10.0, 40.0, None, reframe, tmp_path / "c.mp4")
        assert _video_part(cmd) == TODAY_VIDEO_ARGS
        assert cmd[cmd.index("-c:a") : cmd.index("-c:a") + 4] == ["-c:a", "aac", "-b:a", "128k"]


def test_video_args_replace_only_the_video_encoder(tmp_path: Path) -> None:
    args = ["-c:v", "h264_videotoolbox", "-b:v", "20M"]
    for mode in ("center", "stacked"):
        today = _build_ffmpeg_cmd(
            tmp_path / "v.mp4", 10.0, 40.0, None, ReframeConfig(mode=mode), tmp_path / "c.mp4"
        )
        cmd = _build_ffmpeg_cmd(
            tmp_path / "v.mp4",
            10.0,
            40.0,
            None,
            ReframeConfig(mode=mode, video_args=args),
            tmp_path / "c.mp4",
        )
        assert _video_part(cmd) == args
        assert "libx264" not in cmd
        start = today.index("-c:v")
        assert cmd == today[:start] + args + today[start + len(TODAY_VIDEO_ARGS) :]
