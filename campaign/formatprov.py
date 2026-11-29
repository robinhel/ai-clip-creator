"""Formatprov: mät ett färdigt klipp och säg hur nära det ligger en formatmall.

measure kör reverse-videos measure.py (campaign/vendor/reverse_video) på en lokal video och behåller några
siffror. distance jämför siffrorna med en formatmall (campaign.formatmall.Mall) och ger ett avstånd per del
och ett betyg 0–100. check gör båda. Provloopen kör check på våra egna klipp, rättar renderingen och kör
igen tills betyget är högt. Ingen video laddas ner och inget AI-anrop görs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MEASURE = Path(__file__).resolve().parent / "vendor" / "reverse_video" / "measure.py"
TIMEOUT_S = 3600
WHISPER_MODEL = "small"  # samma standard som local_whisper_model i dev
HOOK_S = 3.0  # text på bilden före så här många sekunder räknas som hook-text
HOOK_KINDS = ("title", "caption", "text")
POSITIONS = ("top", "middle", "bottom")

# Så mycket varje del väger i betyget. Summan är 100, så en del som är helt fel kostar sin vikt.
# Undertexten väger mest: den syns hela klippet och är det som tydligast skiljer formaten åt.
# Längd och hook väger lika: båda avgör om tittaren stannar. Platsen väger minst: den är lätt att
# rätta och measure.py ger den bara som top, middle eller bottom. En del som mallen inte säger något
# om blir None, och dess vikt delas på de andra delarna.
WEIGHTS = {"length": 25, "hook": 25, "captions": 30, "position": 20}


def _position(y_pct: float | None) -> str | None:
    if y_pct is None:
        return None
    return "top" if y_pct < 40 else "middle" if y_pct < 60 else "bottom"


def _hook_text(events: list[dict]) -> bool:
    return any(e.get("kind") in HOOK_KINDS and e.get("start", HOOK_S) < HOOK_S for e in events)


def _has_face(faces: dict | None) -> bool | None:
    return None if faces is None else faces.get("on_screen_pct", 0) >= 10


def _pick(raw: dict) -> dict:
    """Urvalet ur measures.json, med samma fält som campaign/taste.py sparar per klipp."""
    shots = raw.get("shots") or {}
    captions = (raw.get("text") or {}).get("captions") or {}
    return {
        "length_s": (raw.get("format") or {}).get("duration"),
        "first_cut_s": shots.get("first_cut_at"),
        "cuts_per_min": shots.get("cuts_per_min"),
        "caption_words": captions.get("words_per_caption_median"),
        "caption_position": _position(captions.get("y_centre_pct")),
        "hook_text": _hook_text(raw.get("text_events") or []),
        "has_face": _has_face(raw.get("faces")),
        "words_per_min": (raw.get("speech") or {}).get("wpm_overall"),
    }


def _prepare(video: Path, workdir: Path) -> None:
    """Lägg videon som video.mp4 med en liten meta.json i arbetsmappen, som measure.py vill ha den."""
    try:
        os.link(video, workdir / "video.mp4")
    except OSError:  # annan disk eller ett filsystem utan hårda länkar
        shutil.copy2(video, workdir / "video.mp4")
    meta = {"source": str(video), "platform": "file", "title": video.stem}
    (workdir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _run(workdir: Path, model: str) -> dict:
    """Kör measure.py på arbetsmappen och läs measures.json. Kastar RuntimeError när det inte går."""
    cmd = [sys.executable, "-I", str(MEASURE), str(workdir), "--stems", "off", "--model", model]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"measure.py gick över tidsgränsen {TIMEOUT_S} s och stoppades.") from error
    except OSError as error:
        raise RuntimeError(f"measure.py gick inte att starta: {error}") from error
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
        return _pick(_run(workdir, model))


def _get(obj, key: str):
    """Ett fält ur mallen, som kan vara ett objekt eller en dict (YAML)."""
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _wants_hook(mall) -> bool:
    hook = _get(mall, "hook")
    if not hook:
        return False
    seconds = _get(hook, "seconds")
    return seconds is None or seconds > 0


def _length(measures: dict, mall) -> tuple[float | None, str]:
    """0 inom mallens spann. Utanför växer avståndet med gapet, och halva närmaste gränsen bort är 1."""
    span, seconds = _get(mall, "length_s"), measures.get("length_s")
    if not span or seconds is None:
        return None, ""
    low, high = float(span[0]), float(span[-1])
    if low <= seconds <= high:
        return 0.0, ""
    bound = low if seconds < low else high
    value = min(1.0, abs(seconds - bound) / (bound / 2))
    return value, f"Längden är {seconds:g} s, mallen vill ha {low:g}–{high:g} s."


def _hook(measures: dict, mall) -> tuple[float | None, str]:
    """Mallen har en hook: klippet ska ha text på bilden före 3 s. Mallen har ingen: klippet ska inte ha
    det. Då går det bara att avgöra när mallen också saknar undertext, för undertext räknas som text."""
    has_text = bool(measures.get("hook_text"))
    if _wants_hook(mall):
        return (0.0, "") if has_text else (1.0, "Hooken saknas: ingen text på bilden före 3 s.")
    if _get(mall, "captions"):
        return None, ""
    return (1.0, "Klippet har text på bilden före 3 s, mallen har ingen hook.") if has_text else (0.0, "")


def _captions(measures: dict, mall) -> tuple[float | None, str]:
    """Skillnaden i ord per bit, delad med mallens antal. Dubbelt så många ord som mallen är 1."""
    captions, words = _get(mall, "captions"), measures.get("caption_words")
    if not captions:
        return (0.0, "") if words is None else (1.0, "Klippet har undertext, mallen har ingen.")
    if words is None:
        return 1.0, "Undertexten saknas."
    wanted = _get(captions, "words_per_chunk")
    if not wanted:
        return 0.0, ""
    value = min(1.0, abs(words - wanted) / wanted)
    return value, f"Undertexten har {words:g} ord per bit, mallen vill ha {wanted:g}."


def _place(measures: dict, mall) -> tuple[float | None, str]:
    """Undertextens plats: samma tredjedel är 0, ett steg bort 0,5 och andra sidan av bilden 1."""
    wanted = _get(_get(mall, "captions"), "position")
    if wanted not in POSITIONS:
        return None, ""
    where = measures.get("caption_position")
    if where not in POSITIONS:
        return 1.0, f"Undertextens plats är okänd, mallen vill ha {wanted}."
    value = abs(POSITIONS.index(where) - POSITIONS.index(wanted)) / 2
    return value, f"Undertexten ligger {where}, mallen vill ha {wanted}."


PARTS = {"length": _length, "hook": _hook, "captions": _captions, "position": _place}


def distance(measures: dict, mall) -> dict:
    """Avståndet mellan ett mätt klipp och en mall: parts har 0 (stämmer) till 1 (helt fel) per del, eller
    None när delen inte går att bedöma. score är 0–100, där 100 betyder att klippet stämmer med mallen.
    notes säger på svenska vad som skiljer."""
    parts: dict[str, float | None] = {}
    notes = []
    for name, part in PARTS.items():
        value, note = part(measures, mall)
        parts[name] = None if value is None else round(value, 2)
        if value and note:
            notes.append(note)
    judged = {name: value for name, value in parts.items() if value is not None}
    total = sum(WEIGHTS[name] for name in judged)
    lost = sum(WEIGHTS[name] * value for name, value in judged.items())
    score = round(100 * (1 - lost / total)) if total else 0
    return {"score": score, "parts": parts, "notes": notes}


def check(video: Path | str, mall) -> dict:
    """Mät videon och jämför med mallen: measures plus det distance ger."""
    measures = measure(video)
    return {"measures": measures, **distance(measures, mall)}
