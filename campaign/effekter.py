"""Effekterna i receptet som vanliga spår och nyckelbilder. Nivån full lägger dem genom hela klippet (effekttakt),
nivån moments ger riser, smäll och zoom vid klippets starkaste ögonblick.

Ögonblicket väljs med poäng på det som sägs (WEIGHTS), utan anrop till Claude: samma ord och cuts ger samma svar.
Avstånden räknas i det färdiga klippets tid. Spåren har group "effects", nyckelbilderna fx eller MARK_X, ord och
klippningar fx.
"""

from __future__ import annotations

import copy
import math
import re
import zlib
from collections.abc import Iterator
from statistics import median
from typing import NamedTuple

from clipsmith.rendering.clipper import SPLIT_SEAM, SQUARE_TOP, ZOOM_TOP

from . import beats, effektljud, music_library, recipe, recipe_render
from .config import Settings
from .montage import SURE
from .recipe_ass import out_time

GROUP = "effects"
LEVELS = ("full", "moments")
WEIGHTS = {
    "amount": 3.0,  # thousand, million, 50k
    "money": 2.0,  # dollars, $, %
    "both": 0.5,  # fifty thousand dollars
    "strong": 2.5,  # oh my god, no way
    "reaction": 2.0,  # what?, insane
    "turn": 1.0,  # but, then, lost strax före
    "pause": 0.5,  # tyst strax före
    "loud": 0.3,  # högst så mycket, för tre gånger klippets median eller mer
    "late": 1.5,  # växer jämnt mot klippets slut
}
FIRST, SECOND = 2.5, 3.5  # det andra ögonblicket ska vara tydligare än det första
START_S, END_S, APART_S, TWO_FROM_S = 1.5, 0.8, 8.0, 20.0
PAUSE_S, TURN_S, BEAT_S = 0.4, 2.0, 0.15
ZOOM = 1.14
ZOOM_IN_S, ZOOM_HOLD_S, ZOOM_OUT_S = 0.25, 0.9, 0.7
# Mitten i sidled, en tusendels pixel fel: märket på våra nyckelbilder, som inte får ha egna fält. Det följer med
# när webben flyttar tiderna. Webbens egna nyckelbilder kan ärva talet, men de har kurvan linear.
MARK_X = 0.500001

NUMBERS = set(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred".split()
)
SCALES = {"thousand", "million", "billion", "trillion", "k", "grand"}
MONEY = {"dollar", "dollars", "bucks", "euro", "euros", "pounds", "percent"}
LINKS = {"and", "point", "something"}  # inne i en fras: forty something thousand
DIGITS = re.compile(r"^\$?\d[\d,.]*(k|m|%)?$")
BIG_DIGITS = re.compile(r"\d,\d{3}|\d[km]$")
SURE_WORDS = re.compile(r"^(one )?(hundred|100) ?(percent|%)$")  # "jag är helt säker", inget belopp
TURNS = set("but then now unfortunately actually suddenly however until lost".split())
STRONG = re.compile(
    r"^(oh[.!]* my[.!]* (god|gosh|goodness)|omg|holy \S+|no way|wtf|what the \S+|let'?s go+o)\b"
)
# Tas bort före jämförelsen. Punkt, ! och ? är kvar: "what?" är en reaktion, och "oh no. Way too much" är ingen.
MARKS = re.compile(r"""[,;:"“”…—–]""")
REACTION = re.compile(
    r"^(what[?!]|(insane|crazy|unbelievable|ridiculous|impossible|wow|whoa|woah)\b|wait a (second|minute)\b)"
)


# ---------- ögonblicket ----------


def _spoken(r: dict) -> list[dict]:
    """Orden som hörs i det färdiga klippet: text, t (från source.in), at och end (i det
    färdiga klippet), nr (i spåret)."""
    pieces, cold = recipe.kept_pieces(r), bool(r.get("cold_open"))
    main = pieces[1:] if cold else pieces
    track = recipe._captions(r)
    found = []
    for nr, w in enumerate(track["words"] if track else []):
        kept, span = sum(recipe._overlap(w, p) for p in main), w["end"] - w["start"]
        if kept < max(span / 2, 0.001) or recipe.muted(r, w["start"]):
            continue
        at, end = (out_time(w[key], pieces, cold) for key in ("start", "end"))
        found.append({"text": w["text"], "t": w["start"], "at": at, "end": end, "nr": nr})
    return found


