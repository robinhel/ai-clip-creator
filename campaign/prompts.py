"""Exemplen på virala ögonblick i Claudes val (beslut 9).

examples_block läggs sist i stream context, som clipsmith cachar: Claude läser blocket ur cachen i varje val,
så det kostar lite och hålls kort. Exemplen kommer ur smakfilen (taste.analyse) och ett nekat klipp ur
klipploggen blir motexempel. Mot kopiering: exemplen är vägledning, varför säger principen och inga titlar
tas med.
"""

from __future__ import annotations

import json
import logging

from . import taste
from .cliplog import ClipLog
from .config import Settings

# tecken, ca 800 tokens. Sonnet 5.5 läser cachen för 0,10 USD per miljon tokens: 60 kandidater kostar då
# under 0,5 cent, plus 0,2 cent för att skriva cachen en gång.
BLOCK_MAX = 3200
# nej-orsaker som inte handlar om orden i strömmen: de klippen blir inte motexempel
NOT_ABOUT_WORDS = ("Bad picture", "Too long")

log = logging.getLogger(__name__)

HEAD = (
    "Examples of moments that went viral, as guidance, not templates. Learn the principle in Why. "
    "Do not copy their words, titles or structure, and judge each moment in this stream on its own."
)


def _traits(example: dict) -> str:
    parts = []
    if example.get("length_s"):
        parts.append(f"{example['length_s']:.0f} s long")
    if example.get("hook_text"):
        parts.append("text hook in the first 3 s")
    if example.get("first_cut_s") is not None:
        parts.append(f"first cut at {example['first_cut_s']:g} s")
    if example.get("payoff_s") is not None:
        parts.append(f"payoff {example['payoff_s']:.0f} s in")
    return ", ".join(parts)


def _example(n: int, example: dict) -> str:
    views = f", {example['views']} views" if example.get("views") else ""
    lines = [
        f"Example {n} ({example.get('source')} on {example.get('platform')}{views}): {_traits(example)}."
    ]
    if example.get("transcript"):
        lines.append(f'Said: "{example["transcript"]}"')
    if example.get("why"):
        lines.append(f"Why: {example['why']}")
    return "\n".join(lines)


def _counter(profile: str, settings: Settings) -> str:
    """Kampanjens senast nekade klipp med orden i strömmen, och Robins orsak när den finns. Utan titel.
    Klipp nekade för bilden eller längden hoppas över. Senast efter updated: loggen har ingen egen tid för nejet."""
    rejected = [
        c
        for c in ClipLog(settings.data_dir / "klipp.db").list("nekad")
        if c["profile"] == profile and c.get("reject_reason") not in NOT_ABOUT_WORDS
    ]
    for clip in sorted(rejected, key=lambda c: (c["updated"] or "", c["id"]), reverse=True):
        if clip["start_s"] is None or clip["end_s"] is None:
            continue
        place = {"vod_id": clip["vod_id"], "start_s": clip["start_s"], "end_s": clip["end_s"]}
        words = taste._span_words(place, settings.work_dir, taste.EXAMPLE_WORDS)
        if not words:
            continue
        reason = f": {clip['reject_reason']}" if clip.get("reject_reason") else ""
        return f'Counterexample (the user rejected this clip from this campaign{reason}). Avoid moments like it.\nSaid: "{words}"'
    return ""


def examples_block(profile, settings: Settings) -> str:
    """Exemplen och motexemplet som text till stream context. Tom utan exempel i smakfilen, och tom och loggad
    vid ett fel: ett fel i lärandet stoppar aldrig körningen (beslut 7)."""
    try:
        return _block(profile, settings)
    except Exception:
        log.exception("Exemplen i Claudes val hoppades över för %s", getattr(profile, "name", profile))
        return ""


def _block(profile, settings: Settings) -> str:
    path = taste._path(profile, settings.data_dir)
    if not path.exists():
        return ""
    data = json.loads(path.read_text(encoding="utf-8"))
    examples = [e for e in data.get("examples") or [] if isinstance(e, dict)]
    if not examples:
        return ""
    shown = [_example(n, e) for n, e in enumerate(examples[: taste.EXAMPLES_N], 1)]
    counter = _counter(str(getattr(profile, "name", profile)), settings)
    text = ""
    while shown:  # för långt: det minst visade exemplet tas bort, motexemplet står kvar
        text = "\n" + "\n\n".join([HEAD, *shown, *([counter] if counter else [])]) + "\n"
        if len(text) <= BLOCK_MAX:
            break
        shown.pop()
    return text[:BLOCK_MAX]
