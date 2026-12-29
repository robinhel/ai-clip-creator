"""Undertexten och de fria textlagren ur receptet som en ASS-fil, som finish_clip bränner in med libass.

PlayResX/PlayResY är receptets format, och position, storlek och kontur är andelar av höjden, så att samma recept
hamnar på samma relativa plats i alla storlekar. Typsnitten läses ur FONTS (fontsdir i finish). Rubriken,
kampanjtexten och overlayen ritas av finish_clip, inte här. Sidorna följer de delade reglerna i
campaign.recipe och web/lib/recipe.ts.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from pathlib import Path

from clipsmith.rendering.captions import _ass_time

from .finish import FONTS
from .recipe import caption_track, ease, kept_pieces, value_at

__all__ = ["FONTS", "out_time", "pages", "write_ass", "write_words"]

GAP_S = 0.5  # en lucka så lång börjar en ny sida
HOLD_S = 0.8  # en sida syns högst så länge efter sista ordet
LINE_CHARS = 14  # en längre sida delas i två rader (max_lines 2)
SHADOW = 0.004  # skuggans avstånd, andel av höjden
BOX_PAD = 0.25  # rutans luft runt ordet, andel av textens storlek
_SPECIAL = re.compile(r"[{}\\]")  # skulle starta en tagg i ASS
# libass hittar Montserrat-filen bara på dess fullständiga namn; "Montserrat" ger systemets Helvetica.
LIBASS_NAMES = {"Montserrat": "Montserrat ExtraBold", "Poppins": "Poppins Bold"}
LOOK = {"x": 0.5, "y": 0.5, "scale": 1.0, "rotate": 0.0, "opacity": 1.0}  # transformens förval
STEPS = 8  # en kurva delas i så många raka steg, eftersom move och t i ASS är raka
SLIDE = 0.05  # slide-up och slide-down: så långt texten glider, andel av höjden
HIDDEN = "{\\alpha&HFF&}"  # typewriter: bokstäverna efter den här syns inte än

Look = dict[str, float]
Motion = list[
    tuple[float, float, Look, Look]
]  # (start, slut, utseendet vid start, vid slut) i klippets tid


def pages(words: list[dict], words_per_page: int, max_lines: int) -> list[list[list[dict]]]:
    """Orden som sidor av rader. Ny sida vid words_per_page ord eller en lucka på minst GAP_S."""
    found: list[list[dict]] = []
    for word in words:
        if not found or _full(found[-1], word, words_per_page):
            found.append([])
        found[-1].append(word)
    return [_lines(page, max_lines) for page in found]


def _full(page: list[dict], word: dict, words_per_page: int) -> bool:
    """Ordet börjar en ny sida: sidan har sina ord, eller luckan före ordet är minst GAP_S."""
    return len(page) >= words_per_page or word["start"] - page[-1]["end"] >= GAP_S - 1e-6


def _too_long(page: list[dict]) -> bool:
    return len(page) > 1 and len(" ".join(w["text"] for w in page)) > LINE_CHARS


def _lines(page: list[dict], max_lines: int) -> list[list[dict]]:
    if max_lines >= 2 and _too_long(page):
        half = math.ceil(len(page) / 2)
        return [page[:half], page[half:]]
    return [page]


def _n(value: float) -> str:
    return f"{round(value, 2):g}"


def _bgr(hex_colour: str) -> str:
    """#RRGGBB som ASS: BBGGRR."""
    h = hex_colour.lstrip("#").upper()
    return f"{h[4:6]}{h[2:4]}{h[0:2]}"


def _clean(text: str) -> str:
    return _SPECIAL.sub("", str(text)).strip()


def _font(name: str) -> str:
    name = _clean(name).replace(",", "")
    return LIBASS_NAMES.get(name, name)


def _word_colour(track: dict, word: dict, state: str) -> tuple[str, bool]:
    """Ordets färg i läget spoken, active eller upcoming, och om det syns."""
    style, animation = track["style"], track.get("animation", "word-highlight")
    if animation == "karaoke":
        colour = style["upcoming"] if state == "upcoming" else style["active"]
    else:
        colour = style[state]
    own = (word.get("style") or {}).get("color")
    return own or colour, not (animation == "word-by-word" and state == "upcoming")


