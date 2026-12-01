"""Formatprov: mät ett färdigt klipp och säg hur nära det ligger en formatmall.

measure kör reverse-videos measure.py (campaign/vendor/reverse_video) på en lokal video och behåller några
siffror (pick). distance jämför siffrorna med en formatmall (campaign.formatmall.Mall) och ger ett avstånd per del
och ett betyg 0–100. check gör båda. Provloopen kör check på våra egna klipp, rättar renderingen och kör
igen tills betyget är högt. Ingen video laddas ner och inget AI-anrop görs.
"""

from __future__ import annotations

import statistics
import subprocess
import tempfile
from dataclasses import replace
from itertools import groupby
from pathlib import Path

import numpy as np

from . import finish, taste
from .config import load_settings
from .formatmall import TITLE_HOLD_S, Mall, title_as_hook
from .media import need, run
from .profile import Profile

OWN_KINDS = ("title", "text")  # text utanför undertextens band: bara den kan vara en hook
HOOK_SLACK_S = 0.5  # measure.py läser texten 4 gånger i sekunden, så hookens tid är ungefärlig
# En hook syns minst så länge och har bokstäver. Kortare text är en enda läsning av OCR, ofta i streamens bild
# (provet 2026-11-30 läste "888" under 0,25 s), och text utan bokstäver är siffror ur bilden: klocka, poäng.
HOOK_MIN_S = 0.5
# Ordtext i ett eget band: när measure.py tar en rubrik som står still som undertext, läser den ordtexten som
# rubriker. Minst WORD_BAND_MIN korta texter (kortare än formatmall.TITLE_HOLD_S, med bokstäver) vars mitt ligger
# högst WORD_BAND_SLACK av höjden från varandra är då undertexten, som measure.py:s band (±0,05). Versalhöjden
# räknas som i measure.py: textens höjd gånger CAP_HEIGHT, vid 1080 px bredd.
WORD_BAND_MIN, WORD_BAND_SLACK, CAP_HEIGHT = 5, 0.05, 0.72
WORD_BAND_OVERLAP_S = 0.1  # två bitar undertext får överlappa så här mycket (measure.py läser bildrutor i steg)
# Hookens rader: minst så stor del av den största radens höjd, och högst så många radhöjder från nästa rad
HOOK_ROW_HEIGHT, HOOK_ROW_GAP = 0.7, 2.0
# En hook är stor text: minst så stor del av bildens höjd. I provet mättes en rubrik på 64 px till
# 0,032–0,035 per rad, och streamens chatt och HUD på 34 px till 0,021–0,026.
HOOK_MIN_HEIGHT = 0.03
# Kampanjens fasta text döljs före mätningen. Den vita texten får TEXT_PAD px luft uppåt, och radhöjden är
# finish.TEXT_LINE gånger storleken, som finish.py räknar när hooken ställs under den. I en overlay är ett textband
# rader med täckande bildpunkter: minst BAND_MIN av bildens höjd (measure.py räknar mindre text som
# småtext) och högst BAND_MAX (ett högre fält är en ram eller en bild, och att dölja det döljer klippet).
TEXT_PAD = 8
BAND_MIN, BAND_MAX = 0.018, 1 / 3
OPAQUE = bytes(255 if alpha >= 128 else 0 for alpha in range(256))
# Rutan bakom hooken (hook.box): en bildruta läses i FRAME_W px bredd medan hooken syns. En bildpunkt är ljus
# från BOX_LIGHT (0–255). Hooken står i en ljus ruta när minst SIDE_SHARE av banden till vänster och höger om
# textens ruta är ljusa (banden är BOX_PAD av radhöjden breda), eller minst INSIDE_SHARE av textens ruta.
# Sidorna: formatrender ger rutan 28 px luft åt sidorna men bara 18 px uppåt och nedåt, så OCR:s ruta kan gå
# nästan ut till den vita rutans över- och underkant. En ram runt hela texten var 54 % ljus i provet 2026-11-30,
# sidorna 100 %. Inuti: en tät ruta per rad (textrutan i appen) är lika bred som raden, men OCR:s ruta är lika
# bred som den bredaste raden, så bredvid en smalare rad syns bilden. Med riktig OCR var sidorna 8–16 % ljusa
# och textens ruta 53–73 % med vit ruta, och 31 % för vit text med svart kant utan ruta.
FRAME_W, BOX_PAD, BOX_LIGHT, SIDE_SHARE, INSIDE_SHARE = 360, 0.2, 200, 0.6, 0.45
SIZE_SLACK, SIZE_WRONG = 0.1, 0.5  # undertextens storlek: 10 procent ifrån är rätt, 50 procent helt fel
POSITIONS = ("top", "middle", "bottom")

