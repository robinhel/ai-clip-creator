"""Tests for selection.selector — transcript windowing and clip selection logic."""

from __future__ import annotations

import pytest
from helpers import _seg, _transcript, _word

from clipsmith.llm.base import ClipPick, LLMUnavailable
from clipsmith.llm.prompts import build_stream_context
from clipsmith.models.candidates import CandidateMoment
from clipsmith.selection.selector import (
    SIGNALS_REASON,
    _extract_transcript_window,
    select_clips,
)
from clipsmith.settings import ClipConfig


def _candidate(t: float = 300.0, score: float = 50.0) -> CandidateMoment:
    return CandidateMoment(
        t_center=t,
        score=score,
        sources=["chat_density"],
        reasons=["spike at t=300"],
    )


def _cfg(**kwargs: object) -> ClipConfig:
    defaults: dict[str, object] = {
        "min_seconds": 15,
        "max_seconds": 30,
        "preroll_s": 25,
        "postroll_s": 10,
    }
    defaults.update(kwargs)
    return ClipConfig(**defaults)  # type: ignore[arg-type]


# ── transcript window extraction ──────────────────────────────────────────────


def test_extract_window_includes_segments_in_range() -> None:
    t = _transcript(
        _seg(0.0, 5.0, "intro"),
        _seg(240.0, 245.0, "before window"),
        _seg(260.0, 265.0, "in window"),
        _seg(300.0, 305.0, "center"),
        _seg(325.0, 330.0, "after center"),
        _seg(500.0, 505.0, "far future"),
    )
    window = _extract_transcript_window(t, t_center=300.0)
    assert "in window" in window
    assert "center" in window
    assert "after center" in window
    assert "intro" not in window
    assert "far future" not in window


def test_extract_window_empty_transcript() -> None:
    t = _transcript()
    window = _extract_transcript_window(t, t_center=100.0)
    assert "no transcript" in window.lower()


def test_extract_window_has_relative_timestamps() -> None:
    t = _transcript(_seg(300.0, 302.0, "right at center"))
    window = _extract_transcript_window(t, t_center=300.0)
    assert "+0.0s" in window or "+0" in window


# ── select_clips with mock picker ─────────────────────────────────────────────


class _AcceptAll:
    def __init__(self) -> None:
        self.calls: list[CandidateMoment] = []

    def pick(
        self, transcript_window: str, candidate: CandidateMoment, stream_context: str
    ) -> ClipPick:
        self.calls.append(candidate)
        return ClipPick(
            include=True,
            start_offset_s=candidate.t_center - 10,
            end_offset_s=candidate.t_center + 15,
            title_es="Momento gracioso",
            reason="Mock: accepted.",
        )


class _RejectAll:
    def pick(
        self, transcript_window: str, candidate: CandidateMoment, stream_context: str
    ) -> ClipPick:
        return ClipPick(
            include=False,
            start_offset_s=0.0,
            end_offset_s=0.0,
            title_es="n/a",
            reason="Mock: rejected.",
        )


class _FailAll:
    def pick(self, transcript_window: str, candidate: CandidateMoment, stream_context: str) -> None:
        return None


def _make_transcript_with_content() -> object:
    return _transcript(
        _seg(100.0, 105.0, " Muy gracioso"),
        _seg(290.0, 295.0, " Primer candidato"),
        _seg(490.0, 495.0, " Segundo candidato"),
    )


def test_select_clips_accept_all() -> None:
    candidates = [_candidate(300.0, 80.0), _candidate(500.0, 60.0)]
    transcript = _make_transcript_with_content()
    picker = _AcceptAll()
    picks = select_clips(candidates, transcript, picker, "ctx", _cfg(), max_candidates=10)  # type: ignore[arg-type]
    assert len(picks) == 2
    assert len(picker.calls) == 2


def test_select_clips_reject_all() -> None:
    candidates = [_candidate(300.0)]
    picks = select_clips(
        candidates, _make_transcript_with_content(), _RejectAll(), "ctx", _cfg(), min_picks=0
    )  # type: ignore[arg-type]
    assert picks == []


def test_select_clips_all_failed_stops_instead_of_no_clips() -> None:
    candidates = [_candidate(300.0)]
    with pytest.raises(LLMUnavailable):
        select_clips(
            candidates, _make_transcript_with_content(), _FailAll(), "ctx", _cfg(), min_picks=0
        )  # type: ignore[arg-type]


