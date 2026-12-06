"""Instagram i schemat: samma uppladdning som knappen, samma spärrar som TikTok. Låtsas-Instagram, inget nätverk."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, schedule, schedule_api
from campaign.cliplog import ClipLog
from campaign.instagram import BUSY, Instagram, InstagramError

from .conftest import set_profile

CAPTION = "Big play twitch.tv/skiimasktimmy #skiimasktimmy #twitchclips #fps #gaming"


class FakeInstagram(Instagram):
    calls: ClassVar[list[tuple]] = []
    error: InstagramError | None = None

    def accounts(self):
        return {"ig1": {"username": "timmy_ig"}, "ig2": {"username": "timmy_ig2"}}

    def upload(self, clip, path, ig_user_id=None, caption=None):
        FakeInstagram.calls.append((clip["id"], ig_user_id, caption))
        if FakeInstagram.error:
            raise FakeInstagram.error
        return {"clip_id": clip["id"], "status": "processing", "created": datetime.now(UTC).isoformat()}


@pytest.fixture
def notes(monkeypatch) -> list[tuple]:
    sent: list[tuple] = []
    monkeypatch.setattr(schedule, "notify_mac", lambda message, url=None: sent.append((message, url)))
    monkeypatch.setattr(schedule, "Instagram", FakeInstagram)
    FakeInstagram.calls, FakeInstagram.error = [], None
    return sent


def _clip(settings, name: str = "a", caption: str = CAPTION) -> int:
    path = settings.out_dir / name / "klipp.mp4"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"mp4")
    return ClipLog(settings.data_dir / "klipp.db").add(
        vod_id="v", profile="skiimasktimmy", file=str(path), title="Timmy lands it", caption=caption,
        status="godkand", start_s=10.0, end_s=40.0)


@pytest.fixture
def client(settings, notes) -> TestClient:
    app = FastAPI()
    app.include_router(api.router)
    app.include_router(schedule_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def _stockholm(days: int, hour: int) -> datetime:
    day = datetime.now(schedule.STOCKHOLM) + timedelta(days=days)
    return day.replace(hour=hour, minute=0, second=0, microsecond=0)


def _add(settings, clip_id, at=None, account="ig1", fields=None):
    return schedule.Schedule(settings).add(clip_id, "instagram", at or datetime.now(UTC) + timedelta(hours=1),
                                           account, {"caption": CAPTION} if fields is None else fields)


def _row(settings, post_id) -> dict:
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.row_factory = sqlite3.Row
        return dict(db.execute("SELECT * FROM scheduled_posts WHERE id = ?", (post_id,)).fetchone())


def test_instagram_is_scheduled_and_uploaded_the_same_way_as_the_button(settings, notes):
    clip_id = _clip(settings)
    post = _add(settings, clip_id)
    assert post["status"] == "waiting" and post["platform"] == "instagram" and post["account"] == "ig1"
    assert post["fields"] == {"caption": CAPTION}

    schedule.Schedule(settings).run_due(now=datetime.fromisoformat(post["at"]) + timedelta(seconds=10))
    assert FakeInstagram.calls == [(clip_id, "ig1", CAPTION)]
    row = _row(settings, post["id"])
    assert row["status"] == "done" and json.loads(row["result"])["status"] == "processing"
    assert "was sent to Instagram" in notes[0][0]


def test_without_a_caption_the_clips_caption_is_checked_and_saved(settings, notes):
    clip_id = _clip(settings)
    assert _add(settings, clip_id, fields={})["fields"] == {"caption": CAPTION}


def test_the_caption_must_follow_the_campaign_rules_like_the_button(settings, notes):
    clip_id = _clip(settings, caption="c")
    with pytest.raises(schedule.ScheduleError, match="twitch.tv/skiimasktimmy"):
        _add(settings, clip_id, fields={})
    with pytest.raises(schedule.ScheduleError, match="at most 30"):
        _add(settings, clip_id, fields={"caption": CAPTION + " " + " ".join(f"#t{n}" for n in range(30))})


def test_an_instagram_post_needs_an_account(settings, notes):
    with pytest.raises(schedule.ScheduleError, match="Instagram account"):
        _add(settings, _clip(settings), account=None)


def test_the_day_limit_counts_instagram_posts_and_button_uploads(settings, notes):
    set_profile(settings, posting={"max_per_day": 2})
    first, second, third, fourth = (_clip(settings, n) for n in "abcd")
    _add(settings, first, at=_stockholm(1, 10))
    with Instagram(settings)._db() as db:  # en uppladdning med knappen samma dag
        db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, caption, created) "
                   "VALUES (?, 'ig1', 'c1', 'published', '', ?)",
                   (fourth, _stockholm(1, 11).astimezone(UTC).isoformat(timespec="seconds")))
    with pytest.raises(schedule.ScheduleError, match="at most 2"):
        _add(settings, second, at=_stockholm(1, 14))
    assert _add(settings, second, at=_stockholm(1, 14), account="ig2")["status"] == "waiting"
    assert _add(settings, third, at=_stockholm(2, 14))["status"] == "waiting"


def test_a_clip_already_on_the_instagram_account_is_not_scheduled(settings, notes):
    clip_id = _clip(settings)
    with Instagram(settings)._db() as db:
        db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, caption, created) "
                   "VALUES (?, 'ig1', 'c1', 'published', '', ?)", (clip_id, datetime.now(UTC).isoformat()))
    with pytest.raises(schedule.ScheduleError) as error:
        _add(settings, clip_id)
    assert error.value.status == 409


def test_a_campaign_without_instagram_cannot_schedule_it(settings, notes):
    set_profile(settings, platforms=["youtube_shorts", "tiktok"])
    with pytest.raises(schedule.ScheduleError, match="does not post on Instagram"):
        _add(settings, _clip(settings))


def test_the_campaign_accounts_apply_to_instagram(settings, notes):
    set_profile(settings, accounts={"instagram_reels": ["timmy_ig"]})
    clip_id = _clip(settings)
    with pytest.raises(schedule.ScheduleError, match="only posts from timmy_ig"):
        _add(settings, clip_id, account="ig2")
    assert _add(settings, clip_id, account="ig1")["status"] == "waiting"


def test_two_instagram_accounts_need_their_own_text(settings, notes):
    set_profile(settings, accounts={"instagram_reels": ["ig1", "ig2"]})
    clip_id = _clip(settings)
    _add(settings, clip_id, account="ig1")
    with pytest.raises(schedule.ScheduleError, match="same text"):
        _add(settings, clip_id, account="ig2")
    other = CAPTION.replace("Big play", "What a shot")
    assert _add(settings, clip_id, account="ig2", fields={"caption": other})["status"] == "waiting"


def test_another_instagram_upload_going_on_waits_for_the_next_round(settings, notes):
    post = _add(settings, _clip(settings))
    FakeInstagram.error = InstagramError(BUSY, 409)
    schedule.Schedule(settings).run_due(now=datetime.fromisoformat(post["at"]) + timedelta(seconds=10))
    assert _row(settings, post["id"])["status"] == "waiting"


def test_an_instagram_error_fails_the_post_with_its_text(settings, notes):
    post = _add(settings, _clip(settings))
    FakeInstagram.error = InstagramError("Sign in to Instagram again under Settings.", 400)
    schedule.Schedule(settings).run_due(now=datetime.fromisoformat(post["at"]) + timedelta(seconds=10))
    row = _row(settings, post["id"])
    assert row["status"] == "failed" and row["error"] == "Sign in to Instagram again under Settings."


def test_the_schedule_route_and_the_accounts_route_take_instagram(client, settings):
    set_profile(settings, accounts={"instagram_reels": ["timmy_ig"]})
    clip_id = _clip(settings)
    answer = client.post(f"/campaign/clips/{clip_id}/schedule", json={
        "platform": "instagram", "at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(), "account": "ig1",
        "fields": {"caption": CAPTION}})
    assert answer.status_code == 201, answer.text
    accounts = client.get(f"/campaign/clips/{clip_id}/accounts", params={"platform": "instagram"}).json()
    assert accounts["accounts"] == [{"account": "ig1", "name": "timmy_ig", "state": "scheduled",
                                     "at": answer.json()["at"], "text": CAPTION}]
