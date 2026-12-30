"""Effekter genom hela klippet: något nytt händer nästan hela tiden, från första sekunden till den sista.

choose() väljer platserna och sorten i färdig tid ur det som sägs, klippningarna, källans bildbyten och ljudet, utan
anrop till Claude: samma recept ger samma svar. place() lägger in dem i receptet. gaps() mäter resultatet.
"""

from __future__ import annotations

import bisect
import copy
import functools
import math
import re
import subprocess
import zlib
from collections.abc import Iterator
from typing import Literal

from PIL import ImageFont

from . import effektansikte, effektegna, effekter, effektljud, recipe, recipe_ass
from .broll import SCENE_THRESHOLD
from .config import Settings
from .edit_templates import TALLEST
from .finish import seam_height
from .media import need
from .rubrik import SWEAR
from .timemap import _frame

# ---------- talen att finjustera ----------

# Takten, i sekunder mellan två effekter.
FIRST_S = 1.0  # den första kommer inom så lång tid
CLOSEST_S, TARGET_S, FARTHEST_S = 1.3, 2.0, 2.8
LAST_S, END_S = 2.4, 1.0  # den sista ligger mellan så långt och så nära slutet
BEFORE_BIG_S = 1.0  # luften före en stor smäll
WORD_APART_S = 6.0  # högst så långt mellan två ord som sticker ut, när någon talar
THREE_BIG_FROM_S = 30.0  # så långt klipp får tre stora smällar
FLASH_APART_S = 4.0
EXTRA_FLASH_S = 8.0  # klippningar som inte blev valda får också en blixt, så här glest

# Rörelserna: zoom, och tiderna in, håll och ut i sekunder.
PUNCH = (1.09, 0.15, 0.7, 0.35)
SLOW = (1.10, 2.6, 0.0, 0.35)
OUT = (1.10, 0.12, 0.0, 1.5)
WHIP = (1.15, 0.10, 0.22, 0.40)
SHAKE = (1.08, 0.06, 0.3, 0.30)
BIG = (1.17, 0.25, 0.9, 0.7)
WHIP_X = 0.06  # svepet åt var sida, andel av bredden
SHAKE_S, SHAKE_X = 0.3, 0.018  # skakningens längd, och utslag åt var sida
# Läget zoom: bilden växer ner mot undertexten, så där är de små zoomarna hälften så stora och aldrig över taket.
SMALL_IN_ZOOM, SMALL_ZOOM_MAX = 0.5, 1.05

# Orden. Storlekar är andelar av höjden, bredder av bredden.
WORD_SCALE, WORD_SCALE_MIN = 1.35, 1.12
LINE_MAX = 0.94  # undertextens rad med det stora ordet
POP_S, POP_IN_S = 1.2, 0.15
POP_SIZE, POP_WIDTH = 0.065, 0.42  # smalare än halva bilden: ansiktet är i mitten
BIG_POP_SIZE, BIG_POP_WIDTH = 0.08, 0.36
POP_CHARS = 14
YELLOW, RED, GREEN, CYAN, ORANGE = "#FFD400", "#FF4D4D", "#3DFF7A", "#3DD9FF", "#FF9F1C"
ACCENTS = (CYAN, GREEN, ORANGE, YELLOW)

# Platsens vikt, mot avståndet till TARGET_S (DISTANCE per sekund).
WEIGHTS = {
    "amount": 5.0,
    "question": 4.0,
    "reaction": 4.0,
    "cut": 4.0,
    "scene": 3.0,
    "turn": 2.5,
    "pause": 2.5,
    "loud": 2.0,
    "number": 2.0,
    "sentence": 2.0,
    "content": 1.0,
    "word": 0.2,
}
DISTANCE = 1.5
PAUSE_S = 0.4
LOUD = 2.2  # så många gånger klippets median
# Sorterna per plats, den bästa först. Sedan ANY, i en ordning som orden bestämmer.
PREFER = {
    "amount": ("pop", "word", "punch"),
    "question": ("pop", "punch", "word"),
    "reaction": ("shake", "pop", "word"),
    "cut": ("flash", "whip", "out"),
    "scene": ("whip", "slow", "punch"),
    "turn": ("whip", "out", "word"),
    "pause": ("slow", "out", "word"),
    "loud": ("shake", "punch", "word"),
    "number": ("word", "punch"),
}
ANY = ("word", "punch", "slow", "out", "whip")
MOVES = {"punch": PUNCH, "slow": SLOW, "out": OUT, "whip": WHIP, "shake": SHAKE, "hit": BIG}
SHORTEST = {
    "punch": 0.7,
    "slow": 1.3,
    "out": 0.9,
    "whip": 0.7,
    "shake": 0.65,
}  # annars syns de inte
SOUNDS = {
    "punch": ("thud", "tick"),
    "slow": ("whoosh-soft",),
    "out": ("whoosh-deep",),
    "whip": ("whoosh-fast",),
    "shake": ("thud",),
    "flash": ("whoosh-fast",),
    "word": ("pop-low", "tick"),
    "pop": ("pop-high", "ding"),
}

ASKING = set("who what when where why how which".split())
LOSS = set("lose lost loss losing down".split())
GAIN = set("made make up won win profit gained".split())
SIGNS = {"dollar": "$", "dollars": "$", "bucks": "$", "euro": "€", "euros": "€", "pounds": "£"}
UNITS = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split()
    )
}
TENS = {
    w: 10 * i
    for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)
}
SCALES = {"k": 1e3, "grand": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}
SCALES |= {"billion": 1e9, "trillion": 1e12}
DIGITS = re.compile(r"^(\$?)(\d[\d,]*(?:\.\d+)?)(k|m|%)?$")