def _plain(text: str) -> str:
    return text.lower().replace("’", "'").strip(" .,!?…\"'-")


def _amount(words: list[dict]) -> tuple[int, float]:
    """Talfrasen som börjar med det första ordet: antal ord och poäng. (0, 0) när det inte är ett belopp."""
    parts: list[str] = []
    n = 0
    for i, w in enumerate(words):
        if i and w["at"] - words[i - 1]["end"] > 1.0:
            break
        new = _plain(w["text"]).split("-")
        if all(p in NUMBERS | SCALES | MONEY or DIGITS.match(p) for p in new):
            n = i + 1
        elif not i or not set(new) <= LINKS:
            break
        parts += new
    # ett ensamt "k" eller "dollars" är inget belopp
    if not n or parts[0] in MONEY | {"k", "grand"} or SURE_WORDS.match(" ".join(parts)):
        return 0, 0.0
    big = any(p in SCALES or BIG_DIGITS.search(p) for p in parts)
    money = any(p in MONEY or p[0] == "$" or p[-1] == "%" for p in parts if p)
    score = WEIGHTS["amount"] if big else WEIGHTS["money"] if money else 0.0
    return n, score + (WEIGHTS["both"] if big and money else 0.0)


def _phrases(words: list[dict]) -> list[dict]:
    """Fraserna som kan vara ett ögonblick, med grundpoäng. En talfras räknas en gång."""
    found, i = [], 0
    while i < len(words):
        n, score = _amount(words[i:])
        if not score:
            said = " ".join(
                MARKS.sub("", w["text"].lower().replace("’", "'")) for w in words[i : i + 3]
            )
            hit = STRONG.match(said) or REACTION.match(said)
            score = WEIGHTS["strong" if STRONG.match(said) else "reaction"] if hit else 0.0
            n = len(hit.group().split()) if hit else max(n, 1)
        if score:
            text = " ".join(w["text"] for w in words[i : i + n]).strip(" .,")
            found.append({**words[i], "text": text, "score": score, "first": i})
        i += n
    return found


def _loudness(r: dict, settings: Settings) -> tuple[list[float], float]:
    """Ljudets toppar, tio per sekund, och deras median. Tomt när källan inte går att läsa."""
    path, src = recipe.source_path(r, settings), r["source"]
    if path is None:
        return [], 0.0
    try:
        found = recipe_render.peaks(
            path, src["in"], src["out"], max(1, round((src["out"] - src["in"]) * 10))
        )
    except (RuntimeError, ValueError):
        return [], 0.0
    return found, median(found)


def _score(
    phrase: dict, words: list[dict], total: float, sound: tuple[list[float], float]
) -> float:
    before = words[max(0, phrase["first"] - 4) : phrase["first"]]
    score = phrase["score"] + WEIGHTS["late"] * phrase["at"] / total
    if any(_plain(w["text"]) in TURNS and phrase["at"] - w["at"] <= TURN_S for w in before):
        score += WEIGHTS["turn"]
    if before and phrase["at"] - before[-1]["end"] >= PAUSE_S:
        score += WEIGHTS["pause"]
    peaks, middle = sound
    near = peaks[int(phrase["t"] * 10) : int(phrase["t"] * 10) + 5]
    if near and middle > 0:
        score += WEIGHTS["loud"] * min(1.0, max(0.0, (max(near) / middle - 1) / 2))
    return score


def _beats(r: dict, settings: Settings) -> list[float]:
    """Musikens taktslag i det färdiga klippets tid. Tomt utan musik eller när takten är osäker."""
    found: list[float] = []
    for track in recipe_render._sound(r):
        file = music_library.path(settings.root, track["src"]) if track["type"] == "music" else None
        if file is None:
            continue
        try:
            grid = beats.find(file)
        except RuntimeError:
            continue
        if grid["confidence"] >= SURE:
            times = (b - float(track.get("offset") or 0.0) + track["start"] for b in grid["beats"])
            found += [t for t in times if track["start"] <= t < track["end"]]
    return found