def _page_text(
    track: dict, page: list[list[dict]], at: float, box: bool, look: tuple[Look, Look] | None = None
) -> str:
    """Sidan vid tiden at, med orden sagda, aktiva eller kommande som i webben (wordColor). box: rutans lager,
    där bara det aktiva ordets ruta syns. look: undertextens nyckelbilder (skala och genomskinlighet) från
    händelsens början till slut."""
    return "\\N".join(
        " ".join(_word_text(track, word, at, box, look) for word in line) for line in page
    )


def _hex(opacity: float) -> str:
    return f"{round((1 - min(1.0, max(0.0, opacity))) * 255):02X}"


def _alpha(opacity: float) -> str:
    """Fyllning och kontur genomskinliga som opacity. Skuggan är halvgenomskinlig redan (&H80 i stilen)."""
    shadow = 255 - round(min(1.0, max(0.0, opacity)) * 0x7F)
    return f"\\1a&H{_hex(opacity)}&\\3a&H{_hex(opacity)}&\\4a&H{shadow:02X}&"


def _tween(start: str, end: str) -> str:
    """Taggarna start, och \\t till end över hela händelsen om de skiljer sig."""
    return start + (f"\\t({end})" if end != start else "")


def _word_text(
    track: dict, word: dict, at: float, box: bool, look: tuple[Look, Look] | None = None
) -> str:
    """Ordet med sina taggar vid tiden at."""
    state = "spoken" if at >= word["end"] else "active" if at >= word["start"] else "upcoming"
    colour, shown = _word_colour(track, word, state)
    own = float((word.get("style") or {}).get("scale") or 1)
    text = _clean(word["text"])
    text = text.upper() if track["style"].get("uppercase", False) else text
    if look is None:
        scale = round(100 * own)
        if box:
            tag = f"\\fscx{scale}\\fscy{scale}\\3a&H{'00' if state == 'active' else 'FF'}&"
        else:
            tag = f"\\1c&H{_bgr(colour)}&\\fscx{scale}\\fscy{scale}" + (
                "" if shown else "\\alpha&HFF&"
            )
        return f"{{{tag}}}{text}"
    faded = any(v["opacity"] < 1 for v in look)

    def tags(v: Look) -> str:
        scale = round(100 * own * v["scale"])
        out = f"\\fscx{scale}\\fscy{scale}"
        if box:
            return out + f"\\3a&H{_hex(v['opacity']) if state == 'active' else 'FF'}&"
        return out + (_alpha(v["opacity"]) if faded and shown else "")

    hide = "" if shown or box else "\\alpha&HFF&"
    first = "" if box else f"\\1c&H{_bgr(colour)}&"
    return f"{{{first}{_tween(tags(look[0]), tags(look[1]))}{hide}}}{text}"


def _caption_events(
    recipe: dict, track: dict, words: list[dict], size: tuple[int, int], shift: float = 0.0
) -> list[tuple[int, str, float, float, str]]:
    width, height = size
    position = track["position"]
    pos = f"{{\\an5\\pos({_n(position['x'] * width)},{_n(position['y'] * height)})}}"
    motion = None
    if track.get("keyframes"):
        base = {**LOOK, "x": float(position["x"]), "y": float(position["y"])}
        motion = _motion(recipe, track["keyframes"], lambda o, s: _keyed(track, base, s))
    found = pages(words, int(track["words_per_page"]), int(track["max_lines"]))
    events = []
    for p, page in enumerate(found):
        next_start = found[p + 1][0][0]["start"] if p + 1 < len(found) else math.inf
        events += _page_events(track, page, next_start, pos, motion, size, shift)
    return events


