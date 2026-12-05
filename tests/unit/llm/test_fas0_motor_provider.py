"""AnthropicProvider går via KLIPP_AI_ENGINE: claude -p först med abonnemanget, API:t vid fel."""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from campaign import ai_engine
from campaign.ai_engine import CliFailed
from campaign.budget import Budget, BudgetExceeded
from clipsmith.llm.anthropic_provider import AnthropicProvider
from clipsmith.models.candidates import CandidateMoment

pytestmark = pytest.mark.unit

PAYLOAD = {
    "include": True,
    "start_offset_s": 110.0,
    "end_offset_s": 135.0,
    "title_es": "big play",
    "reason": "hype",
}
USAGE = {"input_tokens": 900, "output_tokens": 60}


def _api_response() -> SimpleNamespace:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=100,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(PAYLOAD))], usage=usage
    )


def _provider(tmp_path, key: str = "test-key", month_cap: float = 200.0, **kwargs):
    budget = Budget(tmp_path / "budget.db", tmp_path / "saknas.yaml", month_cap, 10.0)
    provider = AnthropicProvider(key, model="claude-sonnet-5-5", budget=budget, **kwargs)
    if key:
        provider._client = MagicMock()
        provider._client.messages.create.return_value = _api_response()
    return provider, budget


def _candidate() -> CandidateMoment:
    return CandidateMoment(t_center=120.0, score=25.0, sources=["chat_density"], reasons=["x"])


def _engines(budget: Budget) -> list[tuple]:
    with sqlite3.connect(budget.db_path) as con:
        return con.execute("SELECT engine, usd, purpose FROM usage").fetchall()


def _fail(**kw):
    raise CliFailed("gränsen nådd")


def _no_claude(**kw):
    raise AssertionError("claude -p får inte köras")


def test_subscription_uses_claude_without_a_key_and_logs_zero_usd(tmp_path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        ai_engine,
        "run_claude",
        lambda **kw: calls.append(kw) or {"result": json.dumps(PAYLOAD), "usage": USAGE},
    )
    provider, budget = _provider(tmp_path, key="", engine="abonnemang", month_cap=0.0)
    pick = provider.pick("text", _candidate(), "ctx")
    assert pick is not None and pick.include
    assert calls[0]["model"] == "claude-sonnet-5-5" and "schema" not in calls[0]
    assert _engines(budget) == [("abonnemang", 0, "valja")]


def test_cli_failed_goes_to_the_api(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ai_engine, "run_claude", _fail)
    provider, budget = _provider(tmp_path, engine="abonnemang")
    assert provider.pick("text", _candidate(), "ctx") is not None
    provider._client.messages.create.assert_called_once()
    assert [row[0] for row in _engines(budget)] == ["api"]


def test_budget_exceeded_in_the_fallback_reaches_the_caller(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ai_engine, "run_claude", _fail)
    provider, _ = _provider(tmp_path, engine="abonnemang", month_cap=0.0)
    with pytest.raises(BudgetExceeded):
        provider.pick("text", _candidate(), "ctx")
    provider._client.messages.create.assert_not_called()


def test_without_a_key_a_failed_claude_skips_only_the_candidate(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ai_engine, "run_claude", _fail)
    provider, budget = _provider(tmp_path, key="", engine="abonnemang")
    assert provider.pick("text", _candidate(), "ctx") is None
    assert provider.rank(["a", "b"], "ctx") is None
    assert _engines(budget) == []


def test_the_module_does_not_import_campaign() -> None:
    import subprocess
    import sys

    code = (
        "import sys; import clipsmith.llm.anthropic_provider; "
        "print(any(m == 'campaign' or m.startswith('campaign.') for m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_rank_with_subscription_uses_claude(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        ai_engine, "run_claude", lambda **kw: {"result": '{"scores": [80, 40]}', "usage": USAGE}
    )
    provider, budget = _provider(tmp_path, engine="abonnemang")
    assert provider.rank(["a", "b"], "ctx") == [80, 40]
    provider._client.messages.create.assert_not_called()
    assert _engines(budget) == [("abonnemang", 0, "kalibrera")]


def test_engine_api_is_the_default_and_never_runs_claude(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ai_engine, "run_claude", _no_claude)
    provider, budget = _provider(tmp_path)
    assert provider.pick("text", _candidate(), "ctx") is not None
    assert [row[0] for row in _engines(budget)] == ["api"]


def test_engine_api_still_needs_a_key() -> None:
    with pytest.raises(ValueError):
        AnthropicProvider("", engine="api")


def test_get_provider_passes_the_engine(monkeypatch) -> None:
    from clipsmith.llm import get_provider
    from clipsmith.settings import AppConfig

    monkeypatch.setattr(
        "campaign.config.load_settings", lambda: SimpleNamespace(ai_engine="abonnemang")
    )
    monkeypatch.setattr("campaign.budget.budget_from_settings", lambda s: None)
    provider = get_provider(AppConfig(), SimpleNamespace(anthropic_api_key=""))
    assert provider._engine == "abonnemang"  # type: ignore[attr-defined]
