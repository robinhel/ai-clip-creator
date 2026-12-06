"""Rendera klippet ur receptet (campaign.recipe) med appens vanliga rendering.

Källan skärs mellan source.in och source.out: VOD:en med receptets layout som editor.reframe_clip gör, eller
råklippet som editor._trim. Sedan sätter finish_clip ihop bitarna (kept_pieces), bränner in undertexten och de
fria textlagren (recipe_ass) och ritar rubriken, kampanjtexten och overlayen som i dag. frame() ger en exakt
bildruta och peaks() ljudvågen till tidslinjen.
"""

from __future__ import annotations

import array
import dataclasses
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from clipsmith.rendering.clipper import _build_ffmpeg_cmd
from clipsmith.settings import ReframeConfig

from .config import Settings
from .editor import _trim
from .finish import finish_clip, mellanfil_args
from .media import need, probe, run
from .profile import Profile
from .recipe import headline, kept_pieces, output_words, source_path
from .recipe_ass import write_ass

FRAME_WINDOW_S = 0.2  # frame() renderar bara så mycket av klippet runt tiden t
PEAK_RATE = 8000  # ljudvågen läses i den här takten; mer behövs inte för några hundra staplar


def _reframe(recipe: dict, encoder: str) -> ReframeConfig:
    """Receptets layout som clipsmiths ReframeConfig: andelarna blir pixlar av källans storlek."""
    src, layout = recipe["source"], recipe["layout"]

    def px(rect: list[float] | None) -> list[int] | None:
        if not rect:
            return None
        x, y, w, h = rect
        return [
            round(x * src["width"]),
            round(y * src["height"]),
            round(w * src["width"]),
            round(h * src["height"]),
        ]

    return ReframeConfig(
        mode=layout["mode"],
        webcam_rect=px(layout.get("webcam")),
        gameplay_rect=px(layout.get("game")),
        split_ratio=layout.get("split", 0.4),
        video_args=mellanfil_args(encoder),
    )


def _profile(recipe: dict, profile: Profile) -> Profile:
    """Profilen som finish_clip får: utan kampanjtext eller overlay om receptet har tagit bort dem."""
    roles = {t.get("role") for t in recipe["tracks"]}
    changes: dict = {}
    if "campaign_text" not in roles:
        changes["text"] = ""
    if "campaign_overlay" not in roles:
        changes["overlay_file"] = None
    return dataclasses.replace(profile, **changes) if changes else profile


def _source(recipe: dict, settings: Settings) -> Path:
    path = source_path(recipe, settings)
    if path is None:
        raise ValueError(f"The source video is missing: {recipe['source']['file']}.")
    return path


def _render(
    recipe: dict,
    clip: dict,
    profile: Profile,
    settings: Settings,
    out: Path,
    pieces: list[tuple[float, float]],
    cold_open: bool,
    shift: float = 0.0,
) -> dict:
    """Rendera bitarna (tider från source.in) till out. shift: bitarnas början på det färdiga klippets
    tidslinje, så att undertexten följer med när bara en del renderas."""
    src = recipe["source"]
    path = _source(recipe, settings)
    first, last = min(a for a, _ in pieces), max(b for _, b in pieces)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".recipe-", dir=out.parent
    ) as tmp:  # punkt först, som editor._tmp
        base, ass, done = Path(tmp) / "base.mp4", Path(tmp) / "text.ass", Path(tmp) / "done.mp4"
        a, b = src["in"] + first, src["in"] + last
        if src["kind"] == "vod":
            run(_build_ffmpeg_cmd(path, a, b, None, _reframe(recipe, settings.encoder), base))
        else:
            _trim(path, base, a, b, settings.encoder)
        write_ass(
            recipe,
            output_words(recipe),
            ass,
            (recipe["format"]["width"], recipe["format"]["height"]),
            shift,
        )
        moved = [(round(x - first, 6), round(y - first, 6)) for x, y in pieces]
        cuts = recipe["cuts"]
        # borttagen början (timemap.plan via _plan_cuts): den enda tystnaden som börjar vid 0
        head = next(
            (c["end"] for c in cuts if c["start"] <= 0 and c.get("why") == "tystnad"), 0.0
        )
        plan = {
            "pieces": moved,
            "cold_open": cold_open,
            "silence_cut_s": round(
                sum(c["end"] - c["start"] for c in cuts if c.get("why") in ("paus", "tystnad"))
                - head,
                2,
            ),
            "head_cut_s": round(head, 2),
            "fillers_cut": sum(1 for c in cuts if c.get("why") == "utfyllnad"),
            "cold_open_s": round(moved[0][1] - moved[0][0], 3) if cold_open else 0.0,
        }
        manifest = finish_clip(
            base,
            done,
            _profile(recipe, profile),
            settings.root,
            settings.encoder,
            title=headline(recipe, clip) or "",
            subtitles=ass,
            plan=plan,
            frame=recipe["layout"]["mode"],
        )
        os.replace(done, out)
    return {**manifest, "source": str(path), "file": str(out)}


