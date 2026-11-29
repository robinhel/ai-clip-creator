"""Rendera ett råklipp i ett viralt format (campaign.formatmall.Mall), i ett enda ffmpeg-pass.

Mallen bestämmer bildläget (layout), rubriken i början eller hela klippet, med eller utan vit ruta (hook),
undertexten några ord i taget, med eller utan ett färgat nyckelord (captions), inzoomningen i payoffen (zoom),
längden (length_s) och om payoffen visas först (cold_open). Kampanjens overlay och text läggs på som i
finish.finish_clip, så att regelkontrollen blir grön.

Tider: words och payoff_s räknas från råklippets start. timeline gör om dem till det färdiga klippets tid.
Text ritas med drawtext och samma fonter och breddtabell som rubriken i finish, så att storleken är i pixlar
och inget hamnar utanför bilden.

make_finish ger funktionen som campaign.efterlikna.run tar som finish=: den renderar körningens råklipp i
mallens format, kör regelkontrollen och lägger klippen i klipploggen (Att granska). make_cut ger funktionen
till cut=: den skär råklippen liggande, så att mallens bildläge går att lägga på, och från tidigare när
momentet är kortare än mallens kortaste längd. blocked säger om kampanjen alls kan göra formatet.

Kampanjens regler går före mallen: kampanjen bestämmer om rubriken får visas (hook_seconds) och hur kort och
långt klippet får vara (length_s), och dess overlay och text läggs alltid på.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from clipsmith.candidates.builder import load_candidates
from clipsmith.models.transcript import Transcript
from clipsmith.pipeline import save_picks
from clipsmith.rendering import detect
from clipsmith.rendering.clipper import ZOOM_TOP
from clipsmith.settings import CaptionConfig, ReframeConfig

from . import finish, timemap
from .caption import build_caption, headline_text
from .cliplog import ClipLog
from .config import Settings
from .media import find_font, need, probe, run
from .pipeline import clipsmith_config
from .profile import Profile
from .rules import check_clip
from .subtitles import WORD_CHARS, load_words, pick_words, save_words, words_path
from .workflow import _raw_clips, title_from_name

if TYPE_CHECKING:
    from clipsmith.llm.base import ClipPick
    from clipsmith.selection.selector import PickResult

    from .formatmall import Mall

logger = logging.getLogger(__name__)

WIDTH, HEIGHT = finish.WIDTH, finish.HEIGHT
# Det som gör att ett enda klipp inte går att göra: ffmpeg eller ffprobe misslyckades (media.run och probe ger
# RuntimeError), filen gick inte att läsa eller skriva, eller ordfilen eller mallen har ett värde som inte går
# att använda. Körningen fortsätter med nästa klipp.
FAILED = (RuntimeError, OSError, ValueError)
LAYOUTS = ("stacked", "zoom", "center")
ZOOM_H = 1000  # zoom: bildens höjd på det svarta, som clipsmiths bildläge zoom (clipper._video_filter)
PAYOFF_TAIL_S = 3.0  # ett för långt klipp kortas så att reaktionen efter payoffen är kvar
ZOOM_HOLD_S = 2.0  # så länge bilden är inzoomad
HOOK_MIDDLE = 0.45  # rubriken i mitten: blockets mitt, som del av höjden. Mitten räknas som 40–60 % (formatprov)
HOOK_BORDER = 5
HOOK_LINE = 1.25  # radavståndet som del av storleken, som finish.HOOK_LINE_H
HOOK_MIN_PX = 40  # mindre än så krymper inte rubriken: då kortas den med "…"
HOOK_SHRINK = 0.92  # så mycket mindre per försök när rubriken inte ryms
HOOK_TOP_H = finish.HOOK_MAX_LINES * finish.HOOK_LINE_H  # uppe: höjden av tre rader i vanlig storlek
HOOK_MIDDLE_H = 440  # i mitten: höjden av fem rader i vanlig storlek
HOOK_BOX_PAD = (28, 18)  # hook.box: rutans luft runt texten, åt sidorna och uppåt och nedåt
HOOK_ASCENT = {"sans": 0.74, "serif": 0.69}  # de högsta bokstäverna över baslinjen, som del av storleken
BALANCE_STEP = 20  # så många pixlar smalare per försök när raderna görs lika breda
CAPTION_MIDDLE = 0.58  # undertexten i mitten står strax under bildens mitt, där spelets sikte är
# stacked: undertext i mitten står vid skarven mellan kameran och spelet, men mitten räknas som 40–60 % av höjden
# (formatprov och measure.py), så textens mitt hålls 2 % innanför. Med skarven på 40 % står texten strax under den.
CAPTION_MIDDLE_BAND = (0.42, 0.58)
CAPTION_LINE_PX = 900  # bredaste raden: 90 px luft till kanterna, så att TikToks knappar till höger går fria
CAPTION_MAX_LINES = 2
CAPTION_MIN_PX = 40  # mindre än så krymper inte texten
CAPTION_PAD = 16  # luft till den säkra zonens kant
CAPTION_GAP = 20  # luft mellan rubriken och undertexten
# Montserrat ExtraBold: versalerna är 0,70 av storleken höga och g, j, y och komma går 0,24 under baslinjen
CAPTION_ASCENT, CAPTION_DESCENT, CAPTION_LINE = 0.74, 0.24, 1.2
# captions.size_px är versalhöjden som measure.py mäter den, inte typsnittets storlek. Versaler mäts till 0,70
# av storleken (64 px ger 45) och gemener till 0,97 (64 px ger 62), så storleken är size_px delat med det.
CAPTION_MEASURED = {True: 0.70, False: 0.97}
# captions.highlight: bitens längsta ord får färgen. Ordet behöver så många bokstäver, och fler när det står
# ensamt i biten: med ett ord i taget skulle annars nästan varje ord få färg.
HIGHLIGHT_MIN_CHARS, HIGHLIGHT_ALONE_CHARS = 3, 6
HIGHLIGHT_COLOUR = "0xFFE600"  # gult
CAPTION_FONT = finish.HOOK_FONTS["sans"]
# Som clipsmiths undertext (rendering/captions.py: _MAX_GAP, _MAX_WORD och _HOLD). Värdena och de få raderna som
# använder dem (_spoken_end, _groups, _slug) är kopierade hit, så att en ändring i clipsmiths privata
# funktioner efter git pull upstream inte bryter den här modulen.
CAPTION_MAX_GAP_S = 0.6  # en längre paus mellan två ord börjar en ny bit, så att ingen text visas under tystnad
CAPTION_MAX_WORD_S = 1.0  # whisper drar ibland ut ett ord över tystnaden efter det
CAPTION_HOLD_S = 0.3  # biten står kvar en stund efter sitt sista ord, men aldrig in i nästa bit

Piece = tuple[float, float]
Box = tuple[int, int, int, int]  # x, y, bredd, höjd
Zoom = tuple[float, float, float]  # från, till (det färdiga klippets tid) och skala


@dataclass(frozen=True)
class Raw:
    """Råklippet på tidslinjen: längd, bildrutor per sekund och tystnaderna (timemap.silences), och kampanjen
    det klipps för: den bestämmer om utfyllnadsord tas bort och hur kort och långt klippet får vara."""

    duration: float
    fps: float
    silences: tuple[Piece, ...] | list[Piece]
    profile: Profile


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


def _teaser(raw: Raw, words: list[dict], payoff_s: float | None) -> Piece | None:
    """Biten som visas först: från ordet som sägs i payoffen och högst timemap.HOOK_MAX_S framåt, till slutet av
    ett helt ord. None: ingen payoff, eller den ligger redan i början (timemap.HOOK_EARLIEST_S)."""
    if payoff_s is None or not timemap.HOOK_EARLIEST_S <= payoff_s < raw.duration:  # en payoff i början är redan en hook
        return None
    start = min([w["start"] for w in words if w["start"] <= payoff_s < w["end"]], default=payoff_s)
    limit = min(start + timemap.HOOK_MAX_S, raw.duration)
    shortest = start + timemap.HOOK_MIN_S - timemap.EPS
    end = max([w["end"] for w in words if w["start"] >= start and shortest <= w["end"] <= limit + timemap.EPS],
              default=limit)
    if end < shortest:
        return None
    return timemap._frame(start, raw.fps), timemap._frame(end, raw.fps)


def length_s(mall: Mall, profile: Profile) -> Piece:
    """Klippets kortaste och längsta längd: mallens, inom kampanjens gränser, eftersom regelkontrollen
    underkänner ett klipp utanför dem. Går de inte ihop gäller kampanjens."""
    low, high = max(float(mall.length_s[0]), profile.min_seconds), min(float(mall.length_s[1]), profile.max_seconds)
    return (low, high) if low <= high else (profile.min_seconds, profile.max_seconds)


def cut_span(span: Piece, mall: Mall, profile: Profile) -> Piece:
    """Tiderna i VOD:en som ett val skärs på. Ett val som är kortare än klippets kortaste längd (length_s) börjar
    tidigare, så att uppbyggnaden före momentet kommer med, men inte före VOD:ens början. Slutet flyttas aldrig:
    efterlikna har redan lagt det 1,5 s efter förebildens slut (efterlikna.AFTER_S)."""
    start, end = span
    low, _ = length_s(mall, profile)
    return max(0.0, min(start, round(end - low, 3))), end


def timeline(raw: Raw, words: list[dict], payoff_s: float | None, mall: Mall) -> dict:
    """Bitarna av råklippet som blir det färdiga klippet, som en plan i timemap (pieces, cold_open) plus
    payoff_s: payoffens tid i det färdiga klippet (None när den inte är med).

    Tystnad och utfyllnadsord tas bort som i timemap.plan. Ett klipp över den längsta längden (length_s) kortas.
    Med cold_open visas payoffen först, och resten kortas så att allt ryms. Ett klipp under den kortaste längden
    blir inte längre: det renderas som det är."""
    low, high = length_s(mall, raw.profile)
    cut = timemap.plan(raw.duration, raw.fps, words, list(raw.silences), None, low, high,
                       cut_fillers=raw.profile.cut_fillers)
    main = cut["pieces"] if cut else [(0.0, timemap._frame(raw.duration, raw.fps))]
    teaser = _teaser(raw, words, payoff_s) if mall.cold_open else None
    lead = teaser[1] - teaser[0] if teaser else 0.0
    if high - lead < low:  # resten skulle bli kortare än formatet tillåter: ingen payoff först
        teaser, lead = None, 0.0
    main = _window(main, high - lead, payoff_s, raw.fps)
    at = None if payoff_s is None else _on_timeline(main, payoff_s)
    return {"pieces": [teaser, *main] if teaser else main, "cold_open": teaser is not None,
            "cold_open_s": round(lead, 3), "payoff_s": None if at is None else round(lead + at, 3),
            "silence_cut_s": cut["silence_cut_s"] if cut else 0.0, "fillers_cut": cut["fillers_cut"] if cut else 0}


# ---------- undertexten ----------


def _key_word(text: str) -> int | None:
    """Platsen i biten för ordet som får färg (captions.highlight): det längsta ordet, vid lika det första.
    None när det är för kort (HIGHLIGHT_MIN_CHARS, HIGHLIGHT_ALONE_CHARS). Orden har inget mått på betoning,
    så längden får säga vilket ord som bär biten."""
    letters = [len(re.sub(r"\W", "", word)) for word in text.split()]
    longest = max(letters, default=0)
    least = HIGHLIGHT_MIN_CHARS if len(letters) > 1 else HIGHLIGHT_ALONE_CHARS
    return letters.index(longest) if longest >= least else None


def _spoken_end(word: dict) -> float:
    return min(word["end"], word["start"] + CAPTION_MAX_WORD_S)


def _starts_group(group: list[dict], word: dict, most: int) -> bool:
    """Ordet börjar en ny grupp: gruppen är full, eller det är en paus (CAPTION_MAX_GAP_S) före ordet."""
    pause = word["start"] - _spoken_end(group[-1]) > CAPTION_MAX_GAP_S
    return pause or len(group) >= most


def _groups(words: list[dict], most: int) -> list[list[dict]]:
    """Orden i grupper om högst most ord. En paus börjar en ny grupp."""
    groups: list[list[dict]] = []
    for word in words:
        if not groups or _starts_group(groups[-1], word, most):
            groups.append([])
        groups[-1].append(word)
    return groups


def caption_chunks(words: list[dict], mall: Mall) -> list[dict]:
    """Undertextens bitar {start, end, text, highlight}: captions.words_per_chunk ord i taget, i versaler med
    captions.caps. En paus börjar en ny bit och ingen text visas under den (som clipsmiths undertext). Tecken
    som fonten saknar tas bort. words_per_chunk 0: ingen undertext. highlight: platsen i biten för ordet som
    får färg, eller None (alltid None utan captions.highlight)."""
    captions = mall.captions
    if int(captions["words_per_chunk"]) <= 0:
        return []
    spoken = [{"start": float(w["start"]), "end": float(w["end"]), "word": text} for w in words
              if (text := finish.hook_clean(str(w["word"]))[:WORD_CHARS])]
    groups = _groups(spoken, int(captions["words_per_chunk"]))
    chunks = []
    for group, after in zip(groups, [*groups[1:], None], strict=False):  # after: nästa bit, None efter den sista
        end = _spoken_end(group[-1]) + CAPTION_HOLD_S
        text = " ".join(word["word"] for word in group)
        chunks.append({"start": max(0.0, group[0]["start"]), "end": min(end, after[0]["start"]) if after else end,
                       "text": text.upper() if captions["caps"] else text,
                       "highlight": _key_word(text) if captions.get("highlight") else None})
    return chunks


def _moved_chunks(words: list[dict], plan: dict, mall: Mall) -> list[dict]:
    """Bitarna på det färdiga klippets tidslinje. Orden i payoffen först får egna bitar som slutar med den."""
    moved = timemap.move_words(words, plan)
    lead = plan["cold_open_s"]
    first = [{**c, "end": min(c["end"], lead)} for c in caption_chunks([w for w in moved if w["start"] < lead], mall)]
    return first + caption_chunks([w for w in moved if w["start"] >= lead], mall)


def _balance(text: str, px: Callable[[str], float], limit: int, max_lines: int) -> list[str]:
    """Raderna som finish._wrap bryter dem i limit pixlar, men ungefär lika breda: bredden krymper så länge
    raderna är lika många och ingen text delas eller försvinner. Så står inte ett ensamt ord på sista raden."""
    lines = finish._wrap(text, lambda line: px(line) <= limit, max_lines)
    for narrow in range(limit - BALANCE_STEP, 0, -BALANCE_STEP):
        tried = finish._wrap(text, lambda line, narrow=narrow: px(line) <= narrow, max_lines)
        if len(tried) != len(lines) or " ".join(tried) != " ".join(lines):
            break
        lines = tried
    return lines


def _fit(text: str, size: int) -> tuple[list[str], int]:
    """Bitens rader och storlek: högst CAPTION_MAX_LINES rader som ryms i CAPTION_LINE_PX. Ryms den inte krymper
    texten, men inte under CAPTION_MIN_PX."""
    while True:

        def px(line: str, scale: float = size / finish.HOOK_FONT_SIZE) -> float:
            return finish._line_px(line, [CAPTION_FONT.name]) * scale

        lines = _balance(text, px, CAPTION_LINE_PX, len(text))
        fits = len(lines) <= CAPTION_MAX_LINES and all(px(word) <= CAPTION_LINE_PX for word in text.split())
        if fits or size <= CAPTION_MIN_PX:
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
    tops = {"top": room.top + CAPTION_PAD, "middle": room.middle - height // 2}
    top = tops.get(position, room.bottom - CAPTION_PAD - height)  # annars nere
    top = max(room.top, min(top, room.bottom - height))
    if room.hook and start < room.hook_s:
        first, last = room.hook[0] - CAPTION_GAP, room.hook[1] + CAPTION_GAP
        if top < last and top + height > first:
            top = last if last + height <= room.bottom else first - height
    return top


def _key_row(lines: list[str], chunk: dict) -> tuple[int, int] | None:
    """Raden med bitens nyckelord och ordets plats på raden. None: biten har inget nyckelord, eller ett ord
    är delat över två rader, så att orden inte går att räkna."""
    at = chunk["highlight"]
    if at is None or sum(len(line.split()) for line in lines) != len(chunk["text"].split()):
        return None
    for row, line in enumerate(lines):
        if at < len(line.split()):
            return row, at
        at -= len(line.split())
    return None


def _runs(line: str, key: int | None, px: Callable[[str], float]) -> list[tuple[str, str, str]]:
    """Radens delar att rita: (text, x, färg). Utan nyckelord ritas raden hel och centrerad. Med nyckelord ritas
    den ord för ord från radens vänsterkant enligt breddtabellen, så att orden står som i den hela raden, och
    ordet på plats key får färgen."""
    if key is None:
        return [(line, "(w-text_w)/2", "white")]
    words = line.split()
    left = (WIDTH - px(line)) / 2
    return [(word, f"{left + (px(' '.join(words[:i]) + ' ') if i else 0):.1f}",
             HIGHLIGHT_COLOUR if i == key else "white") for i, word in enumerate(words)]


def _caption_draws(chunks: list[dict], mall: Mall, room: _Room) -> list[str]:
    """Ett drawtext per rad och bit (per ord på raden med nyckelordet). Raden ställs på sin baslinje (y_align),
    så att texten inte hoppar i höjd mellan bitar med och utan höga tecken."""
    captions = mall.captions
    draws = []
    for chunk in chunks:
        lines, size = _fit(chunk["text"], round(captions["size_px"] / CAPTION_MEASURED[bool(captions["caps"])]))
        line_h = int(size * CAPTION_LINE)
        height = int(size * (CAPTION_ASCENT + CAPTION_DESCENT)) + (len(lines) - 1) * line_h
        top = _caption_top(captions["position"], height, chunk["start"], room)
        key = _key_row(lines, chunk)
        look = (f"fontfile='{finish._esc(str(CAPTION_FONT))}':expansion=none:y_align=baseline:fontsize={size}:"
                f"borderw={max(4, size // 12)}:bordercolor=black:"
                f"enable='gte(t,{chunk['start']:.3f})*lt(t,{chunk['end']:.3f})'")

        def px(text: str, scale: float = size / finish.HOOK_FONT_SIZE) -> float:
            return finish._line_px(text, [CAPTION_FONT.name]) * scale

        for row, line in enumerate(lines):
            y = top + int(size * CAPTION_ASCENT) + row * line_h
            draws += [f"drawtext=text={finish._hook_esc(text)}:x={x}:y={y}:fontcolor={colour}:{look}"
                      for text, x, colour in _runs(line, key[1] if key and key[0] == row else None, px)]
    return draws


# ---------- rubriken ----------


def hook_seconds(mall: Mall, profile: Profile) -> float:
    """Så länge rubriken visas. 0: ingen rubrik. Kampanjen går före mallen: säger den nej till rubriken
    (hook_text av, eller dess egen text krävs) visas ingen. Kräver den rubriken (on_screen_text.hook_text: true
    i kampanjens YAML) visas den också när mallen har 0 sekunder, och då i finish.HOOK_SECONDS. Annars
    bestämmer mallen."""
    if not profile.hook_text:
        return 0.0
    seconds = float(mall.hook["seconds"])
    required = (profile.raw.get("on_screen_text") or {}).get("hook_text") is True
    return float(finish.HOOK_SECONDS) if required and seconds <= 0 else max(seconds, 0.0)


def blocked(mall: Mall, profile: Profile) -> str | None:
    """Varför formatet inte går att göra för kampanjen, på svenska, eller None när det går. Ett format där
    rubriken är den enda texten (hook.seconds över 0 och ingen undertext) är spärrat för en kampanj som inte
    visar rubrik (hook_text av, uttryckligen eller för att kampanjens egen text krävs): klippet skulle bli utan
    text. Ett format med både rubrik och undertext går att göra, utan rubriken."""
    only_hook = float(mall.hook["seconds"]) > 0 and int(mall.captions["words_per_chunk"]) <= 0
    if profile.hook_text or not only_hook:
        return None
    return f"Formatet {mall.title} bygger på en rubrik i bilden, men kampanjen {profile.name} visar ingen rubrik."


def hook_text(mall: Mall, profile: Profile, headline: str) -> str:
    """Rubriken som den står i bilden: rensad som i finish och högst hook.max_words ord. En avkortad rubrik
    slutar med "…". Stilen serif skrivs i versaler, som i finish. Tom: ingen rubrik, eller den visas inte
    (hook_seconds 0)."""
    hook = mall.hook
    most = int(hook["max_words"]) if hook_seconds(mall, profile) > 0 else 0
    words = finish.hook_clean(headline).split()
    if not words[: max(0, most)]:
        return ""
    text = " ".join(words) if len(words) <= most else " ".join(words[:most]).rstrip(",;:.") + "…"
    return text.upper() if hook["style"] == "serif" else text


@dataclass(frozen=True)
class _Shot:
    """Ett råklipp som ska bli ett klipp: mallen, kampanjen, råklippet (media.probe), hur clipsmith har lagt
    bilden (reframe) och kampanjens overlay, om den finns."""

    mall: Mall
    profile: Profile
    info: dict
    reframe: ReframeConfig
    overlay: Path | None

    @property
    def tall(self) -> bool:
        return self.info["height"] > self.info["width"]

    @property
    def frame(self) -> str:
        """Bildläget klippet får. Ett stående råklipp är redan lagt i sitt bildläge av clipsmith (reframe.mode i
        ordfilen) och behåller det. Ett liggande får mallens, utom när kameran avgör: stacked utan kameraruta
        (reframe.webcam_rect) blir center, eftersom båda delarna annars visar samma bild, och center blir stacked
        när kampanjen kräver facecam och rutan finns, eftersom center skär bort kameran."""
        if self.tall:
            return self.reframe.mode if self.reframe.mode in LAYOUTS else "center"
        layout, camera = self.mall.layout, bool(self.reframe.webcam_rect)
        if layout == "stacked" and not camera:
            return "center"
        cut_away = camera and layout == "center"
        return "stacked" if cut_away and self.profile.facecam_required else layout

    @property
    def warnings(self) -> list[str]:
        """Det i mallen som klippet inte kunde följa, till appen: bildläget, och varför det blev ett annat."""
        if self.frame == self.mall.layout:
            return []
        why = {"center": "the campaign has no camera box, so stacked would show the same picture twice.",
               "stacked": "the campaign requires the facecam, and center would cut the camera away."}
        kept = "the raw clip already has that layout. Cut the raw clip wide (make_cut) to follow the format."
        return [f"The format {self.mall.name} has the layout {self.mall.layout}, but the clip has {self.frame}: "
                + (kept if self.tall else why[self.frame])]

    @property
    def text_on_top(self) -> bool:
        return finish._text_on_top(self.profile, self.overlay is not None)


@dataclass(frozen=True)
class _Headline:
    """Rubriken som den ritas: raderna, första radens överkant, typsnittets storlek, den bredaste radens bredd
    och om den står i en vit ruta (hook.box)."""

    lines: list[str]
    top: int = 0
    size: int = finish.HOOK_FONT_SIZE
    width: int = 0
    box: bool = False

    @property
    def line_h(self) -> int:
        return int(self.size * HOOK_LINE)

    @property
    def height(self) -> int:
        return (len(self.lines) - 1) * self.line_h + self.size

    @property
    def block(self) -> tuple[int, int] | None:
        """Raderna i bilden som rubriken tar, med rutans luft. None utan rubrik."""
        if not self.lines:
            return None
        pad = HOOK_BOX_PAD[1] if self.box else 0
        return self.top - pad, self.top + len(self.lines) * self.line_h + pad


def _hook_style(mall: Mall) -> str:
    return "serif" if mall.hook["style"] == "serif" else "sans"


def _hook_space(shot: _Shot) -> tuple[int, int, str]:
    """Raderna i bilden som rubrikens text får ta (första och sista), och var i dem den ställs: top, bottom
    eller middle. Uppe börjar den under den säkra zonen och kampanjens text, som i finish. I zoom står den på
    det svarta precis över bilden. I mitten står den runt HOOK_MIDDLE."""
    hook = shot.mall.hook
    if hook["position"] != "top":
        middle = int(HEIGHT * HOOK_MIDDLE)
        return middle - HOOK_MIDDLE_H // 2, middle + HOOK_MIDDLE_H // 2, "middle"
    pad = HOOK_BOX_PAD[1] if hook.get("box") else 0
    first = finish._hook_start(shot.profile, shot.text_on_top) + pad
    if shot.frame == "zoom":
        return first, ZOOM_TOP - finish.HOOK_GAP - pad, "bottom"
    return first, first + HOOK_TOP_H, "top"


def _hook_fit(text: str, font: str, room: tuple[int, int]) -> tuple[list[str], int]:
    """Rubrikens rader och storlek i ett rum på (bredd, höjd) pixlar. I finish.HOOK_FONT_SIZE om alla ord ryms.
    Annars krymper texten tills de ryms, men inte under HOOK_MIN_PX: då slutar sista raden med "…"."""
    width, height = room
    size = finish.HOOK_FONT_SIZE
    while True:

        def px(line: str, scale: float = size / finish.HOOK_FONT_SIZE) -> float:
            return finish._line_px(line, [font]) * scale

        most = max(1, 1 + (height - size) // int(size * HOOK_LINE))
        lines = _balance(text, px, width, most)
        if " ".join(lines) == text or size <= HOOK_MIN_PX:
            return lines, size
        size = max(HOOK_MIN_PX, int(size * HOOK_SHRINK))


def _headline(shot: _Shot, headline: str) -> _Headline:
    """Rubriken i bilden: hook_text i rader som ryms på sin plats (_hook_space), i ungefär lika breda rader."""
    text = hook_text(shot.mall, shot.profile, headline)
    if not text:
        return _Headline([])
    boxed = bool(shot.mall.hook.get("box"))
    font = finish.HOOK_FONTS[_hook_style(shot.mall)].name
    first, last, align = _hook_space(shot)
    # rutan håller sig inom finish.HOOK_LINE_PX, så texten i den får smalare rader
    lines, size = _hook_fit(text, font, (finish.HOOK_LINE_PX - 2 * HOOK_BOX_PAD[0] * boxed, last - first))
    widest = max(finish._line_px(line, [font]) for line in lines) * size / finish.HOOK_FONT_SIZE
    head = _Headline(lines, first, size, round(widest), boxed)
    top = {"top": first, "bottom": max(first, last - head.height), "middle": (first + last - head.height) // 2}
    return replace(head, top=top[align])


def _hook_draws(shot: _Shot, head: _Headline) -> list[str]:
    """Rubriken centrerad: vit med svart kant, eller svart i en vit ruta (hook.box). Raderna ställs på sin
    baslinje (y_align), så att radavståndet är lika med och utan höga tecken. En rubrik som står kvar hela
    klippet (hook.seconds når formatets längsta längd) får ingen sluttid."""
    if not head.lines:
        return []
    style = _hook_style(shot.mall)
    seconds = hook_seconds(shot.mall, shot.profile)
    shown = "" if seconds >= float(shot.mall.length_s[1]) else f":enable='lt(t,{seconds:.3f})'"
    pad_x, pad_y = HOOK_BOX_PAD
    box = [f"drawbox=x={(WIDTH - head.width) // 2 - pad_x}:y={head.top - pad_y}:w={head.width + 2 * pad_x}:"
           f"h={head.height + 2 * pad_y}:color=white:t=fill{shown}"] if head.box else []
    look = "fontcolor=black" if head.box else f"fontcolor=white:borderw={HOOK_BORDER}:bordercolor=black@0.9"
    base = head.top + int(head.size * HOOK_ASCENT[style])
    return box + [
        f"drawtext=fontfile='{finish._esc(str(finish.HOOK_FONTS[style]))}':expansion=none:"
        f"text={finish._hook_esc(line)}:x=(w-text_w)/2:y={base + i * head.line_h}:y_align=baseline:"
        f"fontsize={head.size}:{look}{shown}"
        for i, line in enumerate(head.lines)
    ]


# ---------- bilden ----------


def _panels(shot: _Shot) -> list[tuple[Box, int, int]]:
    """Bildens delar uppifrån och ned: (rutan i råklippet, bredd och höjd i klippet). I ett stående råklipp är
    delarna de som clipsmith redan har lagt där, så att inzoomningen går mot varje dels mitt."""
    frame, reframe, width, height = shot.frame, shot.reframe, shot.info["width"], shot.info["height"]
    if frame not in LAYOUTS:
        raise ValueError(f"Okänt bildläge i mallen: {frame!r}. Välj {', '.join(LAYOUTS)}.")
    whole, tall = (0, 0, width, height), shot.tall
    if frame == "center":
        return [(whole, WIDTH, HEIGHT)]
    if frame == "zoom":
        picture = (0, ZOOM_TOP * height // HEIGHT, width, ZOOM_H * height // HEIGHT) if tall else whole
        return [(picture, WIDTH, ZOOM_H)]
    top = int(HEIGHT * reframe.split_ratio) // 2 * 2
    if tall:
        seam = top * height // HEIGHT
        return [((0, 0, width, seam), WIDTH, top), ((0, seam, width, height - seam), WIDTH, HEIGHT - top)]
    camera, game = tuple(reframe.webcam_rect), tuple(reframe.gameplay_rect or whole)  # frame: rutan finns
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


def _picture(src: str, panels: list[tuple[Box, int, int]], zoom: Zoom | None) -> list[str]:
    """Bilden i mallens bildläge till [pic]. zoom (från, till, skala): under den tiden visas en inzoomad kopia,
    som ett klipp in i bilden. Varje del zoomas mot sin egen mitt, så att text och svarta fält står stilla."""
    if zoom is None:
        return _layout(src, panels, 1.0, "pic")
    start, end, scale = zoom
    return [f"[{src}]split[plainin][punchin]", *_layout("plainin", panels, 1.0, "plain"),
            *_layout("punchin", panels, scale, "punch"),
            f"[plain][punch]overlay=enable='between(t,{start:.3f},{end:.3f})'[pic]"]


def _zoom(mall: Mall, plan: dict) -> Zoom | None:
    """Inzoomningen (från, till, skala) i det färdiga klippets tid, när mallen har den och payoffen är med."""
    at = plan["payoff_s"]
    scale = float(mall.zoom["scale"]) if mall.zoom["on_payoff"] else 1.0
    if at is None or scale <= 1.0:
        return None
    return at, min(at + ZOOM_HOLD_S, _length(plan["pieces"])), scale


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


def _room(shot: _Shot, head: _Headline) -> _Room:
    profile = shot.profile
    text_below = bool(profile.text) and shot.overlay is None and not shot.text_on_top
    bottom = int(HEIGHT * (1 - profile.safe_bottom)) - (int(profile.text_font_size * 1.6) if text_below else 0)
    seam = min(max(shot.reframe.split_ratio, CAPTION_MIDDLE_BAND[0]), CAPTION_MIDDLE_BAND[1])
    middle = int(HEIGHT * (seam if shot.frame == "stacked" else CAPTION_MIDDLE))
    return _Room(finish._hook_start(profile, shot.text_on_top), bottom, middle, head.block,
                 hook_seconds(shot.mall, shot.profile))


def _build_filter(shot: _Shot, plan: dict, words: list[dict], head: _Headline) -> tuple[str, list[dict], Zoom | None]:
    """Filtergrafen, och det den ritar: undertextens bitar och inzoomningen, till manifestet. Ingång 0 är
    råklippet, sedan payoffen först (plan["cold_open"]) och kampanjens overlay om de finns. Ordning: bitarna
    sätts ihop, bildläget och inzoomningen, undertexten, kampanjens overlay och text, och sist rubriken."""
    mall, profile, has_audio = shot.mall, shot.profile, shot.info["has_audio"]
    parts = finish._pieces(plan["pieces"], has_audio, plan["cold_open"])
    zoom, chunks = _zoom(mall, plan), _moved_chunks(words, plan, mall)
    parts += _picture("cv", _panels(shot), zoom)
    parts.append("[pic]" + ",".join(["setsar=1", *_caption_draws(chunks, mall, _room(shot, head))]) + "[base]")
    overlay_input = None if shot.overlay is None else 1 + int(plan["cold_open"])
    layers, last = _campaign(profile, "base", overlay_input, find_font(profile.text_font_file))
    final = ",".join([*_hook_draws(shot, head), "format=yuv420p"])
    parts += [*layers, f"[{last}]{final}[vout]"]
    if has_audio:
        parts.append(f"[ca]loudnorm=I={profile.lufs}:TP=-1.5:LRA=11[aout]")
    return ";".join(parts), chunks, zoom


def _inputs(raw: Path, plan: dict, overlay: Path | None) -> list[str]:
    """ffmpegs ingångar: råklippet, payoffen först (samma fil från payoffens start) och kampanjens overlay."""
    args = ["-i", str(raw)]
    if plan["cold_open"]:
        start, end = plan["pieces"][0]
        args += ["-ss", f"{start:.6f}", "-t", f"{end - start:.6f}", "-i", str(raw)]
    return args + (["-i", str(overlay)] if overlay is not None else [])


# ---------- klippet ----------


@dataclass(frozen=True)
class Clip:
    """Det som hör till ett enda klipp. words: ord med tider ({word, start, end}) från råklippets start.
    payoff_s: payoffens tid i råklippet, eller None. headline: rubriken. profile: kampanjen.

    root: projektmappen där kampanjens overlay ligger (KLIPP_ROOT eller mappen kommandot körs i).
    reframe: clipsmiths reframe. För ett liggande råklipp ger den webcam_rect, gameplay_rect och split_ratio
    till bildläget stacked (utan webcam_rect blir stacked center). För ett stående säger mode vilket bildläge
    råklippet redan har."""

    words: list[dict]
    payoff_s: float | None
    headline: str
    profile: Profile
    root: Path | None = None
    reframe: ReframeConfig | None = None
    encoder: str = "libx264"


def render_clip(raw: Path, out: Path, mall: Mall, clip: Clip) -> dict:
    """Rendera klippet och ge ett manifest med samma nycklar som finish.finish_clip (regelkontrollen läser
    overlay_applied och text_applied), plus format, length_s, payoff_s, zoom_applied, hook_lines (rubrikens
    rader som de står i bilden), layout (bildläget klippet fick) och warnings: det i mallen som klippet inte
    kunde följa."""
    words, headline, profile = clip.words, clip.headline, clip.profile
    info = probe(raw)
    overlay = finish._overlay_used(profile, Path(clip.root or os.environ.get("KLIPP_ROOT") or Path.cwd()), None)
    shot = _Shot(mall, profile, info, clip.reframe or ReframeConfig(), overlay)
    found = timemap.silences(raw) if profile.cut_silence and info["has_audio"] else []
    plan = timeline(Raw(info["duration"], info["fps"], found, profile), words, clip.payoff_s, mall)
    head = _headline(shot, headline)
    graph, chunks, zoom = _build_filter(shot, plan, words, head)
    out.parent.mkdir(parents=True, exist_ok=True)
    run([need("ffmpeg"), "-y", "-v", "error", *_inputs(raw, plan, overlay), "-filter_complex", graph, "-map", "[vout]",
         *finish._output_args(info["has_audio"], clip.encoder, 1.0), "-movflags", "+faststart", str(out)])
    return {
        "source": str(raw), "file": str(out), "format": mall.name,
        "length_s": round(_length(plan["pieces"]), 3), "payoff_s": plan["payoff_s"], "zoom_applied": zoom is not None,
        "overlay_applied": overlay is not None, "subtitles_applied": bool(chunks),
        "silence_cut_s": plan["silence_cut_s"], "fillers_cut": plan["fillers_cut"], "cold_open_s": plan["cold_open_s"],
        "text_applied": bool(profile.text), "text": profile.text,
        "hook_text": hook_text(mall, profile, headline) or None, "hook_lines": head.lines,
        "layout": shot.frame, "warnings": shot.warnings,
    }


def render(raw: Path, out: Path, mall: Mall, **clip) -> Path:
    """Gör ett färdigt 9:16-klipp av råklippet i mallens format och ge filen:
    render(raw, out, mall, *, words, payoff_s, headline, profile). Nyckelorden är fälten i Clip, så root,
    reframe och encoder går också att ge."""
    render_clip(raw, out, mall, Clip(**clip))
    return out


# ---------- finish= och cut= till campaign.efterlikna.run ----------


@dataclass
class Run:
    """Körningen som klippen hör till: samma vod_id, profile, settings, log och game som efterlikna.run får.
    log är samma klipplogg som ges till efterlikna.run (log=), som skriver förebildens länk på klippen i den.
    uncut räknas upp av make_cut: så många val gick inte att skära. efterlikna.run får inget resultat från cut=,
    så den som startade körningen läser det här."""

    vod_id: str
    profile: Profile
    settings: Settings
    log: ClipLog
    game: str | None = None  # spelets namn, till captionens hashtag
    uncut: int = 0


def _skipped(src: Path, out: Path, pick: dict, job: Run) -> str | None:
    """Varför klippet inte görs, med samma ord som workflow.finish_vod (appen visar dem): det finns redan i
    klipploggen, eller samma del av VOD:en är redan klippt."""
    if {str(src), str(out)} & {clip["file"] for clip in job.log.list()}:
        return "already in the clip log"
    span = (pick.get("start"), pick.get("end"))
    if None not in span and job.log.overlaps(job.vod_id, *span):
        return "the same part of the VOD is already clipped"
    return None


def _log_fields(pick: dict, title: str, mall: Mall, job: Run) -> dict:
    """Klippets rad i klipploggen, som i workflow.finish_vod. viral_format är mallens namn, för Statistik per
    format."""
    return dict(
        vod_id=job.vod_id, profile=job.profile.name, title=title,
        headline=finish.hook_clean(pick.get("headline") or ""), start_s=pick.get("start"), end_s=pick.get("end"),
        clip_format=pick.get("format"), signals=pick.get("signals"), score=pick.get("score"),
        reason=pick.get("reason", ""), subscores=pick.get("subscores"), viral_format=mall.name,
    )


def candidate_payoff(path: Path, start: float | None, end: float | None) -> float | None:
    """Payoffen i ett råklipp som är start–end i VOD:en, i sekunder från råklippets start: mitten (t_center; för
    ett Twitch-klipp är det klippets mitt) av den kandidat i candidates.json som har högst poäng och ligger i
    klippet. None: filen saknas, eller ingen kandidat ligger i klippet."""
    if None in (start, end) or not path.exists():
        return None
    inside = [c for c in load_candidates(path) if start <= c.t_center <= end]
    return max(inside, key=lambda c: c.score).t_center - start if inside else None


def _clipsmith(job: Run):
    """clipsmiths inställningar för kampanjen, eller None när kampanjen inte har några."""
    try:
        return clipsmith_config(job.profile, job.settings)
    except ValueError:
        return None


def _wide_reframe(src: Path, seconds: float, job: Run) -> ReframeConfig:
    """Rutorna för ett liggande råklipp: kampanjens kamera, spel och delning ur clipsmiths inställningar. Med
    flera kameralägen väljs det där ansiktet syns, som clipsmith gör (utan OpenCV: det första)."""
    config = _clipsmith(job)
    if config is None:
        return ReframeConfig()
    rects = config.reframe.webcam_rects or []
    if len(rects) < 2:
        return config.reframe
    try:
        rect, _ = detect.choose_webcam_rect(src, 0.0, seconds, rects)
    except (ImportError, RuntimeError):
        rect = list(rects[0])
    return config.reframe.model_copy(update={"webcam_rect": rect})


def _clip(src: Path, pick: dict, job: Run) -> Clip:
    """Det render_clip behöver för ett råklipp i körningens mapp. Orden kommer ur ordfilen, som finns när
    råklippet är skuret utan undertext. Payoffen är Claudes (ordfilens hook), annars den bästa kandidaten i
    klippet. Ett liggande råklipp (make_cut) får kampanjens rutor. Ett stående har redan ett bildläge, som
    står i ordfilen."""
    data = load_words(src, src) or {}
    hook = data.get("hook")
    candidates = job.settings.work_dir / job.vod_id / "candidates.json"
    payoff = hook[0] if hook else candidate_payoff(candidates, pick.get("start"), pick.get("end"))
    info = probe(src)
    if info["height"] <= info["width"]:
        reframe = _wide_reframe(src, info["duration"], job)
    else:
        reframe = ReframeConfig(**data["reframe"]) if data else None
    return Clip(words=data.get("words", []), payoff_s=payoff, headline=headline_text(pick), profile=job.profile,
                root=job.settings.root, reframe=reframe, encoder=job.settings.encoder)


def _one_line(error: Exception) -> str:
    """Felet på en rad, så att det går att visa i appen: slutet av ffmpegs utskrift säger vad som gick fel."""
    return " ".join(str(error).split())[-300:]


def _finish_safely(src: Path, pick: dict, mall: Mall, job: Run) -> dict:
    """_finish_one, men ett råklipp som inte går att rendera stoppar inte körningen: det hoppas över med skälet,
    och ett halvfärdigt klipp i klara/ tas bort. Klippet är då inte i klipploggen: _finish_one lägger det där
    sist, och ett klipp som redan är loggat renderas aldrig om."""
    try:
        return _finish_one(src, pick, mall, job)
    except FAILED as error:
        (src.parent / "klara" / src.name).unlink(missing_ok=True)
        return {"file": src.name, "skipped": f"rendering failed: {_one_line(error)}"}


def _finish_one(src: Path, pick: dict, mall: Mall, job: Run) -> dict:
    """Ett råklipp till ett färdigt klipp i klara/, med caption, regelkontroll och en rad i klipploggen.
    payoff_s i resultatet är payoffens tid i råklippet."""
    out = src.parent / "klara" / src.name
    skipped = _skipped(src, out, pick, job)
    if skipped:
        return {"file": src.name, "skipped": skipped}
    # Platshållaren "Moment h:mm:ss" byts inte mot repliken, som workflow.finish_vod gör för källan viral:
    # efterlikna satte den för att repliken var förebildens titel. Regelkontrollen underkänner captionen.
    title = pick.get("title") or title_from_name(src)
    clip = _clip(src, pick, job)
    manifest = render_clip(src, out, mall, clip)
    caption = build_caption(title, job.profile, job.game)
    out.with_suffix(".txt").write_text(caption + "\n", encoding="utf-8")
    problems, warnings = check_clip(probe(out), manifest, job.profile, caption, pick.get("format"), None)
    warnings += manifest["warnings"]
    clip_id = job.log.add(**_log_fields(pick, title, mall, job), file=str(out), caption=caption,
                          status="underkand" if problems else "renderad", problems=problems, warnings=warnings,
                          review=None)
    return {"id": clip_id, "file": out.name, "title": title, "caption": caption, "problems": problems,
            "warnings": warnings, "payoff_s": clip.payoff_s}


def make_finish(mall: Mall, job: Run) -> Callable[[str], list[dict]]:
    """Funktionen som skickas som finish= till campaign.efterlikna.run (efterlikna.Finish): den tar körningens
    mapp under out/<VOD>/ och ger ett resultat per råklipp, som workflow.finish_vod.

    Varje clip_NN_*.mp4 renderas i mallens format till klara/, får sin caption, går igenom regelkontrollen och
    läggs i klipploggen, där det väntar i Att granska. Ingen bildgranskning körs, ett klipp som redan finns i
    klipploggen görs inte om, och titeln är valets titel som den är. Ett råklipp som inte går att rendera ger
    {file, skipped: "rendering failed: …"}, och nästa klipp görs ändå."""

    def finish_in_format(subdir: str) -> list[dict]:
        _, files, picks = _raw_clips(job.vod_id, job.settings, subdir)
        results = []
        for src in files:
            index = int(re.match(r"clip_(\d+)", src.name).group(1))  # clip_03_*.mp4 är rad 3 i picks.json
            results.append(_finish_safely(src, picks[index - 1] if 0 < index <= len(picks) else {}, mall, job))
        return results

    return finish_in_format


def _slug(title: str) -> str:
    """Titeln som en del av ett filnamn: gemener i ASCII med understreck, högst 40 tecken. Samma namn som
    clipsmith ger sina råklipp (clipper._title_slug)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[\s_]+", "_", re.sub(r"[^\w\s-]", "", plain))
    return slug.strip("_-")[:40] or "clip"


