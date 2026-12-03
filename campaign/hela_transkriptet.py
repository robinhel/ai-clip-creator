"""Valet med hela transkriptet (KLIPP_SELECTION=full): Claude läser hela VOD:ens text i ett anrop och väljer
klippen själv, med kandidaterna som tips. Svaret blir samma PickResult-lista som select_clips ger, så att resten
av körningen inte ändras. Går att anropa fristående, till exempel från en mätare med sparad data."""

from __future__ import annotations

import logging
import math

from clipsmith.llm.base import ClipPick
from clipsmith.llm.prompts import _HEADLINE_BLOCK, _SCORED_HEAD, _STREAM_INTRO, _TRANSCRIPT_RULE
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.selection.selector import PickResult, _clamp_duration, _inside_video
from clipsmith.settings import ClipConfig

from .brain import Brain
from .chat import _words, place

log = logging.getLogger(__name__)

# Sonnet 5.5 tar 1M tokens, men ett längre transkript än så här (cirka 8 h stream) kostar mer än det ger:
# då används valet per kandidat.
MAX_TRANSCRIPT_TOKENS = 200_000
MAX_TOKENS = 16_000  # Sonnet 5.5 tänker först; listan med klipp ska inte klippas av

_INTRO = _STREAM_INTRO.replace(
    "You get one candidate moment: viewer and audio signals plus the transcript around it.\n"
    "Decide whether it works as a standalone clip of",
    "You get the whole transcript of one stream. Find every moment that works as a standalone clip of",
).replace("Reject (include: false)", "Leave out")

_NOTE = """\
You get the whole transcript of the stream, each line starting with its VOD second, and a list of candidate
moments that viewers and the audio marked. The candidates are hints: a moment without a candidate may also be
chosen, and a candidate may be left out. Choose at most {max_clips} clips. Clips must not overlap.

"""

_ANSWER = (
    _SCORED_HEAD.replace(
        "Respond ONLY with a valid JSON object matching this schema (no markdown, no extra text):\n",
        'Respond ONLY with JSON (no markdown, no extra text): {"clips": [<clip>, ...]}, an empty list when no '
        "moment works.\nEach clip is an object matching this schema:\n",
    )
    .replace("The transcript lines show offsets relative to the candidate center.",
             "Each transcript line starts with its VOD second.")
    .replace("- If include is false, still fill the times and title with a best estimate.\n", "")
)

SCHEMA = {
    "type": "object",
    "properties": {"clips": {"type": "array", "items": {"type": "object"}}},
    "required": ["clips"],
}


def system_prompt(instructions: str, max_clips: int = 20) -> str:
    """Kampanjens egna instruktioner, annars Twitch-introt, och sedan listsvaret med samma fält som ClipPick."""
    intro = f"{instructions.strip()}\n\n" if instructions.strip() else _INTRO
    return intro + _NOTE.format(max_clips=max_clips) + _ANSWER + _TRANSCRIPT_RULE + _HEADLINE_BLOCK


def transcript_lines(transcript: Transcript) -> str:
    """Transkriptet som rader "[start] text", samma form som chattsökningen skickar."""
    return "\n".join(f"[{s.start:.1f}] {s.text.strip()}" for s in transcript.segments if s.text.strip())


def _candidate_lines(candidates: list[CandidateMoment]) -> str:
    ranked = sorted(candidates, key=lambda c: c.score, reverse=True)
    return "\n".join(f"- t={c.t_center:.1f}s score {c.score:.1f}: {', '.join(c.sources)}" for c in ranked)


def _pick(item: object, words: list[dict], config: ClipConfig, video_end_s: float) -> ClipPick | None:
    """Ett klipp ur svaret, eller None när det är ogiltigt: inga tal, före början, efter VOD:ens slut eller
    slutet före början. Tiderna tas ur citaten när de hittas, och längden hålls inom min och max."""
    if not isinstance(item, dict) or item.get("include") is False:  # Claude kan lista ett nej
        return None
    try:
        pick = ClipPick.from_dict({**item, "include": True, "score": None})  # score: delbetygen summerade
    except (TypeError, ValueError):
        return None
    start, end = pick.start_offset_s, pick.end_offset_s
    if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end <= start:
        return None
    if video_end_s > 0 and start >= video_end_s:
        return None
    times = place(words, pick.start_quote, pick.end_quote, start, end)
    if times is not None:
        pick.start_offset_s, pick.end_offset_s = times
    return _clamp_duration(pick, config)


def _candidate(pick: ClipPick, candidates: list[CandidateMoment]) -> CandidateMoment:
    """Kandidaten inne i klippet, närmast mitten. Utan kandidat: en egen i mitten, så att picks.json ser ut som
    förut."""
    middle = (pick.start_offset_s + pick.end_offset_s) / 2
    inside = [c for c in candidates if pick.start_offset_s <= c.t_center <= pick.end_offset_s]
    if inside:
        return min(inside, key=lambda c: abs(c.t_center - middle))
    return CandidateMoment(t_center=round(middle, 3), score=0.0, sources=["full_transcript"], reasons=[])


def select_full(
    transcript: Transcript,
    candidates: list[CandidateMoment],
    brain: Brain,
    stream_context: str,
    config: ClipConfig,
    *,
    model: str,
    instructions: str = "",
    max_clips: int = 20,
    video_end_s: float = 0.0,
) -> list[PickResult] | None:
    """Ett anrop till Claude med hela transkriptet. None när transkriptet saknas eller är för långt: då ska
    anroparen välja per kandidat (select_clips). Fel från Claude och budgetspärren kastas vidare."""
    lines = transcript_lines(transcript)
    if not lines:
        log.info("Inget transkript: valet görs per kandidat (candidates)")
        return None
    content = (f"{stream_context}\n## Candidate moments\n{_candidate_lines(candidates) or '(none)'}\n\n"
               f"## Transcript\n{lines}\n\nRespond with JSON only.")
    tokens = len(content) // 4  # ungefär 4 tecken per token
    if tokens > MAX_TRANSCRIPT_TOKENS:
        log.warning("Transkriptet är för långt för ett anrop (cirka %d tokens, högst %d): valet görs per "
                    "kandidat (candidates)", tokens, MAX_TRANSCRIPT_TOKENS)
        return None
    answer = brain.ask(purpose="valja", model=model, system=system_prompt(instructions, max_clips),
                       content=content, schema=SCHEMA, max_tokens=MAX_TOKENS, force_tool=False)
    words = _words(transcript)
    picks = [p for item in answer.get("clips") or [] if (p := _pick(item, words, config, video_end_s))]
    kept: list[ClipPick] = []
    for pick in sorted(picks, key=lambda p: p.score, reverse=True):
        if len(kept) < max_clips and all(pick.end_offset_s <= k.start_offset_s or pick.start_offset_s >= k.end_offset_s
                                         for k in kept):
            kept.append(pick)
    kept.sort(key=lambda p: p.start_offset_s)
    results = [PickResult(candidate=_candidate(p, candidates), pick=p) for p in kept]
    log.info("Hela transkriptet: Claude gav %d klipp, %d används", len(answer.get("clips") or []), len(results))
    return _inside_video(results, video_end_s, config)