def test_select_clips_respects_max_candidates() -> None:
    # Candidates centered near transcript segments (100s, 290s, 490s) so none are skipped
    # for missing transcript. Spaced 200s apart to clear min_clip_gap_s=120.
    candidates = [_candidate(float(150 + i * 200), float(100 - i)) for i in range(10)]
    picker = _AcceptAll()
    select_clips(
        candidates, _make_transcript_with_content(), picker, "ctx", _cfg(), max_candidates=3
    )  # type: ignore[arg-type]
    assert len(picker.calls) == 3


def test_select_clips_clamped_duration() -> None:
    class _LongPick:
        def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
            return ClipPick(
                include=True,
                start_offset_s=c.t_center - 5,
                end_offset_s=c.t_center + 55,
                title_es="Largo",
                reason="test",
            )

    candidates = [_candidate(300.0)]
    picks = select_clips(
        candidates,
        _make_transcript_with_content(),
        _LongPick(),
        "ctx",
        _cfg(max_seconds=30),  # type: ignore[arg-type]
    )
    assert len(picks) == 1
    assert picks[0].pick.duration_s == pytest.approx(30.0)


@pytest.mark.parametrize("mode", ["legacy", "v2"])
def test_select_clips_keeps_the_clip_inside_the_video(mode: str) -> None:
    # Claude chose 7.1-18.1 s in a 15.0 s file: the cut stopped at 15.0 and the clip was 7.9 s,
    # under the campaign's minimum. The end stays inside the file and the start moves back instead.
    class _PastTheEnd:
        def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
            return ClipPick(
                include=True, start_offset_s=7.1, end_offset_s=18.1, title_es="Fin", reason="test"
            )

    picks = select_clips(
        [_candidate(10.0)],
        _transcript(_seg(0.1, 15.0, "the talk runs to the end of the file")),
        _PastTheEnd(),
        "ctx",
        _cfg(min_seconds=11, max_seconds=45, selection_mode=mode),  # type: ignore[arg-type]
        video_end_s=15.0,
    )
    assert len(picks) == 1
    assert picks[0].pick.end_offset_s == pytest.approx(15.0)
    assert (
        11.0 <= picks[0].pick.duration_s
    )  # v2 may snap the start back to a sentence, legacy to 4.0
    assert picks[0].pick.start_offset_s <= 4.0


def test_build_stream_context_contains_channel() -> None:
    ctx = build_stream_context("chuyelwuero", "Stream title", "3h21m4s")
    assert "chuyelwuero" in ctx
    assert "English" in ctx
    assert "3h21m4s" in ctx


def test_select_clips_default_forces_nothing() -> None:
    candidates = [_candidate(300.0)]
    picks = select_clips(candidates, _make_transcript_with_content(), _RejectAll(), "ctx", _cfg())  # type: ignore[arg-type]
    assert picks == []


def test_select_clips_min_picks_from_config() -> None:
    candidates = [_candidate(300.0)]
    picks = select_clips(
        candidates, _make_transcript_with_content(), _RejectAll(), "ctx", _cfg(min_picks=1)
    )  # type: ignore[arg-type]
    assert len(picks) == 1


def test_build_stream_context_says_focus_and_target_length() -> None:
    ctx = build_stream_context("timmy", "t", "1h", focus="jump scares", clip_range=(15, 30))
    assert "especially looking for: jump scares" in ctx
    assert "15-30 seconds" in ctx
    plain = build_stream_context("timmy", "t", "1h")
    assert "looking for" not in plain
    assert "Target clip length" not in plain


def test_select_clips_skips_a_moment_without_speech_by_default() -> None:
    picker = _AcceptAll()
    picks = select_clips(
        [_candidate(5000.0)], _make_transcript_with_content(), picker, "ctx", ClipConfig()
    )  # type: ignore[arg-type]
    assert picks == []
    assert picker.calls == []


# ── v2: whole sentences and calibration ──────────────────────────────────────


def _sentences() -> object:
    # Three sentences: 100-104, 105-118, 119-130
    return _transcript(
        _seg(
            100.0,
            118.0,
            " So the boss is here. Watch this, I am going to solo him right now!",
            [
                _word(100.0, 100.5, "So"),
                _word(100.5, 101.0, "the"),
                _word(101.0, 101.5, "boss"),
                _word(101.5, 102.0, "is"),
                _word(102.0, 104.0, "here."),
                _word(105.0, 106.0, "Watch"),
                _word(106.0, 107.0, "this,"),
                _word(107.0, 110.0, "I"),
                _word(110.0, 115.0, "am"),
                _word(115.0, 118.0, "now!"),
            ],
        ),
        _seg(119.0, 130.0, " No way.", [_word(119.0, 125.0, "No"), _word(125.0, 130.0, "way.")]),
    )


