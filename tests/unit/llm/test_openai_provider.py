"""OpenAIProvider: the answer has room for three headlines with question and quote."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from clipsmith.llm.openai_provider import OpenAIProvider
from clipsmith.models.candidates import CandidateMoment

pytestmark = pytest.mark.unit


def test_the_answer_has_room_for_three_headlines(monkeypatch) -> None:
    client = MagicMock()
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=lambda **k: client))
    message = SimpleNamespace(content='{"include": false}')
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=message)], usage=None
    )
    candidate = CandidateMoment(t_center=120.0, score=25.0, sources=["chat"], reasons=["x"])
    assert OpenAIProvider("test-key").pick("text", candidate, "ctx") is not None
    assert client.chat.completions.create.call_args.kwargs["max_tokens"] >= 1024