def _source_time(r: dict, at: float) -> float:
    """Det färdiga klippets tid till tid från source.in, efter en cold_open. Motsatsen till out_time."""
    pieces = recipe.kept_pieces(r)
    if r.get("cold_open"):
        at -= pieces[0][1] - pieces[0][0]
        pieces = pieces[1:]
    for start, end in pieces:
        if at < end - start:
            return round(start + max(0.0, at), 3)
        at -= end - start
    return round(pieces[-1][1], 3)


def _begin(r: dict) -> float:
    """Var klippet börjar i färdig tid: efter en cold_open."""
    if not r.get("cold_open"):
        return 0.0
    start, end = recipe.kept_pieces(r)[0]
    return end - start


def _strongest(
    r: dict, sound: tuple[list[float], float], low: float, high: float
) -> list[tuple[float, dict]]:
    """Fraserna mellan low och high (färdig tid) med minst FIRST poäng, den starkaste först."""
    total, words = recipe.length(r), _spoken(r)
    phrases = [p for p in _phrases(words) if low <= p["at"] <= high]
    scored = [(_score(p, words, total, sound), p) for p in phrases]
    return sorted((s for s in scored if s[0] >= FIRST), key=lambda s: (-s[0], s[1]["at"]))


def _on_beat(r: dict, phrase: dict, grid: list[float]) -> dict:
    """Frasens ögonblick, flyttat till närmaste taktslag i grid inom BEAT_S."""
    t, at = phrase["t"], phrase["at"]
    beat = min(grid, key=lambda b: abs(b - at), default=math.inf)
    if abs(beat - at) <= BEAT_S and not recipe.muted(r, moved := _source_time(r, beat)):
        t, at = moved, beat
    return {"t": t, "text": phrase["text"], "at": at, "first": phrase["first"]}


def _moments(
    r: dict, settings: Settings, sound: tuple[list[float], float], most: int = 2
) -> list[dict]:
    """Ögonblicken med t, text, at (färdig tid) och first (första ordets plats i _spoken), i tidsordning.
    sound: _loudness."""
    total = recipe.length(r)
    low, high = _begin(r) + START_S, total - END_S
    scored = _strongest(r, sound, low, high)
    if not scored:
        return []
    grid = [b for b in _beats(r, settings) if low <= b <= high]
    found = [_on_beat(r, scored[0][1], grid)]
    for score, phrase in scored[1:] if total >= TWO_FROM_S else []:
        m = _on_beat(r, phrase, grid)
        apart = all(abs(m["at"] - f["at"]) >= APART_S for f in found)
        if len(found) < most and score >= SECOND and apart:
            found.append(m)
    return sorted(found, key=lambda m: m["at"])


def plan(recipe: dict, settings: Settings) -> list[dict]:
    """Klippets starkaste ögonblick: t (från source.in) och text (orden som sägs). Högst två, i tidsordning."""
    found = _moments(recipe, settings, _loudness(recipe, settings))
    return [{"t": m["t"], "text": m["text"]} for m in found]


# ---------- in i receptet ----------


def _riser(r: dict, at: float) -> tuple[str, float] | None:
    """Den längsta risern som ryms före smällen vid at, och dess start från source.in. Smällarna ligger minst 8 s
    isär, så den förra smällen är alltid slut."""
    for name, seconds in sorted(effektljud.RISERS.items(), key=lambda x: -x[1]):
        start = at - seconds
        if start >= _begin(r) and not recipe.muted(r, t := _source_time(r, start)):
            return name, t
    return None