class _Fixed:
    def __init__(self, start: float, end: float, score: int = 50) -> None:
        self.start, self.end, self.score = start, end, score

    def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
        return ClipPick(
            include=True,
            start_offset_s=self.start,
            end_offset_s=self.end,
            title="T",
            reason="r",
            score=self.score,
        )


def test_v2_moves_start_and_end_to_the_nearest_sentence_borders() -> None:
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Fixed(106.5, 127.0),
        "ctx",
        _cfg(min_seconds=10, max_seconds=30),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(105.0)
    assert picks[0].pick.end_offset_s == pytest.approx(130.0)


def test_v2_end_border_must_keep_the_clip_length_within_limits() -> None:
    # nearest end 118 would give 13 s; min is 20, so the end goes to 130 (7 s away) instead
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Fixed(105.0, 123.0),
        "ctx",
        _cfg(min_seconds=20, max_seconds=30),
    )  # type: ignore[arg-type]
    assert picks[0].pick.end_offset_s == pytest.approx(130.0)


def test_v2_no_border_nearby_leaves_the_times_and_clamps() -> None:
    picks = select_clips(
        [_candidate(300.0)],
        _sentences(),
        _Fixed(290.0, 350.0),
        "ctx",
        _cfg(min_seconds=10, max_seconds=30, ask_without_speech=True),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(290.0)
    assert picks[0].pick.duration_s == pytest.approx(30.0)


def test_legacy_keeps_the_times_claude_gave() -> None:
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Fixed(106.5, 127.0),
        "ctx",
        _cfg(min_seconds=10, max_seconds=30, selection_mode="legacy"),
    )  # type: ignore[arg-type]
    assert (picks[0].pick.start_offset_s, picks[0].pick.end_offset_s) == (106.5, 127.0)


def test_selection_mode_defaults_to_v2() -> None:
    assert ClipConfig().selection_mode == "v2"


class _Ranker(_AcceptAll):
    def __init__(self, scores: list[int] | None) -> None:
        super().__init__()
        self.scores = scores
        self.ranked: list[list[str]] = []

    def rank(self, lines: list[str], stream_context: str) -> list[int] | None:
        self.ranked.append(lines)
        return self.scores


def test_v2_calibrates_the_accepted_clips_in_one_extra_call() -> None:
    picker = _Ranker([91, 40])
    picks = select_clips(
        [_candidate(300.0, 80.0), _candidate(500.0, 60.0)],
        _make_transcript_with_content(),
        picker,
        "ctx",
        _cfg(),
    )  # type: ignore[arg-type]
    assert len(picker.ranked) == 1 and len(picker.ranked[0]) == 2
    assert "Primer candidato" in picker.ranked[0][0]  # Claude sees what is said in the clip
    assert [p.pick.score for p in picks] == [91, 40]


def test_failed_calibration_keeps_the_first_scores() -> None:
    picker = _Ranker(None)
    picks = select_clips(
        [_candidate(300.0, 80.0), _candidate(500.0, 60.0)],
        _make_transcript_with_content(),
        picker,
        "ctx",
        _cfg(),
    )  # type: ignore[arg-type]
    assert [p.pick.score for p in picks] == [0, 0]


def test_no_calibration_for_one_clip_or_in_legacy() -> None:
    one = _Ranker([99])
    select_clips([_candidate(300.0)], _make_transcript_with_content(), one, "ctx", _cfg())  # type: ignore[arg-type]
    legacy = _Ranker([99, 98])
    select_clips(
        [_candidate(300.0, 80.0), _candidate(500.0, 60.0)],
        _make_transcript_with_content(),
        legacy,
        "ctx",
        _cfg(selection_mode="legacy"),
    )  # type: ignore[arg-type]
    assert one.ranked == [] and legacy.ranked == []


class _Payoff(_Fixed):
    def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
        pick = super().pick(tw, c, sc)
        pick.payoff_start_s, pick.payoff_end_s = 104.6, 125.0
        return pick


def test_v2_snap_never_cuts_the_payoff() -> None:
    # nearest borders are 105 and 118, but the payoff runs 104.6-125
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Payoff(104.5, 123.0),
        "ctx",
        _cfg(min_seconds=10, max_seconds=30),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(100.0)
    assert picks[0].pick.end_offset_s == pytest.approx(130.0)


def test_calibration_with_the_wrong_number_of_scores_keeps_the_first_scores(caplog) -> None:
    picker = _Ranker([91])
    picks = select_clips(
        [_candidate(300.0, 80.0), _candidate(500.0, 60.0)],
        _make_transcript_with_content(),
        picker,
        "ctx",
        _cfg(),
    )  # type: ignore[arg-type]
    assert [p.pick.score for p in picks] == [0, 0]
    assert "rank" in caplog.text