def _page_events(
    track: dict,
    page: list[list[dict]],
    next_start: float,
    pos: str,
    motion: Callable[[float, float, list[float]], Motion] | None = None,
    size: tuple[int, int] = (0, 0),
    shift: float = 0.0,
) -> list[tuple[int, str, float, float, str]]:
    """Sidan till nästa sidas start, högst HOLD_S efter sista ordet. Nytt event vid varje ords start och slut.
    motion: undertextens nyckelbilder, som delar varje event i raka steg med egen plats, skala och
    genomskinlighet. Stegen delas också vid shift (write_ass)."""
    flat = [w for line in page for w in line]
    end = min(next_start, flat[-1]["end"] + HOLD_S)
    times = sorted(
        {flat[0]["start"], end, *(t for w in flat for t in (w["start"], w["end"]) if t < end)}
    )
    events = []
    for a, b in zip(times, times[1:]):
        steps: list[tuple[float, float, tuple[Look, Look] | None]] = (
            [(o0, o1, (v0, v1)) for o0, o1, v0, v1 in motion(a, b, [shift])]
            if motion
            else [(a, b, None)]
        )
        for o0, o1, look in steps:
            place = f"{{\\an5{_place(*look, size)}}}" if look else pos
            if track["style"].get("box"):
                box = place + "{\\1a&HFF&\\4a&HFF&}" + _page_text(track, page, a, True, look)
                events.append((0, "Box", o0, o1, box))
            events.append((1, "Text", o0, o1, place + _page_text(track, page, a, False, look)))
    return events


def _keyed(track: dict, base: Look, s: float) -> Look:
    """Utseendet vid källans tid s (från source.in) ur spårets nyckelbilder."""
    return {**base, **value_at(track["keyframes"], base, s)}


def _place(v0: Look, v1: Look, size: tuple[int, int]) -> str:
    width, height = size
    x0, y0 = _n(v0["x"] * width), _n(v0["y"] * height)
    x1, y1 = _n(v1["x"] * width), _n(v1["y"] * height)
    return f"\\pos({x0},{y0})" if (x0, y0) == (x1, y1) else f"\\move({x0},{y0},{x1},{y1})"


def _spans(
    pieces: list[tuple[float, float]], a: float, b: float, marks: list[float]
) -> list[tuple[float, float, float]]:
    """[a, b] på det färdiga klippets tid i delar (start, slut, källans tid vid start): en per bit, delad vid
    marks (källans tider, nyckelbilderna). Inom en del går källan och klippet i takt."""
    out, at = [], 0.0
    for start, end in pieces:
        lo, hi = max(a, at), min(b, at + end - start)
        if hi > lo:
            s_lo, s_hi = start + lo - at, start + hi - at
            bounds = [s_lo, *sorted(m for m in marks if s_lo < m < s_hi), s_hi]
            out += [(at + x - start, at + y - start, x) for x, y in zip(bounds, bounds[1:])]
        at += end - start
    return out


def _straight(look: Callable[[float, float], Look], o0: float, o1: float, s0: float) -> bool:
    """Utseendet ändras rakt (linjärt) mellan o0 och o1, mätt på en tredjedel och två tredjedelar av vägen."""
    v0, v1 = look(o0, s0), look(o1, s0 + o1 - o0)
    for u in (1 / 3, 2 / 3):
        mid = look(o0 + (o1 - o0) * u, s0 + (o1 - o0) * u)
        if any(abs(mid[k] - (v0[k] + (v1[k] - v0[k]) * u)) > 1e-4 for k in LOOK):
            return False
    return True


def _motion(
    recipe: dict, keyframes: list[dict], look: Callable[[float, float], Look]
) -> Callable[[float, float, list[float]], Motion]:
    """En funktion som delar [a, b] (klippets tid) i raka steg med utseendet vid start och slut. look(o, s) ger
    utseendet vid klippets tid o och källans tid s. Delas vid bitarna, nyckelbilderna och marks (klippets tid),
    och i STEPS steg där kurvan inte är rak."""
    pieces = kept_pieces(recipe)
    times = [float(k["t"]) for k in keyframes]

    def split(a: float, b: float, marks: list[float]) -> Motion:
        steps: Motion = []
        for o0, o1, s0 in _spans(pieces, a, b, times):
            bounds = [o0, *sorted(m for m in marks if o0 < m < o1), o1]
            for x, y in zip(bounds, bounds[1:]):
                n = 1 if _straight(look, x, y, s0 + x - o0) else STEPS
                for i in range(n):
                    p, q = x + (y - x) * i / n, x + (y - x) * (i + 1) / n
                    steps.append((p, q, look(p, s0 + p - o0), look(q, s0 + q - o0)))
        return steps

    return split