def _sounds(r: dict, found: list[dict]) -> list[tuple[str, float]]:
    """Risern och smällen per ögonblick: filen och starten från source.in."""
    # Orden väljer smällen, inte clip_id: automatiken körs innan klippet har fått sitt id. crc32 är lika varje gång.
    hits, first = list(effektljud.HITS), zlib.crc32(found[0]["text"].encode()) if found else 0
    sounds: list[tuple[str, float]] = []
    for i, m in enumerate(found):
        if riser := _riser(r, m["at"]):
            sounds.append(riser)
        sounds.append((hits[(first + i) % len(hits)], m["t"]))
    return sounds


def _sfx(r: dict, settings: Settings, sounds: list[tuple[str, float]]) -> list[dict]:
    """Ljuden som spår. Inget där Robin har ett eget effektljud: annars blir hans ändrade ljud två."""
    from . import effektegna, effektniva  # här: de importerar den här modulen

    sounds = effektegna.without_copies(r, sounds)
    return [
        {
            "type": "sfx",
            "src": f"{effektljud.FOLDER}/{name}",
            "start": t,
            "volume": volume,
        }
        for (name, t), volume in zip(sounds, effektniva.volumes(r, settings, sounds))
    ]


def _named(r: dict, tracks: list[dict]) -> list[dict]:
    """Spåren med lediga id och effekternas group."""
    taken = {t["id"] for t in r["tracks"]}
    ids = (name for n in range(1, 1000) if (name := f"fx{n}") not in taken)
    return [{"id": next(ids), **t, "group": GROUP} for t in tracks]


def _spans(r: dict) -> list[tuple[float, float, float]]:
    """Bitarna efter en cold_open: start och slut från source.in, och var biten börjar i färdig tid."""
    pieces, at = recipe.kept_pieces(r), _begin(r)
    found = []
    for start, end in pieces[1:] if r.get("cold_open") else pieces:
        found.append((start, end, at))
        at += end - start
    return found


def _ramp(
    r: dict, first: tuple[float, float], last: tuple[float, float]
) -> Iterator[tuple[float, float]]:
    """Tid från source.in och zoom, från first till last (färdig tid och zoom). En klippning på vägen får
    samma zoom på båda sidor, så att bilden inte hoppar över skarven."""
    (begin, low), (end, high) = first, last
    for start, stop, at in _spans(r):
        a, b = max(begin, at), min(end, at + stop - start)
        if b - a < 1e-6:  # biten ligger utanför
            continue
        for time in (a, b):
            yield (
                round(start + time - at, 3),
                round(low + (high - low) * (time - begin) / (end - begin), 6),
            )


class Spot(NamedTuple):
    """Var effekterna hör hemma i ett läge, i andelar av bildens höjd."""

    anchor: float = 0.5  # står still när bilden zoomar
    top: float = 0.0  # ord som poppar upp ligger mellan top och bottom
    bottom: float = 1.0
    pop: float = 0.63  # och helst här: under hakan, strax över undertexten


def _spot(layout: dict) -> Spot:
    """Lägets rad i tabellen. Ett nytt läge är en rad. De andra lägena fyller hela 9:16."""
    seam, square, zoom = layout["split"], SQUARE_TOP / 1920, ZOOM_TOP / 1920
    return {
        # skarven, split från överkanten (clipper._stacked_filter_complex). Orden under kameran, där ansiktet är.
        "stacked": Spot(seam, seam, 1.0, seam + 0.08),
        # bildens överkant, så att den inte växer upp i rubriken på det svarta
        "square": Spot(square, square, square + 1080 / 1920),
        "zoom": Spot(zoom, zoom, zoom + 1000 / 1920),
        # zoomen räknas i klippets bild, som är den övre halvan. Orden över undertexten (delad.CAPTION_Y).
        "split": Spot(0.5, 0.0, SPLIT_SEAM / 1920, 0.3),
    }.get(layout["mode"], Spot())


def _fixed_y(anchor: float, zoom: float) -> float:
    """Nyckelbildens y som låter punkten anchor stå still när bilden zoomar."""
    return round(anchor + (0.5 - anchor) / zoom, 6)


