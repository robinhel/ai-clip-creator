"""Undertexten och de fria textlagren ur receptet som en ASS-fil, som finish_clip bränner in med libass.

PlayResX/PlayResY är receptets format, och position, storlek och kontur är andelar av höjden, så att samma recept
hamnar på samma relativa plats i alla storlekar. Typsnitten läses ur FONTS (fontsdir i finish). Rubriken,
kampanjtexten och overlayen ritas av finish_clip, inte här. Sidorna följer de delade reglerna i
campaign.recipe och web/lib/recipe.ts.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from clipsmith.rendering.captions import _ass_time

from .finish import FONTS

__all__ = ["FONTS", "pages", "write_ass"]

GAP_S = 0.5  # en lucka så lång börjar en ny sida
HOLD_S = 0.8  # en sida syns högst så länge efter sista ordet
LINE_CHARS = 14  # en längre sida delas i två rader (max_lines 2)
SHADOW = 0.004  # skuggans avstånd, andel av höjden
BOX_PAD = 0.25  # rutans luft runt ordet, andel av textens storlek
_SPECIAL = re.compile(r"[{}\\]")  # skulle starta en tagg i ASS
# libass hittar Montserrat-filen bara på dess fullständiga namn; "Montserrat" ger systemets Helvetica.
LIBASS_NAMES = {"Montserrat": "Montserrat ExtraBold"}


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


def _page_text(track: dict, page: list[list[dict]], at: float, box: bool) -> str:
    """Sidan vid tiden at, med orden sagda, aktiva eller kommande som i webben (wordColor). box: rutans lager,
    där bara det aktiva ordets ruta syns."""
    return "\\N".join(" ".join(_word_text(track, word, at, box) for word in line) for line in page)


def _word_text(track: dict, word: dict, at: float, box: bool) -> str:
    """Ordet med sina taggar vid tiden at."""
    state = "spoken" if at >= word["end"] else "active" if at >= word["start"] else "upcoming"
    colour, shown = _word_colour(track, word, state)
    scale = round(100 * float((word.get("style") or {}).get("scale") or 1))
    text = _clean(word["text"])
    text = text.upper() if track["style"].get("uppercase", False) else text
    if box:
        tag = f"\\fscx{scale}\\fscy{scale}\\3a&H{'00' if state == 'active' else 'FF'}&"
    else:
        tag = f"\\1c&H{_bgr(colour)}&\\fscx{scale}\\fscy{scale}" + ("" if shown else "\\alpha&HFF&")
    return f"{{{tag}}}{text}"


def _caption_events(
    track: dict, words: list[dict], size: tuple[int, int]
) -> list[tuple[int, str, float, float, str]]:
    width, height = size
    pos = f"{{\\an5\\pos({_n(track['position']['x'] * width)},{_n(track['position']['y'] * height)})}}"
    found = pages(words, int(track["words_per_page"]), int(track["max_lines"]))
    events = []
    for p, page in enumerate(found):
        next_start = found[p + 1][0][0]["start"] if p + 1 < len(found) else math.inf
        events += _page_events(track, page, next_start, pos)
    return events


def _page_events(
    track: dict, page: list[list[dict]], next_start: float, pos: str
) -> list[tuple[int, str, float, float, str]]:
    """Sidan till nästa sidas start, högst HOLD_S efter sista ordet. Nytt event vid varje ords start och slut."""
    flat = [w for line in page for w in line]
    end = min(next_start, flat[-1]["end"] + HOLD_S)
    times = sorted(
        {flat[0]["start"], end, *(t for w in flat for t in (w["start"], w["end"]) if t < end)}
    )
    events = []
    for a, b in zip(times, times[1:]):
        if track["style"].get("box"):
            events.append(
                (0, "Box", a, b, pos + "{\\1a&HFF&\\4a&HFF&}" + _page_text(track, page, a, True))
            )
        events.append((1, "Text", a, b, pos + _page_text(track, page, a, False)))
    return events


def _out_time(t: float, pieces: list[tuple[float, float]], cold_open: bool) -> float:
    """Tid från source.in till det färdiga klippets tid. En tid i ett borttaget intervall blir nästa bits början."""
    offset = pieces[0][1] - pieces[0][0] if cold_open else 0.0
    for start, end in pieces[1:] if cold_open else pieces:
        if t <= end:
            return offset + max(0.0, t - start)
        offset += end - start
    return offset


def _text_events(recipe: dict, size: tuple[int, int]) -> list[tuple[int, str, float, float, str]]:
    layers = [t for t in recipe["tracks"] if t.get("type") == "text" and not t.get("role")]
    if not layers:
        return []
    from .recipe import kept_pieces  # bara när det finns textlager

    pieces, cold = kept_pieces(recipe), bool(recipe.get("cold_open"))
    total = sum(end - start for start, end in pieces)
    events = []
    for layer in layers:
        a = _out_time(float(layer.get("start") or 0.0), pieces, cold)
        b = total if layer.get("end") is None else _out_time(float(layer["end"]), pieces, cold)
        if b > a:
            events.append(
                (2, "Text", a, b, f"{{{_layer_tags(layer, size)}}}{_clean(layer.get('text', ''))}")
            )
    return events


def _layer_tags(layer: dict, size: tuple[int, int]) -> str:
    """Textlagrets plats, typsnitt, färger, skala och rotation som ASS-taggar."""
    width, height = size
    tr, st = layer.get("transform") or {}, layer.get("style") or {}
    scale, rotate = round(100 * float(tr.get("scale", 1))), float(tr.get("rotate", 0))
    return (
        f"\\an5\\pos({_n(tr.get('x', 0.5) * width)},{_n(tr.get('y', 0.5) * height)})"
        f"\\fn{_font(st.get('font', 'Montserrat'))}\\fs{_n(st.get('size', 0.05) * height)}"
        f"\\1c&H{_bgr(st.get('color', '#FFFFFF'))}&\\3c&H{_bgr(st.get('stroke', '#000000'))}&"
        f"\\bord{_n(st.get('stroke_width', 0.004) * height)}\\fscx{scale}\\fscy{scale}"
        f"\\frz{_n(-rotate) if rotate else 0}"
    )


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
    events = _caption_events(track, words, size) if track and track.get("enabled", True) else []
    events += _text_events(recipe, size)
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
