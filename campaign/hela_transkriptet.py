"""Valet med hela transkriptet (KLIPP_SELECTION=full): Claude läser hela VOD:ens text i ett anrop och väljer
klippen själv, med kandidaterna som tips. Svaret blir samma PickResult-lista som select_clips ger, så att resten
av körningen inte ändras. Går att anropa fristående, till exempel från en mätare med sparad data."""

from __future__ import annotations

import logging
import math

from clipsmith.config.models import AppConfig
from clipsmith.llm.base import ClipPick
from clipsmith.llm.prompts import _HEADLINE_BLOCK, _SCORED_HEAD, _STREAM_INTRO, _TRANSCRIPT_RULE
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.selection.selector import PickResult, _clamp_duration, _inside_video
from clipsmith.settings import ClipConfig

from .brain import Brain
from .budget import BudgetExceeded
from .chat import _words, place

log = logging.getLogger(__name__)

# Sonnet 5.5 tar 1M tokens, men ett längre transkript än så här (cirka 8 h stream, grov uppskattning, inte
# mätt) kostar mer än det ger: då används valet per kandidat.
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
    .replace("- If include is false, still fill the times and title with a best estimate. Leave headlines empty.\n", "")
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


def _valid(start: float, end: float, video_end_s: float) -> bool:
    """Tal, inte före början, slutet efter början och början före VOD:ens slut (0 = okänt slut)."""
    inside = video_end_s <= 0 or start < video_end_s
    return math.isfinite(start) and math.isfinite(end) and 0 <= start < end and inside


def _pick(item: object, words: list[dict], config: ClipConfig, video_end_s: float) -> ClipPick | None:
    """Ett klipp ur svaret, eller None när det är ogiltigt. Tiderna tas ur citaten när de hittas, och längden
    hålls inom min och max."""
    if not isinstance(item, dict) or item.get("include") is False:  # Claude kan lista ett nej
        return None
    try:
        pick = ClipPick.from_dict({**item, "include": True, "score": None})  # score: räknas med total()
    except (TypeError, ValueError):
        return None
    if not _valid(pick.start_offset_s, pick.end_offset_s, video_end_s):
        return None
    times = place(words, pick.start_quote, pick.end_quote, pick.start_offset_s, pick.end_offset_s)
    if times is not None:
        pick.start_offset_s, pick.end_offset_s = times
    return _clamp_duration(pick, config)


def _apart(pick: ClipPick, other: ClipPick) -> bool:
    return pick.end_offset_s <= other.start_offset_s or pick.start_offset_s >= other.end_offset_s


def _best(results: list[PickResult], max_clips: int) -> list[PickResult]:
    """De högst max_clips bästa klippen som inte överlappar ett bättre, i tidsordning."""
    kept: list[PickResult] = []
    for result in sorted(results, key=lambda r: r.pick.score, reverse=True):
        if len(kept) < max_clips and all(_apart(result.pick, k.pick) for k in kept):
            kept.append(result)
    return sorted(kept, key=lambda r: r.pick.start_offset_s)


def _candidate(pick: ClipPick, candidates: list[CandidateMoment]) -> CandidateMoment:
    """Kandidaten inne i klippet, närmast mitten. Utan kandidat: en egen i mitten, så att picks.json ser ut som
    förut."""
    middle = (pick.start_offset_s + pick.end_offset_s) / 2
    inside = [c for c in candidates if pick.start_offset_s <= c.t_center <= pick.end_offset_s]
    if inside:
        return min(inside, key=lambda c: abs(c.t_center - middle))
    return CandidateMoment(t_center=round(middle, 3), score=0.0, sources=["full_transcript"], reasons=[])


def _content(transcript: Transcript, candidates: list[CandidateMoment], stream_context: str) -> str | None:
    """Användarmeddelandet, eller None när transkriptet saknas eller är för långt för ett anrop."""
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
    return content


def select_full(
    transcript: Transcript,
    candidates: list[CandidateMoment],
    brain: Brain,
    stream_context: str,
    config: AppConfig,
    *,
    max_clips: int = 20,
    video_end_s: float = 0.0,
) -> list[PickResult] | None:
    """Ett anrop till Claude med hela transkriptet, med kampanjens clipsmith-config (clip: längderna,
    llm: modellen och instruktionerna). None när transkriptet saknas eller är för långt, eller när Claudes svar
    är trasigt: då ska anroparen välja per kandidat (select_clips). Budgetspärren kastas vidare."""
    content = _content(transcript, candidates, stream_context)
    if content is None:
        return None
    clips = _ask(brain, config, content, max_clips)
    if clips is None:
        return None
    words = _words(transcript)
    picks = [p for item in clips if (p := _pick(item, words, config.clip, video_end_s))]
    if clips and not picks:
        log.warning("Inget av Claudes %d klipp var giltigt: valet görs per kandidat (candidates)", len(clips))
        return None
    # _inside_video före _best: den kan flytta början bakåt, och _best ska se de flyttade tiderna
    moved = _inside_video([PickResult(candidate=_candidate(p, candidates), pick=p) for p in picks],
                          video_end_s, config.clip)
    results = _best(moved, max_clips)
    log.info("Hela transkriptet: Claude gav %d klipp, %d används", len(clips), len(results))
    return results


def _ask(brain: Brain, config: AppConfig, content: str, max_clips: int) -> list | None:
    """Claudes lista med klipp, eller None när svaret är trasigt. Budgetspärren kastas vidare."""
    try:
        answer = brain.ask(purpose="valja", model=config.llm.model_anthropic,
                           system=system_prompt(config.llm.instructions, max_clips), content=content,
                           schema=SCHEMA, max_tokens=MAX_TOKENS, force_tool=False)
    except BudgetExceeded:
        raise
    except RuntimeError as exc:
        log.warning("Claude svarade inte med en lista (%s): valet görs per kandidat (candidates)", exc)
        return None
    clips = answer.get("clips")
    if not isinstance(clips, list):
        log.warning("Claudes svar saknar en lista med klipp: valet görs per kandidat (candidates)")
        return None
    return clips