Box = tuple[float, float, float, float]  # vänster, topp, höger, botten i andelar av bilden
Move = tuple[
    float, float, float, str
]  # färdig tid, zoom, mitten i sidled från 0, kurvan till nästa


# ---------- talen som siffror ----------


def _more(now: float, word: str) -> float | None:
    """Talet under tusen med ett ord till: fifty och three blir 53. None när ordet inte passar efter now."""
    if word == "hundred":
        return (now or 1) * 100 if now < 100 else None
    if now % 100 == 0 and (n := {**UNITS, **TENS}.get(word)) is not None:
        return now + n
    if now % 10 == 0 and now % 100 > 10 and 0 < UNITS.get(word, 0) < 10:
        return now + UNITS[word]
    return None


def _value(parts: list[str]) -> float | None:
    """Talet som orden säger, till exempel fifty three thousand. None när de inte är ett enda tal."""
    total: float = 0.0
    now: float | None = 0.0
    for p in parts:
        if p in SCALES:
            total, now = total + (now or 1) * SCALES[p], 0.0
        elif (now := _more(now, p)) is None:
            return None
    return total + now


def _digits(said: list[str]) -> float | None:
    """Talet när det första ordet har siffror: $80,000 eller 50 thousand. Annars None."""
    hit = DIGITS.match(said[0]) if said else None
    if not hit:
        return None
    more = [p for p in (hit[3], *said[1:]) if p and p != "%"]
    scale = _value(more) if more else 1.0
    return float(hit[2].replace(",", "")) * scale if scale else None


def _figure(texts: list[str]) -> str | None:
    """Beloppet som siffror: eighty thousand dollars blir $80K. None när det inte går att läsa säkert."""
    parts = [p for text in texts for p in effekter._plain(text).split("-")]
    said = [p for p in parts if p not in effekter.MONEY | {"something", "and"}]
    value = _digits(said) or _value(said)
    if not value:
        return None
    sign = next((SIGNS[p] for p in parts if p in SIGNS), "$" if said[0][0] == "$" else "")
    percent = "%" if "percent" in parts or said[0][-1] == "%" else ""
    sizes = ((1e9, "B"), (1e6, "M"), (1e3, "K"), (0, ""))
    size, mark = next((n or 1, m) for n, m in sizes if value >= n)
    return f"{sign}{value / size:.4g}{mark}{percent}{'+' if 'something' in parts else ''}"


# ---------- platserna ----------


def _out(r: dict, t: float) -> float:
    return recipe_ass.out_time(t, recipe.kept_pieces(r), bool(r.get("cold_open")))


def _muted(r: dict) -> list[tuple[float, float]]:
    """Tiderna i det färdiga klippet där källan är tyst: där syns en annan bild (montage)."""
    spans = [(_out(r, a), _out(r, b)) for a, b in r.get("mute") or []]
    return sorted((a, b) for a, b in spans if b > a)


