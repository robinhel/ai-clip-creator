"""Korta kandidater och hela underlaget för en kampanj, bara ur scoutens sparade data. Inga anrop."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, scout, scout_api
from campaign.cliplog import ClipLog
from campaign.kampanjsession import SILENT_HOURS, Sessions
from campaign.scout import Scout

NOW = datetime.now(UTC)
CR = "https://contentrewards.com/c/campaigns/a1cefc3b-4533-438f-8e70-a7299550f1cf"


def _iso(**ago) -> str:
    return (NOW - timedelta(**ago)).isoformat(timespec="seconds")


def _data(ref: str, state: str | None = "live", join: dict | None = None, **over) -> dict:
    """Samma form som i den riktiga databasen."""
    brand, series = ref.split("/")
    names = {"title": f"{series} clipping", "brand": brand, "brandSlug": brand, "seriesSlug": series}
    where = {"boardSlug": "content-rewards", "ratePer1kUsd": 2, "budgetLeftUsd": 5000, "budgetTotalUsd": 6000,
             "boardFee": 0.1, "openJoin": True, "gateType": "none", "payoutRounds": "every 10 days",
             "joinUrl": "https://clippingalpha.com/go/1?via=mcp", **(join or {})}
    campaign = {**names, "state": state, "platforms": ["tiktok", "youtube"], "about": "Clip the interview.",
                "launchedAt": _iso(hours=24), "alpha": {"netPer1kUsd": 1.8}, "whereToJoin": [where],
                "rules": {"visibility": "visible", "briefGrade": "B", "flags": ["No ad disclosure"],
                          "checklist": [{"kind": "disclosure", "text": "Add #ad to every post"}]},
                "requirements": {"niches": ["podcast"], "dos": ["Show the logo"], "minFollowers": None},
                "pageUrl": f"https://clippingalpha.com/campaigns/{ref}?via=mcp"}
    data = {"search": {**names, "state": "live", "campaignType": "clipping", "platforms": ["tiktok", "youtube"],
                       "budgetLeftUsd": 5000, "budgetTotalUsd": 6000, "openJoin": True},
            "campaign": campaign, "analytics": {"pay": {"minPayoutUsd": 2, "maxPayoutUsd": 500}},
            "cr_url": CR, "detail_at": _iso(hours=1), "clip_views_at": _iso(hours=1),
            "clip_views": [900, 45], "top_clips": [
                {"post_url": "https://www.tiktok.com/@a/video/1", "video_url": "https://cdn.contentrewards.com/1.mp4",
                 "platform": "tiktok", "views": 900, "title": "Wow", "name": "a"}],
            "creator_moments": {"youtube": [], "twitch_vod": []}, "twitch_login": None}
    return {**data, **over}


def _save(settings, ref: str, data: dict | None = None, dismissed: int = 0, updated: str | None = None) -> None:
    found = Scout(settings)
    with found._db() as db:
        db.execute("INSERT OR REPLACE INTO scout_campaigns (ref, data, first_seen, updated, dismissed) "
                   "VALUES (?, ?, ?, ?, ?)",
                   (ref, json.dumps(data or _data(ref)), _iso(hours=5), updated or _iso(minutes=5), dismissed))
    found.rescore()


def _session(settings, ref: str, name: str, closed_at: str | None = None) -> None:
    session_id = Sessions(settings).open(ref, ref, name, name)["id"]
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute("UPDATE campaign_sessions SET closed_at = ? WHERE id = ?", (closed_at, session_id))


@pytest.fixture
def client(settings, monkeypatch) -> TestClient:
    monkeypatch.setattr(scout, "http_client", lambda: pytest.fail("inget nätverk"))
    app = FastAPI()
    app.include_router(api.router)
    app.include_router(scout_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def _candidates(client, **params) -> dict:
    answer = client.get("/campaign/scout/candidates", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _refs(client, **params) -> list[str]:
    return [c["ref"] for c in _candidates(client, **params)["candidates"]]


def _brief(client, ref: str) -> dict:
    answer = client.get(f"/campaign/scout/{ref}/brief")
    assert answer.status_code == 200, answer.text
    return answer.json()


# ---------- vilka som är kandidater ----------


@pytest.mark.parametrize("state", ["paused", "ended"])
def test_a_campaign_that_is_not_open_in_the_details_is_no_candidate(client, settings, state) -> None:
    _save(settings, "a/open")
    _save(settings, "b/closed", _data("b/closed", state=state))  # sökträffen säger live
    answer = _candidates(client)
    assert [c["ref"] for c in answer["candidates"]] == ["a/open"]
    assert answer["removed"] == {"not_live": 1, "not_open_to_join": 0, "taken": 0}


def test_a_campaign_without_details_can_be_a_candidate(client, settings) -> None:
    _save(settings, "a/new", {"search": _data("a/new")["search"]})
    [found] = _candidates(client)["candidates"]
    assert found["ref"] == "a/new" and found["rules"] == [] and found["rules_complete"] is False


@pytest.mark.parametrize("join", [{"openJoin": False}, {"openJoin": True, "gateType": "application_full"}])
def test_a_campaign_that_is_not_open_to_join_is_no_candidate(client, settings, join) -> None:
    _save(settings, "a/gated", _data("a/gated", join=join))
    assert _candidates(client)["removed"]["not_open_to_join"] == 1 and _refs(client) == []


def test_a_taken_campaign_is_no_candidate_until_its_session_is_closed(client, settings) -> None:
    _save(settings, "a/taken")
    _save(settings, "b/free")
    _session(settings, "a/taken", "Anna")
    _session(settings, "b/free", "Bo", closed_at=_iso(days=1))
    answer = _candidates(client)
    assert [c["ref"] for c in answer["candidates"]] == ["b/free"] and answer["removed"]["taken"] == 1
    assert (_brief(client, "a/taken")["taken_by"], _brief(client, "a/taken")["earlier_sessions"]) == ("Anna", 0)
    assert (_brief(client, "b/free")["taken_by"], _brief(client, "b/free")["earlier_sessions"]) == (None, 1)


def test_a_campaign_is_taken_also_when_its_session_has_been_silent_for_long(client, settings) -> None:
    """K11: den fortsätts med /kampanj namn, och är ledig först när sessionen är stängd."""
    _save(settings, "a/taken")
    sessions = Sessions(settings, now=lambda: NOW - timedelta(hours=SILENT_HOURS + 1))
    sessions.open("a/taken", "A", "Anna", "anna")
    assert Sessions(settings).list()["sessions"][0]["free"] is True  # går att ta över
    answer = _candidates(client)
    assert answer["candidates"] == [] and answer["removed"]["taken"] == 1
    assert _brief(client, "a/taken")["taken_by"] == "Anna"


def test_hidden_campaigns_are_no_candidates_and_the_limit_holds(client, settings) -> None:
    for number in range(4):
        _save(settings, f"a/c{number}", dismissed=int(number == 0))
    assert sorted(_refs(client)) == ["a/c1", "a/c2", "a/c3"] and len(_refs(client, limit=2)) == 2
    assert [client.get(f"/campaign/scout/candidates?limit={n}").status_code for n in (0, 21, 20)] == [422, 422, 200]


# ---------- vad som står i dem ----------


def test_a_candidate_has_what_a_session_needs_to_choose(client, settings) -> None:
    _save(settings, "a/one")
    (settings.profiles_dir / "ett.yaml").write_text("name: ett\nscout_ref: a/one\n", encoding="utf-8")
    (settings.profiles_dir / "trasig.yaml").write_text("a: [", encoding="utf-8")
    Scout(settings)._put(updated_at="2026-12-28T10:00:00+00:00")
    answer = _candidates(client)
    [found] = answer["candidates"]
    assert answer["scout_updated_at"] == "2026-12-28T10:00:00+00:00"
    assert found["rules"] == [{"kind": "disclosure", "text": "Add #ad to every post"}]
    assert (found["flags"], found["brief_grade"], found["profile"]) == (["No ad disclosure"], "B", "ett")
    assert (found["net_rate_usd"], found["min_views"], found["max_payout_usd"]) == (1.8, 1000, 500)
    assert (found["top_clip_views"], found["top_clip_count"]) == ([900, 45], 2)
    assert found["cr_url"] == CR and found["checked_at"] == _iso(hours=1)
    assert len(found["weakest"]) == 3 and set(found["weakest"][0]) == {"label", "fact"}
    assert found["organizer_flag"] is None


def _median_fact(client) -> str:
    return next(part["fact"] for part in _brief(client, "a/one")["parts"] if part["key"] == "minimum")


def test_the_median_is_an_assumption_until_robin_has_enough_posts(client, settings) -> None:
    _save(settings, "a/one")
    answer = _candidates(client)
    assert (answer["median_views"], answer["median_is_default"]) == (1260, True)
    assert "median_views" not in answer["candidates"][0]
    assert "assumed to be 1,260" in _median_fact(client) and "your median is 1,260" not in _median_fact(client)

    log = ClipLog(settings.data_dir / "klipp.db")
    for i in range(20):
        clip_id = log.add(vod_id="1", profile="skiimasktimmy", file=f"/x/{i}.mp4", title="t", caption="c",
                          status="postad")
        log.add_post(clip_id, "tiktok", f"https://www.tiktok.com/@a/video/{i}")
    with log._db() as db:
        db.execute("UPDATE posts SET views = 3000")
    Scout(settings).rescore()
    answer = _candidates(client)
    assert (answer["median_views"], answer["median_is_default"]) == (3000, False)
    assert "your median is 3,000" in _median_fact(client)


@pytest.mark.parametrize(("over", "about", "kind"), [
    ({"twitch_login": "timmy"}, "Clip it.", "twitch"),
    ({"creator_moments": {"youtube": [{"url": "u"}], "twitch_vod": []}}, "Use the footage.", "youtube"),
    ({}, "Cut clips from the approved folder.", "files"),
    ({}, "Post clips of the cake.", "unknown"),
])
def test_the_material_says_where_the_video_comes_from(client, settings, over, about, kind) -> None:
    data = _data("a/one", **over)
    data["campaign"]["about"] = about
    _save(settings, "a/one", data)
    material = _candidates(client)["candidates"][0]["material"]
    assert material["kind"] == kind
    assert material["twitch_channel"] == over.get("twitch_login")
    assert material["youtube_moments"] == len(over.get("creator_moments", {}).get("youtube", []))


def test_newer_details_win_over_an_old_search_hit_for_the_budget(client, settings) -> None:
    """Sett i riktig data: sökträffen sa 6 500 dollar kvar, detaljerna tre dagar senare 55."""
    data = _data("a/one", join={"budgetLeftUsd": 55})
    _save(settings, "a/one", data, updated=_iso(hours=48))
    assert _candidates(client)["candidates"][0]["budget_left_usd"] == 55
    _save(settings, "a/one", data)  # sökträffen är nyare än detaljerna
    assert _candidates(client)["candidates"][0]["budget_left_usd"] == 5000


def test_a_list_with_twelve_rules_may_miss_some(client, settings) -> None:
    """ClippingAlpha ger aldrig fler än 12 regler, så 12 kan betyda att det finns fler."""
    data = _data("a/one")
    data["campaign"]["rules"]["checklist"] = [{"kind": "do", "text": f"Rule {n}"} for n in range(12)]
    _save(settings, "a/one", data)
    assert _candidates(client)["candidates"][0]["rules_complete"] is False
    assert _brief(client, "a/one")["rules_complete"] is False
    _save(settings, "a/one")
    assert _brief(client, "a/one")["rules_complete"] is True


def test_eight_long_candidates_stay_under_25_000_characters(client, settings) -> None:
    for number in range(8):
        data = _data(f"a/c{number}", clip_views=[1234567] * 10)
        data["campaign"].update(title="T" * 900, brand="B" * 900, about="Long text " * 300)
        data["campaign"]["rules"].update(checklist=[{"kind": "custom", "text": "Rule text " * 80}] * 12,
                                         flags=["Rules changed later " * 9] * 9)
        _save(settings, f"a/c{number}", data)
    answer = client.get("/campaign/scout/candidates?limit=8")
    assert len(answer.json()["candidates"]) == 8 and len(answer.text) < 25_000
    first = answer.json()["candidates"][0]
    assert first["about"].endswith("… [cut]") and first["rules"][0]["text"].endswith("… [cut]")
    assert len(_brief(client, "a/c0")["about"]) == 3000  # underlaget kapas aldrig


def test_the_brief_has_everything_that_is_saved(client, settings) -> None:
    data = _data("a/one", creator_moments={"youtube": [{"url": "https://www.youtube.com/watch?v=x"}],
                                           "twitch_vod": []})
    data["geo"] = {"priced": True, "rates": {"tiers": [], "restOfWorld": [
        {"platform": "tiktok", "rate": 200}, {"platform": "youtube", "rate": 0}]},
        "payout_model": [{"platform": "tiktok", "rate": 0, "minPayout": 200, "maxPayout": 50000},
                         {"platform": "youtube", "rate": 0, "minPayout": 200, "maxPayout": 50000}]}
    _save(settings, "a/one", data)
    brief = _brief(client, "a/one")
    assert brief["requirements"] == {"niches": ["podcast"], "dos": ["Show the logo"]}
    assert brief["top_clips"] == data["top_clips"] and brief["creator_moments"] == data["creator_moments"]
    assert brief["payment"]["platforms"] == [
        {"platform": "tiktok", "rate_usd": 2.0, "net_rate_usd": 1.8, "min_payout_usd": 2.0, "max_payout_usd": 500.0},
        {"platform": "youtube", "rate_usd": 0.0, "net_rate_usd": 0.0, "min_payout_usd": 2.0, "max_payout_usd": 500.0}]
    assert "YouTube" in brief["payment"]["country_note"] and brief["payment"]["rounds"] == "every 10 days"
    assert brief["state"] == "live" and len(brief["parts"]) == 11
    assert brief["when_checked"] == {"search": _iso(minutes=5), "details": _iso(hours=1), "clips": _iso(hours=1)}


def test_the_brief_works_for_a_closed_campaign_and_one_without_a_score(client, settings) -> None:
    _save(settings, "a/closed", _data("a/closed", state="ended"))
    assert _brief(client, "a/closed")["state"] == "ended"
    with Scout(settings)._db() as db:
        db.execute("INSERT INTO scout_campaigns (ref, data) VALUES ('a/raw', '{}')")
    assert _brief(client, "a/raw")["parts"] == []


def test_an_unknown_campaign_gives_404(client) -> None:
    assert client.get("/campaign/scout/finns/inte/brief").status_code == 404
