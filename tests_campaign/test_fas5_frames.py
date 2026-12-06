"""Fas 5, A10: bildrutor i urvalet slås på per kampanj och loggas med eget syfte."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from campaign import pipeline
from clipsmith import llm
from clipsmith.llm import anthropic_provider
from clipsmith.llm.anthropic_provider import AnthropicProvider
from clipsmith.models.candidates import CandidateMoment


def _profile(frames: int | None) -> SimpleNamespace:
    p = SimpleNamespace(name="test", clipsmith_config="config.yaml")
    if frames is not None:
        p.frames = frames
    return p


def _cfg(tmp_path: Path, frames: int | None, yaml_frames: int = 0):
    (tmp_path / "config.yaml").write_text(f"llm:\n  provider: anthropic\n  frames: {yaml_frames}\n")
    return pipeline.clipsmith_config(_profile(frames), SimpleNamespace(root=tmp_path))  # type: ignore[arg-type]


def test_profile_frames_reach_the_config(tmp_path) -> None:
    assert _cfg(tmp_path, 4).llm.frames == 4


def test_frames_zero_keeps_the_config_value(tmp_path) -> None:
    assert _cfg(tmp_path, 0, yaml_frames=2).llm.frames == 2
    assert _cfg(tmp_path, None, yaml_frames=2).llm.frames == 2  # profil utan fältet


def test_frames_reach_the_provider(tmp_path, monkeypatch) -> None:
    cfg = _cfg(tmp_path, 3)
    monkeypatch.setattr("campaign.config.load_settings", lambda: SimpleNamespace(ai_engine="api"))
    monkeypatch.setattr("campaign.budget.budget_from_settings", lambda _s: MagicMock())
    provider = llm.get_provider(
        cfg,
        SimpleNamespace(anthropic_api_key="test-key"),
        video=tmp_path / "v.mp4",  # type: ignore[arg-type]
    )
    assert provider._frames == 3  # type: ignore[attr-defined]


def _answer() -> SimpleNamespace:
    payload = {
        "include": True,
        "start_offset_s": 110.0,
        "end_offset_s": 135.0,
        "title_es": "x",
        "reason": "y",
    }
    usage = SimpleNamespace(
        input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(payload))], usage=usage
    )


@pytest.mark.parametrize(("frames", "purpose"), [(2, "valja+bilder"), (0, "valja")])
def test_calls_with_images_get_their_own_purpose(tmp_path, monkeypatch, frames, purpose) -> None:
    monkeypatch.setattr(anthropic_provider, "_frame", lambda *_a, **_k: b"jpg")
    budget = MagicMock()
    provider = AnthropicProvider("test-key", budget=budget, frames=frames, video=tmp_path / "v.mp4")
    provider._client = MagicMock()
    provider._client.messages.create.return_value = _answer()
    candidate = CandidateMoment(t_center=120.0, score=25.0, sources=["chat_density"], reasons=["x"])
    assert provider.pick("text", candidate, "ctx") is not None
    assert budget.record.call_args.args[1] == purpose
    images = [
        b
        for b in provider._client.messages.create.call_args.kwargs["messages"][0]["content"]
        if b["type"] == "image"
    ]
    assert len(images) == frames
