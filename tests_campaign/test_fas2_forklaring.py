"""Fas 2: förklarad poäng. En kort text per signal (E1), sparad med ögonblicken (E2 i test_fas2_sok.py)."""

from __future__ import annotations

import json

from campaign import explain
from clipsmith.models.candidates import CandidateMoment


def _chat(times: list[float], clip_at: tuple[float, ...] = ()) -> list[dict]:
    return [
        {
            "time_in_seconds": t,
            "message": "!clip" if t in clip_at else "lol",
            "is_clip_command": t in clip_at,
        }
        for t in times
    ]


def _candidate(sources: list[str], reasons: list[str] | None = None) -> CandidateMoment:
    return CandidateMoment(t_center=110.0, score=50.0, sources=sources, reasons=reasons or [])


def test_e1_chat_is_explained_when_it_is_at_least_twice_as_dense() -> None:
    # 60 meddelanden jämnt över 3600 s (snitt 1 per minut) och 8 till inom 100-130 s (16 per minut)
    chat = _chat([i * 60.0 for i in range(60)] + [100 + i * 3 for i in range(8)])
    assert explain.why(_candidate(["chat_density"]), 100, 130, chat)[0].startswith("chat ×")
    calm = _chat([i * 60.0 for i in range(60)])
    assert not any(text.startswith("chat") for text in explain.why(_candidate([]), 130, 160, calm))


def test_e1_twitch_clip_views_clip_commands_and_the_other_signals() -> None:
    candidate = _candidate(
        ["existing_clip", "clip_command", "transcript_hype", "audio_energy", "funny_line"],
        ["Twitch clip 'abc' (1200 views): 'wow'", "Twitch clip 'def' (40 views): 'eh'"],
    )
    chat = _chat([105.0, 106.0, 300.0], clip_at=(105.0, 106.0))
    texts = explain.why(candidate, 100, 130, chat)
    assert "Twitch clip with 1,200 views" in texts
    assert "!clip ×2" in texts
    assert {"hype words", "loud audio", "funny line"} <= set(texts)


def test_e1_search_matches_and_no_signals() -> None:
    texts = explain.why(_candidate([]), 0, 30, [], {"rage": 3, "clutch": 1})
    assert texts == ["matches 'rage' ×3", "matches 'clutch' ×1"]
    assert explain.why(_candidate([]), 0, 30, []) == []


def test_load_chat_reads_the_messages_and_tolerates_a_missing_file(tmp_path) -> None:
    assert explain.load_chat(tmp_path) == []
    (tmp_path / "chat.json").write_text(
        json.dumps({"video_id": "1", "messages": _chat([1.0])}), encoding="utf-8"
    )
    assert explain.load_chat(tmp_path)[0]["time_in_seconds"] == 1.0
    (tmp_path / "chat.json").write_text("{trasig", encoding="utf-8")
    assert explain.load_chat(tmp_path) == []