# Så mycket varje del väger i betyget. Summan är 100, så en del som är helt fel kostar sin vikt.
# Undertexten väger mest: den syns hela klippet och är det som tydligast skiljer formaten åt.
# Längd och hook väger lika: båda avgör om tittaren stannar. Platsen väger minst: den är lätt att
# rätta och measure.py ger den bara som top, middle eller bottom. En del som mallen inte säger något
# om blir None, och dess vikt delas på de andra delarna.
WEIGHTS = {"length": 25, "hook": 25, "captions": 30, "position": 20}
# Inom en del: en hook som finns kostar en fjärdedel för fel tid, en fjärdedel för för många ord och hälften
# när den står i en ljus ruta och mallen inte vill det, eller tvärtom. Rutan väger mest: den syns tydligast
# i bild och är det som skiljer rubrik-over-bilden från text-pa-bilden. En hook som saknas kostar allt.
# I undertexten är ord per bit tre femtedelar, versaler en och storleken en. Det som mallen eller
# mätningen inte säger något om räknas inte, och dess andel delas på resten. Storleken räknas bara när versalerna följer mallen: measure.py mäter versalhöjden på ett
# sätt för versaler och ett annat för gemener (typsnitt 64 px gav 45 px och 62 px i provet).
HOOK_SECONDS_SHARE = HOOK_WORDS_SHARE = 0.25
HOOK_BOX_SHARE = 0.5
CAPTION_SHARES = {"words": 0.6, "caps": 0.2, "size": 0.2}


def _centre(event: dict) -> float:
    return (event["box"]["y0"] + event["box"]["y1"]) / 2


def _rows(events: list[dict]) -> list[list[dict]]:
    """Texterna rad för rad uppifrån. OCR läser ibland samma rad på två sätt (WAIT FOR IT, WAITFOR IT):
    texter vars mitt skiljer mindre än halva texthöjden är samma rad."""
    rows: list[list[dict]] = []
    for event in sorted(events, key=_centre):
        height = event["box"]["y1"] - event["box"]["y0"]
        if rows and _centre(event) - _centre(rows[-1][0]) < height / 2:
            rows[-1].append(event)
        else:
            rows.append([event])
    return rows


def _has_letters(event: dict) -> bool:
    return any(char.isalpha() for char in event["text"])


def _could_be_hook(event: dict) -> bool:
    """Text som inte är undertext, börjar före 3 s, syns minst HOOK_MIN_S och har bokstäver."""
    starts_early = event.get("kind") in OWN_KINDS and event["start"] < taste.HOOK_S
    return starts_early and event["end"] - event["start"] >= HOOK_MIN_S and _has_letters(event)


def _hook_events(events: list[dict]) -> list[dict]:
    """Texterna som kan vara en hook (_could_be_hook)."""
    return [event for event in events if _could_be_hook(event)]


def _row_words(row: list[dict]) -> int:
    """Radens ord. En rad som är läst flera gånger räknas en gång, med läsningen som har flest ord
    (OCR tappar mellanslag)."""
    return max(len(e["text"].split()) for e in row)


def _height(row: list[dict]) -> float:
    return row[0]["box"]["y1"] - row[0]["box"]["y0"]


def _belongs(row: list[dict], block: list[list[dict]], largest: float) -> bool:
    """Raden är ungefär lika stor som den största och står intill en rad som redan är med."""
    near = min(abs(_centre(row[0]) - _centre(other[0])) for other in block)
    return _height(row) >= HOOK_ROW_HEIGHT * largest and near <= HOOK_ROW_GAP * largest


