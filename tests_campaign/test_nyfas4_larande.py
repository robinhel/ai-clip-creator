"""Ny fas 4 del B: vinnarna i API:t, egna inlägg i lärorundan och vinnarnas varianter först i dagsvalet.
Påhittade inlägg och mätningar i tmp. Inga nätanrop, inga Claude-anrop."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, dagsplan, editor_api, larande, profiles_api, samling, scout  # noqa: F401
from campaign.cliplog import ClipLog
from campaign.profile import load_profile
from campaign.profile_changes import ProfileChanges

from .conftest import PAKET

P = "skiimasktimmy"
NOW = datetime.now(UTC)


def _log(settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _post(
    log: ClipLog,
    speed: float,
    length_s: float | None = 30.0,
    profile: str = P,
    cold: bool | None = None,
) -> int:
    """Ett postat klipp med mätningar efter 1 och 3 timmar (fart speed visningar per timme) och egna features."""
    clip_id = log.add(
        vod_id="123",
        profile=profile,
        file="x.mp4",
        title=f"t{speed}",
        caption="c",
        status="postad",
        start_s=10.0,
        end_s=40.0,
    )
    created = NOW - timedelta(hours=3)
    post_id = log.add_post(
        clip_id,
        "tiktok",
        f"https://www.tiktok.com/@r/video/{clip_id}",
        created=_iso(created),
        account="a1",
    )
    with sqlite3.connect(log.db_path) as db:
        for hours, views in ((1, 50), (3, 50 + 2 * speed)):
            db.execute(
                "INSERT INTO post_views (post_id, views, at) VALUES (?, ?, ?)",
                (post_id, views, _iso(created + timedelta(hours=hours))),
            )
        db.execute(
            "UPDATE posts SET features = ? WHERE id = ?",
            (json.dumps({"length_s": length_s, "cold_open": cold}), post_id),
        )
    return post_id


def _winner(log: ClipLog, post_id: int, ratio: float = 3.0) -> int:
    post = log.get_post(post_id)
    profile = log.get(post["clip_id"])["profile"]
    row = {
        "clip_id": post["clip_id"],
        "post_id": post_id,
        "profile": profile,
        "ratio": ratio,
        "speed": 300.0,
    }
    assert log.add_fast_winner(row, _iso(NOW))
    return post["clip_id"]


# ---------- 1. GET /campaign/fast-winners ----------


@pytest.fixture
def client(settings, monkeypatch) -> TestClient:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.include_router(editor_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def test_fast_winners_gives_the_campaigns_winners_with_all_fields(client, settings):
    log = _log(settings)
    clip_id = _winner(log, _post(log, 300))
    other = _winner(log, _post(log, 300, profile="annan"))

    body = client.get("/campaign/fast-winners", params={"profile": P}).json()
    assert [w["clip_id"] for w in body] == [clip_id]
    assert set(body[0]) == {
        "clip_id",
        "profile",
        "title",
        "account",
        "platform",
        "url",
        "ratio",
        "speed",
        "at",
        "variants",
    }
    assert body[0]["ratio"] == 3.0 and body[0]["platform"] == "tiktok" and body[0]["variants"] == 0

    assert (
        client.get("/campaign/fast-winners", params={"profile": "annan"}).json()[0]["clip_id"]
        == other
    )
    assert client.get("/campaign/fast-winners", params={"profile": "ingen"}).json() == []
    assert {w["clip_id"] for w in client.get("/campaign/fast-winners").json()} == {clip_id, other}


# ---------- 2. Learning ----------


def test_learning_has_own_winners_and_winner_traits_and_the_old_fields(client, settings):
    log = _log(settings)
    clip_id = _winner(log, _post(log, 300))
    _winner(log, _post(log, 300, profile="annan"))

    body = client.get(f"/campaign/profiles/{P}/learning").json()
    assert {"examples", "yes_rate_weeks", "reject_reasons", "views", "recreated"} <= body.keys()
    assert [w["clip_id"] for w in body["own_winners"]] == [clip_id]
    assert body["winner_traits"] == {
        "n": 0,
        "needed": 30,
        "traits": [],
    }  # ett inlägg: inget att jämföra med


# ---------- 3. Lärorundan med egna inlägg ----------


@pytest.fixture
def setup(settings, monkeypatch):
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    monkeypatch.setattr(samling, "refresh_general", lambda s: "0 new clips", raising=False)
    monkeypatch.setattr(samling, "general_posts", lambda s: [], raising=False)
    notes: list = []
    monkeypatch.setattr(scout, "notify_mac", lambda message, url=None: notes.append(message))
    return notes


def _config_clip(settings) -> tuple[int, int]:
    clip = yaml.safe_load((settings.root / "config.timmy.yaml").read_text(encoding="utf-8"))["clip"]
    return clip["min_seconds"], clip["max_seconds"]


def _own_posts(log: ClipLog, n: int = 10) -> None:
    """n snabba korta, n i mitten och n långsamma långa inlägg."""
    for i in range(n):
        _post(log, 400 + i, length_s=20.0)
        _post(log, 100 + i, length_s=30.0)
        _post(log, 10 + i, length_s=40.0)


def test_thirty_own_posts_where_the_winners_are_short_give_a_shorter_length(settings, setup):
    _own_posts(_log(settings))
    for key, value in (("clip.min_seconds", 15), ("clip.max_seconds", 45)):  # appen satte längden
        ProfileChanges(settings.data_dir / "klipp.db").add(P, key, 1, value, "earlier round")

    changes = larande.run_round(load_profile(P, settings.profiles_dir), settings)

    assert {c["key"]: c["new_value"] for c in changes} == {
        "clip.min_seconds": 10,
        "clip.max_seconds": 30,
    }
    assert _config_clip(settings) == (10, 30)
    assert all("20" in c["why"] for c in changes)
    assert all(c["why"].startswith("Your fastest posts") for c in changes)  # källan syns i texten


def test_twenty_nine_own_posts_change_nothing(settings, setup):
    log = _log(settings)
    _own_posts(log)
    with sqlite3.connect(log.db_path) as db:  # ett inlägg mindre med längd
        db.execute("UPDATE posts SET features = ? WHERE id = 1", (json.dumps({"length_s": None}),))

    assert larande.run_round(load_profile(P, settings.profiles_dir), settings) == []
    assert _config_clip(settings) == (15, 45)
    assert setup == []


def test_own_posts_without_a_ratio_or_in_another_campaign_do_not_count(settings, setup):
    log = _log(settings)
    _own_posts(log)
    for _ in range(5):
        _post(log, 500, length_s=60.0, profile="annan")
    clips = larande._clips(load_profile(P, settings.profiles_dir), settings)
    own = [c for c in clips if c["source"] == "own"]
    assert len(own) == 30
    assert all(c["hook_style"] is None and c["hashtags"] is None for c in own)


def test_a_clip_with_two_posts_counts_once_with_its_highest_ratio(settings, setup):
    from campaign import vinnare

    log = _log(settings)
    _own_posts(log)
    post_id = 1
    clip_id = log.get_post(post_id)["clip_id"]
    created = NOW - timedelta(hours=3)
    second = log.add_post(
        clip_id,
        "youtube_shorts",
        "https://www.youtube.com/shorts/abcDEF12345",
        created=_iso(created),
        account="UC1",
    )
    with sqlite3.connect(log.db_path) as db:
        for hours, views in ((1, 50), (3, 50 + 2 * 1000)):
            db.execute(
                "INSERT INTO post_views (post_id, views, at) VALUES (?, ?, ?)",
                (second, views, _iso(created + timedelta(hours=hours))),
            )
    ratios = {r["post_id"]: r["ratio"] for r in vinnare.measure(log, P)}
    own = [
        c
        for c in larande._clips(load_profile(P, settings.profiles_dir), settings)
        if c["source"] == "own"
    ]
    assert len(own) == 30
    assert max(c["ratio"] for c in own) == pytest.approx(max(ratios[post_id], ratios[second]))


# ---------- 4. Dagsvalet ----------


def test_a_variant_of_a_fast_winner_comes_before_other_variants_and_new_clips(settings):
    log = _log(settings)
    winner = _winner(log, _post(log, 300))
    plain = log.get_post(_post(log, 100))["clip_id"]

    def approved(title: str, score: int, version_of: int | None = None) -> int:
        return log.add(
            vod_id="v",
            profile=P,
            file="x.mp4",
            title=title,
            caption="",
            status="godkand",
            start_s=10.0,
            end_s=40.0,
            score=score,
            version_of=version_of,
        )

    new = approved("new", 99)
    plain_variant = approved("plain variant", 50, version_of=plain)
    winner_variant = approved("winner variant", 10, version_of=winner)

    planner = dagsplan._Planner(settings, load_profile(P, settings.profiles_dir))
    assert [c["id"] for c in planner.candidates()] == [winner_variant, plain_variant, new]


def test_a_variant_of_a_winner_that_is_itself_a_version_comes_first(settings):
    """Fixrunda 1, punkt 2: varianten har roten i version_of, inte vinnaren."""
    log = _log(settings)
    root = log.add(vod_id="v", profile=P, file="r.mp4", title="root", caption="", status="renderad")
    winner_post = _post(log, 300)
    winner = log.get_post(winner_post)["clip_id"]
    with sqlite3.connect(log.db_path) as db:
        db.execute("UPDATE clips SET version_of = ? WHERE id = ?", (root, winner))
    _winner(log, winner_post)

    def approved(title: str, score: int, version_of: int | None = None) -> int:
        return log.add(
            vod_id="v",
            profile=P,
            file="x.mp4",
            title=title,
            caption="",
            status="godkand",
            start_s=10.0,
            end_s=40.0,
            score=score,
            version_of=version_of,
        )

    new = approved("new", 99)
    winner_variant = approved("winner variant", 10, version_of=root)

    planner = dagsplan._Planner(settings, load_profile(P, settings.profiles_dir))
    assert [c["id"] for c in planner.candidates()] == [winner_variant, new]
