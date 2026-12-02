"""Apify: aktörerna för TikTok och Shorts, svaret, kontots gräns och taket per körning. Inga riktiga anrop."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from campaign import apify

TOKEN = "hemlig-testtoken-123"


def test_tiktok_items_give_length_and_hashtags_nested_or_flat() -> None:
    nested = {
        "webVideoUrl": "https://www.tiktok.com/@x/video/1",
        "playCount": 1000,
        "videoMeta": {"duration": 16},
        "hashtags": [{"name": "TwitchClips"}, {"name": "bodycam"}],
        "text": "galet #Bodycam #fyp",
    }
    flat = {
        "webVideoUrl": "https://www.tiktok.com/@y/video/2",
        "playCount": 50,
        "videoMeta.duration": 31.5,
        "text": "lugnt",
    }
    first, second = apify.parse([nested, flat])
    assert first["platform"] == "tiktok" and first["length_s"] == 16
    assert first["hashtags"] == ["twitchclips", "bodycam", "fyp"]
    assert second["length_s"] == 31.5 and second["hashtags"] == []


def test_shorts_items_give_platform_youtube_length_and_hashtags() -> None:
    item = {
        "title": "Insane clutch #Twitch #shorts",
        "url": "https://www.youtube.com/shorts/gnuiMgTzKMQ",
        "viewCount": 1180,
        "date": "2025-06-24T10:01:00.000Z",
        "channelName": "Clipkanal",
        "duration": "00:01:26",
        "hashtags": ["#Gaming"],
    }
    (post,) = apify.parse([item])
    assert post["platform"] == "youtube" and post["source"] == "apify"
    assert post["url"] == item["url"] and post["views"] == 1180 and post["account"] == "Clipkanal"
    assert post["created"] == datetime(2025, 6, 24, 10, 1, tzinfo=UTC)
    assert post["length_s"] == 86 and post["hashtags"] == ["gaming", "twitch", "shorts"]


@pytest.mark.parametrize("duration", [None, "okänd", "", [1]])
def test_missing_or_odd_fields_give_none_and_an_empty_list(duration) -> None:
    item = {
        "url": "https://www.youtube.com/shorts/abc",
        "viewCount": 5,
        "duration": duration,
        "hashtags": "x",
    }
    (post,) = apify.parse([item])
    assert post["length_s"] is None and post["hashtags"] == [] and post["created"] is None


def test_error_rows_and_rows_without_views_are_skipped() -> None:
    items = [
        {"error": "not found", "url": "https://www.youtube.com/@nej"},
        {"url": "https://youtube.com/shorts/a"},
        "trasig",
        {"webVideoUrl": "https://www.tiktok.com/@x/video/1"},
    ]
    assert apify.parse(items) == []


def _limits(data: dict, status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/users/me/limits"
        return httpx.Response(status, json={"data": data})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_the_month_cap_is_read_from_the_account_with_a_margin() -> None:
    free = {"limits": {"maxMonthlyUsageUsd": 5}, "current": {"monthlyUsageUsd": 1.25}}
    assert apify.limits(_limits(free), TOKEN) == (1.25, None, 4.5)
    starter = {"limits": {"maxMonthlyUsageUsd": 39}, "current": {"monthlyUsageUsd": 0}}
    assert apify.limits(_limits(starter), TOKEN)[2] == pytest.approx(35.1)


def test_without_the_accounts_limit_nothing_runs() -> None:
    with pytest.raises(apify.Stopped, match="maxMonthlyUsageUsd"):
        apify.limits(_limits({"current": {"monthlyUsageUsd": 0}}), TOKEN)


def test_the_charge_is_at_most_the_run_cap_the_month_and_the_budget() -> None:
    assert apify.charge_for(0, 4.5) == 1.0
    assert apify.charge_for(0, 4.5, run_cap=0.5) == 0.5
    assert apify.charge_for(3.8, 4.5) == 0.7
    assert apify.charge_for(0, 4.5, left=0.63) == 0.63
    with pytest.raises(apify.Stopped, match="budget"):
        apify.charge_for(0, 4.5, left=0.3)
    with pytest.raises(apify.Stopped, match="less than 0.50"):
        apify.charge_for(4.2, 4.5)


def test_the_shorts_actor_is_run_with_its_own_paths_and_no_tiktok_options() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v2/users/me/limits":
            return httpx.Response(
                200,
                json={
                    "data": {"limits": {"maxMonthlyUsageUsd": 5}, "current": {"monthlyUsageUsd": 0}}
                },
            )
        if request.url.path == "/v2/acts/streamers~youtube-shorts-scraper/runs":
            return httpx.Response(500)
        assert (
            request.url.path
            == "/v2/acts/streamers~youtube-shorts-scraper/run-sync-get-dataset-items"
        )
        return httpx.Response(
            201, json=[{"url": "https://www.youtube.com/shorts/a", "viewCount": 9}]
        )

    costs = []
    posts = apify.run(
        httpx.Client(transport=httpx.MockTransport(handler)),
        TOKEN,
        {"channels": ["twitch"]},
        lambda usage, start, cap: 0.5,
        costs.append,
        actor=apify.SHORTS,
    )
    body = json.loads(seen[1].content)
    assert body == {"channels": ["twitch"]}
    assert posts[0]["platform"] == "youtube" and costs == [0.01]


def test_hashtags_with_other_signs_than_ascii_letters_digits_and_underscore_are_dropped() -> None:
    item = {
        "webVideoUrl": "https://www.tiktok.com/@x/video/1",
        "playCount": 1,
        "hashtags": [{"name": "fypシ゚"}, {"name": "fypシ"}, {"name": "Twitch_Clips2"}],
        "text": "#fypシ #fyp",
    }
    (post,) = apify.parse([item])
    assert post["hashtags"] == ["twitch_clips2", "fyp"]
