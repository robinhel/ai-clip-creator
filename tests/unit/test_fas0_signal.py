"""Fas 0 B1-B4: candidates keep per-signal scores, and the breakdown uses them."""

from __future__ import annotations

import json

import pytest

from clipsmith.api.worker import _build_signal_breakdown
from clipsmith.candidates.builder import _dedupe, load_candidates
from clipsmith.models.candidates import CandidateMoment

pytestmark = pytest.mark.unit


def test_dedupe_keeps_raw_score_per_source():
    raw = [
        (100.0, 30.0, "chat_density", "chat"),
        (110.0, 70.0, "existing_clip", "clip"),
    ]
    (c,) = _dedupe(raw, window_s=60)
    assert c.signal_scores == {"chat_density": 30.0, "existing_clip": 70.0}


def test_dedupe_sums_same_source_in_group():
    raw = [
        (100.0, 10.0, "transcript_hype", "a"),
        (105.0, 15.0, "transcript_hype", "b"),
        (110.0, 20.0, "audio_energy", "c"),
    ]
    (c,) = _dedupe(raw, window_s=60)
    assert c.signal_scores == {"transcript_hype": 25.0, "audio_energy": 20.0}


def test_breakdown_uses_real_shares():
    cand = {
        "score": 50.0,
        "sources": ["chat_density", "existing_clip"],
        "signal_scores": {"chat_density": 30.0, "existing_clip": 70.0},
    }
    assert _build_signal_breakdown(cand) == {"chat_density": 15.0, "existing_clip": 35.0}


def test_breakdown_without_signal_scores_splits_equally():
    cand = {"score": 50.0, "sources": ["chat_density", "existing_clip"]}
    assert _build_signal_breakdown(cand) == {"chat_density": 25.0, "existing_clip": 25.0}


def test_breakdown_with_zero_signal_scores_splits_equally():
    cand = {"score": 40.0, "sources": ["a", "b"], "signal_scores": {"a": 0.0, "b": 0.0}}
    assert _build_signal_breakdown(cand) == {"a": 20.0, "b": 20.0}


def test_breakdown_none_without_sources_or_score():
    assert _build_signal_breakdown({"score": 0.0, "sources": ["a"]}) is None
    assert _build_signal_breakdown({"score": 10.0, "sources": []}) is None


def test_old_candidates_json_without_field_loads(tmp_path):
    path = tmp_path / "candidates.json"
    path.write_text(
        json.dumps([{"t_center": 1.0, "score": 5.0, "sources": ["a"], "reasons": ["r"]}]),
        encoding="utf-8",
    )
    (c,) = load_candidates(path)
    assert c.signal_scores == {}


def test_to_dict_has_signal_scores():
    c = CandidateMoment(
        t_center=1.0, score=5.0, sources=["a"], reasons=["r"], signal_scores={"a": 2.0}
    )
    assert c.to_dict()["signal_scores"] == {"a": 2.0}


def test_breakdown_keeps_source_without_share_as_zero():
    cand = {
        "score": 10.0,
        "sources": ["chat_density", "repliker"],
        "signal_scores": {"chat_density": 4.0},
    }
    assert _build_signal_breakdown(cand) == {"chat_density": 10.0, "repliker": 0.0}
