"""Gör ett färdigt 9:16-klipp kampanjklart: overlay, text på skärmen, jämn ljudnivå.

Det här är ett eget ffmpeg-pass ovanpå klippet från clipsmith. Det betyder en
extra omkodning. Fas 2 i byggplanen flyttar in stegen i clipsmiths egen
rendering (rendering/clipper.py) så att klippet bara kodas en gång.
"""

from __future__ import annotations

import json
import math
import re
import tempfile
from collections.abc import Callable
from functools import cache
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

from clipsmith.rendering.clipper import SPLIT_SEAM, SQUARE_TOP, ZOOM_TOP
from PIL import Image, ImageDraw, ImageFont, features

from . import bakgrunder
from .audio import replace_audio
from .media import find_font, need, probe, run
from .profile import Profile
from .rubrik import EMOJI, MAX_EMOJI

WIDTH, HEIGHT = 1080, 1920
HOOK_FONT_SIZE = 64
HOOK_LINE_PX = 960  # bredaste raden, så att texten inte når bildens kanter (1080 px)
HOOK_MAX_LINES = 3
HOOK_GAP = 24  # zoom och square: luft mellan hookens sista rad och bilden
# Bildlägen där bilden står på svart: bildens överkant. Hooken står på det svarta ovanför.
PICTURE_TOP = {"zoom": ZOOM_TOP, "square": SQUARE_TOP}
HOOK_LINE = 1.25  # hookens radavstånd som del av storleken
HOOK_LINE_H = int(HOOK_FONT_SIZE * HOOK_LINE)  # en rad hook, med luft
HOOK_PAD = 24  # det svarta fältets luft ovanför första raden; under sista raden är luften raden ut
HOOK_SECONDS = 3  # formatmallarna: så länge en rubrik som kampanjen kräver syns (formatrender, formatmall.APP_HOOK)
FADE_S = 0.005  # ljudets övertoning i varje skarv mellan bitarna
# Övergången i en skarv (receptets cut.transition): halva tiden ut ur biten före och halva in i biten efter,
# så att klippets längd inte ändras. fade går genom svart på 0,2 s, flash genom vitt på 0,1 s.
TRANSITIONS = {"fade": (0.1, "black"), "flash": (0.05, "white")}
TEXT_LINE = 1.6  # kampanjens vita text: höjden den tar, som del av storleken
FONTS = Path(__file__).parent / "fonts"
HOOK_FONTS = {"sans": FONTS / "Montserrat-ExtraBold.ttf", "serif": FONTS / "DMSerifDisplay-Regular.ttf"}
# Emoji, pilar, symboler, dingbats (✨ ❤), ZWJ, keycap och U+FE0F: fonterna saknar dem och ritar tomma rutor.
# Emoji (rubrik.EMOJI) som Noto Color Emoji har ritas i stället som en bild (_emoji_png).
NO_GLYPH = re.compile("[\U00010000-\U0010ffff\u2190-\u2bff\u200d\u20e3\ufe0f]")
EMOJI_FONT = FONTS / "NotoColorEmoji.ttf"
EMOJI_SIZE = 109  # Noto Color Emoji är en bitmapfont med bara den här storleken; bilden skalas ner till raden
# En emojis bredd i raden: Notos advance vid storlek 109 är 135,71875 px för varje emoji
# (ImageFont.truetype(EMOJI_FONT, 109).getlength("😭")), skalad till HOOK_FONT_SIZE.
EMOJI_PX = 135.71875 * HOOK_FONT_SIZE / EMOJI_SIZE
EMOJI_SPLIT = re.compile(f"({EMOJI.pattern})")  # re.split med emojin kvar, varannan del
# split: rubriken står i en vit ruta mitt på skarven, svart i Poppins. Samma mått och radbrytning som
# web/components/editor/seam.ts, räknat i heltal (enheter * storlek), så att båda bryter lika.
SEAM_FONT = FONTS / "Poppins-Bold.ttf"
SEAM_UNITS: dict[str, int] = json.loads((FONTS / "widths.json").read_text(encoding="utf-8"))[SEAM_FONT.name]["widths"]
SEAM_EMOJI = 1245  # en emojis bredd i enheter, 1000 per em (Notos 135,71875 / 109)
SEAM_LINE = {60: 70, 56: 66, 52: 61, 48: 56}  # storlek till radavstånd, den största som ger två rader gäller
SEAM_TEXT_PX = 686  # bredaste raden: rutan slutar då vid 907, före TikToks knappar
SEAM_PAD_X, SEAM_PAD_Y, SEAM_RADIUS = 24, 20, 14
SEAM_MAX_LINES = 3