def _keyframes(r: dict, found: list[dict]) -> list[dict]:
    """Zoomen: in till smällen, håll, mjukt tillbaka. y väljs så att bildens fasta punkt står still.
    Ligger en klippning strax före smällen börjar zoomen efter den, och är framme högst ZOOM_IN_S efter smällen."""
    anchor, total = _spot(r["layout"]).anchor, recipe.length(r)
    points: dict[float, float] = {}
    for m in found:
        at = m["at"]
        piece = max(p for _, _, p in _spans(r) if p <= at + 0.001)
        begin = max(at - ZOOM_IN_S, piece)
        end = min(at + ZOOM_HOLD_S + ZOOM_OUT_S, total)
        hold = min(at + ZOOM_HOLD_S, end - 0.5)
        points |= _ramp(r, (begin, 1.0), (begin + ZOOM_IN_S, ZOOM))
        points |= _ramp(r, (hold, ZOOM), (end, 1.0))
    return [
        {
            "t": t,
            "ease": "in-out",
            "zoom": zoom,
            "x": MARK_X,
            "y": _fixed_y(anchor, zoom),
        }
        for t, zoom in sorted(points.items())
    ]


def add(
    recipe: dict, settings: Settings, sounds: bool = True, level: str = "full"
) -> tuple[dict, list[dict]]:
    """Receptet med effekter, och ögonblicken som får en stor smäll. Gamla effekter byts ut. sounds False: inga ljud.
    level full: genom hela klippet, runt Robins egna rörelser. moments: bara ögonblicken. Då läggs ingen zoom när
    layouten har egna nyckelbilder, och inget alls när spåren inte ryms i receptet."""
    if level not in LEVELS:
        raise ValueError(f"The level must be one of {', '.join(LEVELS)}.")
    new, clean = remove(recipe), remove(recipe)
    if level == "full":
        from . import effekttakt  # här: effekttakt importerar den här modulen

        found = effekttakt.place(new, settings, sounds)
    else:
        found = _place_moments(new, settings, sounds)
    if new != clean:
        new["effects_level"] = level
    if any(t.get("group") == GROUP and t["type"] == "sfx" for t in new["tracks"]):
        effektljud.ensure(settings.root)
    return new, found


def _place_moments(r: dict, settings: Settings, sounds: bool) -> list[dict]:
    """Lägg in riser, smäll och zoom i r, som ändras. Ger ögonblicken med t och text."""
    found = _moments(r, settings, _loudness(r, settings))
    tracks = _named(r, _sfx(r, settings, _sounds(r, found))) if sounds else []
    if not found or not _fits([*r["tracks"], *tracks]):
        return []
    r["tracks"] += tracks
    if not r["layout"].get("keyframes"):
        r["layout"]["keyframes"] = _keyframes(r, found)
    return [{"t": m["t"], "text": m["text"]} for m in found]


def _fits(tracks: list[dict]) -> bool:
    sfx = sum(1 for t in tracks if t.get("type") == "sfx")
    return len(tracks) <= recipe.TRACKS_MAX and sfx <= recipe.TRACK_LIMITS["sfx"]


def _own_mark(key: dict) -> bool:
    """Nyckelbilden är vår: fx, eller etapp 1:s märke."""
    return bool(key.get("fx")) or (key.get("x"), key.get("ease")) == (MARK_X, "in-out")


def _unmark(r: dict) -> None:
    """Ta bort våra stilar på ord och våra övergångar på klippningar."""
    for word in (w for t in r["tracks"] for w in t.get("words") or []):
        if (word.get("style") or {}).get("fx"):
            del word["style"]
    for cut in (c for c in r["cuts"] if c.get("fx")):
        del cut["fx"]
        cut.pop("transition", None)


def remove(recipe: dict) -> dict:
    """Receptet utan allt som har effekternas märke."""
    new = copy.deepcopy(recipe)
    new.pop("effects_level", None)
    new["tracks"] = [t for t in new["tracks"] if t.get("group") != GROUP]
    keys = new["layout"].get("keyframes") or []
    own = [k for k in keys if not _own_mark(k)]
    if own:
        new["layout"]["keyframes"] = own
    elif keys:
        del new["layout"]["keyframes"]
    _unmark(new)
    return new
