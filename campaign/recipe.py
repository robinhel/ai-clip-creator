"""Receptet för editorn: ett klipp som JSON med källa, layout, cuts och spår. Webben ändrar det, servern
renderar från det (recipe_render). Sparas i klippdata/recept/<clip_id>.json.

Tider i cuts, cold_open, ord och textlager räknas från source.in. Positioner och storlekar är andelar 0-1.
Samma regler som web/lib/recipe.ts: normalize_cuts, kept_pieces, output_words och length.
Fel i ett recept ger ValueError med engelsk text, som resten av appen.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
from pathlib import Path

from clipsmith.config.loaders import load_config
from clipsmith.models.transcript import Transcript
from clipsmith.rendering.clipper import split_rect
from clipsmith.settings import ReframeConfig

from . import bakgrunder, delad, editor, music_library
from .caption import headline_text
from .config import Settings
from .finish import hook_fits, seam_height
from .media import probe
from .profile import Profile
from .rubrik import SWEAR, headline_problems
from .rules import material_warning
from .subtitles import WORD_CHARS, load_words, mask_words, pick_words
from .timemap import _frame, first_sound, is_filler, plan, silences

logger = logging.getLogger(__name__)

MIN_CUT_S = 0.02  # kortare intervall tas bort
TOUCH_S = 0.001  # intervall närmare än så slås ihop
SAME_WORD_S = 0.05  # ett ord med samma tid i källan behåller sin ändrade text och stil
WHYS = ("ord", "utfyllnad", "paus", "tystnad", "hand")
LAYOUTS = ("stacked", "center", "webcam", "fit", "zoom", "face", "square", "split")
SEAM = 0.5  # split: klippet slutar och bakgrundsvideon börjar, andel av höjden
FILE_NAME = re.compile(r"(?!\.)[^/\\\x00-\x1f]{1,200}")  # bakgrundsvideons filnamn, utan sökväg
EASES = ("linear", "in", "out", "in-out")
TRANSITIONS = ("none", "fade", "flash")
TEXT_IN = ("none", "fade", "pop", "slide-up", "typewriter")
TEXT_OUT = ("none", "fade", "pop", "slide-down")
MEDIA_KINDS = ("image", "video")
SCHEMA = 2  # sparas av version 2; saknas fältet är receptet version 1
KEYFRAMES_MAX = 200
TRACK_LIMITS = {"music": 3, "sfx": 60, "media": 20}
SONG_ID = re.compile(r"^[A-Za-z0-9_-]{1,60}/(?!\.)[^/\\\x00]{1,200}$")  # "<kampanj>/<fil>" i musik/
MEDIA_SRC = re.compile(r"^editor_media/\d+/[A-Za-z0-9_-]+\.[A-Za-z0-9]+$")
# Nyckelbildernas värden och gränser per spår. t och ease kontrolleras för alla.
TEXT_KEYS: dict[str, tuple[float, float]] = {
    "x": (0, 1),
    "y": (0, 1),
    "scale": (0.1, 5),
    "rotate": (-360, 360),
    "opacity": (0, 1),
}
CAPTION_KEYS: dict[str, tuple[float, float]] = {
    "x": (0, 1),
    "y": (0, 1),
    "scale": (0.1, 5),
    "opacity": (0, 1),
}
LAYOUT_KEYS: dict[str, tuple[float, float]] = {"zoom": (1, 4), "x": (0, 1), "y": (0, 1)}
ANIMATIONS = ("word-highlight", "word-by-word", "karaoke")
ROLES = ("headline", "campaign_text", "campaign_overlay")
WORDS_MAX, TRACKS_MAX, CUTS_MAX, TEXT_MAX = 1000, 120, 2000, 200
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Säker zon per plattform (andelar). Regeln använder snittet av dem.
SAFE_ZONES = {
    "tiktok": {"x": [0.04, 0.84], "y": [0.09, 0.78]},
    "reels": {"x": [0.04, 0.88], "y": [0.10, 0.80]},
    "shorts": {"x": [0.04, 0.86], "y": [0.08, 0.80]},
}
SAFE = {
    axis: (
        max(z[axis][0] for z in SAFE_ZONES.values()),
        min(z[axis][1] for z in SAFE_ZONES.values()),
    )
    for axis in ("x", "y")
}

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
# Blueprintens typsnitt. Bara de med en fil i campaign/fonts/ går att välja (beslut B11).
FONT_FILES = {
    "Montserrat": "Montserrat-ExtraBold.ttf",
    "DM Serif Display": "DMSerifDisplay-Regular.ttf",
    "Poppins": "Poppins-Bold.ttf",
    "Inter": "Inter-Bold.ttf",
    "Oswald": "Oswald-Bold.ttf",
    "Anton": "Anton-Regular.ttf",
    "Bebas Neue": "BebasNeue-Regular.ttf",
    "Luckiest Guy": "LuckiestGuy-Regular.ttf",
    "Bangers": "Bangers-Regular.ttf",
}


def fonts() -> dict[str, str]:
    """Typsnitten som har en fil: namn till filnamn."""
    return {name: file for name, file in FONT_FILES.items() if (FONTS_DIR / file).is_file()}


def _style(**over: object) -> dict:
    base = {
        "font": "Montserrat",
        "size": 0.055,
        "spoken": "#FFFFFF",
        "active": "#FFD400",
        "upcoming": "#FFFFFF",
        "stroke": "#000000",
        "stroke_width": 0.006,
        "shadow": True,
        "box": None,
        "uppercase": True,
    }
    return {**base, **over}


# Undertextens mallar. box är dagens (clipsmith captions style box), vit-klassisk dagens outline.
PRESETS = {
    "box": {
        "animation": "word-highlight",
        "words_per_page": 3,
        "max_lines": 2,
        "style": _style(
            size=0.0375, active="#FFFFFF", stroke_width=0.0016, shadow=False, box="#FFD700"
        ),
    },
    "gul-aktiv": {
        "animation": "word-highlight",
        "words_per_page": 3,
        "max_lines": 2,
        "style": _style(),
    },
    "vit-klassisk": {
        "animation": "word-highlight",
        "words_per_page": 5,
        "max_lines": 2,
        "style": _style(size=0.0375, active="#FFFFFF", stroke_width=0.0016, uppercase=False),
    },
    "karaoke": {
        "animation": "karaoke",
        "words_per_page": 4,
        "max_lines": 2,
        "style": _style(active="#00E5FF"),
    },
    "ord-for-ord": {
        "animation": "word-by-word",
        "words_per_page": 3,
        "max_lines": 1,
        "style": _style(size=0.065, active="#FFFFFF"),
    },
    "ett-ord": {  # split: versalerna är 73 px höga på 1920, kanten 12 px
        "animation": "word-by-word",
        "words_per_page": 1,
        "max_lines": 1,
        "style": _style(
            font="Anton", size=0.0766, active="#FFFFFF", stroke_width=0.00625, shadow=False
        ),
    },
}
PRESET_NAMES = {
    "box": "Box",
    "gul-aktiv": "Yellow active",
    "vit-klassisk": "White classic",
    "karaoke": "Karaoke",
    "ord-for-ord": "Word by word",
    "ett-ord": "One word",
}


def presets() -> list[dict]:
    return [
        {"id": key, "name": PRESET_NAMES[key], **copy.deepcopy(value)}
        for key, value in PRESETS.items()
    ]


# ---------- tidslinjen ----------


def _duration(recipe: dict) -> float:
    return recipe["source"]["out"] - recipe["source"]["in"]


def normalize_cuts(cuts: list[dict], duration: float | None = None) -> list[dict]:
    """Sortera, klipp till 0..duration, ta bort korta intervall och slå ihop de som överlappar eller rör vid
    varandra. Ett hopslaget intervall behåller det förstas why, transition och fx."""
    end_at = math.inf if duration is None else duration
    # transition sorteras inte med: None och text går inte att jämföra
    spans = sorted(
        (
            (
                (max(0.0, float(c["start"])), min(end_at, float(c["end"])), c.get("why", "hand")),
                c.get("transition"),
                c.get("fx"),
            )
            for c in cuts
        ),
        key=lambda span: span[0],
    )
    out: list[dict] = []
    for (start, end, why), transition, fx in spans:
        if out and start - out[-1]["end"] <= TOUCH_S:
            out[-1]["end"] = max(out[-1]["end"], end)
        elif end > start:
            out.append({"start": start, "end": end, "why": why})
            if transition is not None:
                out[-1]["transition"] = transition
            if fx:
                out[-1]["fx"] = True
    return [c for c in out if c["end"] - c["start"] >= MIN_CUT_S]


def kept_pieces(recipe: dict) -> list[tuple[float, float]]:
    """Delarna av 0..(out-in) som inte ligger i cuts, i hela bildrutor. cold_open först."""
    fps, duration = recipe["source"]["fps"], _duration(recipe)
    pieces, at = [], 0.0
    for cut in normalize_cuts(recipe["cuts"], duration):
        pieces.append((at, cut["start"]))
        at = cut["end"]
    pieces.append((at, duration))
    if recipe.get("cold_open"):
        pieces.insert(0, tuple(recipe["cold_open"]))
    framed = [(_frame(a, fps), _frame(b, fps)) for a, b in pieces]
    return [(a, b) for a, b in framed if b > a]


def length(recipe: dict) -> float:
    return round(sum(b - a for a, b in kept_pieces(recipe)), 6)


def ease(kind: str, u: float) -> float:
    """Kurvan mellan två nyckelbilder: u 0-1 in, andel av vägen ut. Samma formler som web/lib/recipe.ts."""
    u = min(1.0, max(0.0, u))
    if kind == "in":
        return u * u
    if kind == "out":
        return 1 - (1 - u) ** 2
    if kind == "in-out":
        return 3 * u * u - 2 * u**3
    return u


def _sorted_keys(keyframes: list[dict]) -> list[dict]:
    """Sorterade efter t. Två med samma t: den sista vinner."""
    by_t = {float(k["t"]): k for k in keyframes}
    return [by_t[t] for t in sorted(by_t)]


def value_at(keyframes: list[dict], base: dict, t: float) -> dict:
    """Värdena vid tiden t (från source.in). Ett värde som saknas i en nyckelbild tas från base (transform).
    Före första nyckelbilden gäller den första, efter sista den sista. Mellan två: den förstas kurva."""
    keys = _sorted_keys(keyframes)
    out = dict(base)
    names = {n for k in keys for n in k if n not in ("t", "ease", "fx")}
    if not keys:
        return out
    after = next((i for i, k in enumerate(keys) if k["t"] > t), len(keys))
    for name in names:
        a, b = keys[max(0, after - 1)], keys[min(after, len(keys) - 1)]
        va, vb = a.get(name, base.get(name)), b.get(name, base.get(name))
        if va is None or vb is None:
            continue
        if a is b:
            out[name] = va
        else:
            u = ease(a.get("ease", "linear"), (t - a["t"]) / (b["t"] - a["t"]))
            out[name] = va + (vb - va) * u
    return out


def _captions(recipe: dict) -> dict | None:
    return next((t for t in recipe["tracks"] if t.get("type") == "captions"), None)


def _overlap(word: dict, piece: tuple[float, float]) -> float:
    return max(0.0, min(word["end"], piece[1]) - max(word["start"], piece[0]))


def muted(recipe: dict, t: float) -> bool:
    """Källans ljud är tyst vid t (från source.in): t ligger i ett intervall i mute."""
    return any(a <= t < b for a, b in recipe.get("mute") or [])


def output_words(recipe: dict) -> list[dict]:
    """Orden på det färdiga klippets tidslinje, som timemap.move_words. Ett ord med mer än hälften i cuts tas
    bort. Orden i cold_open visas två gånger. Ett ord som börjar där källan är tyst (mute) visas inte."""
    track = _captions(recipe)
    words = [w for w in (track["words"] if track else []) if not muted(recipe, w["start"])]
    pieces = kept_pieces(recipe)
    offsets = [0.0]
    for a, b in pieces:
        offsets.append(offsets[-1] + b - a)

    def place(w: dict, i: int) -> dict:
        a, b = pieces[i]
        return {
            "text": w["text"],
            "start": round(offsets[i] + max(w["start"], a) - a, 3),
            "end": round(offsets[i] + min(w["end"], b) - a, 3),
            "style": w.get("style"),
        }

    first = 1 if recipe.get("cold_open") and pieces else 0
    out = [place(w, 0) for w in words if first and _overlap(w, pieces[0]) > 0]
    main = range(first, len(pieces))
    for w in words:
        span = w["end"] - w["start"]
        kept = sum(_overlap(w, pieces[i]) for i in main)
        inside = [i for i in main if pieces[i][0] <= w["start"] <= pieces[i][1]]
        if (span > 0 and kept * 2 < span) or (span <= 0 and not inside):
            continue
        best = max(main, key=lambda i: _overlap(w, pieces[i])) if span > 0 else inside[0]
        out.append(place(w, best))
    return out


# ---------- kontroll ----------


def _num(value: object, name: str, lo: float = -math.inf, hi: float = math.inf) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not lo <= value <= hi
    ):
        raise ValueError(f"{name} must be a number from {lo:g} to {hi:g}.")
    return float(value)


def _int(value: object, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}.")
    return value


def _text(value: object, name: str, most: int = TEXT_MAX) -> str:
    if not isinstance(value, str) or len(value) > most or CONTROL.search(value):
        raise ValueError(f"{name} must be text of at most {most} characters, without line breaks.")
    return value


def _color(value: object, name: str, none: bool = False) -> None:
    if not (none and value is None) and not (isinstance(value, str) and COLOR.match(value)):
        raise ValueError(f"{name} must be a colour like #FFD400.")


def _dict(value: object, name: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{name} is missing.")
    return value


def _font(value: object, name: str) -> None:
    if not isinstance(value, str) or value not in fonts():
        raise ValueError(
            f"{name}: the font {value!r} is not available. Choose one of {', '.join(fonts())}."
        )


def _rect(value: object, name: str) -> None:
    if value is not None and (not isinstance(value, list) or len(value) != 4):
        raise ValueError(f"{name} must be [x, y, w, h] or null.")
    for i, v in enumerate(value or []):
        _num(v, f"{name}[{i}]", 0, 1)


def _caption_track(t: dict, duration: float) -> None:
    if not isinstance(t.get("enabled", True), bool):
        raise ValueError("captions.enabled must be true or false.")
    _text(t.get("preset", ""), "captions.preset", 40)
    _int(t.get("words_per_page"), "captions.words_per_page", 1, 10)
    _int(t.get("max_lines"), "captions.max_lines", 1, 2)
    if t.get("animation") not in ANIMATIONS:
        raise ValueError(f"captions.animation must be one of {', '.join(ANIMATIONS)}.")
    pos = _dict(t.get("position"), "captions.position")
    _num(pos.get("x"), "captions.position.x", 0, 1)
    _num(pos.get("y"), "captions.position.y", 0, 1)
    style = _dict(t.get("style"), "captions.style")
    _font(style.get("font"), "captions.style.font")
    _num(style.get("size"), "captions.style.size", 0.01, 0.2)
    for key in ("spoken", "active", "upcoming", "stroke"):
        _color(style.get(key), f"captions.style.{key}")
    _color(style.get("box"), "captions.style.box", none=True)
    _num(style.get("stroke_width"), "captions.style.stroke_width", 0, 0.05)
    for key in ("shadow", "uppercase"):
        if not isinstance(style.get(key), bool):
            raise ValueError(f"captions.style.{key} must be true or false.")
    _keyframes(t, "The subtitles", CAPTION_KEYS)
    words = t.get("words")
    if not isinstance(words, list) or len(words) > WORDS_MAX:
        raise ValueError(f"The subtitles can have at most {WORDS_MAX} words.")
    for w in words:
        _text(_dict(w, "A word").get("text"), "A word")
        start = _num(w.get("start"), "A word's start", 0, duration + 1)
        _num(w.get("end"), "A word's end", start, duration + 1)
        if w.get("style") is not None:
            ws = _dict(w["style"], "A word's style")
            if "color" in ws:
                _color(ws["color"], "A word's colour")
            if "scale" in ws:
                _num(ws["scale"], "A word's scale", 0.5, 2)


def _keyframes(
    owner: dict, name: str, limits: dict[str, tuple[float, float]], marks: tuple[str, ...] = ()
) -> None:
    """Nyckelbilderna på ett spår eller layouten: kontrollerade, sorterade, den sista med samma t vinner.
    marks: fält som får finnas men inte är värden (effekternas fx)."""
    keys = owner.get("keyframes")
    if keys is None:
        return
    if not isinstance(keys, list) or len(keys) > KEYFRAMES_MAX:
        raise ValueError(f"{name} can have at most {KEYFRAMES_MAX} keyframes.")
    for k in keys:
        _num(_dict(k, f"A keyframe in {name}").get("t"), f"A keyframe's time in {name}", 0)
        if k.get("ease", "linear") not in EASES:
            raise ValueError(f"A keyframe's ease must be one of {', '.join(EASES)}.")
        if unknown := sorted(set(k) - {"t", "ease", *limits, *marks}):
            raise ValueError(
                f"A keyframe in {name} cannot have {', '.join(map(str, unknown))}. "
                f"Use t, ease, {', '.join(limits)}."
            )
        for key, (lo, hi) in limits.items():
            if key in k:
                _num(k[key], f"A keyframe's {key} in {name}", lo, hi)
        if not isinstance(k.get("fx", True), bool):
            raise ValueError(f"A keyframe's fx in {name} must be true or false.")
    owner["keyframes"] = _sorted_keys(keys)


def _transform(value: object, name: str) -> None:
    if value is None:
        return
    tr = _dict(value, f"{name}'s transform")
    for key, default in (("x", 0.5), ("y", 0.5), ("scale", 1), ("rotate", 0), ("opacity", 1)):
        lo, hi = TEXT_KEYS[key]
        _num(tr.get(key, default), f"{name}'s {key}", lo, hi)


def _times(t: dict, name: str) -> None:
    start = _num(t.get("start", 0), f"{name}'s start", 0)
    if t.get("end") is not None:
        _num(t["end"], f"{name}'s end", start)


def _text_track(t: dict) -> None:
    _text(t.get("text"), "A text", 80 if t.get("role") == "headline" else TEXT_MAX)
    _times(t, "A text")
    _transform(t.get("transform"), "A text")
    _keyframes(t, "A text", TEXT_KEYS)
    if t.get("animation") is not None:
        anim = _dict(t["animation"], "A text's animation")
        if anim.get("in", "none") not in TEXT_IN or anim.get("out", "none") not in TEXT_OUT:
            raise ValueError(
                f"A text's animation in must be one of {', '.join(TEXT_IN)}, "
                f"and out one of {', '.join(TEXT_OUT)}."
            )
        _num(anim.get("duration", 0.3), "A text's animation duration", 0, 5)
    if t.get("style") is not None:
        style = _dict(t["style"], "A text's style")
        if "font" in style:
            _font(style["font"], "A text's font")
        if "size" in style:
            _num(style["size"], "A text's size", 0.01, 0.3)
        for key in ("color", "stroke"):
            if key in style:
                _color(style[key], f"A text's {key}")


def _sound_track(t: dict) -> None:
    """music och sfx: en låt i biblioteket (dess id), tider från source.in."""
    name = "A music track" if t["type"] == "music" else "A sound effect"
    if not isinstance(t.get("src"), str) or not SONG_ID.match(t["src"]):
        raise ValueError(f"{name} must point to a song in the music library.")
    _times(t, name)
    _num(t.get("volume", 1), f"{name}'s volume", 0, 2)
    if t["type"] == "music":
        _num(t.get("offset", 0), f"{name}'s offset", 0)
        for key in ("fade_in", "fade_out"):
            _num(t.get(key, 0), f"{name}'s {key}", 0, 10)
        if not isinstance(t.get("duck", True), bool):
            raise ValueError(f"{name}'s duck must be true or false.")


def _media_track(t: dict) -> None:
    if t.get("kind") not in MEDIA_KINDS:
        raise ValueError("A media track's kind must be image or video.")
    if not isinstance(t.get("src"), str) or not MEDIA_SRC.match(t["src"]):
        raise ValueError("A media track must point to a file uploaded to the clip.")
    _times(t, "A media track")
    _transform(t.get("transform"), "A media track")
    _keyframes(t, "A media track", TEXT_KEYS)


NEW_TRACKS = {
    "music": _sound_track,
    "sfx": _sound_track,
    "media": _media_track,
}  # spåren från version 2


def _tracks(tracks: object, duration: float) -> None:
    if not isinstance(tracks, list) or len(tracks) > TRACKS_MAX:
        raise ValueError(f"The recipe can have at most {TRACKS_MAX} tracks.")
    ids: set[str] = set()
    roles: set[str | None] = set()
    for t in tracks:
        t = _dict(t, "A track")
        track_id = _text(t.get("id"), "A track id", 40)
        role = t.get("role")
        if not track_id or track_id in ids:
            raise ValueError(f"The track id {track_id!r} is empty or used twice.")
        if role is not None and (role not in ROLES or role in roles):
            raise ValueError(f"The role {role!r} is unknown or used twice.")
        ids.add(track_id)
        roles.add(role)
        kind = t.get("type")
        if kind == "captions":
            if "captions" in roles:
                raise ValueError("The recipe can have only one subtitle track.")
            roles.add("captions")
            _caption_track(t, duration)
        elif kind == "text" and role != "campaign_overlay":
            _text_track(t)
        elif kind == "image" and role == "campaign_overlay":
            _text(t.get("src"), "The overlay")
        elif role is None and kind in NEW_TRACKS:
            NEW_TRACKS[kind](t)
        else:
            raise ValueError(f"The track {track_id!r} has an unknown type.")
    _track_limits(tracks)


def _track_limits(tracks: list[dict]) -> None:
    for kind, most in TRACK_LIMITS.items():
        if sum(1 for t in tracks if t.get("type") == kind) > most:
            raise ValueError(f"The recipe can have at most {most} {kind} tracks.")


def validate(recipe: dict) -> dict:
    """Receptet, kontrollerat. ValueError med text vid fel. Okända nycklar får vara kvar."""
    recipe = copy.deepcopy(_dict(recipe, "The recipe"))
    _int(recipe.get("version"), "version", 1, 10**9)
    _int(recipe.get("clip_id"), "clip_id", 1, 10**12)
    source = _dict(recipe.get("source"), "source")
    if source.get("kind") not in ("vod", "raw"):
        raise ValueError("source.kind must be vod or raw.")
    low, high = _num(source.get("min"), "source.min", 0), _num(source.get("max"), "source.max", 0)
    start = _num(source.get("in"), "The start", low, high)
    _num(source.get("out"), "The end", start + 0.1, high)
    _num(source.get("fps"), "source.fps", 1, 240)
    fmt = _dict(recipe.get("format"), "format")
    _int(fmt.get("width"), "format.width", 16, 4096)
    _int(fmt.get("height"), "format.height", 16, 4096)
    _num(fmt.get("fps"), "format.fps", 1, 120)
    layout = _dict(recipe.get("layout"), "layout")
    if layout.get("mode") not in LAYOUTS:
        raise ValueError(f"layout.mode must be one of {', '.join(LAYOUTS)}.")
    _rect(layout.get("webcam"), "layout.webcam")
    _rect(layout.get("game"), "layout.game")
    _num(layout.get("split"), "layout.split", 0.01, 0.99)
    background = layout.get("background")
    if background is not None and not (isinstance(background, str) and FILE_NAME.fullmatch(background)):
        raise ValueError("layout.background must be a file name without a folder, or null.")
    _keyframes(layout, "The layout", LAYOUT_KEYS, ("fx",))
    duration = _duration(recipe)
    cuts = recipe.get("cuts")
    if not isinstance(cuts, list) or len(cuts) > CUTS_MAX:
        raise ValueError(f"The recipe can have at most {CUTS_MAX} cuts.")
    for cut in cuts:
        a = _num(_dict(cut, "A cut").get("start"), "A cut's start")
        _num(cut.get("end"), "A cut's end", a)
        if cut.get("why") not in WHYS:
            raise ValueError(f"A cut's why must be one of {', '.join(WHYS)}.")
        if cut.get("transition", "none") not in TRANSITIONS:
            raise ValueError(f"A cut's transition must be one of {', '.join(TRANSITIONS)}.")
    cold = recipe.get("cold_open")
    if cold is not None:
        if not isinstance(cold, list) or len(cold) != 2:
            raise ValueError("cold_open must be [start, end] or null.")
        a = _num(cold[0], "The cold open's start", 0, duration)
        _num(cold[1], "The cold open's end", a + 0.1, duration)
    _tracks(recipe.get("tracks"), duration)
    if recipe.get("mute") is not None:
        recipe["mute"] = _mute(recipe["mute"], duration)
    return recipe


def _mute(mute: object, duration: float) -> list[list[float]]:
    """mute: lista med [start, end] från source.in, där källans ljud är tyst. Klampas till klippets längd, så
    att Robin kan korta klippet; ett intervall helt efter slutet försvinner."""
    if not isinstance(mute, list) or len(mute) > CUTS_MAX:
        raise ValueError(f"mute must be a list of at most {CUTS_MAX} [start, end].")
    out = []
    for span in mute:
        if not isinstance(span, list) or len(span) != 2:
            raise ValueError("Each mute must be [start, end].")
        a = _num(span[0], "A mute's start", 0)
        b = _num(span[1], "A mute's end", a)
        if a < duration:
            out.append([a, min(b, duration)])
    return out


# ---------- regelpanelen ----------

GREEN = {
    "length": "The length is within the campaign's limits.",
    "headline": "The headline follows the rules.",
    "swear": "No swear words in the texts.",
    "campaign_text": "The campaign text is there.",
    "overlay": "The campaign overlay is there.",
    "safe_zone": "All text is inside the safe zone.",
    "words": "All subtitle words are fine.",
    "music": "The campaign allows the music in the clip.",
    "music_license": "Every song has a saved license.",
    "media": "All media files are there.",
}


def _rule(rule_id: str, text: str, target: str | None) -> dict:
    return {"id": rule_id, "level": "red", "text": text, "target": target}


def _outside(x: float, y: float) -> bool:
    return not (SAFE["x"][0] <= x <= SAFE["x"][1] and SAFE["y"][0] <= y <= SAFE["y"][1])


def _text_outside(t: dict) -> bool:
    """Ett fritt textlager, eller någon av dess nyckelbilder, ligger utanför den säkra zonen."""
    tr = t.get("transform") or {}
    base = {"x": tr.get("x", 0.5), "y": tr.get("y", 0.5)}
    spots = [base, *({**base, **k} for k in t.get("keyframes") or [])]
    return any(_outside(s["x"], s["y"]) for s in spots)


def _on_seam(captions: dict, box: float) -> bool:
    """Undertextens block (rader * storlek), med sina nyckelbilder, ligger på rubrikrutan (höjden box) eller på
    båda sidor om skarven."""
    base = {"y": captions["position"]["y"], "scale": 1}
    spots = [{**base, **k} for k in captions.get("keyframes") or []] or [base]
    half = captions["max_lines"] * captions["style"]["size"] / 2
    top = min(s["y"] - half * s["scale"] for s in spots)
    bottom = max(s["y"] + half * s["scale"] for s in spots)
    return top < SEAM + box / 2 - 1e-6 and bottom > SEAM - box / 2 + 1e-6


def _split_rules(recipe: dict, clip: dict, profile: Profile) -> tuple[list[dict], list[dict]]:
    """Reglerna i läget split: rött för undertext på rubrikrutan eller över skarven, gult för kampanjens regel om
    material."""
    if recipe["layout"]["mode"] != "split":
        return [], []
    captions, material = _captions(recipe), material_warning(profile)
    shown = captions and captions.get("enabled", True) and captions["words"]
    title = headline(recipe, clip) if headline_shown(profile) else None
    box = seam_height(title or "") / delad.HEIGHT
    text = "The subtitles touch the headline or the line between the clip and the background video."
    red = [_rule("seam", text, captions["id"])] if shown and _on_seam(captions, box) else []
    yellow = [{**_rule("background_material", material, None), "level": "yellow"}] if material else []
    return red, yellow


def _sound_rules(recipe: dict, profile: Profile, settings: Settings) -> list[dict]:
    """Reglerna music, music_license och media för de nya spåren."""
    red: list[dict] = []
    sounds = [t for t in recipe["tracks"] if t.get("type") in ("music", "sfx")]
    if sounds and profile.music == "forbidden":
        red.append(_rule("music", "The campaign does not allow music.", sounds[0]["id"]))
    for t in sounds:
        song = music_library.get(settings.root, t["src"])
        if song is None or not song["license"]:
            name = (song or {}).get("title") or t["src"]
            red.append(_rule("music_license", f"The song {name} has no saved license.", t["id"]))
    for t in recipe["tracks"]:
        if t.get("type") == "media" and not (settings.data_dir / t["src"]).is_file():
            red.append(_rule("media", f"The file {Path(t['src']).name} is missing.", t["id"]))
    return red


def headline_shown(profile: Profile) -> bool:
    """Rubriken syns bara när kampanjen visar den (finish_clip ritar den då)."""
    return bool(profile.hook_text)


def headline(recipe: dict, clip: dict) -> str | None:
    """Rubrikens text i bilden: Robins text, annars titeln (caption.headline_text). None utan rubrikspår.
    Samma text i regelpanelen och renderingen."""
    head = next((t for t in recipe["tracks"] if t.get("role") == "headline"), None)
    if head is None:
        return None
    return head["text"].strip() or headline_text({"title": clip.get("title")})


def check(recipe: dict, clip: dict, profile: Profile, settings: Settings) -> dict:
    """Regelpanelen: rött per fel, gult för det Robin själv avgör, grönt för varje regel utan fel."""
    red: list[dict] = []
    seconds = length(recipe)
    if not profile.min_seconds <= seconds <= profile.max_seconds:
        red.append(
            _rule(
                "length",
                f"The clip is {seconds:.1f} s. The campaign allows "
                f"{profile.min_seconds:g}–{profile.max_seconds:g} s.",
                "cuts",
            )
        )
    roles = {t["role"]: t for t in recipe["tracks"] if t.get("role")}
    head, text = roles.get("headline"), headline(recipe, clip)
    if head is not None and text is not None and headline_shown(profile):
        said = " ".join(w["text"] for w in output_words(recipe))
        mode = recipe["layout"]["mode"]
        problems = headline_problems(text, said, (), mode)
        if mode == "split" and not hook_fits(profile, settings.root, text, frame=mode):
            problems.append("too long: the text does not fit on three lines")
        red += [_rule("headline", problem, head["id"]) for problem in problems]
    for t in recipe["tracks"]:
        if t.get("type") == "text" and t.get("role") in (None, "headline"):
            for match in SWEAR.finditer(t["text"]):
                red.append(_rule("swear", f"The text has a swear word: {match.group()}.", t["id"]))
            if t.get("role") is None and _text_outside(t):
                red.append(
                    _rule("safe_zone", f"The text {t['text']!r} is outside the safe zone.", t["id"])
                )
    if profile.text:
        own = roles.get("campaign_text")
        if own is None:
            red.append(
                _rule(
                    "campaign_text", "The campaign text is missing. The campaign requires it.", None
                )
            )
        elif own["text"] != profile.text:
            red.append(
                _rule(
                    "campaign_text",
                    f"The campaign text was changed. It must be: {profile.text}",
                    own["id"],
                )
            )
    if editor._has_overlay(profile, settings) and "campaign_overlay" not in roles:
        red.append(
            _rule("overlay", "The campaign overlay is missing. The campaign requires it.", None)
        )
    captions = _captions(recipe)
    if captions and captions.get("enabled", True) and captions["words"]:
        pos = captions["position"]
        if _outside(pos["x"], pos["y"]):
            red.append(
                _rule("safe_zone", "The subtitles are outside the safe zone.", captions["id"])
            )
        if any(not w["text"].strip() or len(w["text"]) > WORD_CHARS for w in captions["words"]):
            red.append(
                _rule(
                    "words", f"A subtitle word must be 1–{WORD_CHARS} characters.", captions["id"]
                )
            )
    red += _sound_rules(recipe, profile, settings)
    seam, yellow = _split_rules(recipe, clip, profile)
    red += seam
    bad = {r["id"] for r in red}
    green = [
        {"id": key, "level": "green", "text": text, "target": None}
        for key, text in GREEN.items()
        if key not in bad
    ]
    return {"ok": not red, "rules": red + yellow + green}


# ---------- förvalt recept ----------


def _reframe(profile: Profile, settings: Settings) -> ReframeConfig:
    try:
        return load_config(settings.root / (profile.clipsmith_config or "")).reframe
    except Exception:  # ingen eller trasig config: dagens förval
        return ReframeConfig()


def _share(rect: list[int] | None, width: int, height: int) -> list[float] | None:
    """Pixlar [x, y, w, h] som andelar av källans storlek."""
    if not rect:
        return None
    x, y, w, h = rect
    # shortcut: en ruta som går utanför bilden (config gjord för en annan storlek) kapas vid kanten
    return [
        round(min(1.0, max(0.0, v / size)), 4)
        for v, size in ((x, width), (y, height), (w, width), (h, height))
    ]


def _cut_why(start: float, end: float, words: list[dict]) -> str:
    fillers = [
        w for w in words if is_filler(w) and _overlap(w, (start, end)) * 2 > w["end"] - w["start"]
    ]
    return "utfyllnad" if fillers else "tystnad"


def _plan_cuts(
    raw: Path, words: list[dict], data: dict | None, in_s: float, profile: Profile
) -> tuple[list[dict], list[float] | None]:
    """Samma plan som timemap.prepare gör för råklippet, som cuts och cold_open. Utan ordfil: ingen plan."""
    if data is None:
        return [], None
    info = probe(raw)
    found = silences(raw) if profile.cut_silence and info["has_audio"] else []
    hook = data.get("hook") if profile.cold_open else None
    keep = [(a - in_s, b - in_s) for a, b in data.get("keep") or []]
    timed = [{**w, "word": w["text"]} for w in words]
    result = plan(
        info["duration"],
        info["fps"],
        timed,
        found,
        hook and [hook[0] - in_s, hook[1] - in_s],
        profile.min_seconds,
        profile.max_seconds,
        cut_fillers=profile.cut_fillers,
        keep=keep,
        start_s=first_sound(raw, timed, info["has_audio"], info["duration"] - profile.min_seconds)
        if profile.cut_silence and not keep
        else 0.0,
    )
    return plan_cuts(result, info["duration"], timed)


def plan_cuts(
    result: dict | None, duration: float, timed: list[dict]
) -> tuple[list[dict], list[float] | None]:
    """Tidskartans plan (timemap.plan) som receptets cuts och cold_open. timed: orden, för varför något togs bort."""
    if result is None:
        return [], None
    pieces = result["pieces"][1:] if result["cold_open"] else result["pieces"]
    cuts, at = [], 0.0
    for a, b in [*pieces, (duration, duration)]:
        if a > at:
            cuts.append({"start": at, "end": a, "why": _cut_why(at, a, timed)})
        at = max(at, b)
    return cuts, list(result["pieces"][0]) if result["cold_open"] else None


def _auto_music(profile: Profile, settings: Settings) -> list[dict]:
    """music auto: ett musikspår med den första låten med kampanjens stämning. Ingen låt: inget spår.
    Beslut B7: bara i editorn, pipelinens klipp får ingen musik."""
    song = (
        music_library.pick(settings.root, profile.name, profile.music_mood)
        if profile.music == "auto"
        else None
    )
    if song is None:
        return []
    return [
        {
            "id": "m1",
            "type": "music",
            "src": song["id"],
            "start": 0.0,
            "end": None,
            "offset": 0.0,
            "volume": 0.25,
            "duck": True,
            "fade_in": 0.5,
            "fade_out": 1.0,
        }
    ]


def _caption_spot(mode: str, split: float, style: str) -> tuple[str, float]:
    """Undertextens preset och höjd: ord för ord mitt i kvadraten, i split ett ord i taget ovanför
    rubrikrutan, box på skarven som clipsmith."""
    if mode == "split":
        return "ett-ord", delad.CAPTION_Y
    if mode == "square":
        return "ord-for-ord", 0.5
    if style != "box":
        return "vit-klassisk", 0.75
    return "box", round(1 - split, 3) if mode == "stacked" else 0.75


def caption_track(mode: str, words: list[dict], split: float = 0.4, style: str = "box") -> dict:
    """Undertextens spår i ett nytt recept: lägets preset på sin plats."""
    preset, y = _caption_spot(mode, split, style)
    return {
        "id": "captions",
        "type": "captions",
        "enabled": True,
        "preset": preset,
        **copy.deepcopy(PRESETS[preset]),
        "position": {"x": 0.5, "y": y},
        "words": words,
    }


def _first_mode(own: str | None, campaign: str, on_vod: bool) -> str:
    """Ordfilens läge, annars kampanjens. Ett färdigt 9:16-klipp utan eget läge är inte skuret för split:
    bakgrunden skulle täcka halva."""
    mode = own or campaign
    cut_for_split = on_vod or own == "split"
    return mode if mode in LAYOUTS and (mode != "split" or cut_for_split) else "center"


def _first_layout(
    data: dict | None, reframe: ReframeConfig, src_info: dict, on_vod: bool, settings: Settings
) -> dict:
    """Layouten i ett nytt recept: ordfilens läge, annars configens. Rutorna gäller bara en källa som inte är
    skuren (on_vod)."""
    shape = (data or {}).get("reframe") or {}
    mode = _first_mode(shape.get("mode"), reframe.mode, on_vod)
    layout = {
        "mode": mode,
        "webcam": None,
        "game": None,
        "split": float(shape.get("split_ratio") or reframe.split_ratio),
        "background": None,
    }
    if on_vod:
        game = reframe.gameplay_rect
        if mode == "split":  # rutan klippet skars med, annars configens om den är 9:8; annars settle_box
            game = split_rect(shape.get("gameplay_rect")) or split_rect(game)
        size = (src_info["width"], src_info["height"])
        layout |= {"webcam": _share(reframe.webcam_rect, *size), "game": _share(game, *size)}
    if mode == "split":
        layout["background"] = (
            shape.get("background") or reframe.background or bakgrunder.next_file(settings.root)
        )
    return layout


def raw_words(data: dict | None, in_s: float, duration: float, profile: Profile) -> list[dict]:
    """Ordfilens ord som receptets, med tider från råklippets början (in_s i originalet). Ett trimmat klipps ordfil
    har ord utanför klippet: de släpps, och ett ord över kanten kortas till klippet."""
    words = [
        {
            "text": w["word"],
            "start": round(max(0.0, w["start"] - in_s), 3),
            "end": round(min(duration, w["end"] - in_s), 3),
        }
        for w in (data or {}).get("words", [])
        if w["end"] > in_s and w["start"] - in_s < duration
    ]
    if profile.mask_swears:  # som timemap.prepare: undertexten maskeras
        words = [
            {**w, "text": m["word"]}
            for w, m in zip(words, mask_words([{"word": w["text"]} for w in words]))
        ]
    return words


def _extras(r: dict, profile: Profile, settings: Settings) -> dict:
    """Kampanjens effekter och musik. Musiken sist: klippet från körningen har ingen, och smällen skulle annars
    flyttas till ett taktslag här men inte där. Går effekterna fel öppnas klippet utan dem, och utan ordfil
    läggs inga in, som i effektfinish."""
    if profile.effects_level and (_captions(r) or {}).get("enabled"):
        from . import effekter  # här: effekter importerar recipe

        try:
            r, _ = effekter.add(
                r, settings, sounds=profile.music != "forbidden", level=profile.effects_level
            )
        except Exception as error:  # som i effektfinish: klippet ska alltid gå att öppna
            logger.warning("Clip %s opens without effects: %s", r["clip_id"], error, exc_info=True)
    r["tracks"] += _auto_music(profile, settings)
    return r


def default_recipe(
    clip: dict, profile: Profile, settings: Settings, cut: editor.Cut | None = None
) -> dict:
    """Receptet ur ett befintligt klipp: samma bitar, ord och texter som dagens finish (beslut B4 för källan).
    cut: råklippet i en redigering som inte är sparad än. Utan cut gäller det som ligger på disken."""
    if cut is None:
        raw = editor.raw_path(clip, settings)
        if raw is None or not raw.is_file():
            raise ValueError("The raw clip is missing, so the clip cannot be opened in the editor.")
        cut = editor.saved_cut(raw, clip["start_s"])
    raw, original, data, in_s, start = cut
    info = probe(raw)
    vod = settings.work_dir / clip["vod_id"] / f"{clip['vod_id']}.mp4"
    if vod.is_file() and start is not None:
        src, begin, kind, offset = vod, float(start) + in_s, "vod", 0.0
    else:
        src, begin, kind, offset = original, in_s, "raw", start
    src_info = info if src == raw else probe(src)

    words = raw_words(data, in_s, info["duration"], profile)
    cuts, cold_open = _plan_cuts(raw, words, data, in_s, profile)

    caption = (data or {}).get("caption") or {}
    layout = _first_layout(data, _reframe(profile, settings), src_info, kind == "vod", settings)
    shown = data is not None and (caption.get("enabled", True) or bool(words))  # ord i filen bränns alltid in
    captions = caption_track(
        layout["mode"], words, layout["split"], caption.get("style", "box")
    ) | {"enabled": shown}

    tracks: list[dict] = [
        captions,
        {"id": "rubrik", "type": "text", "role": "headline", "text": headline_text(clip)},
    ]
    if profile.text:
        tracks.append(
            {"id": "kampanjtext", "type": "text", "role": "campaign_text", "text": profile.text}
        )
    if editor._has_overlay(profile, settings):
        tracks.append(
            {
                "id": "overlay",
                "type": "image",
                "role": "campaign_overlay",
                "src": profile.overlay_file,
            }
        )
    made = {
        "version": 1,
        "rendered_version": None,
        "clip_id": clip["id"],
        "source": {
            "kind": kind,
            "file": os.path.relpath(src, settings.root),
            "in": begin,
            "out": begin + info["duration"],
            "min": 0.0,
            "max": max(src_info["duration"], begin + info["duration"]),
            "offset": offset,
            "width": src_info["width"],
            "height": src_info["height"],
            "fps": src_info["fps"],
        },
        "format": {"width": 1080, "height": 1920, "fps": int(round(info["fps"])) or 30},
        "layout": layout,
        "cuts": normalize_cuts(cuts, info["duration"]),
        "cold_open": cold_open,
        "tracks": tracks,
    }
    delad.settle_box(made, settings)  # före effekterna: de läggs runt ansiktet i rutan
    return _extras(made, profile, settings)


# ---------- PUT ----------


def _source_words(
    recipe: dict, clip: dict, profile: Profile, settings: Settings
) -> list[dict] | None:
    """Orden i källan mellan in och out, med tider från in. VOD: ur transkriptet. Råklipp: ur ordfilen.
    None när transkriptet eller ordfilen inte går att läsa."""
    s = recipe["source"]
    if s["kind"] == "vod":
        try:
            path = settings.work_dir / clip["vod_id"] / "transcript.json"
            transcript = Transcript.from_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        found = pick_words(transcript, s["in"], s["out"])
    else:
        raw = editor.raw_path(clip, settings)
        data = (
            load_words(raw, editor.source_path(raw)) if raw is not None and raw.is_file() else None
        )
        if data is None:
            return None
        found = [
            {**w, "start": round(w["start"] - s["in"], 3), "end": round(w["end"] - s["in"], 3)}
            for w in data.get("words", [])
            if s["in"] <= w["start"] and w["end"] <= s["out"] + 0.5
        ]
    if profile.mask_swears:
        found = mask_words(found)
    return [{"text": w["word"], "start": w["start"], "end": w["end"]} for w in found]


def _new_words(recipe: dict, clip: dict, profile: Profile, settings: Settings) -> None:
    """in eller out har ändrats: orden tas om ur källan. Webben har redan flyttat cuts, cold_open, ord och
    textlager så att de ligger kvar i källan. Ett ord med samma tid i källan (source.in + start) som ett ord i
    receptet behåller Robins text och stil."""
    captions = _captions(recipe)
    if captions is None:
        return
    old = captions["words"]  # tider från det nya in, som orden ur källan: källtiden jämförs direkt
    words = _source_words(recipe, clip, profile, settings)
    if words is not None:  # orden under montaget (mute) hör inte till texten, som i montage._recipe
        words = [w for w in words if not muted(recipe, w["start"])]
    if words is None:  # källan går inte att läsa: Robins ord inom det nya intervallet behålls
        captions["words"] = [
            w for w in old if 0 <= w["start"] and w["end"] <= _duration(recipe) + 0.5
        ]
        return
    for w in words:
        same = next((o for o in old if abs(o["start"] - w["start"]) <= SAME_WORD_S), None)
        if same is not None:
            w["text"] = same["text"]
            if same.get("style"):
                w["style"] = same["style"]
    captions["words"] = words


def _trim(recipe: dict, clip: dict, profile: Profile, settings: Settings) -> None:
    """in eller out har ändrats: ord ur källan, cold_open inom 0..längd (null om den hamnar utanför) och inga
    textlager helt utanför. Före validate, så att ett kortare klipp inte ger 400."""
    duration = _duration(recipe)
    _new_words(recipe, clip, profile, settings)
    cold = recipe.get("cold_open")
    if cold is not None:
        a, b = max(0.0, cold[0]), min(duration, cold[1])
        recipe["cold_open"] = [a, b] if b - a >= 0.1 else None
    recipe["tracks"] = [
        t
        for t in recipe["tracks"]
        if t.get("type") != "text"
        or t.get("role")
        or ((t.get("start") or 0) < duration and (t.get("end") is None or t["end"] > 0))
    ]
    for t in recipe["tracks"]:
        if t.get("type") == "text" and not t.get("role") and (t.get("start") or 0) < 0:
            t["start"] = 0.0


def _checked(saved: dict, new: dict, clip: dict, profile: Profile, settings: Settings) -> dict:
    """Ett nytt recept från webben, kontrollerat (validate). Källans fil, gränser och storlek, formatet, klippets
    id, rendered_version och overlayns bild tas från det sparade receptet."""
    new = copy.deepcopy(_dict(new, "The recipe"))
    source = _dict(new.get("source"), "source")
    new["source"] = {**saved["source"], "in": source.get("in"), "out": source.get("out")}
    new.update(
        clip_id=saved["clip_id"],
        rendered_version=saved.get("rendered_version"),
        version=saved["version"],
        format=saved["format"],
    )
    overlay = next(
        (t["src"] for t in saved["tracks"] if t.get("type") == "image"), profile.overlay_file
    )
    for t in new.get("tracks") or []:
        if isinstance(t, dict) and t.get("type") == "image":
            t["src"] = overlay
    old = saved["source"]
    if (new["source"]["in"], new["source"]["out"]) != (old["in"], old["out"]):
        try:
            _num(new["source"]["out"] - new["source"]["in"], "The length", 0.1)
            _trim(new, clip, profile, settings)
        except (TypeError, KeyError, AttributeError, IndexError, ValueError):
            pass  # trasigt recept: validate säger vad som är fel
    return validate(new)


def find_face(saved: dict, new: dict, clip: dict, profile: Profile, settings: Settings) -> None:
    """Söker ansiktet när new är split och ska få en ny ruta. Anroparen gör det innan den tar sitt lås: sökningen tar
    sekunder, och sedan har settle_box svaret i cachen. Källan är den sparade. ValueError när new är trasigt."""
    layout = new.get("layout")
    if isinstance(layout, dict) and layout.get("mode") == "split":
        delad.settle_box(_checked(saved, new, clip, profile, settings), settings)


def update(saved: dict, new: dict, clip: dict, profile: Profile, settings: Settings) -> dict:
    """Ett nytt recept från webben, normaliserat och med nästa version (se _checked)."""
    recipe = _checked(saved, new, clip, profile, settings)
    sent = {**recipe["layout"]}
    delad.settle(recipe, saved, settings)
    layout = recipe["layout"]
    if layout["mode"] == "split" and layout.get("game") != sent.get("game"):  # servern valde rutan efter ansiktet
        delad.move_zoom(recipe, {**sent, "game": None})  # utan ruta räknar webben i mitten
    recipe["cuts"] = normalize_cuts(recipe["cuts"], _duration(recipe))
    recipe["version"] = saved["version"] + 1
    return recipe


# ---------- fil ----------


def path(clip_id: int, settings: Settings) -> Path:
    return settings.data_dir / "recept" / f"{int(clip_id)}.json"


def load(clip_id: int, settings: Settings) -> dict | None:
    try:
        data = json.loads(path(clip_id, settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save(recipe: dict, settings: Settings) -> None:
    """Spara receptet. Sätter "schema": 2 på receptet (det enda som skiljer version 2 från 1)."""
    recipe["schema"] = SCHEMA
    target = path(recipe["clip_id"], settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        tmp.write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def source_path(recipe: dict, settings: Settings) -> Path | None:
    """Receptets källfil, bara om den finns och ligger under KLIPP_ROOT, work/ eller out/ (de kan vara länkar till
    en annan disk)."""
    file = (settings.root / recipe["source"]["file"]).resolve()
    roots = (settings.root, settings.work_dir, settings.out_dir)
    inside = any(file.is_relative_to(folder.resolve()) for folder in roots)
    return file if inside and file.is_file() else None


def remove(clip_id: int, settings: Settings) -> None:
    path(clip_id, settings).unlink(missing_ok=True)