def _load_widths() -> dict[str, tuple[dict[str, float], float]]:
    """Per font i fonts/: (pixlar per tecken vid HOOK_FONT_SIZE, bredaste tecknet). widths.json är genererad
    ur fontfilerna (advance width och unitsPerEm)."""
    tables = {}
    for name, font in json.loads((FONTS / "widths.json").read_text(encoding="utf-8")).items():
        scale = HOOK_FONT_SIZE / font["units_per_em"]
        px = {char: width * scale for char, width in font["widths"].items()}
        tables[name] = (px, max(px.values()))
    return tables


HOOK_WIDTHS = _load_widths()

ENCODER_ARGS = {
    # -threads 4: högst 4 kärnor, datorn ska gå att använda
    "libx264": ["-c:v", "libx264", "-threads", "4", "-preset", "medium", "-crf", "19"],
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "21"],
    "h264_videotoolbox": ["-c:v", "h264_videotoolbox", "-b:v", "8M"],
}

# Mellanfilen: råklippet som finish, redigeraren och versionerna kodar om. Nästan förlustfri, så att
# slutklippet tappar kvalitet en gång och inte två eller tre. Provet (VOD 2919470283, SSIM mot crf 0):
# veryfast crf 12 lika bra som fast crf 14 men snabbare; videotoolbox 20M bäst och cirka 6 gånger snabbare.
MELLANFIL_ARGS = {
    "libx264": ["-c:v", "libx264", "-threads", "4", "-preset", "veryfast", "-crf", "12"],
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "14"],
    "h264_videotoolbox": ["-c:v", "h264_videotoolbox", "-b:v", "20M"],
}


def mellanfil_args(encoder: str) -> list[str]:
    """Mellanfilens kodarrader för KLIPP_ENCODER. En okänd kodare ger libx264."""
    return MELLANFIL_ARGS.get(encoder, MELLANFIL_ARGS["libx264"])


def _esc(value: str) -> str:
    """Skydda tecken som betyder något i ett ffmpeg-filter."""
    for char in ("\\", ":", "'", "%", ",", "[", "]", ";"):
        value = value.replace(char, "\\" + char)
    return value


def _hook_esc(value: str) -> str:
    """Text utan citattecken till drawtext: först optionsnivån, sedan filtergrafens nivå."""
    for char in "\\':":
        value = value.replace(char, "\\" + char)
    for char in "\\'[],;":
        value = value.replace(char, "\\" + char)
    return value


@cache
def _emoji_font() -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(EMOJI_FONT), EMOJI_SIZE)


def _noto_has(emoji: str) -> bool:
    """Noto Color Emoji har en bild för emojin (annars ritar den en tom ruta)."""
    _left, top, _right, bottom = _emoji_font().getbbox(emoji)
    return bottom > top


def hook_clean(title: str) -> str:
    """Rubriken som den bränns in: styrtecken blir blanksteg (NUL stoppar ffmpeg-anropet), tecken utan glyf i
    fonterna tas bort och blanksteg som blir kvar slås ihop. De första MAX_EMOJI emojin som Noto Color Emoji har
    blir kvar (en emoji med FE0F, hudton eller ZWJ räknas som en, rubrik.EMOJI). Bara emoji ger ""."""
    parts = EMOJI_SPLIT.split(re.sub(r"[\x00-\x1f]", " ", title))
    parts[::2] = [NO_GLYPH.sub("", part) for part in parts[::2]]
    if not "".join(parts[::2]).strip():
        return ""
    kept = 0
    for i in range(1, len(parts), 2):
        keep = kept < MAX_EMOJI and _noto_has(parts[i])
        kept += keep
        parts[i] = parts[i] if keep else ""
    return " ".join("".join(parts).split())


def _text_on_top(profile: Profile, has_overlay: bool) -> bool:
    """Kampanjens vita text ritas uppe. Overlayen har redan kanalens text, så den ritas bara utan overlay."""
    return bool(profile.text) and not has_overlay and profile.text_position == "top"


def _hook_start(profile: Profile, text_on_top: bool) -> int:
    """Högsta raden hooken får börja på: under den övre säkra zonen och kampanjens text."""
    return int(HEIGHT * profile.safe_top) + (int(profile.text_font_size * TEXT_LINE) if text_on_top else 0)


