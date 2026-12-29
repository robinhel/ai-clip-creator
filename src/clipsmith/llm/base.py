"""Shared types and Protocol for clip-picker LLM providers."""

from __future__ import annotations

import json
from dataclasses import InitVar, asdict, dataclass, field
from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol, Self, runtime_checkable

from ..models.candidates import CandidateMoment
from .prompts import (
    CLIP_PICK_JSON_SCHEMA,
    SYSTEM_PROMPT,
    build_candidate_prompt,
    build_stream_context,
)

__all__ = [
    "CLIP_PICK_JSON_SCHEMA",
    "SYSTEM_PROMPT",
    "ClipPick",
    "ClipPicker",
    "LLMUnavailable",
    "narrative_of",
    "subscores",
    "total",
    "build_candidate_prompt",
    "build_stream_context",
]


class LLMUnavailable(RuntimeError):
    """The LLM cannot answer (wrong key, down, overloaded). Stops the run instead of giving no clips."""


SUBSCORES = ("hook", "engagement", "value", "shareability")
STORY_PARTS = ("story", "payoff", "arc", "opening")  # nya fas 2; None when the answer had none
ARC_TYPES = (
    "underdog_comeback",
    "cocky_fail",
    "calm_chaos",
    "frustration_breakthrough",
    "expectation_shock",
    "none",
)


def _bounded(value: object, high: int) -> int:
    return min(max(round(float(value or 0)), 0), high)  # type: ignore[arg-type]


def _grade(value: object, high: int = 25) -> int:
    """A grade 0-high. One that is not a number becomes 0 instead of losing the candidate."""
    try:
        return _bounded(value, high)
    except (TypeError, ValueError, OverflowError):
        return 0


def narrative_of(d: Mapping) -> int | None:
    """The story grade: the weakest of hook, story and payoff. None when one of them is missing."""
    values = [d.get(key) for key in ("hook", "story", "payoff")]
    return None if None in values else min(_grade(v) for v in values)


def total(subscores: Mapping) -> int:
    """The score 0-100 from the part grades. The story grade (narrative_of) counts twice. Without all
    four new parts the score is the sum of the four old, as before."""
    g = {key: _grade(subscores.get(key)) for key in (*SUBSCORES, *STORY_PARTS)}
    if any(subscores.get(key) is None for key in STORY_PARTS):
        return sum(g[key] for key in SUBSCORES)
    rest = g["engagement"] + g["value"] + g["shareability"] + g["arc"]
    return round((2 * (narrative_of(g) or 0) + rest) * 100 / 150)


def subscores(d: Mapping) -> dict | None:
    """The part grades saved in clips.subscores and moments.subscores: the four old, the new parts the
    answer had, and narrative when hook, story and payoff are there. None when there is no grade at all."""
    grades: dict = {key: _grade(d.get(key)) for key in SUBSCORES}
    story = {key: _grade(d[key]) for key in STORY_PARTS if d.get(key) is not None}
    if story:
        grades |= story
        narrative = narrative_of(d)
        if narrative is not None:
            grades["narrative"] = narrative
        grades["arc_type"] = _arc_type(d.get("arc_type"))
    elif not any(grades.values()):
        return None
    return grades


def _arc_type(value: object) -> str:
    return value if isinstance(value, str) and value in ARC_TYPES else "none"


MAX_TAGS = 8
MAX_TAG_LEN = 30


def _tags(value: object) -> list[str]:
    """Claude's search terms, cleaned: lowercase, a comma is a space, no leading #, no duplicates, at most
    MAX_TAGS."""
    if not isinstance(value, list):
        return []
    cleaned = (
        " ".join(item.replace(",", " ").split()).lower().lstrip("#").strip()
        for item in value
        if isinstance(item, str)
    )
    # dict.fromkeys drops duplicates and keeps the order
    tags = [tag for tag in dict.fromkeys(cleaned) if 0 < len(tag) <= MAX_TAG_LEN]
    return tags[:MAX_TAGS]


