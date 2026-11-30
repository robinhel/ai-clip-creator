"""Rubriktestet: kontrollen utan Claude, facit-filen och körningen med en falsk Claude."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from campaign import rubrik
from campaign.brain import Brain
from campaign.budget import Budget, BudgetExceeded
from tests_campaign.conftest import FakeClient

FACIT = Path(__file__).resolve().parent.parent / "facit" / "rubriker-lauren.json"
AVOID = ["GTA 6", "GTA VI", "Lauren"]


def test_a_quote_said_with_other_punctuation_is_fine() -> None:
    text = "Oh my god, I parked at another gate. No, there was another gate."
    assert rubrik.headline_problems('"I parked   at ANOTHER gate!"', text) == []
    assert rubrik.headline_problems("“oh my god I parked”", text) == []


def test_a_quote_that_is_not_said_is_a_problem() -> None:
    problems = rubrik.headline_problems(
        '"you don\'t get no better than this"', "Shut up, Billy. Come on."
    )
    assert len(problems) == 1 and "quote" in problems[0]


def test_a_quote_must_be_whole_words_of_the_text() -> None:
    assert rubrik.headline_problems('"park"', "I parked at another gate") != []


def test_avoided_words_without_case_and_as_whole_words() -> None:
    assert rubrik.headline_problems("gta 6 broke her", "x", AVOID) != []
    assert rubrik.headline_problems("Gta vi broke her", "x", AVOID) != []
    # Lauren's är namnet med ett genitiv-s, och namnet syns redan i overlayn: det är ett fel.
    assert rubrik.headline_problems("Lauren's worst gate ever", "x", AVOID) != []
    # Hela ord: Laurens (ett annat ord) och GTA 60 räknas inte.
    assert rubrik.headline_problems("Laurens worst gate ever", "x", AVOID) == []
    assert rubrik.headline_problems("GTA 60 is not a game", "x", AVOID) == []


def test_forty_characters_are_fine_and_forty_one_are_not() -> None:
    forty = "a" * 18 + " " + "b" * 10 + " " + "c" * 10
    assert len(forty) == 40 and rubrik.headline_problems(forty, "") == []
    assert len(forty + "c") == 41 and len(rubrik.headline_problems(forty + "c", "")) == 1


def test_seven_words_are_fine_and_eight_are_not() -> None:
    assert rubrik.headline_problems("a b c d e f g", "") == []
    assert len(rubrik.headline_problems("a b c d e f g h", "")) == 1


@pytest.mark.parametrize(
    "headline",
    [
        "wait for it",
        "Watch till the end",
        "agree or disagree?",
        "part 2 soon",
        "Follow for more",
        "she lost it #gta",
        "she lost it 😭😭😭",
        "she lost it ⭐⭐⭐",
    ],
)
def test_bait_hashtags_and_emojis_are_problems(headline: str) -> None:
    assert len(rubrik.headline_problems(headline, "")) == 1


@pytest.mark.parametrize("headline", ["she lost it 😭", "she lost it 😭😭", "she lost it ⭐️👍🏽"])
def test_at_most_two_emoji_are_fine(headline: str) -> None:
    assert rubrik.headline_problems(headline, "") == []


@pytest.mark.parametrize(
    "headline",
    [
        "”I parked at another gate”",
        "„oh my god I parked“",
        "«no there was another gate»",
        "‘I don’t know’ wow",
    ],
)
def test_other_quotation_marks_are_quotes(headline: str) -> None:
    text = "Oh my god, I parked at another gate. No, there was another gate. I don't know."
    assert rubrik.headline_problems(headline, text) == []
    assert rubrik.headline_problems(headline, "Shut up, Billy.") != []


def test_fewer_than_three_words_is_a_problem_and_emoji_are_not_words() -> None:
    assert rubrik.headline_problems("she lost it", "") == []
    assert len(rubrik.headline_problems("lost it", "")) == 1
    assert len(rubrik.headline_problems("lost it 😭 😭", "")) == 1


def test_the_facit_file_can_be_read() -> None:
    data = json.loads(FACIT.read_text(encoding="utf-8"))
    assert data["avoid"] == AVOID
    assert [clip["id"] for clip in data["clips"]] == [97, 98, 99, 101, 102]
    assert all(clip["old"] and len(clip["new"]) == 2 and clip["text"] for clip in data["clips"])
    assert [clip["id"] for clip in data["clips"] if clip.get("said_outside")] == [102]


def test_the_offline_run_gives_fewer_problems_for_new_than_old(capsys) -> None:
    assert rubrik.main([str(FACIT)]) == 0
    out = capsys.readouterr().out
    assert "#102" in out and "known lie" in out and "too long: 11 words" in out


def test_a_known_lie_is_shown_but_not_counted() -> None:
    clip = {"id": 1, "title": "t", "old": "she forgot her car", "said_outside": True}
    report = rubrik.offline_report(
        {"clips": [{**clip, "new": ["she forgot her car"], "text": "x"}]}
    )
    assert "known lie" in report
    assert report.splitlines()[-1] == "Problems: old 0 in 1 headlines, new 0 in 1 headlines."


def _live(settings, monkeypatch, answer: dict) -> FakeClient:
    fake = FakeClient(answer)
    monkeypatch.setattr(rubrik, "load_settings", lambda: settings)
    monkeypatch.setattr(
        rubrik, "Brain", lambda settings, budget: Brain(settings, budget, client=fake)
    )
    return fake


def test_the_live_run_uses_the_budget_and_no_real_call(settings, monkeypatch, capsys) -> None:
    fake = _live(
        settings,
        monkeypatch,
        {"headline": "she forgot her own car", "stop": 8, "gap": 6, "truth": 9},
    )
    assert rubrik.main([str(FACIT), "--live"]) == 0
    out = capsys.readouterr().out
    calls = fake.messages.calls
    # per klipp: en ny rubrik och ett betyg per rubrik (gammal, två nya och Claudes)
    assert len(calls) == 5 * (1 + 4)
    assert all(call["max_tokens"] <= 200 for call in calls)
    assert {call["model"] for call in calls} == {settings.review_model}
    assert "GTA 6" in calls[0]["system"] or "GTA 6" in calls[0]["messages"][0]["content"]
    summary = Budget(settings.data_dir / "budget.db", settings.prices_path, 200.0, 10.0).summary()
    assert set(summary["by_purpose"]) == {"headline_test"}
    assert summary["by_purpose"]["headline_test"]["calls"] == len(calls)
    assert "she forgot her own car" in out and "8.0" in out


def test_a_budget_stop_gives_a_clear_message(settings, monkeypatch, capsys) -> None:
    fake = _live(settings, monkeypatch, {"headline": "x", "stop": 1, "gap": 1, "truth": 1})

    def stop(self) -> None:
        raise BudgetExceeded("The daily cap is reached: 10.00 of 10.00 dollars.")

    monkeypatch.setattr(Budget, "check", stop)
    assert rubrik.main([str(FACIT), "--live"]) == 1
    out = capsys.readouterr().out
    assert "Budget stop" in out and "daily cap" in out
    assert fake.messages.calls == []


def test_a_budget_stop_prints_what_was_counted_before_the_message(
    settings, monkeypatch, capsys
) -> None:
    _live(
        settings,
        monkeypatch,
        {"headline": "she forgot her own car", "stop": 8, "gap": 6, "truth": 9},
    )
    checks = []

    def stop(self) -> None:
        checks.append(1)
        if len(checks) > 3:  # rubriken och två betyg hinner räknas
            raise BudgetExceeded("The daily cap is reached: 10.00 of 10.00 dollars.")

    monkeypatch.setattr(Budget, "check", stop)
    assert rubrik.main([str(FACIT), "--live"]) == 1
    out = capsys.readouterr().out
    assert out.index("#97") < out.index("stop 8.0") < out.index("Budget stop")


def test_there_is_no_profile_option() -> None:
    with pytest.raises(SystemExit):
        rubrik.main([str(FACIT), "--profile", "skiimasktimmy"])
