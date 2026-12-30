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
    problems = rubrik.headline_problems('"park at another"', "I parked at another gate")
    assert len(problems) == 1 and "quote" in problems[0]


def test_avoided_words_without_case_and_as_whole_words() -> None:
    assert rubrik.headline_problems("gta 6 broke her", "x", AVOID) != []
    assert rubrik.headline_problems("Gta vi broke her", "x", AVOID) != []
    # Lauren's är namnet med ett genitiv-s, och namnet syns redan i overlayn: det är ett fel.
    assert rubrik.headline_problems("Lauren's worst gate ever", "x", AVOID) != []
    # Hela ord: Laurens (ett annat ord) och GTA 60 räknas inte.
    assert rubrik.headline_problems("Laurens worst gate ever", "x", AVOID) == []
    assert rubrik.headline_problems("GTA 60 is not a game", "x", AVOID) == []


@pytest.mark.parametrize(
    ("headline", "problems"),
    [
        ("a" * 18 + " " + "b" * 10 + " " + "c" * 10, 0),  # 40 tecken
        ("a" * 18 + " " + "b" * 10 + " " + "c" * 11, 1),  # 41 tecken
        ("a b c d e f g", 0),
        ("a b c d e f g h", 1),
    ],
)
def test_the_limits_for_characters_and_words(headline: str, problems: int) -> None:
    assert len(rubrik.headline_problems(headline, "")) == problems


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


def test_every_new_headline_in_the_facit_has_no_problems() -> None:
    data = json.loads(FACIT.read_text(encoding="utf-8"))
    assert data["avoid"] == ["Lauren"]
    for clip in data["clips"]:
        for headline in clip["new"]:
            assert rubrik.headline_problems(headline, clip["text"], AVOID) == [], headline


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
    assert "Lauren" in calls[0]["system"] and "GTA 6" not in calls[0]["system"]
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


CLAUDE_HEADLINE = "she forgot her own car"


