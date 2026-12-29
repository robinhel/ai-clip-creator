"""Etapp 2 del B: fliken Learning. Räkningen i metrics.py och GET /campaign/profiles/{id}/learning."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, metrics, profiles_api
from campaign import taste as taste_module
from campaign.cliplog import ClipLog

from .conftest import PAKET

TODAY = date(2026, 12, 2)  # en onsdag; veckan börjar måndag 2026-11-30


def clip(status: str, created: str, reason: str | None = None) -> dict:
    return {"status": status, "created": created, "reject_reason": reason}


# ---------- andel ja per vecka ----------


def test_yes_rate_counts_yes_and_no_per_week_for_eight_weeks():
    clips = [
        clip("godkand", "2026-12-01T10:00:00+00:00"),
        clip("postad", "2026-11-30T08:00:00+00:00"),
        clip("nekad", "2026-12-02T09:00:00+00:00"),
        clip("betald", "2026-11-24T09:00:00+00:00"),
        clip("nekad", "2026-11-23T09:00:00+00:00"),
        clip("nekad", "2026-11-25T09:00:00+00:00"),
    ]
    weeks = metrics.yes_rate_weeks(clips, today=TODAY)
    assert len(weeks) == 8
    assert weeks[-1] == {"week": "2026-11-30", "yes": 2, "no": 1, "yes_pct": pytest.approx(200 / 3)}
    assert weeks[-2] == {"week": "2026-11-23", "yes": 1, "no": 2, "yes_pct": pytest.approx(100 / 3)}
    assert weeks[0]["week"] == "2026-10-12"  # äldst först
    assert weeks[0] == {"week": "2026-10-12", "yes": 0, "no": 0, "yes_pct": None}


def test_yes_rate_skips_undecided_clips_and_clips_older_than_eight_weeks():
    clips = [
        clip("renderad", "2026-12-01T10:00:00+00:00"),  # inget svar än
        clip("underkand", "2026-12-01T10:00:00+00:00"),  # regelkontrollen, inte Robin
        clip("godkand", "2026-10-11T21:00:00+00:00"),  # söndag 23:00 i Stockholm, före veckorna
        clip("postad_utan_lank", "2026-12-01T10:00:00+00:00"),
        clip("godkand", None),  # utan tid
    ]
    weeks = metrics.yes_rate_weeks(clips, today=TODAY)
    assert sum(w["yes"] + w["no"] for w in weeks) == 1
    assert weeks[-1]["yes"] == 1


# ---------- nej-orsaker ----------


def test_yes_rate_weeks_follow_stockholm_time():
    # söndag 23:30 UTC är måndag 00:30 i Stockholm: veckan som börjar 2026-11-30
    weeks = metrics.yes_rate_weeks([clip("godkand", "2026-11-29T23:30:00+00:00")], today=TODAY)
    assert weeks[-1]["yes"] == 1 and weeks[-2]["yes"] == 0


def test_reject_reasons_count_per_reason_with_other_as_one_group():
    clips = [
        clip("nekad", "2026-12-01", "Too long"),
        clip("nekad", "2026-12-01", "Too long"),
        clip("nekad", "2026-12-01", "Other: the joke is lost"),
        clip("nekad", "2026-12-01", "Other: bad audio"),
        clip("nekad", "2026-12-01", "Slow start"),
        clip("nekad", "2026-12-01", None),  # nej utan orsak räknas inte
        clip("godkand", "2026-12-01", None),
    ]
    assert metrics.reject_reasons(clips) == [
        {"reason": "Other", "count": 2},
        {"reason": "Too long", "count": 2},
        {"reason": "Slow start", "count": 1},
    ]


def test_reject_reasons_empty_without_reasons():
    assert metrics.reject_reasons([clip("nekad", "2026-12-01")]) == []


# ---------- visningar ----------


def test_campaign_views_joins_the_clip_title_newest_first():
    clips = [{"id": 1, "title": "Big clutch"}, {"id": 2, "title": "Funny fail"}]
    posts = [
        {
            "clip_id": 1,
            "platform": "tiktok",
            "url": "https://t/1",
            "views": 2500,
            "likes": 30,
            "created": "2026-11-20T10:00:00+00:00",
        },
        {
            "clip_id": 2,
            "platform": "youtube_shorts",
            "url": "https://y/2",
            "views": None,
            "likes": None,
            "created": "2026-11-28T10:00:00+00:00",
        },
        {
            "clip_id": 9,
            "platform": "tiktok",
            "url": "https://t/9",
            "views": 5,
            "likes": 0,
            "created": "2026-11-29T10:00:00+00:00",
        },  # en annan kampanjs klipp
    ]
    assert metrics.campaign_views(clips, posts) == [
        {
            "clip_id": 2,
            "title": "Funny fail",
            "platform": "youtube_shorts",
            "url": "https://y/2",
            "views": None,
            "likes": None,
            "created": "2026-11-28T10:00:00+00:00",
        },
        {
            "clip_id": 1,
            "title": "Big clutch",
            "platform": "tiktok",
            "url": "https://t/1",
            "views": 2500,
            "likes": 30,
            "created": "2026-11-20T10:00:00+00:00",
        },
    ]


# ---------- GET /learning ----------

TASTE = {
    "updated": "2026-11-26T12:00:00Z",
    "profile": "skiimasktimmy",
    "clip_ids": ["v1"],
    "numbers": {},
    "rules": ["Open on the payoff"],
    "summary_en": "Viral clips open on the payoff.",
    "examples": [
        {
            "id": "v1",
            "source": "twitch",
            "platform": "twitch",
            "views": 9000,
            "transcript": "no way he hit that",
            "length_s": 21.0,
            "hook_text": None,
            "first_cut_s": 0.8,
            "payoff_s": 2.1,
            "why": "The payoff comes first.",
        }
    ],
}


@pytest.fixture
def client(settings, monkeypatch) -> TestClient:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def _clip(log: ClipLog, profile: str, status: str, title: str, reason: str | None = None) -> int:
    clip_id = log.add(vod_id="1", profile=profile, file="", title=title, caption="", status=status)
    if reason:
        log.update(clip_id, reject_reason=reason)
    return clip_id


def test_learning_gives_taste_examples_weeks_reasons_and_views(client, settings, monkeypatch):
    monkeypatch.setattr(taste_module, "load_taste", lambda profile: TASTE)
    log = ClipLog(settings.data_dir / "klipp.db")
    posted = _clip(log, "skiimasktimmy", "godkand", "Big clutch")
    log.add_post(posted, "tiktok", "https://www.tiktok.com/@a/video/1")
    log.update_post(log.posts(posted)[0]["id"], views=2500, likes=30)
    _clip(log, "skiimasktimmy", "nekad", "Slow one", "Slow start")
    other = _clip(log, "annan", "godkand", "Not ours")
    log.add_post(other, "tiktok", "https://www.tiktok.com/@b/video/2")

    body = client.get("/campaign/profiles/skiimasktimmy/learning").json()

    assert set(body) == {
        "examples",
        "yes_rate_weeks",
        "reject_reasons",
        "views",
        "recreated",
        "own_winners",
        "winner_traits",
        "score_check",
        "suggestions",
    }  # reglerna kommer från GET /taste
    assert body["examples"] == TASTE["examples"]
    assert len(body["yes_rate_weeks"]) == 8
    assert body["yes_rate_weeks"][-1]["yes"] == 1 and body["yes_rate_weeks"][-1]["no"] == 1
    assert body["reject_reasons"] == [{"reason": "Slow start", "count": 1}]
    assert [(v["title"], v["platform"], v["views"], v["likes"]) for v in body["views"]] == [
        ("Big clutch", "tiktok", 2500, 30)
    ]


def test_learning_without_taste_or_clips_is_empty(client, monkeypatch):
    monkeypatch.setattr(taste_module, "load_taste", lambda profile: None)
    body = client.get("/campaign/profiles/skiimasktimmy/learning").json()
    assert body["examples"] == []
    assert all(w["yes"] == 0 and w["no"] == 0 for w in body["yes_rate_weeks"])
    assert body["reject_reasons"] == [] and body["views"] == []


def test_learning_for_an_unknown_campaign_is_404(client):
    assert client.get("/campaign/profiles/finnsinte/learning").status_code == 404


def test_learning_reads_old_taste_files_without_examples(client, monkeypatch):
    old = {k: v for k, v in TASTE.items() if k != "examples"}
    monkeypatch.setattr(taste_module, "load_taste", lambda profile: old)
    assert client.get("/campaign/profiles/skiimasktimmy/learning").json()["examples"] == []


def test_clip_created_column_is_used_for_the_week(settings):
    """Veckan räknas efter clips.created, som loggen sätter när klippet läggs till."""
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = _clip(log, "skiimasktimmy", "godkand", "x")
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(
            "UPDATE clips SET created = ? WHERE id = ?", ("2026-11-24T09:00:00+00:00", clip_id)
        )
    weeks = metrics.yes_rate_weeks(log.list(), today=TODAY)
    assert weeks[-2]["yes"] == 1