@functools.lru_cache(maxsize=16)
def _scenes(path: str, start: float, end: float, mtime: float) -> tuple[float, ...]:
    """Källans egna bildbyten, i sekunder från start. Tomt när filen inte går att läsa. mtime: en ny fil läses om."""
    look = f"scale=320:-2,select='gt(scene,{SCENE_THRESHOLD})',metadata=print:file=-"
    cut = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}"]
    result = subprocess.run(
        [need("ffmpeg"), "-v", "error", "-threads", "4", *cut, "-i", path, "-an", "-vf", look]
        + ["-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        return ()
    return tuple(float(t) for t in re.findall(r"pts_time:(\S+)", result.stdout))


def _picture_cuts(r: dict, settings: Settings) -> list[float]:
    path, src = recipe.source_path(r, settings), r["source"]
    if path is None:
        return []
    return list(_scenes(str(path), src["in"], src["out"], path.stat().st_mtime))


def _loud(sound: tuple[list[float], float]) -> list[float]:
    """Ljudets tydliga toppar, från source.in. sound: effekter._loudness."""
    peaks, middle = sound
    return [
        i / 10
        for i, p in enumerate(peaks)
        if middle > 0 and p >= LOUD * middle and p == max(peaks[max(0, i - 10) : i + 11])
    ]


def _question(words: list[dict], end: int) -> tuple[int, str | None]:
    """Var frågan som slutar med ordet end börjar, och det stora frågande ordet."""
    first = end
    while first and end - first < 9 and words[first - 1]["text"][-1:] not in ".?!":
        first -= 1
    for i in range(first, end + 1):
        word = effekter._plain(words[i]["text"]).split("'")[0]
        if word in ASKING:
            more = effekter._plain(words[i + 1]["text"]) if i < end else ""
            return i, f"{word} {more}?" if more in ("much", "many") else f"{word}?"
    return end, None


def _colour(words: list[dict], first: int, n: int) -> str:
    """Rött för en förlust, grönt för en vinst, annars gult: orden strax före beloppet, det närmaste först.
    Efter only är beloppet ingen vinst att fira: gult."""
    before = " ".join(w["text"] for w in words[max(0, first - 4) : first])
    if "only" in effekter._plain(re.split(r"[.?!]", before)[-1]).split():
        return YELLOW
    for w in reversed(words[max(0, first - 4) : first + n]):
        said = effekter._plain(w["text"])
        if said in LOSS | GAIN:
            return RED if said in LOSS else GREEN
    return YELLOW


def _reason(words: list[dict], i: int) -> str:
    said = effekter._plain(words[i]["text"])
    if said in effekter.TURNS:
        return "turn"
    if i and words[i]["at"] - words[i - 1]["end"] >= PAUSE_S:
        return "pause"
    if said in effekter.NUMBERS - {"one"}:
        return "number"
    if i and words[i - 1]["text"][-1:] in ".?!":
        return "sentence"
    return "content" if len(said) >= 5 else "word"


def _word_places(words: list[dict]) -> list[dict]:
    """En plats per ord: varför det är värt en effekt, orden den gäller och texten som kan poppa upp."""
    places = [
        {"at": w["at"], "reason": _reason(words, i), "words": [i], "text": None, "color": None}
        for i, w in enumerate(words)
    ]
    for i, w in enumerate(words):
        if w["text"].rstrip("\"'”’").endswith("?"):
            at, text = _question(words, i)
            places[at] |= {"reason": "question", "text": text, "color": YELLOW}
    for p in effekter._phrases(words):
        i, n = p["first"], len(p["text"].split())
        amount = effekter._amount(words[i:])[0]
        places[i] |= {
            "reason": "amount" if amount else "reaction",
            "words": list(range(i, i + n)),
            "text": (amount and _figure([w["text"] for w in words[i : i + n]])) or p["text"],
            "color": _colour(words, i, n) if amount else YELLOW,
        }
    return places


def _empty(at: float, reason: str) -> dict:
    return {"at": at, "reason": reason, "words": [], "text": None, "color": None}


def _places(r: dict, spoken: list[dict], loud: list[float], settings: Settings) -> list[dict]:
    """Alla platser i tidsordning, i det färdiga klippets tid. spoken: _word_places, loud: _loud."""
    spans, silent = effekter._spans(r), _muted(r)
    found = spoken + [_empty(at, "cut") for _, _, at in spans[1:]]
    for reason, times in (("scene", _picture_cuts(r, settings)), ("loud", loud)):
        found += [_empty(at + t - a, reason) for t in times for a, b, at in spans if a <= t < b]
    kept = [p for p in found if not any(a <= p["at"] < b for a, b in silent)]
    return sorted(kept, key=lambda p: p["at"])


# ---------- rutorna ----------


@functools.lru_cache(maxsize=512)
def _width(text: str, font: str) -> float:
    """Textens bredd i storleken 1. libass räknar storleken på hela raden, med luft över och under bokstäverna."""
    file = recipe.FONTS_DIR / recipe.FONT_FILES.get(font, recipe.FONT_FILES["Montserrat"])
    loaded = ImageFont.truetype(str(file), 1000)
    return loaded.getlength(text) / sum(loaded.getmetrics())


def _line_width(line: list[dict], style: dict) -> float:
    """Undertextradens bredd, andel av bildens, med ordens egna storlekar."""
    show = str.upper if style.get("uppercase") else str
    wide = sum(
        _width(show(w["text"]) + (" " if i else ""), style["font"])
        * float((w.get("style") or {}).get("scale") or 1)
        for i, w in enumerate(line)
    )
    return (wide * style["size"] + 2 * style.get("stroke_width", 0)) * 1920 / 1080


def _box(layer: dict) -> Box:
    """Rutan ett textlager täcker, med alla sina nyckelbilder."""
    style, tr = layer.get("style") or {}, layer.get("transform") or {}
    size, font = style.get("size", 0.05), style.get("font", "Montserrat")
    boxes = []
    for v in [{**tr, **k} for k in layer.get("keyframes") or [{}]]:
        big = size * v.get("scale", 1)
        x, y, wide = v.get("x", 0.5), v.get("y", 0.5), _width(layer["text"], font) * big * 8 / 9
        # bokstäverna är lägre än raden: 0,4 åt var håll rymmer versaler med kant
        boxes.append((x - wide - 0.008, y - 0.4 * big, x + wide + 0.008, y + 0.4 * big))
    left, top, right, bottom = zip(*boxes)
    return min(left), min(top), max(right), max(bottom)


def _caption_box(track: dict) -> Box:
    """Bandet där undertexten kan stå, i full bredd. Utan plats och stil (effektfinish): där den brukar stå."""
    if not track.get("enabled", True):
        return (0.0, 1.0, 1.0, 1.0)
    base = (track.get("position") or {}).get("y", 0.72)
    ys = [k.get("y", base) for k in track.get("keyframes") or []] or [base]
    size = (track.get("style") or {}).get("size", 0.055)
    high = size * (track.get("max_lines", 2) + WORD_SCALE - 1) / 2
    return (0.0, min(ys) - high, 1.0, max(ys) + high)


def _meet(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _headline_box(layout: dict) -> Box:
    """Där rubriken får stå: toppen, i split den högsta rutan på skarven (Robin kan skriva en längre rubrik senare)."""
    if layout["mode"] != "split":
        return (0.0, 0.0, 1.0, 0.27)
    half = seam_height(TALLEST) / 1920 / 2
    return (0.0, recipe.SEAM - half, 1.0, recipe.SEAM + half)


def _taken(r: dict) -> list[Box]:
    """Rutorna i receptet där inget får poppa upp. Robins korta texter är med i effektegna.times."""
    roles = {t.get("role") for t in r["tracks"]}
    # shortcut: receptet säger inte var rubriken, kampanjtexten och overlayen står. Därför hålls hela toppen fri, och
    # botten vid kampanjtext eller overlay. En overlay mitt i bilden syns inte här; läs profilen den dagen det behövs.
    found = [_headline_box(r["layout"])] if "headline" in roles else []
    if roles & {"campaign_text", "campaign_overlay"}:
        found += [(0.0, 0.0, 1.0, 0.27), (0.0, 0.72, 1.0, 1.0)]
    found += [_caption_box(t) for t in r["tracks"] if t.get("type") == "captions"]
    return found + [_box(t) for t in effektegna.headlines(r)]


# ---------- rörelserna ----------


def _own_moves(r: dict) -> list[tuple[float, float]] | None:
    """Robins egna rörelser i färdig tid, från zoom 1 till zoom 1. None när hans nyckelbilder inte börjar och slutar
    på zoom 1: då är bilden aldrig säkert i vila, och ingen rörelse läggs in."""
    keys = r["layout"].get("keyframes") or []
    if not keys:
        return []
    rest = [i for i, k in enumerate(keys) if k.get("zoom", 1) == 1]
    if rest[:1] != [0] or rest[-1] != len(keys) - 1:
        return None
    return [
        (_out(r, keys[a]["t"]), _out(r, keys[b]["t"])) for a, b in zip(rest, rest[1:]) if b - a > 1
    ]


def _shaking(up: float, zoom: float, x: float) -> list[Move]:
    """Skakningen från up, i sidled: uppåt skulle bilden gå över rubriken."""
    step = SHAKE_S / 6
    parts = (1, -1, 0.7, -0.7, 0.4, 0)
    return [(up + step * i, zoom, x * part, "linear") for i, part in enumerate(parts, 1)]


def _path(kind: str, at: float, end: float, small: float) -> list[Move]:
    """Rörelsen från at till senast end. Den börjar och slutar på zoom 1, som webben räknar med."""
    zoom, fast, hold, back = MOVES[kind]
    if kind != "hit" and small < 1:
        zoom = min(1 + (zoom - 1) * small, SMALL_ZOOM_MAX)
    room, shakes = end - at, kind in ("shake", "hit")
    if kind == "slow":
        fast = min(fast, room - back)
    least = SHAKE_S if shakes else 0.0
    back = min(back, room - fast - least)
    hold = max(least, min(hold, room - fast - back))
    up, down = at + fast, at + fast + hold
    side = (1 - 1 / zoom) / 2 * 0.95  # längre ut än så finns ingen bild
    turn = min(WHIP_X, side) if kind == "whip" else 0.0
    begin = "in-out" if kind in ("slow", "hit") else "out"
    path = [(at, 1.0, 0.0, begin), (up, zoom, turn, "in-out" if turn else "linear")]
    path += _shaking(up, zoom, min(SHAKE_X, side)) if shakes else []
    if path[-1][0] < down - 0.001:
        path.append((down, zoom, -turn, "in-out"))
    path[-1] = (*path[-1][:3], "in-out")
    return [*path, (down + back, 1.0, 0.0, "linear")]


def _keyframes(r: dict, path: list[Move]) -> Iterator[dict]:
    """Rörelsen som nyckelbilder från source.in. En klippning på vägen får samma bild på båda sidor."""
    anchor, spans = effekter._spot(r["layout"]).anchor, effekter._spans(r)
    for (begin, z0, x0, kind), (end, z1, x1, after) in zip(path, path[1:]):
        for start, stop, at in spans:
            a, b = max(begin, at), min(end, at + stop - start)
            if b - a < 1e-6:  # biten ligger utanför
                continue
            for time in (a, b):
                u = recipe.ease(kind, (time - begin) / (end - begin))
                zoom = round(z0 + (z1 - z0) * u, 5)
                yield {
                    "t": round(start + time - at, 3),
                    "ease": kind if time < end else after,
                    "zoom": zoom,
                    "x": round(0.5 + x0 + (x1 - x0) * u, 5),
                    "y": effekter._fixed_y(anchor, zoom),
                    "fx": True,
                }


# ---------- valet ----------


class _Chooser:
    """Väljer sorten på en plats i taget och minns det som redan är lagt."""

    def __init__(
        self, r: dict, settings: Settings, words: list[dict], spoken: list[dict], bigs: list[dict]
    ) -> None:
        self.r, self.settings, self.words = r, settings, words
        self.begin, self.total = effekter._begin(r), recipe.length(r)
        self.small = SMALL_IN_ZOOM if r["layout"]["mode"] == "zoom" else 1.0
        self.silent, self.places = _muted(r), spoken
        self.events: list[dict] = []
        self.captions = recipe._captions(r) or {}
        self.lines = self._lines()
        self.joints = self._joints()
        self.flashes = [t for t, c in self.joints if c.get("transition", "none") != "none"]
        self.taken, self.pops = _taken(r), 0
        self.spot = effekter._spot(r["layout"])
        self.own_texts = effektegna.times(r)
        self.own_moves = _own_moves(r)
        # nyckelbilderna som får plats bredvid Robins: de stora smällarna tar först
        self.key_room = recipe.KEYFRAMES_MAX - len(r["layout"].get("keyframes") or [])
        self.bigs: list[dict] = []
        for m in bigs:
            self.bigs.append(self._big(m, spoken[m["first"]]))
        self.keys, self.layers = 0, 0  # det som de små har använt av taken
        self.layer_room = recipe.TRACKS_MAX - len(r["tracks"]) - 3 * len(self.bigs)

    def _lines(self) -> list[list[dict]]:
        """Undertextens rader, med ordens nummer i words. Tomt när orden inte kan bli stora."""
        track = self.captions
        if not track.get("enabled", True) or "style" not in track:
            return []
        shown = [
            {**w, "start": w["at"], "i": i, "style": self._own_style(i)}
            for i, w in enumerate(self.words)
        ]
        pages = recipe_ass.pages(shown, track["words_per_page"], track["max_lines"])
        return [line for page in pages for line in page]

    def _own_style(self, i: int) -> dict | None:
        return self.captions["words"][self.words[i]["nr"]].get("style")

    def _joints(self) -> list[tuple[float, dict]]:
        """Skarvarna i färdig tid, och klippningen (ur normalize_cuts) som gör dem."""
        src = self.r["source"]
        cuts = recipe.normalize_cuts(self.r["cuts"], src["out"] - src["in"])
        by_end = {_frame(c["end"], src["fps"]): c for c in cuts}
        return [(at, by_end[a]) for a, _, at in effekter._spans(self.r)[1:] if a in by_end]

    def _big(self, m: dict, place: dict) -> dict:
        begin = max(self.begin, m["at"] - BIG[1])
        big = {**place, "kind": "hit", "at": m["at"], "t": m["t"], "said": m["text"]}
        big |= {"from": begin, "to": min(self.total, begin + sum(BIG[1:]))}
        cost = self._cost({**big, "move": "hit"})
        if cost <= self.key_room and self._free(begin, big["to"]):
            big["move"] = "hit"
            self.key_room -= cost
        pop = self._pop(big, BIG_POP_SIZE, BIG_POP_WIDTH)
        if pop is False and (styles := self._big_words(place)):
            big["styles"] = styles
        return {**big, "pop": pop or None}

    def _cost(self, event: dict) -> int:
        path = _path(event["move"], event["from"], event["to"], self.small)
        return len({k["t"] for k in _keyframes(self.r, path)})

    def _within(self, used: int, room: int, at: float) -> bool:
        """Taken i receptet räcker hela klippet: högst så stor del är använd som klippet har hunnit."""
        return used <= room * (0.15 + 0.85 * (at - self.begin) / (self.total - self.begin))

    def _free(self, a: float, b: float) -> bool:
        """Robin har ingen egen rörelse mellan a och b."""
        own = self.own_moves
        return own is not None and not any(a < d + 0.05 and c - 0.05 < b for c, d in own)

    def _moved(self, event: dict, kind: str) -> dict | None:
        """event med rörelsen kind, eller None när den inte får plats."""
        at = event["at"]
        limits = [b["from"] for b in self.bigs if b["to"] > at]
        limits += [a - 0.06 for a, b in self.own_moves or [] if b > at]
        end = min([self.total, at + sum(MOVES[kind][1:]), *limits])
        moved = {**event, "move": kind, "from": at, "to": end}
        if end - at < SHORTEST[kind] or not self._free(at, end):
            return None
        fits = self._within(self.keys + self._cost(moved), self.key_room, at)
        return moved if fits else None

    def _rows(self, size: float) -> list[float]:
        """Höjderna att prova för en text: i bilden, inom den säkra zonen."""
        top, bottom = (
            max(recipe.SAFE["y"][0], self.spot.top),
            min(recipe.SAFE["y"][1], self.spot.bottom),
        )
        return [y for i in range(80) if (y := top + size / 2 + 0.01 * i) + size / 2 <= bottom]

    def _pop_text(self, place: dict) -> str | None:
        """Texten att poppa upp. None när den är för lång, är en svordom eller när Robin har en egen text där."""
        text, at = (place["text"] or "").upper().strip(), place["at"]
        if len(text) > POP_CHARS or SWEAR.search(text):
            return None
        return None if any(a < at + POP_S and at < b for a, b in self.own_texts) else text

    def _faces(self, event: dict) -> list[Box]:
        """Rutorna som ansiktena täcker medan eventets ord syns, med zoomen från alla rörelser då."""
        begin, end = event["at"], event["at"] + POP_S
        moving = {id(e): e for e in (*self.events, *self.bigs, event) if "move" in e}.values()
        near = sorted(
            (e for e in moving if e["from"] < end and begin < e["to"]), key=lambda e: e["from"]
        )
        keys = [*(self.r["layout"].get("keyframes") or []), *_moves(self.r, near)]
        return effektansikte.boxes(self.r, self.settings, begin, POP_S, keys)

    def _pop(
        self, event: dict, size: float = POP_SIZE, wide: float = POP_WIDTH
    ) -> dict | None | Literal[False]:
        """Textlagret som poppar upp åt sidan, där inget annat står. None utan text, plats eller med en svordom.
        False när bara ansiktet är i vägen: då kan ordet bli stort i undertexten i stället."""
        text = self._pop_text(event)
        if not text:
            return None
        size = round(min(size, wide / (_width(text, "Montserrat") * 16 / 9)), 4)
        look = {"font": "Montserrat", "size": size, "color": event["color"]}
        layer = {"text": text, "style": {**look, "stroke": "#000000", "stroke_width": 0.006}}
        placed = [{**layer, "transform": s} for s in self._spots(size, _box(layer)[2] - 0.5)]
        free = [p for p in placed if not any(_meet(_box(p), t) for t in self.taken)]
        if not free:
            return None
        faces = self._faces(event)
        found = next((p for p in free if not any(_meet(_box(p), f) for f in faces)), None)
        self.pops += 1 if found else 0
        return found or False

    def _spots(self, size: float, half: float) -> list[dict]:
        """Platserna att prova, den bästa först. Varannan text till vänster. half: textens halva bredd."""
        left, right = recipe.SAFE["x"]
        sides = [(right - half - 0.001, 4), (left + half + 0.001, -4)]
        sides = sides[self.pops % 2 :] + sides[: self.pops % 2]
        rows = sorted(self._rows(size), key=lambda y: abs(y - self.spot.pop))
        return [
            {"x": round(x, 4), "y": round(y, 4), "scale": 1, "rotate": turn}
            for y in rows
            for x, turn in sides
        ]

    def _word_colour(self, place: dict) -> str:
        """Beloppets färg betyder något och används alltid. Annars platsens färg eller en ur ACCENTS, aldrig den som
        undertexten redan har på ordet som sägs."""
        used = self.captions["style"].get("active")
        if place["reason"] == "amount" or place["color"] not in (None, used):
            return place["color"]
        free = [c for c in ACCENTS if c != used]
        return free[zlib.crc32(self.words[place["words"][0]]["text"].encode()) % len(free)]

    def _word_scale(self, line: list[dict], chosen: list[int]) -> float:
        """Så stora de valda orden kan bli på raden."""

        def wide(scale: float) -> float:
            sized = [{**w, "style": {"scale": scale}} if w["i"] in chosen else w for w in line]
            return _line_width(sized, self.captions["style"])

        fits = 1 + (LINE_MAX - wide(1)) / (wide(2) - wide(1))
        return math.floor(min(WORD_SCALE, fits) * 100) / 100

    def _worth_it(self, place: dict) -> bool:
        """Orden är långa nog att göra stora, och har ingen egen stil."""
        chosen = place["words"]
        letters = max((len(effekter._plain(self.words[i]["text"])) for i in chosen), default=0)
        least = 5 if place["reason"] in ("word", "sentence", "pause") else 3
        return letters >= least and not any(self._own_style(i) for i in chosen)

    def _big_words(self, place: dict) -> dict[int, dict] | None:
        """Stilen per ord (nummer i spåret). None när orden är små, har en egen stil eller inte får
        plats större bredvid de andra på raden."""
        chosen = place["words"]
        if not self.lines or not self._worth_it(place):
            return None
        colour, styled = self._word_colour(place), {}
        for line in self.lines:
            own = [w for w in line if w["i"] in chosen]
            scale = self._word_scale(line, chosen) if own else WORD_SCALE
            if scale < WORD_SCALE_MIN and len(own) < len(line):
                return None
            scale = max(1.0, scale)  # ordet ensamt på raden: färgen syns ändå
            styled |= {w["nr"]: {"color": colour, "scale": scale, "fx": True} for w in own}
        return styled

    def _flash(self, at: float, apart: float = FLASH_APART_S) -> dict | None:
        """Klippningen vid at som kan få en blixt."""
        if any(abs(at - f) < apart for f in self.flashes):
            return None
        chosen = (c for joint, c in self.joints if joint == at)
        # har klippningen redan en övergång är den Robins, också none
        return next((c for c in chosen if "transition" not in c), None)

    def _try(self, kind: str, place: dict) -> dict | None:
        """Effekten på platsen, eller None när den inte går där."""
        event = {**place, "kind": kind}
        if kind in MOVES:
            return self._moved(event, kind)
        if kind == "flash":
            cut = self._flash(place["at"])
            return {**event, "cut": cut} if cut else None
        if kind == "word":
            styles = self._big_words(place)
            return {**event, "styles": styles} if styles else None
        room = self._within(self.layers + 2, self.layer_room, place["at"])
        return self._try_pop(event) if room else None

    def _try_pop(self, event: dict) -> dict | None:
        """Ordet poppar upp, en fråga med en zoom när ansiktet tillåter det. Täcker ordet ansiktet på alla platser
        blir det stort i undertexten i stället."""
        moved = self._moved(event, "punch") if event["reason"] == "question" else None
        tries = [moved, event] if moved else [event]
        for e in tries:
            pop = self._pop(e)
            if pop is not False:
                return {**e, "pop": pop} if pop else None
        if self.events and self.events[-1]["kind"] == "word":
            return None
        words = event["words"]
        if event["reason"] == "question":  # how much? är två ord, men platsen har bara det första
            words = range(words[0], words[0] + len(event["text"].split()))
        styles = self._big_words({**event, "words": list(words)})
        return {**tries[0], "kind": "word", "styles": styles} if styles else None

    def _kinds(self, place: dict) -> list[str]:
        """Sorterna att prova, den bästa först. Den förra sortens effekt kommer aldrig igen, den före den sist."""
        said = [self.words[i]["text"] for i in place["words"]]
        turn = zlib.crc32(f"{place['reason']}{said}{round(place['at'])}".encode()) % len(ANY)
        kinds = dict.fromkeys((*PREFER.get(place["reason"], ()), *ANY[turn:], *ANY[:turn]))
        last = [e["kind"] for e in self.events[-2:]]
        return sorted((k for k in kinds if k not in last[-1:]), key=lambda k: k in last)

    def _said(self, place: dict) -> dict:
        """Platsen där ordet självt poppar upp: när bilden inte kan röra sig och undertexten inte kan ändras."""
        word = effekter._plain(self.words[place["words"][0]]["text"]) if place["words"] else ""
        return {**place, "text": word if len(word) >= 3 else None, "color": YELLOW}

    def _near(self, low: float, high: float, target: float) -> list[dict]:
        """Platserna mellan low och high (färdig tid), den bästa först."""
        near = [p for p in self.places if low - 1e-6 <= p["at"] <= high + 1e-6]
        return sorted(near, key=lambda p: DISTANCE * abs(p["at"] - target) - WEIGHTS[p["reason"]])

    def _next_word_by(self, low: float) -> float:
        """När nästa ord som sticker ut senast ska komma. Aldrig när en stor smäll med ett ord hinner före."""
        shown = [e["at"] for e in self.events if e.get("pop") or e.get("styles")]
        shown += [a for a, _ in self.own_texts if a <= low]
        latest = max(shown, default=self.begin) + WORD_APART_S
        soon = any((b["pop"] or "styles" in b) and low < b["at"] <= latest for b in self.bigs)
        return math.inf if soon else latest

    def _word_due(self, low: float, high: float, target: float) -> list[tuple[str, dict]]:
        """Orden att prova först när det snart har gått WORD_APART_S utan ett ord som sticker ut."""
        latest = self._next_word_by(low)
        if target + TARGET_S <= latest:  # nästa effekt hinner
            return []
        near = [p for p in self._near(low, max(low + 0.5, min(high, latest)), target) if p["words"]]
        last = self.events[-1]["kind"] if self.events else None
        tries = [(kind, p) for p in near for kind in ("pop", "word")]
        tries += [("pop", self._said(p)) for p in near]
        return [(kind, p) for kind, p in tries if kind != last]

    def pick(self, low: float, high: float, target: float) -> dict | None:
        """Lägg en effekt på den bästa platsen mellan low och high (färdig tid)."""
        near = self._near(low, high, target)
        tries = self._word_due(low, high, target)
        tries += [(kind, p) for p in near for kind in self._kinds(p)]
        empty = _empty(min(max(target, low), high), "empty")
        tries += [(kind, empty) for kind in self._kinds(empty) if kind != "word"]
        if not self.events or self.events[-1]["kind"] != "pop":
            tries += [("pop", self._said(p)) for p in near]
        event = next((e for kind, p in tries if (e := self._try(kind, p))), None)
        if event:
            self._keep(event)
        return event

    def fill(self, last: float | None, end: float, goal: float) -> None:
        """Effekter i takt från last (None: klippets början) till senast end, tills goal är nära nog."""
        while last is None or goal - last > LAST_S:
            low, high, target = _window(last, self.begin, self.silent)
            high = min(high, end)
            if low > high:
                return
            event = self.pick(low, high, target)
            last = event["at"] if event else high

    def flash_the_rest(self) -> None:
        """Blixt på klippningarna som inte blev valda, så att ett hopp ser menat ut."""
        for at, _ in self.joints:
            i = bisect.bisect([e["at"] for e in self.events], at)
            beside = [e["kind"] for e in self.events[max(0, i - 1) : i + 1]]
            if "flash" not in beside and (cut := self._flash(at, EXTRA_FLASH_S)):
                self.events.insert(i, {**_empty(at, "cut"), "kind": "flash", "cut": cut})
                self.flashes.append(at)

    def _keep(self, event: dict) -> None:
        self.events.append(event)
        self.keys += self._cost(event) if "move" in event else 0
        self.layers += 2 if "pop" in event else 1  # ljudet är också ett spår
        if event["kind"] == "flash":
            self.flashes.append(event["at"])


def _window(
    last: float | None, begin: float, silent: list[tuple[float, float]]
) -> tuple[float, float, float]:
    """Mellan vilka tider nästa effekt ska ligga, och helst var. Där källan är tyst fortsätter det efter."""
    low, high, target = begin, begin + FIRST_S, begin + 0.3
    if last is not None:
        low, high, target = last + CLOSEST_S, last + FARTHEST_S, last + TARGET_S
    for a, b in silent:
        if a - 0.2 < low < b:
            low, high, target = b, max(b + 0.5, high), b
        elif low <= a < high:
            high = a - 0.01
    return low, high, target


def choose(r: dict, settings: Settings) -> list[dict]:
    """Effekterna i tidsordning: at (färdig tid), kind och det place() behöver. r är utan gamla effekter."""
    words, total = effekter._spoken(r), recipe.length(r)
    spoken, sound = _word_places(words), effekter._loudness(r, settings)
    most = 3 if total >= THREE_BIG_FROM_S else 2
    chooser = _Chooser(r, settings, words, spoken, effekter._moments(r, settings, sound, most))
    chooser.places = _places(r, spoken, _loud(sound), settings)
    last = None
    for big in chooser.bigs:  # fyll på före varje stor smäll, och sist till slutet
        chooser.fill(last, big["at"] - BEFORE_BIG_S, big["at"])
        chooser.events.append(big)
        last = big["at"]
    chooser.fill(last, total - END_S, total)
    chooser.flash_the_rest()
    return chooser.events


# ---------- in i receptet ----------


def _small_sound(r: dict, event: dict) -> tuple[str, float] | None:
    """Det lilla ljudet och dess start i färdig tid, så att toppen hörs när effekten syns."""
    names = SOUNDS[event["kind"]]
    seed = zlib.crc32(f"{event['reason']}{event['text']}{round(event['at'])}".encode())
    name = f"{names[seed % len(names)]}.wav"
    peak = event["at"] + (WHIP[1] if event["kind"] == "whip" else 0.0)
    start = peak - effektljud.PEAK[name]
    return (name, start) if start >= effekter._begin(r) else None


def _sounds(r: dict, events: list[dict]) -> list[tuple[str, float]]:
    """Ljuden, med tider från source.in."""
    big = effekter._sounds(r, [e for e in events if e["kind"] == "hit"])
    small = [s for e in events if e["kind"] != "hit" if (s := _small_sound(r, e))]
    room = recipe.TRACK_LIMITS["sfx"] - len(big)
    room -= sum(1 for t in r["tracks"] if t.get("type") == "sfx")
    if room < 0:
        return []
    return sorted(big + _beside(r, small, big, room), key=lambda s: s[1])


def _beside(
    r: dict, small: list[tuple[str, float]], big: list[tuple[str, float]], room: int
) -> list[tuple[str, float]]:
    """De små ljuden (färdig tid) som får plats, med tider från source.in, högst room och jämnt fördelade. Två
    effektljud ligger aldrig på varandra: summan skulle störa talet."""
    known = [(name, _out(r, t)) for name, t in big] + effektegna.sounds(r)
    busy = [(at, at + effektljud.LENGTHS.get(name, 0.0)) for name, at in known]
    kept: list[tuple[str, float]] = []
    for i, (name, at) in enumerate(small, 1):
        end, t = at + effektljud.LENGTHS[name], effekter._source_time(r, at)
        clash = recipe.muted(r, t) or any(a < end - 0.001 and at < b - 0.001 for a, b in busy)
        if not clash and len(kept) < room * i / len(small):
            busy.append((at, end))
            kept.append((name, t))
    return kept


def _texts(r: dict, events: list[dict]) -> list[dict]:
    """Textlagren som poppar upp, ett i taget."""
    shown, total = [e for e in events if e.get("pop")], recipe.length(r)
    ends = [e["at"] for e in shown[1:]] + [total]
    return [
        {
            "type": "text",
            **e["pop"],
            "start": effekter._source_time(r, e["at"]),
            "end": effekter._source_time(r, min(e["at"] + POP_S, end)),
            "animation": {"in": "pop", "out": "fade", "duration": POP_IN_S},
        }
        for e, end in zip(shown, ends)
    ]


def _moves(r: dict, events: list[dict]) -> list[dict]:
    """Nyckelbilderna för alla rörelser. En rörelse är klar när nästa börjar."""
    moving = [e for e in events if "move" in e]
    small = SMALL_IN_ZOOM if r["layout"]["mode"] == "zoom" else 1.0
    keys: dict[float, dict] = {}
    for e, after in zip(moving, [*(m["from"] for m in moving[1:]), math.inf]):
        path = _path(e["move"], e["from"], min(e["to"], after), small)
        keys |= {k["t"]: k for k in _keyframes(r, path)}
    return list(keys.values())


def _flash_cut(r: dict, cut: dict) -> None:
    """Blixten på den klippning i receptet som cut (ur normalize_cuts) har sin övergång från."""
    same = [c for c in r["cuts"] if max(0.0, float(c["start"])) == cut["start"]]
    min(same, key=lambda c: (c["end"], c.get("why", "hand"))).update(transition="flash", fx=True)


def place(r: dict, settings: Settings, sounds: bool) -> list[dict]:
    """Lägg in effekterna genom hela klippet i r, som ändras. Ger de stora smällarna med t och text."""
    events = choose(r, settings)
    new = (effekter._sfx(r, settings, _sounds(r, events)) if sounds else []) + _texts(r, events)
    if keys := _moves(r, events):
        own = r["layout"].get("keyframes") or []
        r["layout"]["keyframes"] = recipe._sorted_keys([*own, *keys])
    r["tracks"] += effekter._named(r, new[: max(0, recipe.TRACKS_MAX - len(r["tracks"]))])
    for e in events:
        for nr, style in e.get("styles", {}).items():
            recipe._captions(r)["words"][nr]["style"] = copy.copy(style)  # type: ignore[index]
        if "cut" in e:
            _flash_cut(r, e["cut"])
    return [{"t": e["t"], "text": e["said"]} for e in events if e["kind"] == "hit"]


# ---------- kontrollen ----------


def _starts(r: dict) -> list[float]:
    """Tiderna från source.in där en av våra effekter börjar. En rörelse börjar när bilden lämnar zoom 1."""
    keys = r["layout"].get("keyframes") or []
    leaves = [a for a, b in zip(keys, keys[1:]) if a.get("zoom", 1) == 1 != b.get("zoom", 1)]
    words = (recipe._captions(r) or {}).get("words", [])
    return [
        *(t["start"] for t in r["tracks"] if t.get("group") == effekter.GROUP),
        *(w["start"] for w in words if (w.get("style") or {}).get("fx")),
        *(c["end"] for c in r["cuts"] if c.get("fx")),
        *(k["t"] for k in leaves if effekter._own_mark(k)),
    ]


def gaps(r: dict) -> dict:
    """times: när något nytt börjar i det färdiga klippet. longest och mean: hålen i sekunder, från klippets början
    (efter en cold_open) till slutet. Det som börjar inom en halv sekund är samma händelse. I mute syns en annan bild: där är inget hål."""
    times: list[float] = []
    for t in sorted(
        [
            *(_out(r, t) for t in _starts(r)),
            *(a for a, _ in effektegna.times(r)),
            *(at for _, at in effektegna.sounds(r)),
        ]
    ):
        if not times or t - times[-1] >= 0.5:
            times.append(round(t, 3))
    total, at, holes = recipe.length(r), effekter._begin(r), []
    for a, b in sorted([*((t, t) for t in times), *_muted(r), (total, total)]):
        holes.append(max(0.0, a - at))
        at = max(at, b)
    mean = round(sum(holes) / len(holes), 3)
    return {"times": times, "longest": round(max(holes), 3), "mean": mean}
