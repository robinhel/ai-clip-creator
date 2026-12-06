"""Kanalpaket: ett YouTube-konto med valfritt TikTok och Instagram. Påhittade konton i JSON-filer i tmp_path,
fejkad tid. Inga nätverksanrop."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from campaign import api, schedule  # noqa: F401  (api först: annars en cirkulär import)
from campaign.kanalpaket import Packs

from .conftest import set_profile

NOW = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)  # 09:00 svensk tid


def connect_accounts(settings) -> None:
    """Påhittade kopplade konton, som YouTube-, TikTok- och Instagram-klasserna läser dem."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "youtube_accounts.json": {"UC1": {"title": "Timmy Clips", "handle": "@timmyclips"},
                                  "UC2": {"title": "Timmy Two", "handle": "@timmytwo"}},
        "tiktok_accounts.json": {"tt1": {"username": "timmytok", "scopes": ["video.upload", "video.publish"]}},
        "instagram_accounts.json": {"ig1": {"username": "timmyig"}},
    }
    for name, accounts in files.items():
        (settings.data_dir / name).write_text(json.dumps(accounts), encoding="utf-8")


@pytest.fixture
def now(monkeypatch) -> datetime:
    monkeypatch.setattr(schedule, "_now", lambda: NOW)
    return NOW


@pytest.fixture
def packs(settings, now) -> Packs:
    connect_accounts(settings)
    return Packs(settings)


def test_pack_without_youtube_is_refused(packs):
    with pytest.raises(ValueError, match="YouTube"):
        packs.create("skiimasktimmy", {"name": "A", "youtube": None, "tiktok": "tt1"})


def test_account_that_is_not_connected_is_refused(packs):
    with pytest.raises(ValueError, match="not connected"):
        packs.create("skiimasktimmy", {"name": "A", "youtube": "UCX"})
    with pytest.raises(ValueError, match="not connected"):
        packs.create("skiimasktimmy", {"name": "A", "youtube": "UC1", "instagram": "igX"})


def test_account_outside_the_campaign_list_is_refused(packs, settings):
    set_profile(settings, accounts={"youtube_shorts": ["@timmytwo"]})
    with pytest.raises(ValueError, match="only posts from"):
        packs.create("skiimasktimmy", {"name": "A", "youtube": "UC1"})
    assert packs.create("skiimasktimmy", {"name": "A", "youtube": "UC2"})["youtube"] == "UC2"


def test_unknown_campaign_is_refused(packs):
    with pytest.raises(ValueError, match="campaign"):
        packs.create("finnsinte", {"name": "A", "youtube": "UC1"})


def test_ready_dates_count_from_the_start_date(packs):
    pack = packs.create("skiimasktimmy", {"name": "A", "youtube": "UC1", "tiktok": "tt1", "instagram": "ig1"})
    assert (pack["youtube_start"], pack["tiktok_start"], pack["instagram_start"]) == ("2026-12-06",) * 3
    accounts = {a["platform"]: a for a in pack["accounts"]}
    assert [(a["ready_on"], a["ready"]) for a in accounts.values()] == [
        ("2026-12-06", True), ("2026-12-07", False), ("2026-12-11", False)]
    assert [a["label"] for a in accounts.values()] == ["Timmy Clips", "timmytok", "timmyig"]
    assert accounts["tiktok"]["start"] == "2026-12-06" and accounts["tiktok"]["account"] == "tt1"

    old = packs.create("skiimasktimmy", {"name": "B", "youtube": "UC2", "tiktok": "tt1", "instagram": "ig1",
                                         "tiktok_start": "2026-12-05", "instagram_start": "2026-12-01"})
    assert [a["ready"] for a in old["accounts"]] == [True, True, True]


def test_post_time_defaults_follow_the_order_of_the_packs(packs):
    times = [packs.create("skiimasktimmy", {"name": str(n), "youtube": "UC1"})["post_time"] for n in range(5)]
    assert times == ["11:00", "14:00", "17:00", "20:00", "11:00"]
    assert packs.create("skiimasktimmy", {"name": "x", "youtube": "UC1", "post_time": "09:30"})["post_time"] == "09:30"
    with pytest.raises(ValueError, match="HH:MM"):
        packs.create("skiimasktimmy", {"name": "x", "youtube": "UC1", "post_time": "25:00"})


def test_update_list_and_delete(packs):
    pack = packs.create("skiimasktimmy", {"name": "A", "youtube": "UC1"})
    assert pack["tiktok"] is None and pack["tiktok_start"] is None
    changed = packs.update(pack["id"], {"name": "Main", "tiktok": "tt1"})
    assert changed["name"] == "Main" and changed["tiktok"] == "tt1" and changed["tiktok_start"] == "2026-12-06"
    with pytest.raises(ValueError, match="YouTube"):
        packs.update(pack["id"], {"youtube": None})
    assert [p["id"] for p in packs.list("skiimasktimmy")] == [pack["id"]]
    assert packs.list("annan") == []
    packs.delete(pack["id"])
    assert packs.list("skiimasktimmy") == []
    with pytest.raises(LookupError):
        packs.delete(pack["id"])