class _Judge(FakeClient):
    """Låtsas-domare: de gamla rubrikerna får truth old, de nya i facit truth new och Claudes rubrik truth claude."""

    def __init__(self, old: int, new: int, claude: int):
        super().__init__({})
        olds = {clip["old"] for clip in json.loads(FACIT.read_text(encoding="utf-8"))["clips"]}
        create = self.messages.create

        def judge(**kwargs):
            content = str(kwargs["messages"])
            if "Headline:" not in content:
                self.messages.answer = {"headline": CLAUDE_HEADLINE}
            else:
                if f"Headline: {CLAUDE_HEADLINE}" in content:
                    truth = claude
                elif any(f"Headline: {headline}" in content for headline in olds):
                    truth = old
                else:
                    truth = new
                self.messages.answer = {"stop": 5, "gap": 5, "truth": truth}
            return create(**kwargs)

        self.messages.create = judge  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("old", "new", "claude", "verdict"),
    [
        (8, 5, 5, "truth lower than old"),
        (7, 8, 5, "truth lower than old"),  # Claudes rubrik ljuger fast facits nya håller
        (7, 5, 8, "truth lower than old"),  # facits nya ljuger fast Claudes rubrik håller
        (7, 7, 7, "truth ok"),
        (6, 9, 8, "truth ok"),
    ],
)
def test_the_live_run_ends_with_whether_truth_held(
    settings, monkeypatch, capsys, old: int, new: int, claude: int, verdict: str
) -> None:
    judge = _Judge(old, new, claude)
    monkeypatch.setattr(rubrik, "load_settings", lambda: settings)
    monkeypatch.setattr(
        rubrik, "Brain", lambda settings, budget: Brain(settings, budget, client=judge)
    )
    assert rubrik.main([str(FACIT), "--live"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == verdict
    assert [line.split()[0] for line in lines[-4:-1]] == ["old", "new", "claude"]
    for line, truth in zip(lines[-4:-1], (old, new, claude), strict=True):
        assert line.endswith(f"truth {truth:.1f}"), line


def test_the_judge_and_the_facit_give_the_streamer_no_feeling() -> None:
    assert "full panic" not in rubrik.SCORE_SYSTEM
    assert "no way" in rubrik.SCORE_SYSTEM and "A feeling given to the streamer" in rubrik.SCORE_SYSTEM
    clips = json.loads(FACIT.read_text(encoding="utf-8"))["clips"]
    assert not [h for clip in clips for h in clip["new"] if "panic" in h]


def test_the_new_headlines_in_the_facit_have_no_swear_words() -> None:
    clips = json.loads(FACIT.read_text(encoding="utf-8"))["clips"]
    swears = ("fuck", "shit", "bitch", "damn")
    assert not [h for clip in clips for h in clip["new"] if any(s in h.lower() for s in swears)]


def test_the_examples_in_the_rules_are_not_taken_from_the_facit() -> None:
    # Exempel ur facit gör provet riggat: Claude skulle bara skriva av dem.
    from clipsmith.llm.prompts import HEADLINE_RULES

    examples = [match.group(1) for match in rubrik.QUOTED.finditer(HEADLINE_RULES)]
    assert examples
    clips = json.loads(FACIT.read_text(encoding="utf-8"))["clips"]
    said = " ".join(rubrik._plain(" ".join([clip["text"], clip["old"], *clip["new"]])) for clip in clips)
    for example in examples:
        words = rubrik._plain(example).split()
        for i in range(len(words) - 3):
            assert " ".join(words[i : i + 4]) not in said, example
    assert "{" not in HEADLINE_RULES and "GTA 6" not in HEADLINE_RULES


def test_a_budget_stop_gives_no_truth_line(settings, monkeypatch, capsys) -> None:
    _live(settings, monkeypatch, {"headline": "she forgot her own car", "stop": 8, "gap": 6, "truth": 9})
    checks = []

    def stop(self) -> None:
        checks.append(1)
        if len(checks) > 5:  # #97 hinner räknas helt, så alla grupper har betyg
            raise BudgetExceeded("The daily cap is reached: 10.00 of 10.00 dollars.")

    monkeypatch.setattr(Budget, "check", stop)
    assert rubrik.main([str(FACIT), "--live"]) == 1
    out = capsys.readouterr().out
    assert "  claude " in out.split("Mean scores")[1]  # alla grupper fick medelvärden
    assert "truth ok" not in out and "truth lower" not in out


@pytest.mark.parametrize(
    "headline",
    [
        "okay, fuck it, back",
        "what the f*ck is this",
        "what the f*** is this",
        "that call was bullshit",
        "Moby Dick was better",  # dick stoppas alltid, även i ett namn
        "this is so fucking good",
        "SHIT, she parked there",
        "sh*t, she parked there",
        "he called her a b*tch",
        "what an a**hole move",
        "you motherfuckers are fast",
    ],
)
def test_a_swear_word_is_a_problem(headline: str) -> None:
    problems = rubrik.headline_problems(headline, "")
    assert len(problems) == 1 and "swear word" in problems[0]


@pytest.mark.parametrize(
    "headline",
    [
        "classic shot from her",  # minst tre ord, annars blir rubriken för kort
        "Scunthorpe drivers again",
        "assassin creed vibes",
        "she passed the test",
        "shitake mushrooms for dinner",
        "a dickens of a day",
        "it's!!! no way",  # ! sist är skiljetecken, inte en maskerad bokstav
    ],
)
def test_a_word_that_only_contains_a_swear_word_is_fine(headline: str) -> None:
    assert rubrik.headline_problems(headline, "") == []


@pytest.mark.parametrize(
    "headline,split_ok",
    [
        ("TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳", True),  # 10 ord, 55 tecken
        ("a " * 13 + "b", True),  # 14 ord
        ("a " * 14 + "b", False),  # 15 ord
        ("aaa bbb " + "c" * 67, True),  # 75 tecken
        ("aaa bbb " + "c" * 68, False),  # 76 tecken
        ("lost it", False),  # under 3 ord
    ],
)
def test_split_har_egna_granser(headline, split_ok):
    assert (rubrik.headline_problems(headline, "", mode="split") == []) is split_ok
    for mode in ("", "square", "stacked"):  # alla andra lägen: 7 ord och 40 tecken som förut
        assert rubrik.headline_problems(headline, "", mode=mode) == rubrik.headline_problems(headline, "") != []


def test_split_har_kvar_ovriga_regler():
    assert rubrik.headline_problems('said "never" wait for it #wow', "x", mode="split") == rubrik.headline_problems(
        'said "never" wait for it #wow', "x"
    )
