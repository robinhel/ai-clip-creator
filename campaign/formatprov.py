"""Formatprov: mät ett färdigt klipp och säg hur nära det ligger en formatmall.

measure kör reverse-videos measure.py (campaign/vendor/reverse_video) på en lokal video och behåller några
siffror (pick). distance jämför siffrorna med en formatmall (campaign.formatmall.Mall) och ger ett avstånd per del
och ett betyg 0–100. check gör båda. Provloopen kör check på våra egna klipp, rättar renderingen och kör
igen tills betyget är högt. Ingen video laddas ner och inget AI-anrop görs.
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

MEASURE = Path(__file__).resolve().parent / "vendor" / "reverse_video" / "measure.py"
TIMEOUT_S = 3600
WHISPER_MODEL = "small"  # samma standard som local_whisper_model i dev
HOOK_S = 3.0  # text på bilden före så här många sekunder räknas som hook-text
HOOK_KINDS = ("title", "caption", "text")
OWN_KINDS = ("title", "text")  # text utanför undertextens band: bara den kan vara en hook
HOOK_SLACK_S = 0.5  # measure.py läser texten 4 gånger i sekunden, så hookens tid är ungefärlig
# Hookens rader: minst så stor del av den största radens höjd, och högst så många radhöjder från nästa rad
HOOK_ROW_HEIGHT, HOOK_ROW_GAP = 0.7, 2.0
# En hook är stor text: minst så stor del av bildens höjd. I provet mättes en rubrik på 64 px till
# 0,032–0,035 per rad, och streamens chatt och HUD på 34 px till 0,021–0,026.
HOOK_MIN_HEIGHT = 0.03
SIZE_SLACK, SIZE_WRONG = 0.1, 0.5  # undertextens storlek: 10 procent ifrån är rätt, 50 procent helt fel
POSITIONS = ("top", "middle", "bottom")

# Så mycket varje del väger i betyget. Summan är 100, så en del som är helt fel kostar sin vikt.
# Undertexten väger mest: den syns hela klippet och är det som tydligast skiljer formaten åt.
# Längd och hook väger lika: båda avgör om tittaren stannar. Platsen väger minst: den är lätt att
# rätta och measure.py ger den bara som top, middle eller bottom. En del som mallen inte säger något
# om blir None, och dess vikt delas på de andra delarna.
WEIGHTS = {"length": 25, "hook": 25, "captions": 30, "position": 20}
# Inom en del: en hook som finns kostar högst hälften (en fjärdedel för fel tid, en för för många ord),
# en hook som saknas kostar allt. I undertexten är ord per bit tre femtedelar, versaler en och
# storleken en. Det som mallen eller mätningen inte säger något om räknas inte, och dess andel delas
# på resten. Storleken räknas bara när versalerna följer mallen: measure.py mäter versalhöjden på ett
# sätt för versaler och ett annat för gemener (typsnitt 64 px gav 45 px och 62 px i provet).
HOOK_SECONDS_SHARE = HOOK_WORDS_SHARE = 0.25
CAPTION_SHARES = {"words": 0.6, "caps": 0.2, "size": 0.2}


def _position(y_pct: float | None) -> str | None:
    if y_pct is None:
        return None
    return "top" if y_pct < 40 else "middle" if y_pct < 60 else "bottom"


def _hook_text(events: list[dict]) -> bool:
    return any(e.get("kind") in HOOK_KINDS and e.get("start", HOOK_S) < HOOK_S for e in events)


def _has_face(faces: dict | None) -> bool | None:
    return None if faces is None else faces.get("on_screen_pct", 0) >= 10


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


def _hook_events(events: list[dict]) -> list[dict]:
    """Text som inte är undertext och börjar före 3 s."""
    return [e for e in events if e.get("kind") in OWN_KINDS and e.get("start", HOOK_S) < HOOK_S]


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


def _own_hook(events: list[dict]) -> dict:
    """Hooken som egen text: den största texten som inte är undertext och börjar före 3 s, med sina
    rader. En hook som ligger i undertextens band går inte att skilja från undertexten och syns inte här."""
    rows = _largest_block(_rows(_hook_events(events)))
    if not rows:
        return {"hook_seconds": None, "hook_position": None, "hook_words": None}
    shown = [event for row in rows for event in row]
    return {
        "hook_seconds": round(max(e["end"] for e in shown) - min(e["start"] for e in shown), 2),
        "hook_position": _position(statistics.mean(_centre(row[0]) for row in rows) * 100),
        "hook_words": sum(_row_words(row) for row in rows),
    }


def _caps(all_caps_pct: float | None) -> bool | None:
    return None if all_caps_pct is None else all_caps_pct >= 50


def pick(raw: dict) -> dict:
    """Urvalet ur measures.json: samma fält som campaign/taste.py sparar per klipp, och efter dem hooken
    som egen text (hook_seconds, hook_position, hook_words), om undertexten är i versaler, dess
    versalhöjd i pixlar vid 1080 bredd och hur länge en bit undertext hålls (caption_hold_s, medianen).
    Samma fältnamn som i campaign/formatmall.py (del F)."""
    shots = raw.get("shots") or {}
    captions = (raw.get("text") or {}).get("captions") or {}
    events = raw.get("text_events") or []
    return {
        "length_s": (raw.get("format") or {}).get("duration"),
        "first_cut_s": shots.get("first_cut_at"),
        "cuts_per_min": shots.get("cuts_per_min"),
        "caption_words": captions.get("words_per_caption_median"),
        "caption_position": _position(captions.get("y_centre_pct")),
        "hook_text": _hook_text(events),
        "has_face": _has_face(raw.get("faces")),
        "words_per_min": (raw.get("speech") or {}).get("wpm_overall"),
        **_own_hook(events),
        "caption_caps": _caps(captions.get("all_caps_pct")),
        "caption_size_px": captions.get("approx_cap_height_px_at_1080w"),
        "caption_hold_s": captions.get("hold_median_s"),
    }


def _prepare(video: Path, workdir: Path) -> None:
    """Lägg videon som video.mp4 med en liten meta.json i arbetsmappen, som measure.py vill ha den."""
    try:
        os.link(video, workdir / "video.mp4")
    except OSError:  # annan disk eller ett filsystem utan hårda länkar
        shutil.copy2(video, workdir / "video.mp4")
    meta = {"source": str(video), "platform": "file", "title": video.stem}
    (workdir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _run(workdir: Path, model: str) -> subprocess.CompletedProcess:
    """Kör measure.py på arbetsmappen. Kastar RuntimeError vid tidsgräns eller när den inte startar."""
    cmd = [sys.executable, "-I", str(MEASURE), str(workdir), "--stems", "off", "--model", model]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"measure.py gick över tidsgränsen {TIMEOUT_S} s och stoppades.") from error
    except OSError as error:
        raise RuntimeError(f"measure.py gick inte att starta: {error}") from error


def _read(workdir: Path, result: subprocess.CompletedProcess) -> dict:
    """measures.json som measure.py skrev. Kastar RuntimeError när körningen misslyckades."""
    raw = workdir / "measures.json"
    if result.returncode or not raw.exists():
        raise RuntimeError(f"measure.py misslyckades: {(result.stderr or result.stdout)[-600:]}")
    try:
        return json.loads(raw.read_text(encoding="utf-8"))
    except ValueError as error:
        raise RuntimeError(f"measures.json gick inte att läsa: {error}") from error


def measure(video: Path | str, model: str = WHISPER_MODEL) -> dict:
    """Mät en lokal video med measure.py (utan stems). Arbetsmappen raderas efteråt.
    Kastar RuntimeError när videon saknas, mätningen går över tidsgränsen eller misslyckas."""
    video = Path(video).resolve()
    if not video.is_file():
        raise RuntimeError(f"Videon finns inte: {video}")
    with tempfile.TemporaryDirectory(prefix="formatprov-") as tmp:
        workdir = Path(tmp)
        _prepare(video, workdir)
        return pick(_read(workdir, _run(workdir, model)))


def _get(obj, key: str):
    """Ett fält ur mallen, som kan vara ett objekt eller en dict (YAML)."""
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _mall_hook(mall):
    """Mallens hook, eller None när mallen inte har någon (ingen hook eller 0 sekunder)."""
    hook = _get(mall, "hook")
    seconds = _get(hook, "seconds")
    return hook if hook and (seconds is None or seconds > 0) else None


def _mall_captions(mall):
    """Mallens undertext, eller None när mallen inte har någon (ingen undertext eller 0 ord per bit)."""
    captions = _get(mall, "captions")
    return captions if captions and _get(captions, "words_per_chunk") != 0 else None


def _share(over: float, base: float | None) -> float:
    """Hur stor del av base som over är, mellan 0 och 1."""
    return min(1.0, max(0.0, over) / base) if base else 0.0


def _steps(where: str, wanted: str) -> float:
    """Samma tredjedel av bilden är 0, ett steg bort 0,5 och andra sidan 1."""
    return abs(POSITIONS.index(where) - POSITIONS.index(wanted)) / 2


def _length(measures: dict, mall) -> tuple[float | None, list[str]]:
    """0 inom mallens spann. Utanför växer avståndet med gapet, och halva närmaste gränsen bort är 1."""
    span, seconds = _get(mall, "length_s"), measures.get("length_s")
    if not span or seconds is None:
        return None, []
    low, high = float(span[0]), float(span[-1])
    if low <= seconds <= high:
        return 0.0, []
    bound = low if seconds < low else high
    value = _share(abs(seconds - bound), bound / 2)
    return value, [f"Längden är {seconds:g} s, mallen vill ha {low:g}–{high:g} s."]


def _whole_clip(mall, hook) -> bool:
    """Mallens hook står kvar hela klippet: hook.seconds når length_s[1] (campaign/formatmall.py)."""
    seconds, span = _get(hook, "seconds"), _get(mall, "length_s")
    if not seconds or not span:
        return False
    return seconds >= span[-1]


def _hook_time(measures: dict, mall, hook) -> tuple[float | None, str]:
    """Så länge hooken ska synas och hur det skrivs. När mallens hook står kvar hela klippet gäller
    klippets egen längd."""
    length = measures.get("length_s")
    if length and _whole_clip(mall, hook):
        return length, f"hela klippet ({length:g} s)"
    seconds = _get(hook, "seconds")
    return seconds, f"{seconds:g} s" if seconds else ""


def _hook(measures: dict, mall) -> tuple[float | None, list[str]]:
    """Mallen har en hook: klippet ska ha egen text före 3 s, lika länge som mallen säger (_hook_time)
    och med högst max_words ord. Mallen har ingen hook: klippet ska inte ha någon."""
    hook, shown = _mall_hook(mall), measures.get("hook_seconds")
    if hook is None:
        return (0.0, []) if shown is None else (1.0, ["Klippet har en hook, mallen har ingen."])
    if shown is None:
        return 1.0, ["Hooken saknas: ingen egen text på bilden före 3 s."]
    (seconds, wanted), most = _hook_time(measures, mall, hook), _get(hook, "max_words")
    words = measures.get("hook_words") or 0
    late = _share(abs(shown - seconds) - HOOK_SLACK_S, seconds) if seconds else 0.0
    wordy = _share(words - most, most) if most else 0.0
    notes = []
    if late:
        notes.append(f"Hooken visas {shown:g} s, mallen vill ha {wanted}.")
    if wordy:
        notes.append(f"Hooken har {words} ord, mallen vill ha högst {most}.")
    return HOOK_SECONDS_SHARE * late + HOOK_WORDS_SHARE * wordy, notes


def _words_gap(measures: dict, captions) -> tuple[float, str] | None:
    """Skillnaden i ord per bit, delad med mallens antal: dubbelt så många ord är helt fel."""
    words, wanted = measures["caption_words"], _get(captions, "words_per_chunk")
    if not wanted:
        return None
    note = f"Undertexten har {words:g} ord per bit, mallen vill ha {wanted:g}."
    return _share(abs(words - wanted), wanted), note


def _caps_gap(measures: dict, captions) -> tuple[float, str] | None:
    caps, is_caps = _get(captions, "caps"), measures.get("caption_caps")
    if None in (caps, is_caps):
        return None
    return float(caps != is_caps), f"Undertexten ska {'' if caps else 'inte '}vara i versaler."


def _size_gap(measures: dict, captions) -> tuple[float, str] | None:
    """Versalhöjden mot mallens. Bedöms inte när versalerna skiljer sig från mallen (se CAPTION_SHARES)."""
    size, is_size = _get(captions, "size_px"), measures.get("caption_size_px")
    if _get(captions, "caps") != measures.get("caption_caps"):
        return None
    if not size or is_size is None:
        return None
    gap = _share(abs(is_size - size) / size - SIZE_SLACK, SIZE_WRONG - SIZE_SLACK)
    return gap, f"Undertextens versalhöjd är {is_size:g} px, mallen vill ha {size:g} px."


CAPTION_GAPS = {"words": _words_gap, "caps": _caps_gap, "size": _size_gap}


def _caption_style(measures: dict, captions) -> tuple[float, list[str]]:
    """Ord per bit, versaler och storlek, vägda med CAPTION_SHARES över det som går att bedöma."""
    found = {name: gap(measures, captions) for name, gap in CAPTION_GAPS.items()}
    judged = {name: pair for name, pair in found.items() if pair is not None}
    total = sum(CAPTION_SHARES[name] for name in judged)
    lost = sum(CAPTION_SHARES[name] * gap for name, (gap, _) in judged.items())
    return (lost / total if total else 0.0), [note for gap, note in judged.values() if gap]


def _captions(measures: dict, mall) -> tuple[float | None, list[str]]:
    """Mallen har undertext: klippet ska ha den i mallens stil. Mallen har ingen: klippet ska inte ha
    någon."""
    captions = _mall_captions(mall)
    if measures.get("caption_words") is None:
        return (1.0, ["Undertexten saknas."]) if captions else (0.0, [])
    if not captions:
        return 1.0, ["Klippet har undertext, mallen har ingen."]
    return _caption_style(measures, captions)


def _place(measures: dict, mall) -> tuple[float | None, list[str]]:
    """Medelvärdet av hur långt undertexten och hooken ligger från mallens plats. En text som saknas i
    klippet har ingen plats och räknas inte här: den kostar redan i sin egen del."""
    pairs = {
        "Undertexten": (_get(_mall_captions(mall), "position"), measures.get("caption_position")),
        "Hooken": (_get(_mall_hook(mall), "position"), measures.get("hook_position")),
    }
    steps, notes = [], []
    for what, (wanted, where) in pairs.items():
        if wanted not in POSITIONS or where not in POSITIONS:
            continue
        steps.append(_steps(where, wanted))
        if steps[-1]:
            notes.append(f"{what} ligger {where}, mallen vill ha {wanted}.")
    return (statistics.mean(steps), notes) if steps else (None, [])


PARTS = {"length": _length, "hook": _hook, "captions": _captions, "position": _place}


def distance(measures: dict, mall) -> dict:
    """Avståndet mellan ett mätt klipp och en mall: parts har 0 (stämmer) till 1 (helt fel) per del, eller
    None när mallen inte säger något om delen. score är 0–100, där 100 betyder att klippet stämmer med
    mallen. notes säger på svenska vad som skiljer."""
    judged, notes = {}, []
    for name, part in PARTS.items():
        value, why = part(measures, mall)
        if value is not None:
            judged[name] = value
        notes += why
    total = sum(WEIGHTS[name] for name in judged)
    lost = sum(WEIGHTS[name] * value for name, value in judged.items())
    return {
        "score": round(100 * (1 - lost / total)) if total else 0,
        "parts": {name: round(judged[name], 2) if name in judged else None for name in PARTS},
        "notes": notes,
    }


def check(video: Path | str, mall) -> dict:
    """Mät videon och jämför med mallen: measures plus det distance ger. En rubrik som står still i bild
    räknas som klippets hook, på samma sätt som när mallen byggdes (formatmall.title_as_hook). measures
    är mätvärdena efter det, alltså de som betyget är räknat på."""
    from .formatmall import title_as_hook

    measures = title_as_hook(measure(video))
    return {"measures": measures, **distance(measures, mall)}