# ── fast mode: clips straight from the signals, no LLM ───────────────────────


class _NeverAsk:
    def pick(self, *args: object) -> ClipPick:
        raise AssertionError("the LLM must not be asked in signals mode")


def test_signals_mode_picks_the_top_n_spread_candidates_without_the_llm() -> None:
    cfg = _cfg(select="signals", signals_top_n=2, min_clip_gap_s=60, preroll_s=20, postroll_s=8)
    candidates = [
        _candidate(300.0, 90.0),
        _candidate(320.0, 80.0),
        _candidate(900.0, 70.0),
        _candidate(5.0, 60.0),
    ]
    picks = select_clips(candidates, _transcript(), _NeverAsk(), "ctx", cfg)  # type: ignore[arg-type]
    assert [p.candidate.t_center for p in picks] == [300.0, 900.0]  # 320 is too close to 300
    first = picks[0].pick
    assert (first.start_offset_s, first.end_offset_s) == (280.0, 308.0)  # 20 s before, 8 s after
    assert first.include and first.title_es == "Moment 0:05:00"
    assert first.reason.startswith(SIGNALS_REASON) and "chat_density" in first.reason
    short = select_clips(
        [_candidate(5.0)], _transcript(), _NeverAsk(), "ctx", _cfg(select="signals")
    )  # type: ignore[arg-type]
    assert (short[0].pick.start_offset_s, short[0].pick.end_offset_s) == (
        0.0,
        15.0,
    )  # min length holds
    assert ClipConfig().select == "llm"


# ── times from quotes (v2) ────────────────────────────────────────────────────


class _Quoted:
    def __init__(self, start: float, end: float, start_quote: str, end_quote: str) -> None:
        self.start, self.end, self.start_quote, self.end_quote = start, end, start_quote, end_quote

    def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
        return ClipPick(
            include=True,
            start_offset_s=self.start,
            end_offset_s=self.end,
            title="T",
            reason="r",
            score=50,
            start_quote=self.start_quote,
            end_quote=self.end_quote,
        )


def _twice() -> object:
    """_sentences plus "No way." said a second time at 135-137."""
    first = _sentences()
    return _transcript(
        *first.segments,
        _seg(135.0, 137.0, " No way.", [_word(135.0, 136.0, "No"), _word(136.0, 137.0, "way.")]),
    )


def test_v2_quotes_give_the_times_even_when_the_seconds_are_wrong() -> None:
    # the seconds are off by 10 s; the quotes are exact. No snap: the start stays on "the", not on "So" (100.0)
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Quoted(90.0, 140.0, "the boss is here", "No way."),
        "ctx",
        _cfg(min_seconds=10, max_seconds=40),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(100.5)
    assert picks[0].pick.end_offset_s == pytest.approx(130.0)


def test_v2_quotes_ignore_case_and_punctuation() -> None:
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Quoted(100.0, 120.0, "WATCH THIS I am", "no way"),
        "ctx",
        _cfg(min_seconds=10, max_seconds=40),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(105.0)
    assert picks[0].pick.end_offset_s == pytest.approx(130.0)


def test_v2_a_quote_said_twice_takes_the_one_nearest_the_seconds() -> None:
    picks = select_clips(
        [_candidate(110.0)],
        _twice(),
        _Quoted(105.0, 138.0, "Watch this", "No way."),
        "ctx",
        _cfg(min_seconds=10, max_seconds=40),
    )  # type: ignore[arg-type]
    assert picks[0].pick.end_offset_s == pytest.approx(137.0)


