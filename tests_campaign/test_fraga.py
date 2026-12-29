"""Rubriken öppnar en fråga som klippet svarar på: kontrollen, valet mellan förslagen och det enda nya försöket.
Ingen riktig Claude."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from campaign import fraga
from campaign.budget import BudgetExceeded
from campaign.profile import load_profile
from clipsmith.llm.base import ClipPick
from clipsmith.llm.prompts import HEADLINE_RULES, SPLIT_HEADLINE_RULES, build_stream_context, headline_rules
from clipsmith.models.transcript import Segment, Transcript, Word

SPLIT = "She shows what was HIDING under the floor 😳"


def option(headline: str, question: str = "What did she find?", answer_s: object = 5.0) -> dict:
    return {"headline": headline, "question": question, "answer_s": answer_s}


class FakeBrain:
    def __init__(self, *options: dict, error: Exception | None = None, available: bool = True):
        self.options, self.error, self.available, self.calls = list(options), error, available, []

    def ask(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"headlines": self.options}


def _clip(**kwargs) -> fraga.Clip:
    words = [{"start": float(t), "text": f"word{t}"} for t in range(12)]
    return fraga.Clip(words=words, length=12.0, **kwargs)


def _pick(options, brain=None, **kwargs):
    return fraga.headlines(options, _clip(**kwargs), brain, "claude-haiku-5-5")


def test_the_first_good_option_wins_without_a_new_call() -> None:
    brain = FakeBrain()
    assert _pick([option("what she did next"), option("why she ran away")], brain) == (
        ["what she did next", "why she ran away"], "")
    assert brain.calls == []


@pytest.mark.parametrize("bad", [
    option("she found it there", question=" "),  # ingen fråga
    {"headline": "she found it there"},  # inga fält alls
    option("she found it there", answer_s=0.4),  # svaret i första sekunden
    option("she found it there", answer_s=1.0),
    option("she found it there", answer_s=12.5),  # efter klippets slut
    option("she found it there", answer_s=None),
    option("she found it there", answer_s="soon"),
    option("she found it there", answer_s=True),
    option("she found it there", answer_s=math.nan),
    option("wait for it now"),  # headline_problems
    option('she said "never" twice'),
    option(SPLIT),  # för lång utanför split
    "x",
])
def test_a_bad_option_is_skipped_for_the_next(bad) -> None:
    brain = FakeBrain()
    assert _pick([bad, option("why she ran away", answer_s=12.0)], brain) == (["why she ran away"], "")
    assert brain.calls == []


def test_split_uses_its_own_limits_and_the_fit_in_the_picture_counts() -> None:
    assert _pick([option(SPLIT)], mode="split") == ([SPLIT], "")
    found, _ = _pick([option("what she did next"), option("why she ran")], fits=lambda text: "next" not in text)
    assert found == ["why she ran"]


def test_all_bad_gives_exactly_one_short_new_call_with_the_reasons() -> None:
    brain = FakeBrain(option("why she ran away"))
    found = _pick([option("she found it there", question="")], brain, mode="split", language="sv", rules="Say Bodycam.")
    assert found == (["why she ran away"], "") and len(brain.calls) == 1
    call = brain.calls[0]
    assert HEADLINE_RULES in call["system"] and SPLIT_HEADLINE_RULES in call["system"]
    assert "code sv" in call["system"] and "Say Bodycam." in call["system"]
    assert "[0.0] word0 word1" in call["content"] and "[10.0] word10 word11" in call["content"]
    assert "she found it there: no question" in call["content"]


@pytest.mark.parametrize("brain", [
    None,
    FakeBrain(available=False),
    FakeBrain(option("bad again now", answer_s=0)),
    FakeBrain(error=BudgetExceeded("slut")),
    FakeBrain(error=RuntimeError("nätverk")),
])
def test_when_the_new_try_fails_the_best_true_headline_stays_with_a_warning(brain) -> None:
    options = [option('she said "never" twice'), option("she found it there", answer_s=0)]
    found, warning = _pick(options, brain)
    assert found[0] == "she found it there" and warning == fraga.WARNING
    assert brain is None or len(brain.calls) == int(brain.available)


def test_nothing_true_gives_no_headline_and_a_warning() -> None:
    assert _pick([option("wait for it now")]) == ([], fraga.WARNING)


def test_a_broken_new_answer_does_not_stop() -> None:
    brain = FakeBrain()
    brain.options = None  # type: ignore[assignment]
    assert _pick([option("she found it there", question="")], brain) == (["she found it there"], fraga.WARNING)


def test_words_follow_the_pieces_of_the_clip() -> None:
    words = [{"start": 1.0, "word": " a"}, {"start": 5.0, "word": "b "}, {"start": 11.0, "word": "c"}]
    assert fraga.clip_words(words, [(0.5, 2.0), (10.0, 12.0)]) == [
        {"start": 0.5, "text": "a"}, {"start": 2.5, "text": "c"}]
    assert fraga.clip_time(5.0, [(0.5, 2.0), (10.0, 12.0)]) is None


# ---------- urvalet i en körning ----------


def _run(settings, monkeypatch, brain, *picks: ClipPick, frame: str = "square", shown: bool = True, **kwargs) -> None:
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    profile.hook_text = shown
    monkeypatch.setattr(fraga, "Brain", lambda *args: brain)
    words = [Word(float(t), t + 0.5, f"word{t}", 1.0) for t in range(100, 140)]
    cfg = SimpleNamespace(reframe=SimpleNamespace(mode=frame),
                          llm=SimpleNamespace(model_anthropic="claude-sonnet-5-5", instructions="Say Bodycam."))
    fraga.settle_picks([SimpleNamespace(pick=p) for p in picks], Transcript("1", "en", [Segment(100, 140, "x", words)]),
                       profile, settings, cfg, **kwargs)


def _claude_pick(*options: dict, **fields) -> ClipPick:
    return ClipPick.from_dict({"include": True, "start_offset_s": 100, "end_offset_s": 120, "title": "Big play",
                               "headlines": list(options), **fields})


def test_the_run_reads_the_answer_as_vod_seconds(settings, monkeypatch) -> None:
    brain = FakeBrain()
    pick = _claude_pick(option("too early to count", answer_s=100.5), option("why she ran away", answer_s=110))
    _run(settings, monkeypatch, brain, pick)
    assert (pick.headline, pick.headline_warning, pick.headlines) == ("why she ran away", "", [])
    assert brain.calls == []


def test_the_run_asks_again_with_the_clips_own_words_and_the_campaigns_rules(settings, monkeypatch) -> None:
    brain = FakeBrain(option(SPLIT, answer_s=4))  # det nya svaret räknar från klippets början
    pick = _claude_pick(option("too early to count", answer_s=100.5))
    _run(settings, monkeypatch, brain, pick, frame="split")
    assert pick.headline == SPLIT and len(brain.calls) == 1
    assert "[0.0] word100" in brain.calls[0]["content"] and "word121" not in brain.calls[0]["content"]
    assert "Say Bodycam." in brain.calls[0]["system"] and brain.calls[0]["model"] == "claude-sonnet-5-5"


def test_a_failed_new_try_keeps_the_headline_with_a_warning_in_the_picks_file(settings, monkeypatch) -> None:
    pick = _claude_pick(option("she found it there", answer_s=300))
    _run(settings, monkeypatch, FakeBrain(error=BudgetExceeded("slut")), pick)
    saved = ClipPick.from_dict(pick.to_dict())
    assert (saved.headline, saved.headline_warning) == ("she found it there", fraga.WARNING)


def test_old_answers_and_campaigns_without_a_headline_are_left_alone(settings, monkeypatch) -> None:
    brain = FakeBrain()
    old = ClipPick.from_dict({"include": True, "start_offset_s": 100, "end_offset_s": 120, "headline": "no way"})
    _run(settings, monkeypatch, brain, old)
    assert (old.headline, old.headline_warning) == ("no way", "")
    hidden = _claude_pick(option("she found it there", question=""))
    _run(settings, monkeypatch, brain, hidden, shown=False)
    assert (hidden.headline, hidden.headline_warning) == ("she found it there", "") and brain.calls == []


def test_a_cancelled_run_stops_before_the_next_call(settings, monkeypatch) -> None:
    def stop() -> None:
        raise KeyboardInterrupt

    brain = FakeBrain()
    with pytest.raises(KeyboardInterrupt):
        _run(settings, monkeypatch, brain, _claude_pick(option("she found it there", question="")), stop=stop)
    assert brain.calls == []


# ---------- reglerna ----------


def test_the_rules_open_a_question_and_keep_the_answer_secret() -> None:
    assert "question" in HEADLINE_RULES and "never give the answer away" in HEADLINE_RULES
    assert "campaign's own rules about headlines go before" in HEADLINE_RULES
    assert headline_rules() == headline_rules("square") == HEADLINE_RULES
    assert headline_rules("split") == HEADLINE_RULES + SPLIT_HEADLINE_RULES
    assert "{" not in SPLIT_HEADLINE_RULES and "75 characters" in SPLIT_HEADLINE_RULES


def test_the_stream_context_carries_the_split_form_only_in_split_with_headlines() -> None:
    def context(**kwargs) -> str:
        return build_stream_context("timmy", "t", "1h", **kwargs)

    assert SPLIT_HEADLINE_RULES in context(mode="v2", frame="split")
    assert context(mode="v2", frame="square") == context(mode="v2")
    assert context(frame="split") == context()  # legacy har ingen headline
