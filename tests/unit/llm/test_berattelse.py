"""Nya fas 2: berättelsebetyget i urvalet (krav B1-B6). Påhittad Claude, inga riktiga anrop."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from clipsmith.llm.base import ClipPick, subscores, total
from clipsmith.llm.prompts import HEADLINE_RULES, RANK_PROMPT, SCORED_ANSWER_FORMAT
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Segment, Transcript
from clipsmith.selection.selector import PickResult, _calibrate

pytestmark = pytest.mark.unit

OLD = {"hook": 20, "engagement": 15, "value": 10, "shareability": 12}
NEW = {**OLD, "story": 18, "payoff": 14, "arc": 16, "opening": 9, "arc_type": "cocky_fail"}


def _pick(answer: dict) -> ClipPick:
    return ClipPick.from_dict({"include": True, "start_offset_s": 10, "end_offset_s": 30, **answer})


# ---------- B1 ----------


def test_from_dict_reads_the_new_parts_and_the_arc_type() -> None:
    pick = _pick(NEW)
    assert (pick.story, pick.payoff, pick.arc, pick.opening) == (18, 14, 16, 9)
    assert pick.arc_type == "cocky_fail"


@pytest.mark.parametrize(("given", "expected"), [("abc", 0), (-3, 0), (40, 25), (12.6, 13)])
def test_a_wrong_new_part_becomes_0_to_25(given: object, expected: int) -> None:
    assert _pick({**NEW, "story": given}).story == expected


@pytest.mark.parametrize("given", ["villain_arc", "", None, 5])
def test_an_unknown_arc_type_becomes_none(given: object) -> None:
    assert _pick({**NEW, "arc_type": given}).arc_type == "none"


def test_an_old_answer_has_no_new_parts() -> None:
    pick = _pick(OLD)
    assert pick.story is None and pick.opening is None and pick.arc_type == "none"
    # null is read as missing: an old pick in picks.json has "story": null and keeps the old score
    assert _pick({**OLD, "story": None}).story is None


# ---------- B2 ----------


def test_narrative_is_the_lowest_of_hook_story_and_payoff() -> None:
    assert _pick(NEW).narrative == 14
    assert _pick({**NEW, "hook": 5}).narrative == 5
    assert _pick({**NEW, "story": 3}).narrative == 3


# ---------- B3 ----------


def test_total_uses_the_new_formula() -> None:
    # (2 * 14 + 15 + 10 + 12 + 16) * 100 / 150 = 81 * 100 / 150 = 54
    assert total(NEW) == 54
    assert (
        total(
            {
                key: 25
                for key in ("hook", "engagement", "value", "shareability", "story", "payoff", "arc")
            }
        )
        == 100
    )


def test_total_without_the_new_keys_is_the_sum_of_the_four_old() -> None:
    assert total(OLD) == 57


def test_a_new_part_with_value_0_still_uses_the_new_formula() -> None:
    zero = {**OLD, "story": 0, "payoff": 0, "arc": 0, "opening": 0}
    assert total(zero) == round((15 + 10 + 12) * 100 / 150)


def test_from_dict_scores_with_total_and_keeps_a_saved_score() -> None:
    assert _pick(NEW).score == 54
    assert _pick(OLD).score == 57
    assert _pick({**NEW, "score": 77}).score == 77


def test_the_new_parts_survive_picks_json() -> None:
    pick = _pick(NEW)
    again = ClipPick.from_dict(pick.to_dict())
    assert (again.story, again.payoff, again.arc, again.opening, again.arc_type) == (
        18,
        14,
        16,
        9,
        "cocky_fail",
    )
    assert ClipPick.from_dict(_pick(OLD).to_dict()).story is None


# ---------- subscores, samma nycklar överallt (B8 i klipploggen) ----------


def test_subscores_has_the_old_four_and_the_new_parts_when_given() -> None:
    assert subscores(_pick(OLD).to_dict()) == OLD
    assert subscores(_pick(NEW).to_dict()) == {
        **OLD,
        "story": 18,
        "payoff": 14,
        "arc": 16,
        "opening": 9,
        "narrative": 14,
        "arc_type": "cocky_fail",
    }


def test_subscores_is_none_without_any_grade() -> None:
    assert subscores(_pick({}).to_dict()) is None


def test_total_of_the_saved_subscores_is_the_same() -> None:
    assert total(subscores(_pick(NEW).to_dict()) or {}) == 54


# ---------- B4 ----------


@pytest.mark.parametrize("field", ['"story"', '"payoff"', '"arc"', '"opening"', '"arc_type"'])
def test_the_answer_format_asks_for_the_new_parts(field: str) -> None:
    assert field in SCORED_ANSWER_FORMAT


def test_the_answer_format_lists_every_arc_type_and_the_rules() -> None:
    for arc in (
        "underdog_comeback",
        "cocky_fail",
        "calm_chaos",
        "frustration_breakthrough",
        "expectation_shock",
    ):
        assert arc in SCORED_ANSWER_FORMAT
    text = SCORED_ANSWER_FORMAT.lower()
    assert "before state" in text and "within 2 seconds" in text and "first 3 seconds" in text


# ---------- B5 ----------


def test_headline_rules_show_the_before_state_or_tease_the_after_state() -> None:
    assert "before state" in HEADLINE_RULES and "after state" in HEADLINE_RULES
    assert "{" not in HEADLINE_RULES and "}" not in HEADLINE_RULES


def test_rank_prompt_weighs_the_story_most_and_no_payoff_stays_under_40() -> None:
    assert "story" in RANK_PROMPT.lower() and "under 40" in RANK_PROMPT


# ---------- B6 ----------


def test_the_calibration_line_shows_narrative_arc_and_opening() -> None:
    lines: list[list[str]] = []

    def rank(given, context):
        lines.append(given)
        return [60, 50]

    transcript = Transcript(
        video_id="v",
        language="en",
        segments=[Segment(start=10, end=30, text="here we go", words=[])],
    )
    picks = [
        PickResult(
            candidate=CandidateMoment(t_center=20, score=1.0, sources=[], reasons=[]), pick=p
        )
        for p in (_pick(NEW), _pick(OLD))
    ]
    _calibrate(picks, transcript, SimpleNamespace(rank=rank), "ctx")
    assert "narrative 14, arc 16, opening 9" in lines[0][0]
    assert "narrative" not in lines[0][1]  # gamla svar: samma rad som förut
    assert [r.pick.score for r in picks] == [60, 50]


# ---------- fixrunda 1: delsvar (beslut 28) ----------

PARTIAL = {**OLD, "arc": 20, "opening": 15}  # arc och opening men ingen story


def test_a_partial_answer_gives_the_old_sum() -> None:
    assert total(PARTIAL) == 57
    assert total({**OLD, "story": 18, "payoff": 14}) == 57
    assert _pick(PARTIAL).score == 57


def test_narrative_needs_hook_story_and_payoff() -> None:
    assert _pick(PARTIAL).narrative is None
    assert "narrative" not in (subscores(PARTIAL) or {})
    assert subscores({**OLD, "story": 18, "payoff": 14}) == {
        **OLD,
        "story": 18,
        "payoff": 14,
        "narrative": 14,
        "arc_type": "none",
    }


def test_the_calibration_line_shows_only_the_parts_that_are_there() -> None:
    lines: list[list[str]] = []

    def rank(given, context):
        lines.append(given)
        return [60, 50]

    transcript = Transcript(
        video_id="v",
        language="en",
        segments=[Segment(start=10, end=30, text="here we go", words=[])],
    )
    picks = [
        PickResult(
            candidate=CandidateMoment(t_center=20, score=1.0, sources=[], reasons=[]), pick=p
        )
        for p in (_pick(PARTIAL), _pick({**OLD, "story": 18, "payoff": 14}))
    ]
    _calibrate(picks, transcript, SimpleNamespace(rank=rank), "ctx")
    assert "arc 20, opening 15" in lines[0][0] and "narrative" not in lines[0][0]
    assert "narrative 14" in lines[0][1] and "None" not in lines[0][1]