def test_v2_the_end_quote_is_never_before_the_start_quote() -> None:
    # the start is the second "No way." (135); the end seconds point at the first one (119-130), before the start
    picks = select_clips(
        [_candidate(110.0)],
        _twice(),
        _Quoted(136.0, 120.0, "No way.", "No way."),
        "ctx",
        _cfg(min_seconds=1, max_seconds=40),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(135.0)
    assert picks[0].pick.end_offset_s == pytest.approx(137.0)


def test_v2_a_quote_not_in_the_transcript_falls_back_to_the_seconds() -> None:
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Quoted(106.5, 127.0, "never said this", "No way."),
        "ctx",
        _cfg(min_seconds=10, max_seconds=30),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(105.0)  # snapped as before
    assert picks[0].pick.end_offset_s == pytest.approx(130.0)


def test_v2_quoted_times_are_still_clamped_to_the_length() -> None:
    picks = select_clips(
        [_candidate(110.0)],
        _sentences(),
        _Quoted(100.0, 130.0, "So the boss", "No way."),
        "ctx",
        _cfg(min_seconds=10, max_seconds=20),
    )  # type: ignore[arg-type]
    assert picks[0].pick.start_offset_s == pytest.approx(100.0)
    assert picks[0].pick.duration_s == pytest.approx(20.0)


# ── parallel_picks: several LLM calls at the same time ───────────────────────


def _many(n: int = 6) -> tuple[list[CandidateMoment], object]:
    """n candidates 200 s apart, each with its own speech, highest score first."""
    candidates = [_candidate(float(200 + i * 200), float(100 - i)) for i in range(n)]
    transcript = _transcript(
        *[_seg(c.t_center, c.t_center + 4, f" line {i}") for i, c in enumerate(candidates)]
    )
    return candidates, transcript


class _PerCandidate:
    """Accepts every second candidate; the answer depends only on the candidate."""

    def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
        return ClipPick(
            include=int(c.t_center) % 400 == 200,
            start_offset_s=c.t_center - 5,
            end_offset_s=c.t_center + 15,
            title_es=f"t{c.t_center:.0f}",
            reason="test",
        )


def test_parallel_picks_give_the_same_picks_in_the_same_order() -> None:
    candidates, transcript = _many()
    one = select_clips(candidates, transcript, _PerCandidate(), "ctx", _cfg(), max_candidates=10)  # type: ignore[arg-type]
    three = select_clips(
        candidates, transcript, _PerCandidate(), "ctx", _cfg(parallel_picks=3), max_candidates=10
    )  # type: ignore[arg-type]
    assert [r.pick.to_dict() for r in three] == [r.pick.to_dict() for r in one]
    assert [r.candidate.t_center for r in three] == [200.0, 600.0, 1000.0]


def test_parallel_picks_run_the_calls_at_the_same_time() -> None:
    import threading

    barrier = threading.Barrier(3, timeout=5)

    class _Waits(_PerCandidate):
        def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
            barrier.wait()  # BrokenBarrierError unless three calls run at once
            return super().pick(tw, c, sc)

    candidates, transcript = _many(3)
    picks = select_clips(candidates, transcript, _Waits(), "ctx", _cfg(parallel_picks=3))  # type: ignore[arg-type]
    assert len(picks) == 2


def test_an_error_in_one_call_is_raised_and_stops_the_calls_not_started() -> None:
    import threading

    class _Stop(Exception):
        pass

    calls: list[float] = []
    lock = threading.Lock()

    class _FailsFirst(_PerCandidate):
        def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
            with lock:
                calls.append(c.t_center)
            if c.t_center == 200.0:
                raise _Stop("Avbryt")
            return super().pick(tw, c, sc)

    candidates, transcript = _many(20)
    with pytest.raises(_Stop):
        select_clips(
            candidates, transcript, _FailsFirst(), "ctx", _cfg(parallel_picks=3), max_candidates=20
        )  # type: ignore[arg-type]
    assert len(calls) < 20


def test_on_pick_is_called_once_per_accepted_pick() -> None:
    candidates, transcript = _many()
    seen: list[float] = []
    picks = select_clips(
        candidates,
        transcript,
        _PerCandidate(),
        "ctx",
        _cfg(parallel_picks=3),
        max_candidates=10,
        on_pick=lambda r: seen.append(r.candidate.t_center),
    )  # type: ignore[arg-type]
    assert seen == [r.candidate.t_center for r in picks] == [200.0, 600.0, 1000.0]


def test_a_context_var_is_seen_in_every_call() -> None:
    import contextvars

    run_id: contextvars.ContextVar[int | None] = contextvars.ContextVar("run_id", default=None)
    seen: list[int | None] = []

    class _Reads(_PerCandidate):
        def pick(self, tw: str, c: CandidateMoment, sc: str) -> ClipPick:
            seen.append(run_id.get())
            return super().pick(tw, c, sc)

    candidates, transcript = _many()
    token = run_id.set(7)
    try:
        select_clips(
            candidates, transcript, _Reads(), "ctx", _cfg(parallel_picks=3), max_candidates=10
        )  # type: ignore[arg-type]
    finally:
        run_id.reset(token)
    assert seen == [7] * 6


def test_parallel_picks_must_be_1_to_8() -> None:
    with pytest.raises(ValueError):
        _cfg(parallel_picks=0)
    with pytest.raises(ValueError):
        _cfg(parallel_picks=9)
