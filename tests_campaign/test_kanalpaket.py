"""Kanalpaket: ett YouTube-konto med valfritt TikTok och Instagram. Påhittade konton i JSON-filer i tmp_path,
fejkad tid. Inga nätverksanrop."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime

import pytest

from campaign import api, schedule  # noqa: F401  (api först: annars en cirkulär import)
from campaign.kanalpaket import PackMissing, Packs

from .conftest import set_profile

NOW = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)  # 09:00 svensk tid


def connect_accounts(settings) -> None:
    """Påhittade kopplade konton, som YouTube-, TikTok- och Instagram-klasserna läser dem."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "youtube_accounts.json": {
            "UC1": {"title": "Timmy Clips", "handle": "@timmyclips", "refresh_token": "r"},
            "UC2": {"title": "Timmy Two", "handle": "@timmytwo", "refresh_token": "r"},
            "UC3": {"title": "Logged Out", "refresh_token": "r", "needs_login": True},
            **{f"UC{n}": {"title": f"Extra {n}", "refresh_token": "r"} for n in range(4, 9)},
        },
        "tiktok_accounts.json": {
            "tt1": {
                "username": "timmytok",
                "scopes": ["video.upload", "video.publish"],
                "refresh_expires_at": "2027-06-01T00:00:00+00:00",
            },
            "tt2": {"username": "oldtok", "refresh_expires_at": "2026-12-01T00:00:00+00:00"},
        },
        "instagram_accounts.json": {
            "ig1": {"username": "timmyig", "access_token": "t"},
            "ig2": {"username": "noig"},
        },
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
    pack = packs.create(
        "skiimasktimmy", {"name": "A", "youtube": "UC1", "tiktok": "tt1", "instagram": "ig1"}
    )
    assert (pack["youtube_start"], pack["tiktok_start"], pack["instagram_start"]) == (
        "2026-12-06",
    ) * 3
    accounts = {a["platform"]: a for a in pack["accounts"]}
    assert [(a["ready_on"], a["ready"]) for a in accounts.values()] == [
        ("2026-12-06", True),
        ("2026-12-07", False),
        ("2026-12-11", False),
    ]
    assert [a["label"] for a in accounts.values()] == ["Timmy Clips", "timmytok", "timmyig"]
    assert accounts["tiktok"]["start"] == "2026-12-06" and accounts["tiktok"]["account"] == "tt1"

    old = packs.create(
        "skiimasktimmy",
        {
            "name": "B",
            "youtube": "UC2",
            "tiktok": "tt1",
            "instagram": "ig1",
            "tiktok_start": "2026-12-05",
            "instagram_start": "2026-12-01",
        },
    )
    assert [a["ready"] for a in old["accounts"]] == [True, True, True]


def test_post_time_defaults_follow_the_order_of_the_packs(packs):
    times = [
        packs.create("skiimasktimmy", {"name": str(n), "youtube": f"UC{n + 4}"})["post_time"]
        for n in range(5)
    ]
    assert times == ["11:00", "14:00", "17:00", "20:00", "11:00"]
    assert (
        packs.create("skiimasktimmy", {"name": "x", "youtube": "UC1", "post_time": "09:30"})[
            "post_time"
        ]
        == "09:30"
    )
    with pytest.raises(ValueError, match="HH:MM"):
        packs.create("skiimasktimmy", {"name": "x", "youtube": "UC2", "post_time": "25:00"})


def test_update_list_and_delete(packs):
    pack = packs.create("skiimasktimmy", {"name": "A", "youtube": "UC1"})
    assert pack["tiktok"] is None and pack["tiktok_start"] is None
    changed = packs.update(pack["id"], {"name": "Main", "tiktok": "tt1"})
    assert (
        changed["name"] == "Main"
        and changed["tiktok"] == "tt1"
        and changed["tiktok_start"] == "2026-12-06"
    )
    with pytest.raises(ValueError, match="YouTube"):
        packs.update(pack["id"], {"youtube": None})
    assert [p["id"] for p in packs.list("skiimasktimmy")] == [pack["id"]]
    assert packs.list("annan") == []
    packs.delete(pack["id"])
    assert packs.list("skiimasktimmy") == []
    with pytest.raises(PackMissing):
        packs.delete(pack["id"])


