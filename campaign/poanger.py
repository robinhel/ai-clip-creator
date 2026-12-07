"""Korta poänger: Haiku läser hela transkriptet i ett anrop och hittar självständiga poänger på 4-12 s (skämt med
tvist, pengatips, starka påståenden) som blir korta TJR-klipp. Svaret ger meningsindex, så start och slut ligger
alltid på hela meningar; sekunderna räknas ur orden. Sparas i work/<vod>/poanger.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .brain import Brain
from .budget import budget_from_settings
from .config import load_settings

MODEL = "claude-haiku-5-5"  # samma Haiku som repliker.py
MIN_S, MAX_S = 4.0, 12.0
KINDS = ("joke", "tip", "claim")
VOD_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
END = re.compile(r"[.!?]$")
# shortcut: ett enkelt ordfilter bakom regeln i prompten; uppgradera om Robin ser poänger som slinker igenom.
BANNED = re.compile(
    r"\b(stake|casinos?|slots?|slot machines?|gambl\w*|betting|memecoins?|meme coins?|"
    r"you should (buy|invest|sell)|invest in|financial advice|"
    r"gays?|trans|transgender|retard\w*|immigrants?|illegals?)\b",
    re.IGNORECASE,
)

SYSTEM = """You read the full transcript of a stream or video by a money and lifestyle creator. Find standalone \
points of 4 to 12 seconds that work as a short clip for a stranger: a joke with a twist, a money tip, or a strong \
claim. The point must make sense without anything said before or after it.
Each line is one sentence: [index] (start seconds) text.
Never pick: gambling, betting, casinos, slots or sponsor codes for them; memecoins or crypto pumps; jokes about \
minorities, gender, sexuality, disability or immigrants; anything that sounds like personal financial advice \
(telling the viewer what to buy, sell or invest in).
Return up to 30 points, the best first. For each: start = index of the first sentence, end = index of the last \
sentence (the same as start for one sentence), kind = joke, tip or claim, score = how likely it goes viral from \
0 to 100, reason = a few words on why."""

SCHEMA = {
    "type": "object",
    "properties": {
        "points": {
            "type": "array",
            "maxItems": 30,
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "reason": {"type": "string"},
                },
                "required": ["start", "end", "kind", "score", "reason"],
            },
        }
    },
    "required": ["points"],
}


def banned(text: str) -> bool:
    """Spel, memecoins, minoritetsskämt eller något som låter som personlig finansiell rådgivning."""
    return bool(BANNED.search(text))


def _split(words: list[dict]) -> list[tuple[str, float, float]]:
    out: list[tuple[str, float, float]] = []
    part: list[dict] = []
    for i, word in enumerate(words):
        part.append(word)
        if END.search(str(word["word"]).strip()) or i == len(words) - 1:
            text = " ".join(str(w["word"]).strip() for w in part).strip()
            if text:
                out.append((text, float(part[0]["start"]), float(part[-1]["end"])))
            part = []
    return out


def sentences(segments: list[dict]) -> list[tuple[str, float, float]]:
    """Meningarna (text, start, slut) ur orden. En mening slutar på . ! ? eller där segmentet slutar."""
    return [
        row
        for seg in segments
        for row in _split(
            seg.get("words")
            or [{"word": seg.get("text", ""), "start": seg["start"], "end": seg["end"]}]
        )
    ]


def _point(vod_id: str, rows: list[tuple[str, float, float]], answer: dict) -> dict | None:
    try:
        first, last = int(answer["start"]), int(answer["end"])
        score = max(0, min(100, int(answer.get("score") or 0)))
    except (KeyError, TypeError, ValueError):
        return None
    if not 0 <= first <= last < len(rows):
        return None
    text = " ".join(row[0] for row in rows[first : last + 1])
    start, end = rows[first][1], rows[last][2]
    if not MIN_S <= end - start <= MAX_S or banned(text):
        return None
    return {
        "vod_id": vod_id,
        "start_s": round(start, 3),
        "end_s": round(end, 3),
        "text": text,
        "kind": answer.get("kind") if answer.get("kind") in KINDS else "claim",
        "score": score,
        "reason": str(answer.get("reason") or "").strip(),
    }


def _points(vod_id: str, rows: list[tuple[str, float, float]], answers: list) -> list[dict]:
    return [p for a in answers if isinstance(a, dict) and (p := _point(vod_id, rows, a))]


def find(vod_id: str, *, brain: Brain | None = None, force: bool = False) -> list[dict]:
    """Poängerna {vod_id, start_s, end_s, text, kind, score, reason}. Läser work/<vod>/poanger.json om den finns
    (utan anrop), annars ett anrop via Brain. force=True frågar igen."""
    if not VOD_ID.match(vod_id):
        raise ValueError(f"{vod_id!r} is not a VOD id.")
    settings = load_settings()
    folder: Path = settings.work_dir / vod_id
    cache = folder / "poanger.json"
    if cache.exists() and not force:
        return list(json.loads(cache.read_text(encoding="utf-8")))
    rows = sentences(
        json.loads((folder / "transcript.json").read_text(encoding="utf-8"))["segments"]
    )
    answer = _ask(rows, brain or Brain(settings, budget_from_settings(settings)))
    found = _points(vod_id, rows, answer.get("points") or [])
    cache.write_text(json.dumps(found, ensure_ascii=False, indent=2), encoding="utf-8")
    return found


def _ask(rows: list[tuple[str, float, float]], brain: Brain) -> dict:
    return brain.ask(
        purpose="poanger",
        model=MODEL,
        system=SYSTEM,
        content="\n".join(f"[{i}] ({start:.1f}) {text}" for i, (text, start, _) in enumerate(rows)),
        schema=SCHEMA,
        max_tokens=4000,
    )
