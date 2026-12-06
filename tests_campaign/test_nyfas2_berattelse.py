"""Nya fas 2: svag start sänker poängen (B7), nya delbetyg i klipploggen (B8) och viralpoang (B9).
Påhittad Claude: inga riktiga anrop."""

from __future__ import annotations

import json
import shutil

import pytest

from campaign import berattelse, viralpoang
from campaign import hela_transkriptet as full
from campaign.brain import Brain
from campaign.cliplog import ClipLog
from campaign.moments import Moments
from campaign.workflow import load_picks
from clipsmith.llm.base import ClipPick
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.selection.selector import PickResult

from .conftest import PAKET, FakeClient, set_profile
from .test_natt_korning import FakePicker, _make, _no, vod  # noqa: F401  (fixture)

NEW = {
    "hook": 20,
    "engagement": 15,
    "value": 10,
    "shareability": 12,
    "story": 18,
    "payoff": 14,
    "arc": 16,
    "opening": 9,
    "arc_type": "calm_chaos",
}


def _pick(opening: int | None = 5, payoff_at: float | None = None, score: int = 80) -> ClipPick:
    pick = ClipPick(
        include=True,
        start_offset_s=100.0,
        end_offset_s=120.0,
        title="Big play",
        reason="Hype.",
        score=score,
        opening=opening,
    )
    if payoff_at is not None:  # payoff minst 3 s in: klippet kan få cold open
        pick.payoff_start_s, pick.payoff_end_s = payoff_at, payoff_at + 2.0
    return pick


def _result(pick: ClipPick) -> PickResult:
    return PickResult(
        candidate=CandidateMoment(t_center=110.0, score=1.0, sources=["chat"], reasons=[]),
        pick=pick,
    )


# ---------- B7 ----------


def test_a_weak_start_without_cold_open_loses_10_and_says_weak_start() -> None:
    picks = [_result(_pick())]
    berattelse.weak_start(picks, cold_open=True)
    assert picks[0].pick.score == 70 and picks[0].pick.reason == "Hype. Weak start."


def test_a_weak_start_with_cold_open_is_unchanged() -> None:
    picks = [_result(_pick(payoff_at=110.0))]
    berattelse.weak_start(picks, cold_open=True)
    assert picks[0].pick.score == 80 and picks[0].pick.reason == "Hype."


def test_cold_open_turned_off_lowers_also_a_clip_with_a_payoff() -> None:
    picks = [_result(_pick(payoff_at=110.0))]
    berattelse.weak_start(picks, cold_open=False)
    assert picks[0].pick.score == 70


@pytest.mark.parametrize("opening", [12, 20, None])
def test_an_opening_from_12_or_an_old_answer_is_unchanged(opening) -> None:
    picks = [_result(_pick(opening=opening))]
    berattelse.weak_start(picks, cold_open=True)
    assert picks[0].pick.score == 80 and "Weak start" not in picks[0].pick.reason


def test_the_score_never_goes_below_0() -> None:
    picks = [_result(_pick(score=4))]
    berattelse.weak_start(picks, cold_open=True)
    assert picks[0].pick.score == 0


def _saved(settings) -> dict:
    saved = json.loads(
        (settings.out_dir / "123" / "run_7" / "picks.json").read_text(encoding="utf-8")
    )
    return saved[0]["pick"]


def test_the_run_lowers_a_weak_start_when_choosing_per_candidate(settings, vod) -> None:  # noqa: F811
    vod.picker = FakePicker([_pick(), _no()])
    _make(settings, vod)
    pick = _saved(settings)
    assert pick["score"] == 70 and pick["reason"].endswith("Weak start.")


def test_the_run_lowers_a_weak_start_with_the_whole_transcript(settings, vod, monkeypatch) -> None:  # noqa: F811
    settings.selection = "full"
    vod.picker = FakePicker([])
    monkeypatch.setattr(
        full,
        "select_full",
        lambda transcript, candidates, *a, **k: [PickResult(candidate=candidates[0], pick=_pick())],
    )
    _make(settings, vod)
    pick = _saved(settings)
    assert pick["score"] == 70 and pick["reason"].endswith("Weak start.")


# ---------- B8 ----------


def test_load_picks_brings_the_new_parts_to_the_cliplog(tmp_path) -> None:
    picks = tmp_path / "picks.json"
    pick = ClipPick.from_dict({"include": True, "start_offset_s": 1, "end_offset_s": 20, **NEW})
    picks.write_text(json.dumps([{"candidate": {}, "pick": pick.to_dict()}]), encoding="utf-8")
    assert load_picks(picks)[0]["subscores"] == {**NEW, "narrative": 14}


def test_moments_save_the_new_parts(settings) -> None:
    pick = ClipPick.from_dict({"include": True, "start_offset_s": 100, "end_offset_s": 120, **NEW})
    transcript = Transcript(video_id="123", language="en", segments=[])
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    moments = Moments(settings.data_dir / "klipp.db")
    moments.add(9, "123", [_result(pick)], transcript)
    assert json.loads(moments.of_run(9)[0]["subscores"]) == {**NEW, "narrative": 14}


# ---------- B9 ----------


def test_viralpoang_asks_for_the_same_parts() -> None:
    for part in ("story", "payoff", "arc", "opening", "arc_type"):
        assert part in viralpoang.SCHEMA["properties"] and part in viralpoang.SCHEMA["required"]
        assert part in viralpoang.SYSTEM


def test_viralpoang_scores_with_total(settings, budget) -> None:
    (settings.root / "smak").mkdir()
    shutil.copy(PAKET / "smak" / "gta.md", settings.root / "smak" / "gta.md")
    set_profile(settings, style="gta")
    folder = settings.work_dir / "123"
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(
        json.dumps(
            {
                "segments": [
                    {"start": 9.0, "text": "", "words": [{"word": " banned", "start": 12.0}]}
                ]
            }
        )
    )
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(
        vod_id="123",
        profile="skiimasktimmy",
        file="x.mp4",
        title="Banned",
        caption="c",
        start_s=10.0,
        end_s=37.0,
        score=0,
    )
    result = viralpoang.grade(
        log.get(clip_id), Brain(settings, budget, client=FakeClient(NEW)), settings
    )
    assert result["score"] == 54  # (2 * 14 + 15 + 10 + 12 + 16) * 100 / 150
    assert result["subscores"] == {**NEW, "narrative": 14}


def test_why_names_the_story_when_it_is_there() -> None:
    text = viralpoang.why(
        {"subscores": {**NEW, "narrative": 14}, "headline": "x", "length_s": 20.0}
    )
    assert "berättelse (14/25)" in text
    old = viralpoang.why(
        {"subscores": {"hook": 22, "engagement": 15, "value": 16, "shareability": 12}}
    )
    assert "berättelse" not in old