def _grow(block: list[list[dict]], rows: list[list[dict]], largest: float) -> None:
    """Lägg raderna till blocket, en i taget bort från det, tills en rad inte hör dit."""
    for row in rows:
        if not _belongs(row, block, largest):
            return
        block.append(row)


def _largest_block(rows: list[list[dict]]) -> list[list[dict]]:
    """Raden med störst text och raderna intill den som är ungefär lika stora. Streamens egen text
    (chatt, HUD, skyltar) är mindre eller står på ett annat ställe, och hör inte till hooken.
    Tom lista när ingen text är stor nog för att vara en hook (HOOK_MIN_HEIGHT)."""
    top = max(range(len(rows)), key=lambda i: _height(rows[i]), default=None)
    if top is None or _height(rows[top]) < HOOK_MIN_HEIGHT:
        return []
    largest, block = _height(rows[top]), [rows[top]]
    _grow(block, rows[top + 1:], largest)  # raderna under, uppifrån
    _grow(block, rows[:top][::-1], largest)  # raderna över, nerifrån
    return block


def _own_hook_rows(events: list[dict]) -> list[list[dict]]:
    """Hooken som egen text: den största texten som inte är undertext och börjar före 3 s, med sina
    rader. En hook som ligger i undertextens band går inte att skilja från undertexten och syns inte här."""
    return _largest_block(_rows(_hook_events(events)))


def _own_hook(events: list[dict]) -> dict:
    """Hookens tid, plats och ord, räknade på raderna i _own_hook_rows."""
    rows = _own_hook_rows(events)
    if not rows:
        return {"hook_seconds": None, "hook_position": None, "hook_words": None}
    shown = [event for row in rows for event in row]
    return {
        "hook_seconds": round(max(e["end"] for e in shown) - min(e["start"] for e in shown), 2),
        "hook_position": taste._position(statistics.mean(_centre(row[0]) for row in rows) * 100),
        "hook_words": sum(_row_words(row) for row in rows),
    }


def _caps(all_caps_pct: float | None) -> bool | None:
    return None if all_caps_pct is None else all_caps_pct >= 50


def _short_texts(events: list[dict]) -> list[dict]:
    """Egen text med bokstäver som syns kortare än en rubrik som står still."""
    own = [event for event in events if event.get("kind") in OWN_KINDS and _has_letters(event)]
    return [event for event in own if event["end"] - event["start"] < TITLE_HOLD_S]


def _text_band(texts: list[dict]) -> list[dict]:
    """Bandet av texter vars mitt ligger högst WORD_BAND_SLACK från en av dem, med flest texter som avlöser
    varandra (_in_turn). Många namn som står samtidigt slår alltså inte ut undertexten."""
    near = ([other for other in texts if abs(_centre(other) - _centre(text)) <= WORD_BAND_SLACK] for text in texts)
    return max(near, key=lambda band: len(_in_turn(band)), default=[])


def _in_turn(texts: list[dict]) -> list[dict]:
    """Texterna som avlöser varandra i tid, som undertext gör. Text som står samtidigt (namn över gubbar, HUD,
    chatt) räknas en gång: en text som börjar innan den förra har slutat hoppas över."""
    shown: list[dict] = []
    for text in sorted(texts, key=lambda event: event["start"]):
        if not shown or text["start"] >= shown[-1]["end"] - WORD_BAND_OVERLAP_S:
            shown.append(text)
    return shown


def _word_band(raw: dict) -> dict | None:
    """Undertexten byggd av de korta texterna i ett gemensamt band (WORD_BAND_MIN): ord per bit, plats, versaler
    och versalhöjd vid 1080 px bredd, med samma namn som undertextens fält. None utan ett sådant band."""
    band = _in_turn(_text_band(_short_texts(raw.get("text_events") or [])))
    if len(band) < WORD_BAND_MIN:
        return None
    upper = [event["text"] == event["text"].upper() for event in band]
    return {
        "caption_words": float(statistics.median(len(event["text"].split()) for event in band)),
        "caption_position": taste._position(statistics.median(_centre(event) for event in band) * 100),
        "caption_caps": _caps(100 * sum(upper) / len(upper)),
        "caption_size_px": round(statistics.median(event["box"]["h"] for event in band) * _cap_scale(raw)),
    }