def _options(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _headline(d: Mapping) -> str:
    """The saved or old headline, otherwise the first option: Claude's best, until campaign.fraga checks it."""
    options = _options(d.get("headlines"))
    return str(d.get("headline", options[0].get("headline") if options else "") or "")


def _seconds(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]


@dataclass
class ClipPick:
    include: bool
    start_offset_s: float
    end_offset_s: float
    title: str = ""
    reason: str = ""
    score: int = (
        0  # 0-100. v2: the subscores summed, then calibrated within the VOD. 0 for old answers.
    )
    format: str | None = None  # id of the campaign format the clip fits, when formats were given
    hook: int = 0  # 0-25 each (v2). 0 when the answer had none.
    engagement: int = 0
    value: int = 0
    shareability: int = 0
    payoff_start_s: float | None = None  # VOD seconds of the payoff, when Claude gave it
    payoff_end_s: float | None = None
    start_quote: str = ""  # the clip's first words as Claude quoted them (v2); the times are found from them
    end_quote: str = ""
    headline: str = ""  # the short line shown on screen (v2); empty means the title is used
    # Claude's options, each with question and answer, a quote (old answers: answer_s, VOD seconds). campaign.fraga picks one and empties it.
    headlines: list[dict] = field(default_factory=list)
    headline_warning: str = ""  # shown on the clip when no option opened a question
    # search terms for YouTube tags and title hashtags
    tags: list[str] = field(default_factory=list)
    story: int | None = None  # 0-25 each (nya fas 2). None when the answer had none.
    payoff: int | None = None
    arc: int | None = None
    opening: int | None = None
    arc_type: str = "none"
    if TYPE_CHECKING:

        @property
        def title_es(self) -> str: ...  # the old name of title; set as a property below the class

    else:
        title_es: InitVar[str] = ""  # the old name of title, still accepted by the constructor

    def __post_init__(self, title_es: str) -> None:  # type: ignore[override]
        self.title = self.title or title_es

    @property
    def narrative(self) -> int | None:
        """The story grade: the weakest of hook, story and payoff. None without story or payoff."""
        return narrative_of(vars(self))

    @property
    def duration_s(self) -> float:
        return self.end_offset_s - self.start_offset_s

    def to_dict(self) -> dict:
        # title_es too: api/worker.py and older tools still read it from picks.json
        return {**asdict(self), "title_es": self.title}

    @classmethod
    def from_dict(cls: type[Self], d: dict) -> Self:
        grades = {key: _grade(d.get(key)) for key in SUBSCORES}
        story = {key: None if d.get(key) is None else _grade(d[key]) for key in STORY_PARTS}
        score = d.get("score")  # a saved score is the calibrated one; keep it
        return cls(
            include=bool(d.get("include", False)),
            start_offset_s=float(d.get("start_offset_s", 0.0)),
            end_offset_s=float(d.get("end_offset_s", 0.0)),
            title=str(d.get("title") or d.get("title_es") or ""),
            reason=str(d.get("reason", "")),
            score=_grade(total(d) if score is None else score, 100),
            format=str(d["format"]) if d.get("format") else None,
            payoff_start_s=_seconds(d.get("payoff_start_s")),
            payoff_end_s=_seconds(d.get("payoff_end_s")),
            start_quote=str(d.get("start_quote") or ""),
            end_quote=str(d.get("end_quote") or ""),
            headline=_headline(d),
            headlines=_options(d.get("headlines")),
            headline_warning=str(d.get("headline_warning") or ""),
            tags=_tags(d.get("tags")),
            hook=grades["hook"],
            engagement=grades["engagement"],
            value=grades["value"],
            shareability=grades["shareability"],
            **story,
            arc_type=_arc_type(d.get("arc_type")),
        )

    @classmethod
    def from_json(cls: type[Self], text: str) -> Self:
        # Strip markdown code fences if the LLM wrapped in ```json...```
        text = text.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            text = "\n".join(line for line in lines if not line.startswith("```")).strip()
        # Text after the JSON object (a short explanation) is ignored.
        start = text.find("{")
        obj, _ = json.JSONDecoder().raw_decode(text, max(start, 0))
        return cls.from_dict(obj)


@runtime_checkable
class ClipPicker(Protocol):
    def pick(
        self,
        transcript_window: str,
        candidate: CandidateMoment,
        stream_context: str,
    ) -> ClipPick | None:
        """Evaluate one candidate moment.

        Returns ClipPick with include=True if clip-worthy, include=False to skip,
        or None if the provider failed (caller should treat as skip).
        """
        ...


# Read access under the old name, set after @dataclass so the constructor still takes title_es=.
ClipPick.title_es = property(lambda self: self.title)  # type: ignore[method-assign,assignment,misc]