def render(recipe: dict, clip: dict, profile: Profile, settings: Settings, out: Path) -> dict:
    """Det färdiga klippet ur receptet till out, atomiskt. Manifestet som finish_clip ger, plus recipe_version."""
    manifest = _render(
        recipe, clip, profile, settings, out, kept_pieces(recipe), bool(recipe.get("cold_open"))
    )
    return {**manifest, "recipe_version": recipe["version"]}


def frame(
    recipe: dict,
    clip: dict,
    profile: Profile,
    settings: Settings,
    t: float,
    out_png: Path,
    size: tuple[int, int] | None = None,
) -> None:
    """Bildrutan vid tiden t på det färdiga klippet som PNG, i storleken size eller receptets format. Bara
    FRAME_WINDOW_S av klippet runt t renderas, med samma steg som render(), så att rutan blir densamma."""
    pieces, fps = kept_pieces(recipe), recipe["source"]["fps"]
    total = sum(b - a for a, b in pieces)
    t = (
        math.floor(min(max(0.0, t), total - 1 / fps) * fps + 1e-6) / fps
    )  # på en hel bildruta, före slutet
    at = 0.0
    for a, b in pieces:
        if t < at + (b - a) - 1e-6 or (a, b) == pieces[-1]:
            break
        at += b - a
    start = a + t - at
    # Biten börjar en stund före t: vid källans sista bildruta ger en bit som börjar på t ingen bild alls.
    before = min(start - a, FRAME_WINDOW_S / 2)
    width, height = size or (recipe["format"]["width"], recipe["format"]["height"])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="recipe-frame-") as tmp:
        clip_part = Path(tmp) / "part.mp4"
        # En halv bildruta extra före: -ss med tre decimaler kan annars hoppa över bitens första bildruta.
        lo = max(start - before - 0.5 / fps, -recipe["source"]["in"])
        _render(
            recipe,
            clip,
            profile,
            settings,
            clip_part,
            [(lo, min(b, start + FRAME_WINDOW_S))],
            False,
            shift=t - before,
        )
        run(
            [
                need("ffmpeg"),
                "-y",
                "-v",
                "error",
                "-i",
                str(clip_part),
                "-frames:v",
                "1",
                "-vf",
                f"select=eq(n\\,{round(before * fps)}),scale={width}:{height}:flags=lanczos",
                str(out_png),
            ]
        )


def peaks(path: Path, start: float, end: float, buckets: int) -> list[float]:
    """Ljudets toppar mellan start och end (källans tid) i buckets delar, 0-1. Utan ljud: nollor."""
    if buckets < 1 or end <= start:
        raise ValueError("The waveform needs an end after the start and at least one bucket.")
    if not probe(path)["has_audio"]:
        return [0.0] * buckets
    result = subprocess.run(
        [
            need("ffmpeg"),
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{end - start:.3f}",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(PEAK_RATE),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg could not read the sound:\n{result.stderr.decode(errors='replace')[-1500:]}"
        )
    samples = array.array("h", result.stdout[: len(result.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return _bucket_peaks(samples, buckets)


def _bucket_peaks(samples: array.array, buckets: int) -> list[float]:
    """Största utslaget i varje del, 0-1."""
    n = len(samples)
    out = []
    for i in range(buckets):
        part = samples[i * n // buckets : (i + 1) * n // buckets]
        out.append(round(min(1.0, max(max(part), -min(part)) / 32768), 4) if part else 0.0)
    return out
