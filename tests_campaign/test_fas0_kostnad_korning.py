"""Fas 0: anrop inne i en körning loggas med körningens run_id, och kostnaden syns i API:t.
Påhittade Claude. Inga riktiga anrop."""

from __future__ import annotations

import sqlite3

from campaign import chat, pipeline
from campaign.brain import Brain
from campaign.budget import budget_from_settings
from campaign.cliplog import ClipLog

from .conftest import FakeClient
from .test_api import client  # noqa: F401  (fixture)
from .test_natt_lage import _run


def _ask(settings) -> None:
    Brain(settings, budget_from_settings(settings), client=FakeClient({"ok": True})).ask(
        purpose="prov", model="claude-haiku-4-5", system="s", content="c", schema={}
    )


def _run_ids(settings) -> list:
    with sqlite3.connect(settings.data_dir / "budget.db") as db:
        return [row[0] for row in db.execute("SELECT run_id FROM usage ORDER BY rowid")]


def test_a_claude_call_in_a_run_gets_the_run_id(client, settings, monkeypatch) -> None:  # noqa: F811
    run_id = _run("pending")
    ClipLog(settings.data_dir / "klipp.db").add_run(run_id, "123", "skiimasktimmy", None)

    def make_clips(*args, **kwargs):
        _ask(settings)
        return None, ""

    monkeypatch.setattr(pipeline, "make_clips", make_clips)
    monkeypatch.setattr(pipeline, "_harvest_clips", lambda *a: None)
    pipeline.run_campaign_vod(run_id, "123", "skiimasktimmy", None, settings)
    _ask(settings)  # utanför körningen
    assert _run_ids(settings) == [run_id, None]


def test_finish_run_logs_with_the_run_id(client, settings, monkeypatch) -> None:  # noqa: F811
    run_id = _run("done")
    monkeypatch.setattr(pipeline, "finish", lambda *a: _ask(settings) or [])
    pipeline.finish_run(run_id, "123", "skiimasktimmy", None, settings)
    assert _run_ids(settings) == [run_id]


def test_the_chat_logs_each_video_with_its_own_run_id(client, settings, monkeypatch) -> None:  # noqa: F811
    first, second = _run("pending"), _run("pending")
    monkeypatch.setattr(chat, "_clip_vod", lambda *a: _ask(settings))
    chat.make_clips(1, [(first, "1", []), (second, "2", [])], "skiimasktimmy", settings)
    assert _run_ids(settings) == [first, second]


def test_the_cost_of_a_run(client, settings) -> None:  # noqa: F811
    run_id = _run("done")
    ClipLog(settings.data_dir / "klipp.db").add_run(run_id, "123", "skiimasktimmy", None)
    from campaign.budget import run_scope

    with run_scope(run_id):
        budget_from_settings(settings).record_apify(0.5, "a")
        budget_from_settings(settings).record("claude-haiku-4-5", "b", 10, 10, engine="abonnemang")
    response = client.get(f"/campaign/runs/{run_id}/cost")
    assert response.status_code == 200
    # Apify kostar men är inget Claude-anrop
    assert response.json() == {"usd": 0.5, "calls": {"api": 0, "abonnemang": 1}}
    assert client.get("/campaign/runs/999/cost").status_code == 404
