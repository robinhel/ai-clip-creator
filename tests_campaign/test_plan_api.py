"""Vägarna för kanalpaket, dagens plan och Idag: formen på svaren och 400 med detail vid fel."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, plan_api

from .test_dagsplan import P, add_clip, now  # noqa: F401  (now är en fixtur)
from .test_kanalpaket import connect_accounts


@pytest.fixture
def client(settings, now) -> TestClient:  # noqa: F811
    connect_accounts(settings)
    app = FastAPI()
    app.include_router(plan_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def test_packs_create_list_change_and_delete(client):
    answer = client.post(
        "/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UC1", "tiktok": "tt1"}
    )
    assert answer.status_code == 201, answer.text
    pack = answer.json()
    assert set(pack) >= {
        "id",
        "profile",
        "name",
        "post_time",
        "youtube",
        "tiktok",
        "instagram",
        "youtube_start",
        "tiktok_start",
        "instagram_start",
        "accounts",
    }
    assert pack["post_time"] == "11:00" and pack["instagram"] is None
    assert set(pack["accounts"][0]) == {
        "platform",
        "account",
        "label",
        "start",
        "ready_on",
        "ready",
    }

    assert client.get("/campaign/packs", params={"profile": P}).json() == {"packs": [pack]}
    changed = client.patch(f"/campaign/packs/{pack['id']}", json={"post_time": "12:30"})
    assert changed.status_code == 200 and changed.json()["post_time"] == "12:30"
    assert client.delete(f"/campaign/packs/{pack['id']}").status_code == 204
    assert client.get("/campaign/packs", params={"profile": P}).json() == {"packs": []}
    assert client.delete(f"/campaign/packs/{pack['id']}").status_code == 404
    assert client.patch(f"/campaign/packs/{pack['id']}", json={"name": "B"}).status_code == 404


def test_pack_errors_are_400_with_detail(client):
    answer = client.post("/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UCX"})
    assert answer.status_code == 400 and "not connected" in answer.json()["detail"]
    answer = client.post("/campaign/packs", json={"profile": P, "name": "Main", "youtube": None})
    assert answer.status_code == 400 and "YouTube" in answer.json()["detail"]
    pack = client.post(
        "/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UC1"}
    ).json()
    answer = client.patch(f"/campaign/packs/{pack['id']}", json={"youtube_start": "not a date"})
    assert answer.status_code == 400 and answer.json()["detail"]


def test_plan_schedule_and_today(client, settings):
    client.post("/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UC1"})
    clip = add_clip(settings, "a", 90)

    plan = client.get("/campaign/plan", params={"profile": P}).json()
    assert plan["date"] == "2026-12-06"
    slot = plan["slots"][0]
    assert set(slot) == {
        "pack_id",
        "pack_name",
        "state",
        "clip_id",
        "title",
        "score",
        "posts",
        "reason",
    }
    assert slot["reason"] is None
    assert slot["state"] == "proposed" and slot["clip_id"] == clip
    assert set(slot["posts"][0]) == {
        "platform",
        "account",
        "label",
        "at",
        "status",
        "post_id",
        "reminder",
    }

    answer = client.post("/campaign/plan/schedule", json={"profile": P})
    assert answer.status_code == 200, answer.text
    scheduled = answer.json()
    assert scheduled["skipped"] == []
    assert set(scheduled["scheduled"][0]) == {
        "clip_id",
        "pack_id",
        "platform",
        "account",
        "at",
        "post_id",
    }

    today = client.get("/campaign/today", params={"profile": P}).json()
    assert set(today) == {"date", "goal", "plan", "to_review", "to_submit", "warming", "winners"}
    assert today["plan"][0]["state"] == "scheduled"


def test_plan_errors_are_400_with_detail(client):
    for answer in (
        client.get("/campaign/plan", params={"profile": "finnsinte"}),
        client.get("/campaign/plan", params={"profile": P, "date": "igår"}),
        client.post("/campaign/plan/schedule", json={"profile": P, "date": "2026-12-01"}),
        client.get("/campaign/today", params={"profile": "finnsinte"}),
    ):
        assert answer.status_code == 400 and answer.json()["detail"]


def test_a_changed_plan_is_409(client, settings):
    """N2: expected med förslaget som visades."""
    client.post("/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UC1"})
    clip = add_clip(settings, "a", 50)
    answer = client.post(
        "/campaign/plan/schedule", json={"profile": P, "expected": [{"pack_id": 1, "clip_id": 999}]}
    )
    assert (answer.status_code, answer.json()["detail"]) == (
        409,
        "The plan changed. Look at it again.",
    )
    answer = client.post(
        "/campaign/plan/schedule",
        json={"profile": P, "expected": [{"pack_id": 1, "clip_id": clip}]},
    )
    assert answer.status_code == 200 and answer.json()["scheduled"][0]["clip_id"] == clip


def test_far_dates_unknown_campaigns_and_long_names_are_400(client):
    """N8. 9999-12-31 gav förut 500."""
    for answer in (
        client.get("/campaign/plan", params={"profile": P, "date": "9999-12-31"}),
        client.post("/campaign/plan/schedule", json={"profile": P, "date": "9999-12-31"}),
        client.get("/campaign/packs", params={"profile": "finnsinte"}),
        client.post("/campaign/packs", json={"profile": P, "name": "x" * 81, "youtube": "UC1"}),
    ):
        assert answer.status_code == 400 and answer.json()["detail"]


def test_a_start_date_more_than_a_year_ahead_is_400_and_the_packs_still_load(client):
    """Fixrunda 2. 9999-12-28 gav förut 500, och sedan gav GET /campaign/packs 500."""
    far = "9999-12-28"
    answer = client.post(
        "/campaign/packs",
        json={"profile": P, "name": "Main", "youtube": "UC1", "youtube_start": far},
    )
    assert answer.status_code == 400
    assert answer.json()["detail"] == "The start date can be at most a year ahead."
    pack = client.post(
        "/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UC1"}
    ).json()
    answer = client.patch(f"/campaign/packs/{pack['id']}", json={"youtube_start": far})
    assert answer.status_code == 400
    assert client.get("/campaign/packs", params={"profile": P}).status_code == 200


def test_changes_need_the_api_key(client, monkeypatch):
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    for answer in (
        client.post("/campaign/packs", json={"profile": P, "name": "Main", "youtube": "UC1"}),
        client.patch("/campaign/packs/1", json={"name": "B"}),
        client.delete("/campaign/packs/1"),
        client.post("/campaign/plan/schedule", json={"profile": P}),
    ):
        assert answer.status_code == 401
    assert client.get("/campaign/plan", params={"profile": P}).status_code == 200
    answer = client.post(
        "/campaign/packs",
        json={"profile": P, "name": "Main", "youtube": "UC1"},
        headers={"X-Api-Key": "hemlig"},
    )
    assert answer.status_code == 201
