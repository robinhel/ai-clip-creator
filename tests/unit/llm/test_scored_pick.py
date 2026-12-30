"""v2-valet i AnthropicProvider: delpoäng blir score, och ett extra anrop kalibrerar. Påhittad Claude."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from campaign.budget import Budget
from clipsmith.llm.anthropic_provider import AnthropicProvider
from clipsmith.llm.base import ClipPick
from clipsmith.llm.prompts import SYSTEM_PROMPT
from clipsmith.models.candidates import CandidateMoment

pytestmark = pytest.mark.unit


def _response(payload: dict) -> SimpleNamespace:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=100,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(payload))], usage=usage
    )


def _provider(tmp_path, payload: dict, **kwargs) -> tuple[AnthropicProvider, Budget]:
    budget = Budget(tmp_path / "budget.db", tmp_path / "saknas.yaml", 200.0, 10.0)
    provider = AnthropicProvider("test-key", model="claude-sonnet-5-5", budget=budget, **kwargs)
    provider._client = MagicMock()
    provider._client.messages.create.return_value = _response(payload)
    return provider, budget


_ANSWER = {
    "include": True,
    "start_offset_s": 100.0,
    "end_offset_s": 120.0,
    "title": "Solo boss",
    "reason": "r",
    "hook": 22,
    "engagement": 18,
    "value": 15,
    "shareability": 20,
    "score": 99,
}


def _candidate() -> CandidateMoment:
    return CandidateMoment(t_center=110.0, score=25.0, sources=["chat_density"], reasons=["x"])


def test_v2_score_is_the_sum_of_the_subscores(tmp_path) -> None:
    provider, _ = _provider(tmp_path, _ANSWER)
    pick = provider.pick("text", _candidate(), "ctx")
    assert pick is not None and pick.score == 75 and pick.title == "Solo boss"
    system = provider._client.messages.create.call_args.kwargs["system"][0]["text"]
    assert '"hook"' in system


def test_legacy_keeps_todays_prompt_and_score(tmp_path) -> None:
    provider, _ = _provider(tmp_path, _ANSWER, mode="legacy")
    pick = provider.pick("text", _candidate(), "ctx")
    assert pick is not None and pick.score == 99
    assert provider._client.messages.create.call_args.kwargs["system"][0]["text"] == SYSTEM_PROMPT


def test_rank_returns_one_score_per_clip_and_goes_via_the_budget(tmp_path) -> None:
    provider, budget = _provider(tmp_path, {"scores": [88, 120, -4]})
    assert provider.rank(["a", "b", "c"], "ctx") == [88, 100, 0]
    assert budget.summary()["by_purpose"]["kalibrera"]["calls"] == 1
    text = json.dumps(provider._client.messages.create.call_args.kwargs["messages"])
    assert "a" in text and "same for every stream" in json.dumps(
        provider._client.messages.create.call_args.kwargs["system"]
    )


def test_rank_with_a_wrong_answer_gives_none(tmp_path) -> None:
    provider, _ = _provider(tmp_path, {"scores": [88]})
    assert provider.rank(["a", "b"], "ctx") is None


def test_rank_over_budget_skips_the_call_and_keeps_the_picks(tmp_path) -> None:
    provider, _ = _provider(tmp_path, {"scores": [1, 2]})
    provider._budget = Budget(tmp_path / "b2.db", tmp_path / "saknas.yaml", 0.0, 10.0)
    assert provider.rank(["a", "b"], "ctx") is None
    provider._client.messages.create.assert_not_called()


def test_get_provider_passes_the_selection_mode(monkeypatch) -> None:
    from clipsmith.llm import get_provider
    from clipsmith.settings import AppConfig

    monkeypatch.setattr("campaign.config.load_settings", lambda: SimpleNamespace(ai_engine="api"))
    monkeypatch.setattr("campaign.budget.budget_from_settings", lambda s: None)
    cfg = AppConfig()
    cfg.clip.selection_mode = "legacy"
    provider = get_provider(cfg, SimpleNamespace(anthropic_api_key="k"))
    assert provider._system_prompt == SYSTEM_PROMPT  # type: ignore[attr-defined]


def test_v2_without_subscores_keeps_claudes_score(tmp_path) -> None:
    answer = {
        k: v for k, v in _ANSWER.items() if k not in ("hook", "engagement", "value", "shareability")
    }
    provider, _ = _provider(tmp_path, {**answer, "score": 70})
    pick = provider.pick("text", _candidate(), "ctx")
    assert pick is not None and pick.score == 70


def test_a_subscore_that_is_not_a_number_becomes_0(tmp_path) -> None:
    provider, _ = _provider(tmp_path, {**_ANSWER, "hook": "high"})
    pick = provider.pick("text", _candidate(), "ctx")
    assert pick is not None and pick.hook == 0 and pick.score == 53


def test_rank_sends_one_line_per_clip(tmp_path) -> None:
    provider, _ = _provider(tmp_path, {"scores": [50, 60]})
    provider.rank(["Big\nplay | starts: so\nthen", "B"], "ctx")
    text = provider._client.messages.create.call_args.kwargs["messages"][0]["content"][0]["text"]
    assert "1. Big play | starts: so then\n2. B" in text


def test_v2_stream_context_names_the_field_title() -> None:
    from clipsmith.llm.prompts import build_stream_context, get_system_prompt

    ctx = build_stream_context("timmy", "t", "1h", language="sv", mode="v2")
    assert "Write title and headline in sv" in ctx and "title_es" not in ctx
    assert "title_es" not in get_system_prompt("v1", "", mode="v2")


def test_v2_asks_for_the_first_and_last_words_as_quotes() -> None:
    from clipsmith.llm.prompts import get_system_prompt

    for prompt in (
        get_system_prompt("v1", "", mode="v2"),
        get_system_prompt("v1", "Campaign rules.", mode="v2"),
    ):
        assert '"start_quote"' in prompt and '"end_quote"' in prompt


def test_v2_reads_the_headline_and_saves_it_in_picks_json(tmp_path) -> None:
    provider, _ = _provider(tmp_path, {**_ANSWER, "headline": "This WoW world is beautiful"})
    pick = provider.pick("text", _candidate(), "ctx")
    assert pick is not None and pick.headline == "This WoW world is beautiful"
    assert pick.to_dict()["headline"] == "This WoW world is beautiful"
    assert ClipPick.from_dict(pick.to_dict()).headline == "This WoW world is beautiful"


def test_an_answer_without_headline_gives_an_empty_headline() -> None:
    assert ClipPick.from_dict({"include": True, "title": "Solo boss"}).headline == ""


def test_v2_asks_for_a_headline_after_the_title_with_its_rules() -> None:
    from clipsmith.llm.prompts import (
        ANSWER_FORMAT,
        SCORED_ANSWER_FORMAT,
        get_system_prompt,
    )

    assert (
        SCORED_ANSWER_FORMAT.index('"title"')
        < SCORED_ANSWER_FORMAT.index('"headline"')
        < (SCORED_ANSWER_FORMAT.index('"reason"'))
    )
    rules = SCORED_ANSWER_FORMAT.split("Rules:")[1]
    (headline_rule,) = [r for r in rules.split("\n- ") if r.startswith("headline")]
    assert "rules for title also apply to headline" in headline_rule
    assert "language of the title" in headline_rule
    assert "payoff" in rules
    # antalet ord står som "3 to 7 words", aldrig som 3-10
    assert "3-10" not in SCORED_ANSWER_FORMAT
    assert "headline" in get_system_prompt("v1", "Campaign rules.", mode="v2")
    assert "headline" not in ANSWER_FORMAT and "headline" not in SYSTEM_PROMPT


def test_legacy_stream_context_still_names_title_es() -> None:
    from clipsmith.llm.prompts import build_stream_context

    ctx = build_stream_context("timmy", "t", "1h", language="sv")
    assert "Write title_es in sv" in ctx and "headline" not in ctx


def test_v2_prompt_carries_the_headline_rules_also_with_campaign_instructions() -> None:
    from clipsmith.llm.prompts import HEADLINE_RULES, get_system_prompt

    assert HEADLINE_RULES in get_system_prompt(mode="v2")
    assert HEADLINE_RULES in get_system_prompt("v1", "Campaign rules.", mode="v2")
    assert HEADLINE_RULES not in get_system_prompt()  # legacy har ingen headline


def test_the_transcript_rule_comes_before_the_headline_rules() -> None:
    from clipsmith.llm.prompts import SCORED_SYSTEM_PROMPT, get_system_prompt

    prompt = get_system_prompt(mode="v2")
    assert prompt == SCORED_SYSTEM_PROMPT
    assert prompt.index("Choose start and end from what is said") < prompt.index("Headline rules:")
    # en kampanjs egna instruktioner säger själva hur start och slut väljs
    assert "Choose start and end" not in get_system_prompt("v1", "Campaign rules.", mode="v2")


def test_the_headline_rules_survive_format() -> None:
    from clipsmith.llm.prompts import HEADLINE_RULES

    # Föreslå hook (campaign/variant.py) .format()-ar en text med reglerna i, så de får inte ha { }.
    # Rubriktestet ger dem bara som värde till .format(), och där spelar { } ingen roll.
    assert HEADLINE_RULES.format() == HEADLINE_RULES


def test_the_reaction_is_the_viewers_and_a_feeling_for_the_streamer_is_a_claim() -> None:
    from clipsmith.llm.prompts import HEADLINE_RULES

    # "full panic" ger streamern en känsla, och det förbjuder reglerna själva.
    assert "full panic" not in HEADLINE_RULES
    assert "no way" in HEADLINE_RULES and "💀" in HEADLINE_RULES
    assert "A feeling given to the streamer, such as panic, counts as a claim." in HEADLINE_RULES


def test_a_clip_without_speech_gets_what_is_at_stake_from_the_text_only() -> None:
    from clipsmith.llm.prompts import HEADLINE_RULES

    # Modellen ser bara text, så den kan inte se en "tip the clip clearly shows".
    assert "tip the clip clearly shows" not in HEADLINE_RULES
    assert (
        "- If nothing is said in the clip, such as a trailer: write what is at stake, using only the clip "
        "title and reason; describe nothing you cannot read." in HEADLINE_RULES
    )


def test_no_swear_words_unless_the_campaign_allows_them() -> None:
    from clipsmith.llm.prompts import HEADLINE_RULES

    assert "- No swear words unless the campaign's rules allow them." in HEADLINE_RULES


def test_v2_reads_the_tags_and_cleans_them() -> None:
    tags = [
        "  Timmy ",
        "#GTA RP",
        "gta  rp",
        "",
        5,
        "x" * 31,
        "car chase",
        "a",
        "b",
        "c",
        "d",
        "e",
        "f",
    ]
    pick = ClipPick.from_dict({"include": True, "title": "Solo boss", "tags": tags})
    assert pick.tags == ["timmy", "gta rp", "car chase", "a", "b", "c", "d", "e"]
    assert ClipPick.from_dict(pick.to_dict()).tags == pick.tags


def test_tags_that_are_not_a_list_or_missing_give_no_tags() -> None:
    assert ClipPick.from_dict({"include": True, "tags": "timmy, gta"}).tags == []
    assert ClipPick.from_dict({"include": True, "title": "Solo boss"}).tags == []


def test_v2_asks_for_tags_after_the_headline() -> None:
    from clipsmith.llm.prompts import SCORED_ANSWER_FORMAT

    assert SCORED_ANSWER_FORMAT.index('"headline"') < SCORED_ANSWER_FORMAT.index('"tags"')


def test_a_comma_in_a_tag_becomes_a_space() -> None:
    pick = ClipPick.from_dict({"include": True, "tags": ["gta, rp", "a,b", ","]})
    assert pick.tags == ["gta rp", "a b"]


# ---------- tre förslag på rubrik ----------


def test_v2_asks_for_three_headlines_with_their_question_and_answer() -> None:
    from clipsmith.llm.prompts import SCORED_ANSWER_FORMAT

    for part in ('"headlines"', '"question"', '"answer"', "three different headlines"):
        assert part in SCORED_ANSWER_FORMAT


def test_the_first_option_is_the_headline_until_the_campaign_checks_them() -> None:
    options = [
        {"headline": "what she did next", "question": "What?", "answer": "it burned"},
        {"headline": "why she ran", "question": "Why?", "answer": "the fire"},
    ]
    pick = ClipPick.from_dict({"include": True, "headlines": [*options, "x"]})
    assert pick.headline == "what she did next" and pick.headlines == options
    assert ClipPick.from_dict(pick.to_dict()).headlines == options


@pytest.mark.parametrize("extra", [{}, {"headlines": None}, {"headlines": "x"}, {"headlines": []}])
def test_an_old_answer_keeps_its_headline(extra: dict) -> None:
    pick = ClipPick.from_dict({"include": True, "headline": "no way", **extra})
    assert (pick.headline, pick.headlines, pick.headline_warning) == ("no way", [], "")


def test_a_saved_empty_headline_stays_empty() -> None:
    options = [{"headline": "wait for it"}]
    assert ClipPick.from_dict({"headline": "", "headlines": options}).headline == ""

