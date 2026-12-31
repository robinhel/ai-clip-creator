"""Punkt 11: Claude läser hela transkriptet i ett anrop och väljer klippen. Påhittad Brain: inga riktiga anrop."""

from __future__ import annotations

import logging

import pytest

from campaign import hela_transkriptet as full
from campaign.budget import BudgetExceeded
from campaign.config import load_settings
from clipsmith.config.models import AppConfig, LLMConfig
from clipsmith.llm.prompts import _SCORED_HEAD, _STREAM_INTRO, HEADLINE_RULES
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Segment, Transcript, Word
from clipsmith.selection.selector import PickResult
from clipsmith.settings import ClipConfig

from .test_natt_korning import FakePicker, _make, _yes, vod  # noqa: F401  (fixture)

CONFIG = AppConfig(clip=ClipConfig(min_seconds=15, max_seconds=45), llm=LLMConfig(model_anthropic="claude-sonnet-5-5"))


def _transcript(end: int = 600) -> Transcript:
    segments = []
    for t in range(0, end, 5):
        names = [f"alpha{t}", f"beta{t}", f"gamma{t}"]
        words = [Word(t + i * 1.5, t + i * 1.5 + 1.5, name, 1.0) for i, name in enumerate(names)]
        segments.append(Segment(start=float(t), end=t + 4.5, text=" ".join(names), words=words))
    return Transcript("123", "en", segments)


def _clip(start: float, end: float, **fields) -> dict:
    return {"start_offset_s": start, "end_offset_s": end, "title": "Big play", "headline": "no way",
            "reason": "Hype.", "hook": 20, "engagement": 15, "value": 10, "shareability": 5, **fields}