def out_time(t: float, pieces: list[tuple[float, float]], cold_open: bool) -> float:
    """Tid från source.in till det färdiga klippets tid. En tid i ett borttaget intervall blir nästa bits början."""
    offset = pieces[0][1] - pieces[0][0] if cold_open else 0.0
    for start, end in pieces[1:] if cold_open else pieces:
        if t <= end:
            return offset + max(0.0, t - start)
        offset += end - start
    return offset


def _text_events(
    recipe: dict, size: tuple[int, int], shift: float = 0.0
) -> list[tuple[int, str, float, float, str]]:
    layers = [t for t in recipe["tracks"] if t.get("type") == "text" and not t.get("role")]
    if not layers:
        return []
    pieces, cold = kept_pieces(recipe), bool(recipe.get("cold_open"))
    total = sum(end - start for start, end in pieces)
    events = []
    for layer in layers:
        a = out_time(float(layer.get("start") or 0.0), pieces, cold)
        b = total if layer.get("end") is None else out_time(float(layer["end"]), pieces, cold)
        if b <= a:
            continue
        text = _clean(layer.get("text", ""))
        anim = layer.get("animation") or {}
        if (
            not layer.get("keyframes")
            and anim.get("in", "none") == anim.get("out", "none") == "none"
        ):
            base = _base(layer)
            events.append((2, "Text", a, b, f"{{{_layer_tags(layer, size, base, base)}}}{text}"))
            continue
        events += _moving_layer(recipe, layer, text, a, b, size, shift)
    return events


def _base(layer: dict) -> Look:
    tr = layer.get("transform") or {}
    return {k: float(tr.get(k, v)) for k, v in LOOK.items()}


def _animate(v: Look, kind: str, u: float) -> None:
    """In- eller utanimationen på utseendet v, där u går från 0 (osynlig) till 1 (som utan animation)."""
    u = min(1.0, max(0.0, u))
    if kind == "fade":
        v["opacity"] *= u
    elif kind == "pop":
        v["scale"] *= ease("out", u)
    elif kind in ("slide-up", "slide-down"):
        v["y"] += SLIDE * (1 - ease("out", u))
        v["opacity"] *= u


def _moving_layer(
    recipe: dict,
    layer: dict,
    text: str,
    a: float,
    b: float,
    size: tuple[int, int],
    shift: float = 0.0,
) -> list[tuple[int, str, float, float, str]]:
    """Ett textlager med nyckelbilder eller animation: ett event per rakt steg, delat också vid shift."""
    base, keys = _base(layer), layer.get("keyframes") or []
    anim = layer.get("animation") or {}
    kind_in, kind_out = anim.get("in", "none"), anim.get("out", "none")
    d = min(float(anim.get("duration", 0.3)), (b - a) / 2)

    def look(o: float, s: float) -> Look:
        v = {**base, **value_at(keys, base, s)} if keys else dict(base)
        if kind_in != "none" and d > 0 and o < a + d:
            _animate(v, kind_in, (o - a) / d)
        if kind_out != "none" and d > 0 and o > b - d:
            _animate(v, kind_out, (b - o) / d)
        return v

    marks = [a + d] if kind_in != "none" else []
    marks += [b - d] if kind_out != "none" else []
    marks.append(shift)
    typed = len(text) if kind_in == "typewriter" and d > 0 else 0
    marks += [a + d * k / typed for k in range(1, typed)]
    events = []
    for o0, o1, v0, v1 in _motion(recipe, keys, look)(a, b, marks):
        shown = text
        if typed and o0 < a + d - 1e-6:
            k = min(typed, math.floor((o0 - a) / d * typed + 1e-6) + 1)
            shown = text[:k] + (HIDDEN + text[k:] if k < typed else "")
        events.append((2, "Text", o0, o1, f"{{{_layer_tags(layer, size, v0, v1)}}}{shown}"))
    return events