def _cap_scale(raw: dict) -> float:
    """Från textens höjd (del av bildens höjd) till versalhöjd i pixlar vid 1080 bredd, som measure.py räknar."""
    size = raw.get("format") or {}
    return (size.get("height") or finish.HEIGHT) / (size.get("width") or finish.WIDTH) * 1080 * CAP_HEIGHT


def pick(raw: dict) -> dict:
    """Urvalet ur measures.json: fälten som campaign/taste.py sparar per klipp, och efter dem hooken som
    egen text (hook_seconds, hook_position, hook_words), om undertexten är i versaler, dess versalhöjd i
    pixlar vid 1080 bredd, hur länge en bit undertext hålls (caption_hold_s, medianen) och bildens
    bredd och höjd i pixlar. word_captions är undertexten byggd av ordtext i ett eget band (_word_band), som
    formatmall.title_as_hook använder när rubriken står still."""
    captions = (raw.get("text") or {}).get("captions") or {}
    return {
        **taste.pick(raw),
        **_own_hook(raw.get("text_events") or []),
        "caption_caps": _caps(captions.get("all_caps_pct")),
        "caption_size_px": captions.get("approx_cap_height_px_at_1080w"),
        "caption_hold_s": captions.get("hold_median_s"),
        "width": (raw.get("format") or {}).get("width"),
        "height": (raw.get("format") or {}).get("height"),
        "word_captions": _word_band(raw),
    }


def _hook_shown(raw: dict, picked: dict) -> list[dict]:
    """Texterna som är klippets hook, som check räknar den: en rubrik som står still (title_as_hook) är den bit
    undertext som syns längst, annars hookens rader som egen text. Tom lista när klippet saknar hook."""
    events = raw.get("text_events") or []
    if (picked.get("caption_hold_s") or 0) >= TITLE_HOLD_S:
        captions = [event for event in events if event.get("kind") == "caption"]
        return [max(captions, key=lambda event: event["end"] - event["start"])] if captions else []
    return [event for row in _own_hook_rows(events) for event in row]