def test_an_account_that_needs_login_is_refused(packs):
    """N5: needs_login, en gammal token eller ingen token."""
    for data in (
        {"youtube": "UC3"},
        {"youtube": "UC1", "tiktok": "tt2"},
        {"youtube": "UC1", "instagram": "ig2"},
    ):
        with pytest.raises(ValueError, match="Log in again"):
            packs.create("skiimasktimmy", {"name": "A", **data})


def test_patch_only_checks_the_accounts_that_changed(packs, settings):
    pack = packs.create("skiimasktimmy", {"name": "A", "youtube": "UC1", "tiktok": "tt1"})
    path = settings.data_dir / "tiktok_accounts.json"
    accounts = json.loads(path.read_text())
    accounts["tt1"]["refresh_expires_at"] = (
        "2026-12-01T00:00:00+00:00"  # TikTok har gått ut sedan dess
    )
    path.write_text(json.dumps(accounts))
    assert packs.update(pack["id"], {"name": "Renamed"})["name"] == "Renamed"
    with pytest.raises(ValueError, match="Log in again"):
        packs.update(pack["id"], {"youtube": "UC3"})


def test_a_youtube_channel_is_only_in_one_pack(packs, settings):
    """N4: inte heller i en annan kampanj."""
    shutil.copy(settings.profiles_dir / "skiimasktimmy.yaml", settings.profiles_dir / "annan.yaml")
    first = packs.create("skiimasktimmy", {"name": "One", "youtube": "UC1"})
    with pytest.raises(ValueError, match="This YouTube channel is already in the pack One."):
        packs.create("skiimasktimmy", {"name": "Two", "youtube": "UC1"})
    with pytest.raises(ValueError, match="already in the pack One"):
        packs.create("annan", {"name": "Two", "youtube": "UC1"})
    second = packs.create("skiimasktimmy", {"name": "Two", "youtube": "UC2"})
    with pytest.raises(ValueError, match="already in the pack One"):
        packs.update(second["id"], {"youtube": "UC1"})
    assert packs.update(first["id"], {"youtube": "UC1", "name": "Same"})["name"] == "Same"


def test_name_length_campaign_name_and_missing_pack(packs):
    """N8: namnet högst 80 tecken, kampanjen bland profilerna och en egen felklass för ett saknat paket."""
    with pytest.raises(ValueError, match="80"):
        packs.create("skiimasktimmy", {"name": "x" * 81, "youtube": "UC1"})
    assert packs.create("skiimasktimmy", {"name": "x" * 80, "youtube": "UC1"})
    with pytest.raises(ValueError, match="campaign"):
        packs.create("../profiles/skiimasktimmy", {"name": "A", "youtube": "UC2"})
    for call in (
        lambda: packs.get(999),
        lambda: packs.update(999, {"name": "B"}),
        lambda: packs.delete(999),
    ):
        with pytest.raises(PackMissing) as error:
            call()
        assert not isinstance(error.value, LookupError)


def test_a_start_date_at_most_a_year_ahead(packs):
    """Fixrunda 2: högst 365 dagar fram, kontrollerat före INSERT och UPDATE."""
    pack = packs.create(
        "skiimasktimmy", {"name": "Main", "youtube": "UC1", "youtube_start": "2027-12-06"}
    )
    assert pack["youtube_start"] == "2027-12-06"  # i dag plus 365 dagar går
    for start in ("2027-12-07", "9999-12-28"):
        with pytest.raises(ValueError, match="at most a year ahead"):
            packs.create(
                "skiimasktimmy", {"name": "Other", "youtube": "UC2", "youtube_start": start}
            )
        with pytest.raises(ValueError, match="at most a year ahead"):
            packs.update(pack["id"], {"tiktok": "tt1", "tiktok_start": start})
    assert [p["name"] for p in packs.list("skiimasktimmy")] == ["Main"]
