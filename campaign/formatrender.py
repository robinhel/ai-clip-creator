"""Rendera ett råklipp i ett viralt format (campaign.formatmall.Mall), i ett enda ffmpeg-pass.

Mallen bestämmer bildläget (layout), rubriken de första sekunderna (hook), undertexten några ord i taget
(captions), inzoomningen i payoffen (zoom), längden (length_s) och om payoffen visas först (cold_open).
Kampanjens overlay och text läggs på som i finish.finish_clip, så att regelkontrollen blir grön.

Tider: words och payoff_s räknas från råklippets start. timeline gör om dem till det färdiga klippets tid.
Text ritas med drawtext och samma fonter och breddtabell som rubriken i finish, så att storleken är i pixlar
och inget hamnar utanför bilden.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, is_dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from clipsmith.models.transcript import Word
from clipsmith.rendering import captions as karaoke
from clipsmith.rendering.clipper import ZOOM_TOP
from clipsmith.settings import ReframeConfig

from . import finish, timemap
from .media import find_font, need, probe, run
from .profile import Profile
from .subtitles import WORD_CHARS

if TYPE_CHECKING:
    from .formatmall import Mall

WIDTH, HEIGHT = finish.WIDTH, finish.HEIGHT
LAYOUTS = ("stacked", "zoom", "center")
ZOOM_H = 1000  # zoom: bildens höjd på det svarta, som clipsmiths bildläge zoom (clipper._video_filter)
PAYOFF_TAIL_S = 3.0  # ett för långt klipp kortas så att reaktionen efter payoffen är kvar
ZOOM_HOLD_S = 2.0  # så länge bilden är inzoomad
HOOK_MIDDLE = 0.40  # rubriken i mitten: blockets mitt, som del av bildens höjd
HOOK_BORDER = 5
CAPTION_MIDDLE = 0.58  # undertexten i mitten står strax under bildens mitt, där spelets sikte är
CAPTION_LINE_PX = 900  # bredaste raden: 90 px luft till kanterna, så att TikToks knappar till höger går fria
CAPTION_MAX_LINES = 2
CAPTION_MIN_PX = 40  # mindre än så krymper inte texten
CAPTION_PAD = 16  # luft till den säkra zonens kant
CAPTION_GAP = 20  # luft mellan rubriken och undertexten
# Montserrat ExtraBold: versalerna är 0,70 av storleken höga och g, j, y och komma går 0,24 under baslinjen
CAPTION_ASCENT, CAPTION_DESCENT, CAPTION_LINE = 0.74, 0.24, 1.2
CAPTION_FONT = finish.HOOK_FONTS["sans"]

Piece = tuple[float, float]
Box = tuple[int, int, int, int]  # x, y, bredd, höjd


def _part(mall: Mall, name: str) -> dict:
    """Mallens del hook, captions eller zoom som dict, också när den är ett objekt."""
    part = getattr(mall, name)
    if isinstance(part, dict):
        return part
    return asdict(part) if is_dataclass(part) else vars(part)


# ---------- tidslinjen ----------


def _length(pieces: list[Piece]) -> float:
    return sum(end - start for start, end in pieces)


def _on_timeline(pieces: list[Piece], t: float) -> float | None:
    """Källans tid t på bitarnas tidslinje. En tid i en borttagen lucka blir nästa bits start. None: efter slutet."""
    offset = 0.0
    for start, end in pieces:
        if t < end:
            return offset + max(t, start) - start
        offset += end - start
    return None


def _slice(pieces: list[Piece], a: float, b: float, fps: float) -> list[Piece]:
    """Bitarna mellan a och b på bitarnas egen tidslinje, i hela bildrutor."""
    out, offset = [], 0.0
    for start, end in pieces:
        low, high = max(a, offset), min(b, offset + end - start)
        if high - low >= timemap.MIN_PIECE_S - timemap.EPS:
            out.append((timemap._frame(start + low - offset, fps), timemap._frame(start + high - offset, fps)))
        offset += end - start
    return out


def _window(pieces: list[Piece], room: float, payoff_s: float | None, fps: float) -> list[Piece]:
    """Högst room sekunder av bitarna: från början, eller så att payoffen och reaktionen efter den är med."""
    total = _length(pieces)
    if total <= room + timemap.EPS:
        return pieces
    at = None if payoff_s is None else _on_timeline(pieces, payoff_s)
    end = room if at is None else min(total, max(room, at + PAYOFF_TAIL_S))
    return _slice(pieces, end - room, end, fps)


def _teaser(duration: float, fps: float, words: list[dict], payoff_s: float | None) -> Piece | None:
    """Biten som visas först: från ordet som sägs i payoffen och högst timemap.HOOK_MAX_S framåt, till slutet av
    ett helt ord. None: ingen payoff, eller den ligger redan i början (timemap.HOOK_EARLIEST_S)."""
    if payoff_s is None or payoff_s < timemap.HOOK_EARLIEST_S or payoff_s >= duration:
        return None
    start = min([w["start"] for w in words if w["start"] <= payoff_s < w["end"]], default=payoff_s)
    limit = min(start + timemap.HOOK_MAX_S, duration)
    shortest = start + timemap.HOOK_MIN_S - timemap.EPS
    end = max([w["end"] for w in words if w["start"] >= start and shortest <= w["end"] <= limit + timemap.EPS],
              default=limit)
    if end < shortest:
        return None
    return timemap._frame(start, fps), timemap._frame(end, fps)


def timeline(duration: float, fps: float, words: list[dict], silences: list[Piece], payoff_s: float | None,
             mall: Mall, cut_fillers: bool = True) -> dict:
    """Bitarna av råklippet som blir det färdiga klippet, som en plan i timemap (pieces, cold_open) plus
    payoff_s: payoffens tid i det färdiga klippet (None när den inte är med).

    Tystnad och utfyllnadsord tas bort som i timemap.plan. Ett klipp över mallens längsta längd kortas. Med
    cold_open visas payoffen först, och resten kortas så att allt ryms. Ett klipp under den kortaste längden
    blir inte längre: det renderas som det är."""
    low, high = (float(x) for x in mall.length_s)
    cut = timemap.plan(duration, fps, words, silences, None, low, high, cut_fillers=cut_fillers)
    main = cut["pieces"] if cut else [(0.0, timemap._frame(duration, fps))]
    teaser = _teaser(duration, fps, words, payoff_s) if mall.cold_open else None
    lead = teaser[1] - teaser[0] if teaser else 0.0
    if high - lead < low:  # resten skulle bli kortare än formatet tillåter: ingen payoff först
        teaser, lead = None, 0.0
    main = _window(main, high - lead, payoff_s, fps)
    at = None if payoff_s is None else _on_timeline(main, payoff_s)
    return {"pieces": [teaser, *main] if teaser else main, "cold_open": teaser is not None,
            "cold_open_s": round(lead, 3), "payoff_s": None if at is None else round(lead + at, 3),
            "silence_cut_s": cut["silence_cut_s"] if cut else 0.0, "fillers_cut": cut["fillers_cut"] if cut else 0}


# ---------- undertexten ----------


def caption_chunks(words: list[dict], mall: Mall) -> list[dict]:
    """Undertextens bitar {start, end, text}: captions.words_per_chunk ord i taget, i versaler med captions.caps.
    En paus börjar en ny bit och ingen text visas under den (som clipsmiths undertext). Tecken som fonten
    saknar tas bort."""
    captions = _part(mall, "captions")
    spoken = [Word(float(w["start"]), float(w["end"]), text, 1.0) for w in words
              if (text := finish.hook_clean(str(w["word"]))[:WORD_CHARS])]
    groups = karaoke._split_lines(spoken, max(1, int(captions["words_per_chunk"])), max_chars=10**6)
    chunks = []
    for i, group in enumerate(groups):
        end = karaoke._spoken_end(group[-1]) + karaoke._HOLD
        if i + 1 < len(groups):
            end = min(end, groups[i + 1][0].start)
        text = " ".join(w.word for w in group)
        chunks.append({"start": max(0.0, group[0].start), "end": end,
                       "text": text.upper() if captions["caps"] else text})
    return chunks


def _moved_chunks(words: list[dict], plan: dict, mall: Mall) -> list[dict]:
    """Bitarna på det färdiga klippets tidslinje. Orden i payoffen först får egna bitar som slutar med den."""
    moved = timemap.move_words(words, plan)
    lead = plan["cold_open_s"]
    first = [{**c, "end": min(c["end"], lead)} for c in caption_chunks([w for w in moved if w["start"] < lead], mall)]
    return first + caption_chunks([w for w in moved if w["start"] >= lead], mall)


def _fit(text: str, size: int) -> tuple[list[str], int]:
    """Bitens rader och storlek: högst CAPTION_MAX_LINES rader som ryms i CAPTION_LINE_PX. Ryms den inte krymper
    texten, men inte under CAPTION_MIN_PX."""
    while True:
        scale = size / finish.HOOK_FONT_SIZE

        def fits(line: str, scale: float = scale) -> bool:
            return finish._line_px(line, [CAPTION_FONT.name]) * scale <= CAPTION_LINE_PX

        lines = finish._wrap(text, fits, max_lines=len(text))
        whole_words = all(fits(word) for word in text.split())
        if (len(lines) <= CAPTION_MAX_LINES and whole_words) or size <= CAPTION_MIN_PX:
            return lines, size
        size = max(CAPTION_MIN_PX, int(size * 0.9))


@dataclass(frozen=True)
class _Room:
    """Var text får stå i bilden. top och bottom: den säkra zonens kanter, innanför kampanjens text.
    middle: mitten för undertext i mitten. hook: rubrikens block (första och sista raden i bilden) eller None,
    och hook_s: så länge den syns."""

    top: int
    bottom: int
    middle: int
    hook: tuple[int, int] | None
    hook_s: float


def _caption_top(position: str, height: int, start: float, room: _Room) -> int:
    """Blockets första rad i bilden. En bit som visas samtidigt som rubriken och skulle röra den står under
    rubriken, eller över den om den inte ryms under."""
    if position == "top":
        top = room.top + CAPTION_PAD
    elif position == "middle":
        top = room.middle - height // 2
    else:
        top = room.bottom - CAPTION_PAD - height
    top = max(room.top, min(top, room.bottom - height))
    if room.hook and start < room.hook_s:
        first, last = room.hook[0] - CAPTION_GAP, room.hook[1] + CAPTION_GAP
        if top < last and top + height > first:
            top = last if last + height <= room.bottom else first - height
    return top


def _caption_draws(chunks: list[dict], mall: Mall, room: _Room) -> list[str]:
    """Ett drawtext per rad och bit. Raden ställs på sin baslinje (y_align), så att texten inte hoppar i höjd
    mellan bitar med och utan höga tecken."""
    captions = _part(mall, "captions")
    draws = []
    for chunk in chunks:
        lines, size = _fit(chunk["text"], int(captions["size_px"]))
        line_h = int(size * CAPTION_LINE)
        height = int(size * (CAPTION_ASCENT + CAPTION_DESCENT)) + (len(lines) - 1) * line_h
        top = _caption_top(captions["position"], height, chunk["start"], room)
        shown = f"enable='gte(t,{chunk['start']:.3f})*lt(t,{chunk['end']:.3f})'"
        draws += [
            f"drawtext=fontfile='{finish._esc(str(CAPTION_FONT))}':expansion=none:text={finish._hook_esc(line)}:"
            f"x=(w-text_w)/2:y={top + int(size * CAPTION_ASCENT) + i * line_h}:y_align=baseline:fontsize={size}:"
            f"fontcolor=white:borderw={max(4, size // 12)}:bordercolor=black:{shown}"
            for i, line in enumerate(lines)
        ]
    return draws


# ---------- rubriken ----------


def _hook(mall: Mall, profile: Profile, headline: str, text_on_top: bool) -> tuple[list[str], int]:
    """Rubrikens rader och första radens läge i bilden: högst hook.max_words ord, bruten som i finish. Uppe står
    den som i finish (i zoom på det svarta över bilden). Inga rader: ingen rubrik eller hook.seconds 0."""
    hook = _part(mall, "hook")
    words = finish.hook_clean(headline).split()[: int(hook["max_words"])]
    if not words or float(hook["seconds"]) <= 0:
        return [], 0
    styled = replace(profile, hook_text=True, hook_style=hook["style"])
    frame = mall.layout if hook["position"] == "top" else ""
    most = finish._max_lines(finish._hook_start(styled, text_on_top), frame)
    lines = finish._hook_wrap(styled, " ".join(words), False, most)
    if hook["position"] == "top":
        return lines, finish._hook_top(styled, text_on_top, len(lines), frame)
    return lines, int(HEIGHT * HOOK_MIDDLE) - len(lines) * finish.HOOK_LINE_H // 2


def _hook_draws(mall: Mall, lines: list[str], top: int) -> list[str]:
    """Rubriken vit med svart kant, centrerad, under hook.seconds."""
    hook = _part(mall, "hook")
    font = finish.HOOK_FONTS["serif" if hook["style"] == "serif" else "sans"]
    return [
        f"drawtext=fontfile='{finish._esc(str(font))}':expansion=none:text={finish._hook_esc(line)}:"
        f"x=(w-text_w)/2:y={top + i * finish.HOOK_LINE_H}:fontsize={finish.HOOK_FONT_SIZE}:fontcolor=white:"
        f"borderw={HOOK_BORDER}:bordercolor=black@0.9:enable='lt(t,{float(hook['seconds']):.3f})'"
        for i, line in enumerate(lines)
    ]


# ---------- bilden ----------


def _panels(layout: str, width: int, height: int, reframe: ReframeConfig) -> list[tuple[Box, int, int]]:
    """Bildens delar uppifrån och ned: (rutan i råklippet, bredd och höjd i klippet). Ett stående råklipp är
    redan lagt i sitt bildläge och fyller hela bilden."""
    if layout not in LAYOUTS:
        raise ValueError(f"Okänt bildläge i mallen: {layout!r}. Välj {', '.join(LAYOUTS)}.")
    whole = (0, 0, width, height)
    if height > width or layout == "center":
        return [(whole, WIDTH, HEIGHT)]
    if layout == "zoom":
        return [(whole, WIDTH, ZOOM_H)]
    top = int(HEIGHT * reframe.split_ratio) // 2 * 2
    camera, game = tuple(reframe.webcam_rect or whole), tuple(reframe.gameplay_rect or whole)
    return [(camera, WIDTH, top), (game, WIDTH, HEIGHT - top)]


def _cover(box: Box, out_w: int, out_h: int, zoom: float) -> str:
    """Den största biten mitt i rutan med målets form, zoom gånger mindre, skalad till målet. Bilden dras
    aldrig ut."""
    x, y, w, h = box
    crop_w = min(w, h * out_w / out_h) / zoom
    cw, ch = (max(2, int(side) // 2 * 2) for side in (crop_w, crop_w * out_h / out_w))
    return f"crop={cw}:{ch}:{x + (w - cw) // 2}:{y + (h - ch) // 2},scale={out_w}:{out_h}:flags=lanczos"


def _layout(src: str, panels: list[tuple[Box, int, int]], zoom: float, out: str) -> list[str]:
    """Delarna ur [src] satta under varandra till [out]. En ensam del som inte fyller höjden ställs på svart."""
    if len(panels) == 1:
        box, w, h = panels[0]
        pad = f",pad={WIDTH}:{HEIGHT}:0:{ZOOM_TOP}:black" if h < HEIGHT else ""
        return [f"[{src}]{_cover(box, w, h, zoom)}{pad}[{out}]"]
    names = [f"{out}{i}" for i in range(len(panels))]
    parts = [f"[{src}]split={len(names)}" + "".join(f"[{name}in]" for name in names)]
    parts += [f"[{name}in]{_cover(box, w, h, zoom)}[{name}]" for name, (box, w, h) in zip(names, panels)]
    return [*parts, "".join(f"[{name}]" for name in names) + f"vstack=inputs={len(names)}[{out}]"]


def _picture(src: str, panels: list[tuple[Box, int, int]], zoom: tuple[float, float, float] | None) -> list[str]:
    """Bilden i mallens bildläge till [pic]. zoom (från, till, skala): under den tiden visas en inzoomad kopia,
    som ett klipp in i bilden. Varje del zoomas mot sin egen mitt, så att text och svarta fält står stilla."""
    if zoom is None:
        return _layout(src, panels, 1.0, "pic")
    start, end, scale = zoom
    return [f"[{src}]split[plainin][punchin]", *_layout("plainin", panels, 1.0, "plain"),
            *_layout("punchin", panels, scale, "punch"),
            f"[plain][punch]overlay=enable='between(t,{start:.3f},{end:.3f})'[pic]"]


def _zoom(mall: Mall, plan: dict) -> tuple[float, float, float] | None:
    """Inzoomningen (från, till, skala) i det färdiga klippets tid, när mallen har den och payoffen är med."""
    zoom = _part(mall, "zoom")
    at = plan["payoff_s"]
    if not zoom["on_payoff"] or at is None or float(zoom["scale"]) <= 1.0:
        return None
    return at, min(at + ZOOM_HOLD_S, _length(plan["pieces"])), float(zoom["scale"])


def _campaign(profile: Profile, last: str, overlay_input: int | None, font: str | None) -> tuple[list[str], str]:
    """Kampanjens overlay och vita text ovanpå [last], som finish.build_filter. Overlayen har redan kanalens
    text, så texten ritas bara utan overlay."""
    if overlay_input is not None:
        size, position = (f"{WIDTH}:{HEIGHT}", "0:0") if profile.overlay_mode == "full" else \
            (f"{WIDTH}:-1", "0:0" if profile.overlay_mode == "top" else "0:H-h")
        return [f"[{overlay_input}:v]scale={size}[ov]", f"[{last}][ov]overlay={position}[withov]"], "withov"
    if not profile.text:
        return [], last
    y = str(int(HEIGHT * profile.safe_top)) if profile.text_position == "top" else \
        f"h-text_h-{int(HEIGHT * profile.safe_bottom)}"
    font_part = f"fontfile='{finish._esc(font)}':" if font else ""
    return [f"[{last}]drawtext={font_part}text='{finish._esc(profile.text)}':fontsize={profile.text_font_size}:"
            f"fontcolor=white:borderw=4:bordercolor=black@0.85:x=(w-text_w)/2:y={y}[withtext]"], "withtext"


def _room(mall: Mall, profile: Profile, reframe: ReframeConfig, has_overlay: bool, hook_lines: int,
          hook_top: int) -> _Room:
    text_on_top = finish._text_on_top(profile, has_overlay)
    text_below = bool(profile.text) and not has_overlay and not text_on_top
    bottom = int(HEIGHT * (1 - profile.safe_bottom)) - (int(profile.text_font_size * 1.6) if text_below else 0)
    middle = int(HEIGHT * (reframe.split_ratio if mall.layout == "stacked" else CAPTION_MIDDLE))
    hook = (hook_top, hook_top + hook_lines * finish.HOOK_LINE_H) if hook_lines else None
    return _Room(finish._hook_start(profile, text_on_top), bottom, middle, hook, float(_part(mall, "hook")["seconds"]))


def build_filter(mall: Mall, profile: Profile, info: dict, plan: dict, words: list[dict], headline: str,
                 reframe: ReframeConfig, overlay_input: int | None = None, font: str | None = None) -> str:
    """Filtergrafen. Ingång 0 är råklippet, ingång 1 payoffen först (plan["cold_open"]) och overlay_input
    kampanjens overlay. Ordning: bitarna sätts ihop, bildläget och inzoomningen, undertexten, kampanjens
    overlay och text, och sist rubriken."""
    has_overlay = overlay_input is not None
    hook_lines, hook_top = _hook(mall, profile, headline, finish._text_on_top(profile, has_overlay))
    room = _room(mall, profile, reframe, has_overlay, len(hook_lines), hook_top)
    parts = finish._pieces(plan["pieces"], info["has_audio"], plan["cold_open"])
    parts += _picture("cv", _panels(mall.layout, info["width"], info["height"], reframe), _zoom(mall, plan))
    captions = ",".join(["setsar=1", *_caption_draws(_moved_chunks(words, plan, mall), mall, room)])
    parts.append(f"[pic]{captions}[base]")
    layers, last = _campaign(profile, "base", overlay_input, font)
    final = ",".join([*_hook_draws(mall, hook_lines, hook_top), "format=yuv420p"])
    parts += [*layers, f"[{last}]{final}[vout]"]
    if info["has_audio"]:
        parts.append(f"[ca]loudnorm=I={profile.lufs}:TP=-1.5:LRA=11[aout]")
    return ";".join(parts)


# ---------- klippet ----------


def render_clip(raw: Path, out: Path, mall: Mall, *, words: list[dict], payoff_s: float | None, headline: str,
                profile: Profile, root: Path | None = None, reframe: ReframeConfig | None = None,
                encoder: str = "libx264") -> dict:
    """Rendera klippet och ge ett manifest med samma nycklar som finish.finish_clip (regelkontrollen läser
    overlay_applied och text_applied), plus format, length_s, payoff_s och zoom_applied.

    root: projektmappen där kampanjens overlay ligger (KLIPP_ROOT eller mappen kommandot körs i).
    reframe: clipsmiths reframe med webcam_rect, gameplay_rect och split_ratio för bildläget stacked. Utan
    rutor tas mitten av bilden."""
    reframe = reframe or ReframeConfig()
    info = probe(raw)
    found = timemap.silences(raw) if profile.cut_silence and info["has_audio"] else []
    plan = timeline(info["duration"], info["fps"], words, found, payoff_s, mall, cut_fillers=profile.cut_fillers)
    overlay = finish._overlay_used(profile, Path(root or os.environ.get("KLIPP_ROOT") or Path.cwd()), None)
    out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [need("ffmpeg"), "-y", "-v", "error", "-i", str(raw)]
    if plan["cold_open"]:
        start, end = plan["pieces"][0]
        cmd += ["-ss", f"{start:.6f}", "-t", f"{end - start:.6f}", "-i", str(raw)]
    overlay_input = None
    if overlay is not None:
        overlay_input = 2 if plan["cold_open"] else 1
        cmd += ["-i", str(overlay)]
    graph = build_filter(mall, profile, info, plan, words, headline, reframe, overlay_input,
                         find_font(profile.text_font_file))
    cmd += ["-filter_complex", graph, "-map", "[vout]", *finish._output_args(info["has_audio"], encoder, 1.0),
            "-movflags", "+faststart", str(out)]
    run(cmd)
    hook_lines, _ = _hook(mall, profile, headline, finish._text_on_top(profile, overlay is not None))
    return {
        "source": str(raw),
        "file": str(out),
        "format": mall.name,
        "length_s": round(_length(plan["pieces"]), 3),
        "payoff_s": plan["payoff_s"],
        "zoom_applied": _zoom(mall, plan) is not None,
        "overlay_applied": overlay is not None,
        "subtitles_applied": bool(_moved_chunks(words, plan, mall)),
        "silence_cut_s": plan["silence_cut_s"],
        "fillers_cut": plan["fillers_cut"],
        "cold_open_s": plan["cold_open_s"],
        "text_applied": bool(profile.text),
        "text": profile.text,
        "hook_text": " ".join(hook_lines) or None,
    }


def render(raw: Path, out: Path, mall: Mall, *, words: list[dict], payoff_s: float | None, headline: str,
           profile: Profile, root: Path | None = None, reframe: ReframeConfig | None = None,
           encoder: str = "libx264") -> Path:
    """Gör ett färdigt 9:16-klipp av råklippet i mallens format och ge filen. words: ord med tider
    ({word, start, end}) från råklippets start. payoff_s: payoffens tid i råklippet, eller None. Se render_clip."""
    render_clip(raw, out, mall, words=words, payoff_s=payoff_s, headline=headline, profile=profile, root=root,
                reframe=reframe, encoder=encoder)
    return out


def make_finish(mall: Mall, *, root: Path | None = None, reframe: ReframeConfig | None = None,
                encoder: str = "libx264") -> Callable[..., Path]:
    """Funktionen som skickas som finish= till campaign.efterlikna.run:
    finish(raw, out, *, words, payoff_s, headline, profile) -> Path. Den renderar råklippet i mallens format."""

    def finish_in_format(raw: Path, out: Path, *, words: list[dict], payoff_s: float | None, headline: str,
                         profile: Profile) -> Path:
        return render(raw, out, mall, words=words, payoff_s=payoff_s, headline=headline, profile=profile,
                      root=root, reframe=reframe, encoder=encoder)

    return finish_in_format