def _max_lines(start: int, frame: str) -> int:
    """I zoom och square bara så många rader som ryms mellan start och bilden, minst en."""
    if frame not in PICTURE_TOP:
        return HOOK_MAX_LINES
    room = PICTURE_TOP[frame] - HOOK_GAP - HOOK_FONT_SIZE - start
    return max(1, min(HOOK_MAX_LINES, 1 + room // HOOK_LINE_H))


def _style_font(profile: Profile) -> Path:
    return HOOK_FONTS["serif" if profile.hook_style == "serif" else "sans"]


def _line_px(line: str, fonts: list[str]) -> float:
    """Radens bredd enligt tabellen: det bredaste värdet per tecken i fonterna. Ett okänt tecken räknas som
    fontens bredaste."""
    return sum(max(HOOK_WIDTHS[font][0].get(char, HOOK_WIDTHS[font][1]) for font in fonts) for char in line)


def _hook_px(line: str, fonts: list[str]) -> float:
    """Hookens radbredd: varje emoji EMOJI_PX, resten med _line_px."""
    return len(EMOJI.findall(line)) * EMOJI_PX + _line_px(EMOJI.sub("", line), fonts)


def _split_word(word: str, fits: Callable[[str], bool]) -> list[str]:
    """Ett ord som ensamt är bredare än en rad delas, som textwrap gör."""
    pieces = [""]
    for char in word:
        if pieces[-1] and not fits(pieces[-1] + char):
            pieces.append("")
        pieces[-1] += char
    return pieces


def _with_ellipsis(line: str, fits: Callable[[str], bool]) -> str:
    """Sista raden med "…", kortad ord för ord tills den ryms."""
    while line and not fits(line + "…"):
        line = line.rsplit(" ", 1)[0] if " " in line else line[:-1]
    return line + "…"


def _wrap(text: str, fits: Callable[[str], bool], max_lines: int) -> list[str]:
    """Raderna efter bredd: så många ord som ryms på varje rad, högst max_lines rader, annars "…" sist."""
    lines: list[str] = []
    for word in text.split():
        joined = f"{lines[-1]} {word}" if lines else word
        if lines and fits(joined):
            lines[-1] = joined
        else:
            lines += _split_word(word, fits)
    if len(lines) <= max_lines:
        return lines
    return lines[: max_lines - 1] + [_with_ellipsis(lines[max_lines - 1], fits)]


def _hook_wrap(profile: Profile, title: str, own_font: bool, max_lines: int) -> list[str]:
    """Titelns rader, högst HOOK_LINE_PX breda och högst max_lines, också när kampanjen inte visar hooken. Stilen
    serif skrivs och mäts i versaler. Med en egen font (own_font) mäts raden med det bredaste värdet ur båda
    stilarnas tabeller. Emoji mäts med Notos bredd (_hook_px)."""
    title = hook_clean(title)
    if profile.hook_style == "serif":
        title = title.upper()
    fonts = list(HOOK_WIDTHS) if own_font else [_style_font(profile).name]
    return _wrap(title, lambda line: _hook_px(line, fonts) <= HOOK_LINE_PX, max_lines)


def _hook_lines(
    profile: Profile, title: str, text_on_top: bool = False, frame: str = "", own_font: bool = False
) -> list[str]:
    """Hookens rader i bilden (_hook_wrap), inga när kampanjen inte visar hooken."""
    if not profile.hook_text:
        return []
    return _hook_wrap(profile, title, own_font, _max_lines(_hook_start(profile, text_on_top), frame))


class SeamText(NamedTuple):
    """Rubriken i split: storleken, raderna och rutans bredd."""

    size: int
    lines: list[str]
    width: int


def _seam_units(line: str, font: str | None) -> int:
    """Radens bredd i tusendelar av storleken. font: en versions egen fontfil, som saknar tabell."""
    text = EMOJI.sub("", line)
    if font is None:
        own = sum(SEAM_UNITS.get(char, max(SEAM_UNITS.values())) for char in text)
    else:
        own = math.ceil(ImageFont.truetype(font, 1000).getlength(text))
    return own + SEAM_EMOJI * len(EMOJI.findall(line))


def _even_lines(lines: list[str], fits: Callable[[str], bool], units: Callable[[str], int]) -> list[str]:
    """Lika många rader, delade så att den bredaste blir så smal som möjligt. Vid lika: flest ord överst."""
    words = " ".join(lines).split()
    ways = []
    for cuts in combinations(range(1, len(words)), len(lines) - 1):
        way = [" ".join(words[a:b]) for a, b in zip((0, *cuts), (*cuts, len(words)))]
        if all(map(fits, way)):
            ways.append((max(map(units, way)), [-cut for cut in cuts], way))
    return min(ways)[2]


def seam_layout(title: str, font: str | None = None) -> SeamText:
    """Rubriken i rutan på skarven: den största storleken som ger högst två rader, annars tre rader i den minsta.
    Det som inte ryms kortas med "…". Ett ensamt ord eller en ensam emoji sist jämnas ut."""
    text = hook_clean(title)

    def units(line: str) -> int:
        return _seam_units(line, font)

    for size in SEAM_LINE:
        def fits(line: str, size: int = size) -> bool:
            return units(line) * size <= SEAM_TEXT_PX * 1000

        lines = _wrap(text, fits, SEAM_MAX_LINES)
        whole = " ".join(lines) == text  # inget ord är delat eller kortat
        if whole and len(lines) <= 2:
            break
    lonely = whole and len(lines) > 1 and " " not in lines[-1]
    if lonely:
        lines = _even_lines(lines, fits, units)
    widest = max(map(units, lines), default=0) * size / 1000
    return SeamText(size, lines, math.ceil((widest + 2 * SEAM_PAD_X) / 2) * 2)


def seam_height(title: str, font: str | None = None) -> int:
    """Rubrikrutans höjd på skarven. 0 utan text."""
    size, lines, _ = seam_layout(title, font)
    return len(lines) * SEAM_LINE[size] + 2 * SEAM_PAD_Y if lines else 0


def _hook_top(profile: Profile, text_on_top: bool, lines: int = 1, frame: str = "") -> int:
    """Hookens första rad. I bildläget zoom står den på det svarta precis ovanför bilden, i square mitt i
    det svarta ovanför bilden, men aldrig i den övre säkra zonen."""
    top = _hook_start(profile, text_on_top)
    block = HOOK_FONT_SIZE + (lines - 1) * HOOK_LINE_H
    if frame == "zoom":
        top = max(top, ZOOM_TOP - HOOK_GAP - block)
    elif frame == "square":
        # _max_lines keeps the block small, so centred it always ends HOOK_GAP or more above the picture
        top = max(top, (SQUARE_TOP - block) // 2)
    return top


def _overlay_used(profile: Profile, root: Path, overlay: Path | None) -> Path | None:
    """Overlayen klippet får: en egen eller kampanjens, om filen finns."""
    overlay = overlay or profile.overlay_path(root)
    return overlay if overlay is not None and overlay.exists() else None


def top_text_end(
    profile: Profile, root: Path, title: str, overlay: Path | None = None, frame: str = "",
    font_file: str | None = None,
) -> int:
    """Raden i bilden där texten uppe slutar: kampanjens text och hooken med sitt svarta fält. 0 när ingen text
    ritas uppe. Samma läge som build_filter ritar dem på, så att ett klistermärke kan läggas under. font_file:
    samma som till finish_clip, eftersom en egen font kan ge fler rader."""
    on_top = _text_on_top(profile, _overlay_used(profile, root, overlay) is not None)
    # split: rubriken står på skarven, inte uppe
    lines = [] if frame == "split" else _hook_lines(profile, title, on_top, frame, font_file is not None)
    if lines:
        return _hook_top(profile, on_top, len(lines), frame) + len(lines) * HOOK_LINE_H
    return _hook_top(profile, on_top) if on_top else 0


def hook_fits(
    profile: Profile, root: Path, title: str, overlay: Path | None = None, frame: str = "",
    font_file: str | None = None,
) -> bool:
    """Texten ryms i bilden utan "…", med samma radbrytning som build_filter och samma argument som top_text_end.
    Mäts också när kampanjen inte visar hooken (hook_text), eftersom den kan slås på."""
    if frame == "split":
        return "".join(seam_layout(title, font_file).lines).replace(" ", "") == hook_clean(title).replace(" ", "")
    on_top = _text_on_top(profile, _overlay_used(profile, root, overlay) is not None)
    most = _max_lines(_hook_start(profile, on_top), frame)
    return len(_hook_wrap(profile, title, font_file is not None, most + 1)) <= most


def _emoji_image(emoji: str, scale: float) -> tuple[Image.Image, int]:
    """Emojin i färg, och hur långt över baslinjen bilden börjar. Utan raqm ritar Pillow en ZWJ-sammansättning som
    flera bilder, så då ritas bara första tecknet."""
    ascent, descent = _emoji_font().getmetrics()
    one = Image.new("RGBA", (round(EMOJI_PX * EMOJI_SIZE / HOOK_FONT_SIZE), ascent + descent))
    glyph = emoji if features.check("raqm") else emoji[0]
    ImageDraw.Draw(one).text((0, ascent), glyph, font=_emoji_font(), anchor="ls", embedded_color=True)
    size = (round(one.width * scale), round(one.height * scale))
    return one.resize(size, Image.Resampling.LANCZOS), round(ascent * scale)


def _emoji_png(line: str, font: str, border: bool, path: Path) -> int:
    """Raden med emoji som en genomskinlig PNG (path): texten vit i fonten och storleken drawtext har, med samma
    svarta kant om border, och emojin i färg. Bilden har lika mycket luft på båda sidor om radens bredd, så att
    overlay x=(W-w)/2 centrerar raden som drawtexts x=(w-text_w)/2. Returnerar bildens överkant mätt från drawtexts
    y, som är textens översta pixel."""
    text_font = ImageFont.truetype(font, HOOK_FONT_SIZE)
    scale = HOOK_FONT_SIZE / EMOJI_SIZE
    parts = EMOJI_SPLIT.split(line)
    width = sum(text_font.getlength(part) for part in parts[::2]) + len(parts[1::2]) * EMOJI_PX
    size = (int(width) + 2 * HOOK_FONT_SIZE, 4 * HOOK_FONT_SIZE)
    base = 2 * HOOK_FONT_SIZE  # baslinjen
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    top = None
    x = float(HOOK_FONT_SIZE)
    for i, part in enumerate(parts):
        if i % 2 == 0:  # kanten (stroke 5, alpha 230) motsvarar borderw=5:bordercolor=black@0.9 i stacked
            draw.text((x, base), part, (255, 255, 255, 255), text_font, "ls", stroke_width=5 if border else 0,
                      stroke_fill=(0, 0, 0, 230))
            if part.strip():
                part_top = draw.textbbox((x, base), part, text_font, "ls")[1]
                top = part_top if top is None else min(top, part_top)
            x += text_font.getlength(part)
            continue
        one, above = _emoji_image(part, scale)
        image.alpha_composite(one, (round(x), base - above))
        x += EMOJI_PX
    image.save(path)
    if top is None:  # raden bara emoji
        top = draw.textbbox((0, base), "H", text_font, "ls")[1]
    return -top


def _seam_png(title: str, font: str | None, path: Path) -> int:
    """Rubrikrutan i split som PNG: vit med rundade hörn, svart text och emoji i färg. Returnerar höjden."""
    size, lines, width = seam_layout(title, font)
    line_px, height = SEAM_LINE[size], seam_height(title, font)
    text_font = ImageFont.truetype(font or str(SEAM_FONT), size)
    ascent, descent = text_font.getmetrics()
    corners = Image.new("L", (4 * width, 4 * height))  # ritas i 4x, så att hörnen blir mjuka
    ImageDraw.Draw(corners).rounded_rectangle((0, 0, 4 * width - 1, 4 * height - 1), 4 * SEAM_RADIUS, fill=255)
    image = Image.new("RGBA", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(lines):
        x = (width - _seam_units(line, font) * size / 1000) / 2
        base = SEAM_PAD_Y + i * line_px + round((line_px - ascent - descent) / 2 + ascent)  # som line-height i CSS
        for k, part in enumerate(EMOJI_SPLIT.split(line)):
            if k % 2:
                one, above = _emoji_image(part, size / EMOJI_SIZE)
                image.alpha_composite(one, (round(x), base - above))
            else:
                draw.text((x, base), part, "black", text_font, "ls")
            x += _seam_units(part, font) * size / 1000
    image.putalpha(corners.resize((width, height), Image.Resampling.LANCZOS))
    image.save(path)
    return height


def _seam_box(title: str, font: str | None, last: str, hook_dir: Path | None) -> list[str]:
    """Rubrikrutan mitt på skarven, ovanpå allt annat."""
    if hook_dir is None:
        raise ValueError("The headline in split needs hook_dir for its PNG.")
    png = hook_dir / "seam.png"
    y = SPLIT_SEAM - _seam_png(title, font, png) // 2
    return [f"movie=filename='{_esc(str(png))}'[seampng]",
            f"[{last}][seampng]overlay=x=(W-w)/2:y={y}:format=yuv444[withhook]"]


def _hook(
    profile: Profile, title: str, font: str | None, last: str, text_on_top: bool, frame: str = "",
    hook_dir: Path | None = None,
) -> list[str]:
    """Titeln vit och centrerad under övre säkra zonen hela klippet, på upp till tre rader (_hook_top). Utom i
    zoom och square, där bakgrunden redan är svart, ligger ett svart fält i full bredd bakom. I stacked ligger streamerns
    kamera överst, så där får texten en svart kant i stället för fält. I split står den i en ruta på skarven.
    font: stilens font om None."""
    if frame == "split":
        return _seam_box(title, font, last, hook_dir)
    lines = _hook_lines(profile, title, text_on_top, frame, font is not None)
    top = _hook_top(profile, text_on_top, len(lines), frame)
    font = font or str(_style_font(profile))
    parts = []
    color = "fontcolor=white"
    if frame == "stacked":
        color += ":borderw=5:bordercolor=black@0.9"
    elif frame not in PICTURE_TOP:
        height = HOOK_PAD + len(lines) * HOOK_LINE_H
        parts.append(f"[{last}]drawbox=x=0:y={top - HOOK_PAD}:w=iw:h={height}:color=black:t=fill[hookbar]")
        last = "hookbar"
    for i, line in enumerate(lines):
        out = "withhook" if i == len(lines) - 1 else f"hook{i}"
        y = top + i * HOOK_LINE_H
        if EMOJI.search(line):  # en rad med emoji: en PNG i hook_dir, med movie och overlay
            if hook_dir is None:
                raise ValueError(f"The hook line {line!r} has emoji and needs hook_dir for its PNG.")
            png = hook_dir / f"hook{i}.png"
            y += _emoji_png(line, font, frame == "stacked", png)
            # Ingen enable: rubriken syns hela klippet.
            # yuv444: i yuv420 avrundar overlay läget till jämna pixlar, och raden hamnade 1 px fel.
            parts += [f"movie=filename='{_esc(str(png))}'[hookpng{i}]",
                      f"[{last}][hookpng{i}]overlay=x=(W-w)/2:y={y}:format=yuv444[{out}]"]
        else:
            parts.append(
                f"[{last}]drawtext=fontfile='{_esc(font)}':expansion=none:text={_hook_esc(line)}:"
                f"x=(w-text_w)/2:y={y}:fontsize={HOOK_FONT_SIZE}:{color}[{out}]"
            )
        last = out
    return parts


def _fades(fades: list[tuple[str, str, float]]) -> str:
    """Bildens övergångar i en bit: (in eller out, fade eller flash, starttid i biten)."""
    out = ""
    for way, kind, at in fades:
        half, colour = TRANSITIONS[kind]
        out += f",fade=t={way}:st={at:.6f}:d={half:g}:c={colour}"
    return out


def _pieces(
    pieces: list[tuple[float, float]], has_audio: bool, cold_open: bool,
    fades: list[list[tuple[str, str, float]]] | None = None,
) -> list[str]:
    """Bitarna ur klippet efter varandra (tidskartan). Ut: [cv] och, med ljud, [ca]. Hooken (cold_open, första
    biten) läses från ingång 1, samma fil från hookens start: ur ingång 0 skulle bildrutorna före den vänta i
    minnet tills hooken är klar. fades: övergångarna per bit (_fades), None ger inga."""
    parts, inputs = [], ""
    for i, (start, end) in enumerate(pieces):
        src, span = ("1", f"duration={end - start:.6f}") if cold_open and i == 0 else \
            ("0", f"start={start:.6f}:end={end:.6f}")
        parts.append(f"[{src}:v]trim={span},setpts=PTS-STARTPTS{_fades(fades[i] if fades else [])}[v{i}]")
        inputs += f"[v{i}]"
        if has_audio:
            # Med flera bitar tonas ljudet in och ut i varje skarv (FADE_S), så att klippet inte klickar.
            fade = (f",afade=t=in:d={FADE_S},afade=t=out:st={end - start - FADE_S:.6f}:d={FADE_S}"
                    if len(pieces) > 1 else "")
            parts.append(f"[{src}:a]atrim={span},asetpts=PTS-STARTPTS{fade}[a{i}]")
            inputs += f"[a{i}]"
    outputs = "[cv][ca]" if has_audio else "[cv]"
    parts.append(f"{inputs}concat=n={len(pieces)}:v=1:a={int(has_audio)}{outputs}")
    return parts


def overlay_parts(profile: Profile, index: int, last: str) -> list[str]:
    """Kampanjens overlay från ingång index ovanpå [last], till [withov]."""
    if profile.overlay_mode == "full":
        size, position = f"{WIDTH}:{HEIGHT}", "0:0"
    else:
        size, position = f"{WIDTH}:-1", "0:0" if profile.overlay_mode == "top" else "0:H-h"
    return [f"[{index}:v]scale={size}[ov]", f"[{last}][ov]overlay={position}[withov]"]


def text_part(profile: Profile, font: str | None, last: str) -> str:
    """Kampanjens vita text ovanpå [last], till [withtext]. font är fontfilen; None ger ffmpegs."""
    if profile.text_position == "top":
        y = str(int(HEIGHT * profile.safe_top))
    else:
        y = f"h-text_h-{int(HEIGHT * profile.safe_bottom)}"
    font_part = f"fontfile='{_esc(font)}':" if font else ""
    return (f"[{last}]drawtext={font_part}text='{_esc(profile.text)}':"
            f"fontsize={profile.text_font_size}:fontcolor=white:"
            f"borderw=4:bordercolor=black@0.85:x=(w-text_w)/2:y={y}[withtext]")


def _background_chain(at: float, fps: float) -> str:
    """Bakgrundsvideon i läget split: fyller nederhalvan, från tiden at i den upprepade videon. Tiderna flyttas
    0,3 bildruta bakåt: klippets och bakgrundens tider avrundas olika, och lika tider gav ibland bildrutan före."""
    # shortcut: allt före at avkodas, eftersom -ss och -stream_loop ihop ger fel tider; byt om Exact frame blir
    # för långsam med stora bakgrundsfiler.
    size = f"{WIDTH}:{HEIGHT - SPLIT_SEAM}"
    return (f"trim=start={max(0.0, at - 1):.6f},settb=AVTB,setpts=PTS-{at + 0.3 / fps:.6f}/TB,"
            f"scale={size}:force_original_aspect_ratio=increase,crop={size},setsar=1")


def _under(index: int, background: str) -> str:
    """Bakgrundsvideon från ingång index på nederhalvan, mellan klippets filter och undertexten."""
    return f"[klipp];[{index}:v]{background}[bakgrund];[klipp][bakgrund]overlay=0:{SPLIT_SEAM}:shortest=1"


def build_filter(
    profile: Profile, has_overlay: bool, has_audio: bool, font: str | None, title: str = "",
    subtitles: Path | None = None, pieces: list[tuple[float, float]] | None = None, cold_open: bool = False,
    sticker: dict | None = None, look: str = "", speed: float = 1.0, frame: str = "", hook_font: str | None = None,
    hook_dir: Path | None = None, fades: list[list[tuple[str, str, float]]] | None = None, background: str = "",
    subtitles_at: float = 0.0,
) -> str:
    """Filtergrafen. Ingång 0 är klippet, sedan hooken (cold_open), overlay-bilden och klistermärket om de finns.
    Med bitar (tidskartan) sätts de ihop först. Undertexten bränns in sedan, så att overlayen ligger ovanpå den.
    sticker: {w, h, x, y, start_s, end_s}, en ny versions klistermärke ovanpå overlayen under en stund.
    look: filter (",hflip,eq=...") på bilden före undertexten, så att texten inte speglas. speed: hela klippet
    snabbare sist, så att undertexten och hooken följer med. frame: råklippets bildläge (ordfilens reframe.mode),
    som bestämmer var hooken står. hook_font: en egen font till hooken; None ger stilens (profile.hook_style).
    font är kampanjens vita text. hook_dir: mappen där hookens rader med emoji sparas som PNG (_hook). En
    rubrik utan emoji behöver ingen mapp och skriver inga filer; en rubrik med emoji utan mapp ger ValueError.
    fades: övergångarna i skarvarna per bit (_pieces). background: filtren på bakgrundsvideon, den sista ingången
    (_background_chain). Den läggs efter bitarna, så att den går utan hopp genom skarvarna, och under all text.
    subtitles_at: klippets tid vid bildens första ruta, när bara en bit av klippet renderas."""
    # fontsdir: libass hittar typsnitten i fonts/ (receptets undertext); systemets typsnitt finns kvar.
    burn = f",subtitles=filename='{_esc(str(subtitles))}':fontsdir='{_esc(str(FONTS))}'" if subtitles else ""
    if burn and subtitles_at:  # klippets klocka under undertexten: ASS-tiderna har bara hundradelar och flyttas inte
        burn = f",setpts=PTS+round({subtitles_at:.6f}/TB){burn},setpts=PTS-round({subtitles_at:.6f}/TB)"
    parts = _pieces(pieces, has_audio, cold_open, fades) if pieces else []
    ov = 2 if pieces and cold_open else 1
    video, audio = ("cv", "ca") if pieces else ("0:v", "0:a")
    under = _under(ov + int(has_overlay) + int(bool(sticker)), background) if background else ""
    parts.append(f"[{video}]setsar=1{look}{under}{burn}[base]")
    last = "base"
    if has_overlay:
        parts += overlay_parts(profile, ov, last)
        last = "withov"
    if sticker:
        index = ov + int(has_overlay)
        parts.append(f"[{index}:v]scale={sticker['w']}:{sticker['h']}[st]")
        parts.append(f"[{last}][st]overlay={sticker['x']}:{sticker['y']}:"
                     f"enable='between(t,{sticker['start_s']:.3f},{sticker['end_s']:.3f})'[withsticker]")
        last = "withsticker"
    # Overlayen har redan kanalens text, så den vita texten ritas bara utan overlay.
    if profile.text and not has_overlay:
        parts.append(text_part(profile, font, last))
        last = "withtext"
    if _hook_lines(profile, title):
        parts += _hook(profile, title, hook_font, last, _text_on_top(profile, has_overlay), frame, hook_dir)
        last = "withhook"
    fast = (f",setpts=PTS/{speed:g}", f",atempo={speed:g}") if speed != 1.0 else ("", "")
    parts.append(f"[{last}]format=yuv420p{fast[0]}[vout]")
    if has_audio:
        parts.append(f"[{audio}]loudnorm=I={profile.lufs}:TP=-1.5:LRA=11{fast[1]}[aout]")
    return ";".join(parts)


def _output_args(has_audio: bool, encoder: str, speed: float) -> list[str]:
    """Ljudet, tidsbasen och kodaren efter -map [vout]."""
    args = ["-map", "[aout]", "-c:a", "aac", "-b:a", "160k", "-ar", "48000"] if has_audio else []
    if speed != 1.0:
        # Alla bildrutor med tiderna från setpts, i ffmpeg 7 och 8 lika. Från ffmpeg 8 behåller setpts
        # källans bildfrekvens, och kodaren räknade då i 1/30 s och kastade var elfte ruta vid 1,1. Förhandsbilden
        # (drafts.frame) räknar med att ruta n i klippet är ruta n i råklippet. Värdet filter finns från ffmpeg 6.1.
        args += ["-enc_time_base:v", "filter"]
    return args + ENCODER_ARGS.get(encoder, ENCODER_ARGS["libx264"])


def finish_clip(
    src: Path, out: Path, profile: Profile, root: Path, encoder: str = "libx264", title: str = "",
    subtitles: Path | None = None, plan: dict | None = None, overlay: Path | None = None,
    font_file: str | None = None, sticker: dict | None = None, look: str = "", speed: float = 1.0,
    frame: str = "", audio: dict | None = None, background: str | None = None, background_at: float = 0.0,
    subtitles_at: float = 0.0,
) -> dict:
    """Rendera den kampanjklara versionen. plan är tidskartan (campaign.timemap). En ny version kan ge en egen
    overlay, en fontfil till texten på skärmen och hooken, och ett klistermärke (med path). Utan fontfil får
    hooken stilens font. background: bakgrundsvideons filnamn i läget split (None: den första i biblioteket),
    och background_at var i den klippet börjar. subtitles_at: se build_filter. Returnerar ett manifest om vad som gjordes."""
    title = hook_clean(title)
    info = probe(src)
    overlay = _overlay_used(profile, root, overlay)
    has_overlay = overlay is not None
    font = font_file or find_font(profile.text_font_file)
    behind = bakgrunder.resolve(root, background) if frame == "split" else None
    out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [need("ffmpeg"), "-y", "-v", "error", "-i", str(src)]
    cold_open = bool(plan and plan["cold_open"])
    if plan and cold_open:
        start, end = plan["pieces"][0]
        cmd += ["-ss", f"{start:.6f}", "-t", f"{end - start:.6f}", "-i", str(src)]
    if has_overlay:
        cmd += ["-i", str(overlay)]
    if sticker:
        cmd += ["-i", str(sticker["path"])]
    if behind:
        cmd += ["-stream_loop", "-1", "-an", "-i", str(behind)]
    with tempfile.TemporaryDirectory(prefix="hook-") as hook_dir:  # PNG-raderna med emoji, bara under renderingen
        cmd += [
            "-filter_complex",
            build_filter(profile, has_overlay, info["has_audio"], font, title, subtitles,
                         plan["pieces"] if plan else None, cold_open, sticker, look, speed, frame, font_file,
                         hook_dir=Path(hook_dir), fades=plan.get("fades") if plan else None,
                         background=_background_chain(background_at, info["fps"]) if behind else "",
                         subtitles_at=subtitles_at),
            "-map",
            "[vout]",
        ]
        cmd += _output_args(info["has_audio"], encoder, speed)
        cmd += ["-movflags", "+faststart", str(out)]
        run(cmd)
    sound = replace_audio(out, profile, audio)  # en egen video: Tyst eller Musik byter ljudet
    return {
        "source": str(src),
        "file": str(out),
        "overlay_applied": has_overlay,
        "subtitles_applied": subtitles is not None,
        "sticker_applied": sticker is not None,
        "silence_cut_s": plan["silence_cut_s"] if plan else 0.0,
        "head_cut_s": plan["head_cut_s"] if plan else 0.0,
        "fillers_cut": plan["fillers_cut"] if plan else 0,
        "cold_open_s": plan["cold_open_s"] if plan else 0.0,
        "background": behind.name if behind else None,
        "background_missing": background if behind and background != behind.name else None,  # den valda finns inte
        "text_applied": bool(profile.text),
        "text": profile.text,
        "hook_text": title if profile.hook_text and title else None,
        **sound,
    }
