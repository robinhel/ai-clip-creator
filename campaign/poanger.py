"""Korta poänger: Sonnet läser transkriptet i fönster på 30 min och hittar självständiga poänger på 4-12 s (skämt med
tvist, pengatips, starka påståenden) som blir korta TJR-klipp. Svaret ger meningsindex, så start och slut ligger
alltid på hela meningar; sekunderna räknas ur orden. Sparas i work/<vod>/poanger.json.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from .brain import Brain
from .budget import budget_from_settings
from .config import Settings, load_settings

MODEL = "claude-sonnet-5-5"  # samma Sonnet som kampanjernas config (llm.model_anthropic)
WINDOW_S = (
    1800.0  # ett anrop per 30 min: långa videor ger fler poänger och anropet når inte tidsgränsen
)
OVERLAP_S = 60.0  # en poäng (högst 12 s) vid gränsen kommer med hel i ett av fönstren
PER_WINDOW = 20
MIN_S, MAX_S = 4.0, 12.0
KINDS = ("joke", "tip", "claim")
VOD_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
END = re.compile(r"[.!?]$")
# shortcut: ett enkelt ordfilter bakom regeln i prompten; uppgradera om Robin ser poänger som slinker igenom.
BANNED = re.compile(
    r"\b(stakes?|casinos?|slots?|slot machines?|gambl\w*|betting|bet on|poker|roulette|blackjack|"
    r"memecoins?|meme coins?|you should (buy|invest|sell)|buy bitcoin|put your money in|invest in|"
    r"financial advice|"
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
Return up to 20 points, the best first. For each: start = index of the first sentence, end = index of the last \
sentence (the same as start for one sentence), kind = joke, tip or claim, score = how likely it goes viral from \
0 to 100, reason = a few words on why."""

SCHEMA = {
    "type": "object",
    "properties": {
        "points": {
            "type": "array",
            "maxItems": PER_WINDOW,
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


def find(
    vod_id: str,
    *,
    brain: Brain | None = None,
    force: bool = False,
    settings: Settings | None = None,
) -> list[dict]:
    """Poängerna {vod_id, start_s, end_s, text, kind, score, reason}. Läser work/<vod>/poanger.json om den finns
    (utan anrop), annars ett anrop via Brain per fönster på 30 min. force=True frågar igen. En tom lista
    sparas inte, så nästa körning frågar igen. `settings` pekar ut work-mappen (förval: load_settings())."""
    if not VOD_ID.match(vod_id):
        raise ValueError(f"{vod_id!r} is not a VOD id.")
    settings = settings or load_settings()
    folder: Path = settings.work_dir / vod_id
    cache = folder / "poanger.json"
    if cache.exists() and not force:
        return list(json.loads(cache.read_text(encoding="utf-8")))
    rows = sentences(
        json.loads((folder / "transcript.json").read_text(encoding="utf-8"))["segments"]
    )
    brain = brain or Brain(settings, budget_from_settings(settings))
    found = _unique(
        p
        for window in _windows(rows)
        for p in _points(vod_id, rows, _ask(rows, window, brain).get("points") or [])
    )
    if found:
        cache.write_text(json.dumps(found, ensure_ascii=False, indent=2), encoding="utf-8")
    return found


def _windows(rows: list[tuple[str, float, float]]) -> list[list[int]]:
    """Radernas index per fönster på 30 min. Rader som börjar högst 60 s före gränsen kommer med i båda."""
    if not rows:
        return []
    out = []
    t = rows[0][1]
    while t <= rows[-1][1]:
        out.append([i for i, row in enumerate(rows) if t - OVERLAP_S <= row[1] < t + WINDOW_S])
        t += WINDOW_S
    return [w for w in out if w]


def _unique(points: Iterable[dict]) -> list[dict]:
    """Bästa först. En poäng som överlappar en bättre (samma poäng från två fönster) kommer inte med."""
    kept: list[dict] = []
    for p in sorted(points, key=lambda p: -p["score"]):
        if all(p["end_s"] <= k["start_s"] or p["start_s"] >= k["end_s"] for k in kept):
            kept.append(p)
    return kept


def _ask(rows: list[tuple[str, float, float]], window: list[int], brain: Brain) -> dict:
    return brain.ask(
        purpose="poanger",
        model=MODEL,
        system=SYSTEM,
        content="\n".join(f"[{i}] ({rows[i][1]:.1f}) {rows[i][0]}" for i in window),
        schema=SCHEMA,
        max_tokens=4000,
        force_tool=False,  # Sonnet 5.5 tar inte ett tvingat verktyg (brain.ask)
    )