class FakeBrain:
    def __init__(self, clips: list[dict], answer: dict | None = None, error: Exception | None = None):
        self.answer = {"clips": clips} if answer is None else answer
        self.error = error
        self.calls: list[dict] = []
        self.last_usd = 0.0

    def ask(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.answer


def _select(clips: list[dict], candidates=None, transcript=None, answer=None, error=None, **kwargs):
    brain = FakeBrain(clips, answer, error)
    picks = full.select_full(transcript or _transcript(), candidates or [], brain, "Stream context:\nChannel: timmy\n",
                             CONFIG, **kwargs)
    return picks, brain


def test_one_call_with_the_whole_transcript_gives_picks_with_times_from_the_quotes() -> None:
    picks, brain = _select([_clip(99, 131, start_quote="alpha100 beta100", end_quote="beta130 gamma130")])
    assert len(brain.calls) == 1
    assert len(picks) == 1 and isinstance(picks[0], PickResult)
    pick = picks[0].pick
    assert (pick.start_offset_s, pick.end_offset_s) == (100.0, 134.5)
    assert pick.include and pick.score == 50 and pick.headline == "no way" and pick.title == "Big play"


def test_the_call_goes_via_brain_with_the_selection_budget_and_room_to_think() -> None:
    candidate = CandidateMoment(t_center=120.0, score=33.0, sources=["chat_density"], reasons=["long text"])
    _, brain = _select([], candidates=[candidate])
    call = brain.calls[0]
    assert call["purpose"] == "valja" and call["model"] == "claude-sonnet-5-5"
    assert call["max_tokens"] >= 8000 and call["force_tool"] is False
    assert "[100.0] alpha100 beta100 gamma100" in call["content"]
    assert "Channel: timmy" in call["content"]
    assert "t=120.0s" in call["content"] and "chat_density" in call["content"]


def test_the_prompt_keeps_the_headline_rules_and_says_the_times_are_vod_seconds() -> None:
    system = full.system_prompt("")
    assert HEADLINE_RULES in system
    assert "relative to the candidate center" not in system
    assert "one candidate" not in system.lower() and "include is false" not in system
    assert '{"clips": [<clip>, ...]}' in system and "Leave out dead air" in system
    own = full.system_prompt("You select moments from Blizzard video.")
    assert own.startswith("You select moments from Blizzard video.") and HEADLINE_RULES in own


@pytest.mark.parametrize("bad", [
    _clip(700, 730),  # efter VOD:ens slut
    _clip(130, 120),  # slutet före början
    _clip(-5, 20),  # före början
    _clip("x", 20),  # inget tal
    _clip(100, 130, include=False),  # Claudes nej
])
def test_invalid_clips_are_dropped(bad) -> None:
    picks, _ = _select([bad, _clip(200, 230)], video_end_s=600.0)
    assert [p.pick.start_offset_s for p in picks] == [200.0]


def test_the_prompt_replacements_took() -> None:
    # Ändras texten i clipsmiths prompts.py gör replace inget, tyst. Det här testet säger till.
    old_intro = "You get one candidate moment: viewer and audio signals plus the transcript around it."
    assert old_intro in _STREAM_INTRO and old_intro not in full._INTRO
    assert "You get the whole transcript of one stream." in full._INTRO
    assert "Reject (include: false)" in _STREAM_INTRO and "Reject (include: false)" not in full._INTRO
    for old in ("Respond ONLY with a valid JSON object matching this schema",
                "The transcript lines show offsets relative to the candidate center.",
                "- If include is false, still fill the times and title with a best estimate. Leave headlines empty."):
        assert old in _SCORED_HEAD and old not in full._ANSWER
    assert '{"clips": [<clip>, ...]}' in full._ANSWER and "Each transcript line starts with its VOD second." in full._ANSWER


def test_the_length_follows_min_and_max_from_the_config() -> None:
    picks, _ = _select([_clip(100, 103), _clip(300, 400)])
    assert [p.pick.duration_s for p in picks] == [15.0, 45.0]


def test_an_overlapping_clip_with_lower_score_is_dropped() -> None:
    picks, _ = _select([_clip(100, 130, hook=5), _clip(110, 140, hook=25), _clip(300, 330)])
    assert sorted(p.pick.start_offset_s for p in picks) == [110.0, 300.0]


def test_at_most_max_clips_with_the_highest_scores() -> None:
    clips = [_clip(t, t + 20, hook=t // 50) for t in (50, 100, 150, 200)]
    picks, _ = _select(clips, max_clips=2)
    assert sorted(p.pick.start_offset_s for p in picks) == [150.0, 200.0]


def test_a_pick_gets_the_candidate_inside_it_or_its_own_candidate() -> None:
    inside = CandidateMoment(t_center=115.0, score=40.0, sources=["chat_density"], reasons=[])
    picks, _ = _select([_clip(100, 130), _clip(300, 330)], candidates=[inside])
    by_start = {p.pick.start_offset_s: p.candidate for p in picks}
    assert by_start[100.0] is inside
    assert by_start[300.0].sources == ["full_transcript"] and by_start[300.0].t_center == 315.0


def test_a_too_long_transcript_gives_none_without_a_call_and_a_line_in_the_log(monkeypatch, caplog) -> None:
    monkeypatch.setattr(full, "MAX_TRANSCRIPT_TOKENS", 100)
    with caplog.at_level(logging.WARNING, logger=full.__name__):
        picks, brain = _select([_clip(100, 130)])
    assert picks is None and brain.calls == []
    assert "candidates" in caplog.text


def test_clips_moved_inside_the_video_do_not_overlap() -> None:
    # Klippet vid slutet flyttas bakåt till 585-600 och krockar då med 570-595, som har högre poäng.
    picks, _ = _select([_clip(570, 595, hook=25), _clip(598, 620, hook=5)], video_end_s=600.0)
    assert [(p.pick.start_offset_s, p.pick.end_offset_s) for p in picks] == [(570.0, 595.0)]


def test_an_empty_transcript_gives_none_without_a_call() -> None:
    picks, brain = _select([_clip(100, 130)], transcript=Transcript("123", "en", []))
    assert picks is None and brain.calls == []


def test_the_budget_stop_is_raised() -> None:
    with pytest.raises(BudgetExceeded):
        _select([], error=BudgetExceeded("taket"))


@pytest.mark.parametrize("answer, error", [
    (None, RuntimeError("Claude svarade utan strukturerat svar.")),  # tomt svar eller trasig JSON
    ({}, None),  # clips saknas
    ({"clips": "x"}, None),  # fel typ
    ({"clips": None}, None),
    ({"clips": ["x", _clip(700, 730)]}, None),  # bara ogiltiga klipp
])
def test_a_broken_answer_gives_none_so_the_run_chooses_per_candidate(answer, error) -> None:
    picks, brain = _select([], answer=answer, error=error, video_end_s=600.0)
    assert picks is None and len(brain.calls) == 1


def test_an_empty_list_is_claudes_answer_and_gives_no_clips() -> None:
    picks, _ = _select([])
    assert picks == []


def test_klipp_selection_is_candidates_by_default_and_full_when_set(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("KLIPP_SELECTION", raising=False)
    assert load_settings(tmp_path).selection == "candidates"
    monkeypatch.setenv("KLIPP_SELECTION", "full")
    assert load_settings(tmp_path).selection == "full"
    monkeypatch.setenv("KLIPP_SELECTION", "allt")
    assert load_settings(tmp_path).selection == "candidates"


# ---------- i körningen ----------


def test_the_run_uses_the_whole_transcript_when_klipp_selection_is_full(settings, vod, monkeypatch) -> None:  # noqa: F811
    settings.selection = "full"
    vod.picker = FakePicker([])
    seen = {}

    def select_full(transcript, candidates, brain, context, config, **kwargs):
        seen.update(candidates=candidates, context=context, config=config)
        return [PickResult(candidate=candidates[0], pick=_yes("clutch"))]

    monkeypatch.setattr(full, "select_full", select_full)
    _make(settings, vod)
    assert len(seen["candidates"]) == 2 and "VOD title" in seen["context"]
    assert seen["config"].llm.model_anthropic == "claude-sonnet-5-5" and seen["config"].clip.max_seconds == 45
    assert vod.picker.contexts == []  # inget anrop per kandidat
    assert vod.finish is not None


def test_a_too_long_transcript_falls_back_to_one_call_per_candidate(settings, vod, monkeypatch) -> None:  # noqa: F811
    settings.selection = "full"
    vod.picker = FakePicker([_yes("clutch"), _yes(start=400)])
    monkeypatch.setattr(full, "select_full", lambda *a, **k: None)
    _make(settings, vod)
    assert len(vod.picker.contexts) == 2