def _cut_raw(vod: Path, span: Piece, raw: Path, encoder: str) -> None:
    """Skär span ur VOD:en med ny kodning, så att råklippet börjar på rätt bildruta (med -c copy börjar det på
    en nyckelbild, och då glider orden). Bilden ändras inte."""
    start, end = span
    run([need("ffmpeg"), "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(vod), "-t", f"{end - start:.3f}",
         *finish.ENCODER_ARGS.get(encoder, finish.ENCODER_ARGS["libx264"]), "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(raw)])


@dataclass(frozen=True)
class _Vod:
    """VOD:en som råklippen skärs ur, och det ordfilen behöver: transkriptet och clipsmiths inställningar."""

    path: Path
    transcript: Transcript
    caption: CaptionConfig
    reframe: ReframeConfig


def _vod(job: Run) -> _Vod:
    path = job.settings.work_dir / job.vod_id / f"{job.vod_id}.mp4"
    if not path.exists():
        raise SystemExit(f"VOD:en saknas: {path}. Hämta den först.")
    transcript = Transcript.from_json((path.parent / "transcript.json").read_text(encoding="utf-8"))
    config = _clipsmith(job)
    reframe = ReframeConfig(mode="none", split_ratio=config.reframe.split_ratio if config else 0.4)
    return _Vod(path, transcript, config.caption if config else CaptionConfig(), reframe)


def _cut_one(vod: _Vod, pick: ClipPick, raw: Path, encoder: str) -> bool:
    """Ett val till ett liggande råklipp med ordfil. False: valet gick inte att skära, för att det saknar tider,
    ligger utanför VOD:en eller för att ffmpeg misslyckades. Råklippet och ordfilen tas då bort, så att
    make_finish inte får ett trasigt råklipp, och nästa val skärs ändå."""
    span = (pick.start_offset_s, pick.end_offset_s)
    try:
        if None in span:
            raise ValueError("the pick has no times")
        _cut_raw(vod.path, span, raw, encoder)
        probe(raw)  # ett val efter VOD:ens slut ger en fil utan bild, utan att ffmpeg säger ifrån
        save_words(raw, pick_words(vod.transcript, *span), vod.caption, vod.reframe, hook=timemap.hook_span(pick))
    except FAILED as error:
        raw.unlink(missing_ok=True)
        words_path(raw).unlink(missing_ok=True)
        logger.warning("formatrender: %s could not be cut and is skipped: %s", raw.name, _one_line(error))
        return False
    return True


def _widened(result: PickResult, mall: Mall, profile: Profile) -> PickResult:
    """Valet med tiderna det skärs på (cut_span). Ett val utan tider lämnas: _cut_one räknar det som oskuret."""
    span = (result.pick.start_offset_s, result.pick.end_offset_s)
    if None in span:
        return result
    start, end = cut_span(span, mall, profile)
    return replace(result, pick=replace(result.pick, start_offset_s=start, end_offset_s=end))


def make_cut(mall: Mall, job: Run) -> Callable[[list[PickResult], Path], None]:
    """Funktionen som skickas som cut= till campaign.efterlikna.run (efterlikna.Cut): den skär varje val ur
    VOD:en (work/<VOD>/<VOD>.mp4) till clip_NN_*.mp4 i körningens mapp, liggande och utan bildläge, så att
    make_finish lägger på mallens. Orden sparas i ordfilen bredvid, som pipeline.cut_picks gör. Utan cut= skär
    efterlikna råklippen i kampanjens bildläge, och då behåller klippet det.

    Ett val som är kortare än mallens kortaste längd skärs från tidigare (cut_span). picks.json i körningens
    mapp skrivs om med tiderna som skärs, så att make_finish räknar payoffen från råklippets start och
    klipploggen får klippets verkliga tider. Ett val som inte går att skära hoppas över och räknas i job.uncut."""

    def cut_wide(picks: list[PickResult], clip_dir: Path) -> None:
        vod = _vod(job)
        clip_dir.mkdir(parents=True, exist_ok=True)
        picks = [_widened(result, mall, job.profile) for result in picks]
        save_picks(picks, clip_dir / "picks.json")  # före klippningen, som efterlikna.run gör
        for index, result in enumerate(picks, 1):
            raw = clip_dir / f"clip_{index:02d}_{_slug(result.pick.title)}.mp4"
            if not _cut_one(vod, result.pick, raw, job.settings.encoder):
                job.uncut += 1

    return cut_wide