def _look_tags(v: Look, faded: bool) -> str:
    scale, rotate = round(100 * v["scale"]), v["rotate"]
    return f"\\fscx{scale}\\fscy{scale}\\frz{_n(-rotate) if rotate else 0}" + (
        _alpha(v["opacity"]) if faded else ""
    )


def _layer_tags(layer: dict, size: tuple[int, int], v0: Look, v1: Look) -> str:
    """Textlagrets plats, typsnitt, färger, skala, rotation och genomskinlighet som ASS-taggar, från v0 vid
    händelsens början till v1 vid slutet (\\move och \\t)."""
    height = size[1]
    st = layer.get("style") or {}
    faded = v0["opacity"] < 1 or v1["opacity"] < 1
    return (
        f"\\an5{_place(v0, v1, size)}"
        f"\\fn{_font(st.get('font', 'Montserrat'))}\\fs{_n(st.get('size', 0.05) * height)}"
        f"\\1c&H{_bgr(st.get('color', '#FFFFFF'))}&\\3c&H{_bgr(st.get('stroke', '#000000'))}&"
        f"\\bord{_n(st.get('stroke_width', 0.004) * height)}"
        + _tween(_look_tags(v0, faded), _look_tags(v1, faded))
    )


def write_words(words: list[dict], out: Path, font: str | None = None) -> None:
    """Körningens undertext i split: orden (klippets tider) i editorns förval för läget, så att bilden blir lika."""
    track = caption_track("split", words)
    if font:
        track["style"]["font"] = font
    write_ass({"tracks": [track]}, words, out, (1080, 1920))


def write_ass(
    recipe: dict, words: list[dict], out: Path, size: tuple[int, int], shift: float = 0.0
) -> None:
    """ASS-filen för receptet i storleken size. words är output_words (det färdiga klippets tider). shift flyttar
    allt bakåt, så att en bit av klippet som börjar vid shift kan renderas för sig (recipe_render.frame)."""
    width, height = size
    track = next((t for t in recipe["tracks"] if t.get("type") == "captions"), None)
    style: dict = (
        track["style"]
        if track
        else {
            "font": "Montserrat",
            "size": 0.05,
            "stroke": "#000000",
            "stroke_width": 0.004,
            "shadow": False,
            "box": None,
        }
    )
    font, fs = _font(style.get("font", "Montserrat")), _n(style["size"] * height)
    shadow = _n(SHADOW * height) if style.get("shadow") else "0"
    box = style.get("box") or "#000000"
    events = (
        _caption_events(recipe, track, words, size, shift)
        if track and track.get("enabled", True)
        else []
    )
    # Stegen delas vid shift: ett steg som började före klipps annars till 0 av _ass_time, och \move och \t
    # sträcks då över resten av steget (fel plats i frame()).
    events += _text_events(recipe, size, shift)
    dialogue = [
        f"Dialogue: {layer},{_ass_time(a - shift)},{_ass_time(b - shift)},{name},,0,0,0,,{text}"
        for layer, name, a, b, text in events
        if b - shift > 0
    ]
    out.write_text(
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Text,{font},{fs},&H00FFFFFF,&H000000FF,&H00{_bgr(style.get('stroke', '#000000'))},&H80000000,"
        f"0,0,0,0,100,100,0,0,1,{_n(style.get('stroke_width', 0.004) * height)},{shadow},5,0,0,0,1\n"
        f"Style: Box,{font},{fs},&H00FFFFFF,&H000000FF,&H00{_bgr(box)},&H00000000,"
        f"0,0,0,0,100,100,0,0,3,{_n(BOX_PAD * style['size'] * height)},0,5,0,0,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(dialogue)
        + "\n",
        encoding="utf-8-sig",
    )