def _gray_frame(video: Path, seconds: float) -> np.ndarray | None:
    """Bildrutan vid seconds i gråskala, FRAME_W px bred. None när den inte går att läsa."""
    cmd = [need("ffmpeg"), "-v", "error", "-ss", f"{seconds:.2f}", "-i", str(video), "-frames:v", "1",
           "-vf", f"scale={FRAME_W}:-2,format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    rows = len(raw) // FRAME_W
    return np.frombuffer(raw[:rows * FRAME_W], np.uint8).reshape(rows, FRAME_W) if rows else None


def _span(boxes: list[dict], axis: str, size: int) -> tuple[int, int]:
    """Boxarnas gemensamma spann längs axis (x eller y) i bildpunkter."""
    start = min(box[f"{axis}0"] for box in boxes)
    return round(start * size), round(max(box[f"{axis}1"] for box in boxes) * size)


def _light(pixels: np.ndarray) -> float:
    """Andelen ljusa bildpunkter (BOX_LIGHT), 0 utan bildpunkter."""
    return float((pixels >= BOX_LIGHT).mean()) if pixels.size else 0.0


def _boxed(frame: np.ndarray, shown: list[dict]) -> bool:
    """Om texternas gemensamma ruta står i en ljus ruta: banden till vänster och höger om den (BOX_PAD av
    radhöjden breda och lika höga som texten) eller rutan själv är ljus nog (SIDE_SHARE, INSIDE_SHARE)."""
    height, width = frame.shape
    boxes = [event["box"] for event in shown]
    pad = max(1, round(BOX_PAD * min(box["h"] for box in boxes) * height))
    (x0, x1), (y0, y1) = _span(boxes, "x", width), _span(boxes, "y", height)
    rows = frame[y0:y1]
    sides = np.concatenate([rows[:, max(0, x0 - pad):x0].ravel(), rows[:, x1:x1 + pad].ravel()])
    return _light(sides) >= SIDE_SHARE or _light(rows[:, x0:x1]) >= INSIDE_SHARE


def hook_box(video: Path, shown: list[dict]) -> bool | None:
    """Om hooken står i en ljus ruta (_boxed) i bildrutan mitt i tiden då alla texter i shown syns. None utan
    hook eller när bildrutan inte går att läsa."""
    if not shown:
        return None
    frame = _gray_frame(video, (max(e["start"] for e in shown) + min(e["end"] for e in shown)) / 2)
    return None if frame is None else _boxed(frame, shown)


def measure(video: Path | str) -> dict:
    """Mät en lokal video med measure.py, som campaign.taste.measure kör den (utan stems, och arbetsmappen
    raderas efteråt), och behåll fälten i pick. Efter dem kommer hook_box: om hooken står i en ljus ruta, sett i
    en bildruta ur videon. Kastar RuntimeError när videon saknas eller mätningen inte går."""
    video = Path(video)
    if not video.is_file():
        raise RuntimeError(f"Videon finns inte: {video}")

    def picker(raw: dict) -> dict:
        picked = pick(raw)
        return {**picked, "hook_box": hook_box(video, _hook_shown(raw, picked))}

    try:
        return taste.measure(video, picker=picker)
    except (OSError, ValueError) as error:
        raise RuntimeError(f"measure.py gick inte att köra på {video.name}: {error}") from error


def _mall_hook(mall: Mall) -> dict | None:
    """Mallens hook, eller None när mallen inte har någon (hook.seconds 0)."""
    return mall.hook if mall.hook["seconds"] > 0 else None


def _mall_captions(mall: Mall) -> dict | None:
    """Mallens undertext, eller None när mallen inte har någon (captions.words_per_chunk 0)."""
    return mall.captions if mall.captions["words_per_chunk"] else None


def _share(over: float, base: float) -> float:
    """Hur stor del av base som over är, mellan 0 och 1."""
    return min(1.0, max(0.0, over) / base) if base else 0.0


def _steps(where: str, wanted: str) -> float:
    """Samma tredjedel av bilden är 0, ett steg bort 0,5 och andra sidan 1."""
    return abs(POSITIONS.index(where) - POSITIONS.index(wanted)) / 2


def _length(measures: dict, mall: Mall) -> tuple[float | None, list[str]]:
    """0 inom mallens spann. Utanför växer avståndet med gapet, och halva närmaste gränsen bort är 1."""
    seconds = measures.get("length_s")
    if seconds is None:
        return None, []
    low, high = (float(bound) for bound in mall.length_s)
    if low <= seconds <= high:
        return 0.0, []
    bound = low if seconds < low else high
    value = _share(abs(seconds - bound), bound / 2)
    return value, [f"Längden är {seconds:g} s, mallen vill ha {low:g}–{high:g} s."]


def _hook_time(measures: dict, mall: Mall) -> tuple[float, str]:
    """Så länge hooken ska synas och hur det skrivs. När mallens hook.seconds når length_s[1] står hooken
    kvar hela klippet (campaign/formatmall.py), och då gäller klippets egen längd."""
    seconds, length = mall.hook["seconds"], measures.get("length_s")
    if length and seconds >= mall.length_s[1]:
        return length, f"hela klippet ({length:g} s)"
    return seconds, f"{seconds:g} s"


def _hook(measures: dict, mall: Mall) -> tuple[float | None, list[str]]:
    """Mallen har en hook: klippet ska ha egen text före 3 s, lika länge som mallen säger (_hook_time)
    och med högst max_words ord. Mallen har ingen hook: klippet ska inte ha någon."""
    hook, shown = _mall_hook(mall), measures.get("hook_seconds")
    if hook is None:
        return (0.0, []) if shown is None else (1.0, ["Klippet har en hook, mallen har ingen."])
    if shown is None:
        return 1.0, ["Hooken saknas: ingen egen text på bilden före 3 s."]
    (seconds, wanted), most = _hook_time(measures, mall), hook["max_words"]
    words = measures.get("hook_words") or 0
    late = _share(abs(shown - seconds) - HOOK_SLACK_S, seconds)
    wordy = _share(words - most, most)
    boxed = measures.get("hook_box")
    unboxed = boxed is not None and boxed != hook["box"]  # en ruta som inte gick att mäta bedöms inte
    notes = []
    if late:
        notes.append(f"Hooken visas {shown:g} s, mallen vill ha {wanted}.")
    if wordy:
        notes.append(f"Hooken har {words} ord, mallen vill ha högst {most}.")
    if unboxed:
        notes.append("Hooken står i en ljus ruta, mallen vill ha den utan ruta." if boxed
                     else "Hooken står inte i en ljus ruta, mallen vill ha en.")
    return HOOK_SECONDS_SHARE * late + HOOK_WORDS_SHARE * wordy + HOOK_BOX_SHARE * unboxed, notes


def _words_gap(measures: dict, captions: dict) -> tuple[float, str]:
    """Skillnaden i ord per bit, delad med mallens antal: dubbelt så många ord är helt fel."""
    words, wanted = measures["caption_words"], captions["words_per_chunk"]
    note = f"Undertexten har {words:g} ord per bit, mallen vill ha {wanted:g}."
    return _share(abs(words - wanted), wanted), note


def _caps_gap(measures: dict, captions: dict) -> tuple[float, str] | None:
    caps, is_caps = captions["caps"], measures.get("caption_caps")
    if is_caps is None:
        return None
    return float(caps != is_caps), f"Undertexten ska {'' if caps else 'inte '}vara i versaler."


def _size_gap(measures: dict, captions: dict) -> tuple[float, str] | None:
    """Versalhöjden mot mallens. Bedöms inte när versalerna skiljer sig från mallen (se CAPTION_SHARES)."""
    size, is_size = captions["size_px"], measures.get("caption_size_px")
    measured = bool(size) and is_size is not None
    if not (measured and captions["caps"] == measures.get("caption_caps")):
        return None
    gap = _share(abs(is_size - size) / size - SIZE_SLACK, SIZE_WRONG - SIZE_SLACK)
    return gap, f"Undertextens versalhöjd är {is_size:g} px, mallen vill ha {size:g} px."


CAPTION_GAPS = {"words": _words_gap, "caps": _caps_gap, "size": _size_gap}


def _caption_style(measures: dict, captions: dict) -> tuple[float, list[str]]:
    """Ord per bit, versaler och storlek, vägda med CAPTION_SHARES över det som går att bedöma."""
    found = {name: gap(measures, captions) for name, gap in CAPTION_GAPS.items()}
    judged = {name: pair for name, pair in found.items() if pair is not None}
    total = sum(CAPTION_SHARES[name] for name in judged)
    lost = sum(CAPTION_SHARES[name] * gap for name, (gap, _) in judged.items())
    return lost / total, [note for gap, note in judged.values() if gap]


def _captions(measures: dict, mall: Mall) -> tuple[float | None, list[str]]:
    """Mallen har undertext: klippet ska ha den i mallens stil. Mallen har ingen: klippet ska inte ha
    någon."""
    captions = _mall_captions(mall)
    if measures.get("caption_words") is None:
        return (1.0, ["Undertexten saknas."]) if captions else (0.0, [])
    if not captions:
        return 1.0, ["Klippet har undertext, mallen har ingen."]
    return _caption_style(measures, captions)


def _place(measures: dict, mall: Mall) -> tuple[float | None, list[str]]:
    """Medelvärdet av hur långt undertexten och hooken ligger från mallens plats. En text som saknas i
    klippet eller i mallen har ingen plats och räknas inte här: den kostar redan i sin egen del."""
    pairs = {
        "Undertexten": (_mall_captions(mall), measures.get("caption_position")),
        "Hooken": (_mall_hook(mall), measures.get("hook_position")),
    }
    steps, notes = [], []
    for what, (part, where) in pairs.items():
        if part is None or where is None:
            continue
        steps.append(_steps(where, part["position"]))
        if steps[-1]:
            notes.append(f"{what} ligger {where}, mallen vill ha {part['position']}.")
    return (statistics.mean(steps), notes) if steps else (None, [])


PARTS = {"length": _length, "hook": _hook, "captions": _captions, "position": _place}


def _landscape(measures: dict) -> str | None:
    """Skälet när klippet är liggande (bredare än högt), annars None. Utan mätt storlek: None."""
    width = measures.get("width") or 0  # en omätt sida kan aldrig göra klippet liggande
    height = measures.get("height") or float("inf")
    if width <= height:
        return None
    return f"Klippet är liggande ({width}x{height}). Mallarna gäller stående klipp."


def _as_made(mall: Mall, profile: Profile | None) -> Mall:
    """Mallen som formatrender gör den för kampanjen: längden inom kampanjens min och max (formatrender.length_s)
    och rubrikens tid som kampanjen bestämmer den (formatrender.hook_seconds). Utan kampanj: mallen som den är."""
    if profile is None:
        return mall
    from . import formatrender  # först här: formatrender drar in clipsmiths pipeline

    hook = {**mall.hook, "seconds": formatrender.hook_seconds(mall, profile)}
    return replace(mall, length_s=list(formatrender.length_s(mall, profile)), hook=hook)


def _blocked(mall: Mall, profile: Profile | None) -> str | None:
    """Skälet när formatet inte går att göra för kampanjen (formatrender.blocked), annars None."""
    if profile is None:
        return None
    from . import formatrender  # först här: formatrender drar in clipsmiths pipeline

    return formatrender.blocked(mall, profile)


def _stops(measures: dict, mall: Mall, profile: Profile | None) -> list[str]:
    """Skälen till att betyget är 0 vad delarna än säger: liggande klipp och spärrat format."""
    return [why for why in (_landscape(measures), _blocked(mall, profile)) if why]


def _campaign_decides(profile: Profile | None) -> set[str]:
    """Delarna som kampanjen bestämmer över mallen. Säger kampanjen nej till rubrik (hook_text av) renderas
    ingen, som i formatrender.hook_seconds, och då bedöms inte hooken."""
    return {"hook"} if profile is not None and not profile.hook_text else set()


def _judge(measures: dict, mall: Mall, skipped: set[str]) -> tuple[dict[str, float], list[str]]:
    """Avståndet per bedömd del och anteckningarna om det som skiljer. skipped är delarna som inte bedöms."""
    if "hook" in skipped:
        measures = measures | {"hook_position": None}  # hookens plats bedöms inte heller
    judged, notes = {}, []
    for name, part in PARTS.items():
        value, why = (None, []) if name in skipped else part(measures, mall)
        if value is not None:
            judged[name] = value
        notes += why
    return judged, notes


def distance(measures: dict, mall: Mall, profile: Profile | None = None) -> dict:
    """Avståndet mellan ett mätt klipp och en mall: parts har 0 (stämmer) till 1 (helt fel) per del, eller
    None när delen inte bedöms: mallen säger inget om den, eller kampanjen (profile) bestämmer över
    mallen. En del som inte bedöms räknas bort ur vikterna. score är 0–100, där 100 betyder att klippet
    stämmer med mallen. notes säger på svenska vad som skiljer. Två spärrar ger score 0, och då står bara
    skälen i notes: klippet är liggande (mallarna är stående klipp), eller formatet går inte att göra för
    kampanjen (formatrender.blocked). parts räknas som vanligt också då. Med kampanj jämförs klippet med
    mallen som formatrender gör den för kampanjen (_as_made)."""
    judged, notes = _judge(measures, _as_made(mall, profile), _campaign_decides(profile))
    total = sum(WEIGHTS[name] for name in judged)
    lost = sum(WEIGHTS[name] * value for name, value in judged.items())
    stops = _stops(measures, mall, profile)
    return {
        "score": round(100 * (1 - lost / total)) if total and not stops else 0,
        "parts": {name: round(judged[name], 2) if name in judged else None for name in PARTS},
        "notes": stops or notes,
    }


Box = tuple[int, int, int, int]  # x, y, bredd och höjd i en bild på finish.WIDTH x finish.HEIGHT


def _text_box(profile: Profile) -> Box:
    """Fältet där finish.py ritar kampanjens vita text: på safe_top uppe, eller med slutet på safe_bottom
    nere. Texten är centrerad och bredden är inte känd, så fältet är hela bildens bredd."""
    height = int(profile.text_font_size * finish.TEXT_LINE)
    if profile.text_position == "top":
        return 0, int(finish.HEIGHT * profile.safe_top) - TEXT_PAD, finish.WIDTH, height
    end = finish.HEIGHT - int(finish.HEIGHT * profile.safe_bottom) + TEXT_PAD
    return 0, end - height, finish.WIDTH, height


def _alpha_rows(overlay: Path, mode: str) -> list[bytes]:
    """Overlayens alfakanal rad för rad i bildens bredd, skalad som finish.py lägger den. 255 är en täckande
    bildpunkt och 0 en genomskinlig. En bild utan alfakanal är täckande överallt. Tom lista när bilden inte
    går att läsa."""
    size = f"{finish.WIDTH}:{finish.HEIGHT}" if mode == "full" else f"{finish.WIDTH}:-1"
    cmd = [need("ffmpeg"), "-v", "error", "-i", str(overlay), "-frames:v", "1",
           "-vf", f"scale={size},format=rgba,alphaextract,format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout.translate(OPAQUE)
    return [raw[start:start + finish.WIDTH] for start in range(0, len(raw), finish.WIDTH)]


def _band(rows: list[tuple[int, bytes]]) -> Box:
    """Fältet runt de täckande bildpunkterna i raderna (radnummer, rad)."""
    left = min(len(row) - len(row.lstrip(b"\0")) for _, row in rows)
    right = max(len(row.rstrip(b"\0")) for _, row in rows)
    return left, rows[0][0], right - left, len(rows)


def _overlay_boxes(overlay: Path, mode: str) -> list[Box]:
    """Overlayens textband: sammanhängande rader med täckande bildpunkter, mellan BAND_MIN och BAND_MAX höga."""
    rows = _alpha_rows(overlay, mode)
    first = finish.HEIGHT - len(rows) if mode == "bottom" else 0  # en remsa nere ligger mot bildens nederkant
    runs = groupby(enumerate(rows, first), key=lambda numbered: any(numbered[1]))
    bands = [_band(list(run)) for opaque, run in runs if opaque]
    return [band for band in bands if BAND_MIN <= band[3] / finish.HEIGHT <= BAND_MAX]


def campaign_boxes(profile: Profile | None) -> list[Box]:
    """Fälten i bilden med kampanjens fasta text, som finish.py lägger den: overlayens textband när
    kampanjen har en overlay-bild, annars den vita texten. Utan kampanj eller fast text: inga."""
    if profile is None:
        return []
    overlay = finish._overlay_used(profile, load_settings().root, None)
    if overlay is not None:
        return _overlay_boxes(overlay, profile.overlay_mode)
    return [_text_box(profile)] if profile.text else []


def _hide(video: Path, boxes: list[Box], out: Path) -> Path:
    """En kopia av videon med fälten svarta (ffmpeg drawbox). Fälten skalas till videons storlek."""
    width, height = finish.WIDTH, finish.HEIGHT
    draw = ",".join(
        f"drawbox=x=iw*{x / width:.4f}:y=ih*{y / height:.4f}:w=iw*{w / width:.4f}:h=ih*{h / height:.4f}:"
        "color=black:t=fill"
        for x, y, w, h in boxes
    )
    # -threads 4: högst 4 kärnor, datorn ska gå att använda
    run([need("ffmpeg"), "-y", "-v", "error", "-i", str(video), "-vf", draw, "-c:v", "libx264",
         "-threads", "4", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", str(out)])
    return out


def _measure_without(video: Path, boxes: list[Box]) -> dict:
    """Mät videon med fälten dolda. Kopian raderas efter mätningen, och originalet rörs inte."""
    if not boxes:
        return measure(video)
    with tempfile.TemporaryDirectory(prefix="formatprov-") as tmp:
        return measure(_hide(video, boxes, Path(tmp) / video.name))


def check(video: Path | str, mall: Mall, profile: Profile | None = None) -> dict:
    """Mät videon och jämför med mallen: measures plus det distance ger. profile är kampanjen klippet är
    gjort för. Kampanjens fasta text (campaign_boxes) döljs på en kopia före mätningen, så att den inte
    mäts som undertext eller hook. En rubrik som står still i bild räknas som klippets hook, på samma sätt
    som när mallen byggdes (formatmall.title_as_hook). measures är mätvärdena efter det, alltså de som
    betyget är räknat på."""
    measures = title_as_hook(_measure_without(Path(video), campaign_boxes(profile)))
    return {"measures": measures, **distance(measures, mall, profile)}
