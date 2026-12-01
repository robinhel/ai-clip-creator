"""Lärandet, del A: Content Rewards toppklipp sparas fullt ut, per kampanj och i den allmänna listan
(klippdata/viral/_general.json). Inga riktiga nätverksanrop görs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from campaign import content_views, scout, viral
from campaign.profile import Profile

NOW = datetime(2026, 11, 26, 12, tzinfo=UTC)
CR = "https://contentrewards.com/c/campaigns/abc"
MP4 = "https://cdn.contentrewards.com/a.mp4"


def page_clip(**changes) -> dict:
    """Ett klipp i examples.fetch form."""
    return {
        "rank": 1,
        "platform": "tiktok",
        "views": 5000,
        "name": "klippare",
        "earner_rank": None,
        "post_url": "https://www.tiktok.com/@k/video/1",
        "video_url": MP4,
        "thumbnail_url": None,
        "title": "Toppklipp",
        **changes,
    }


# ---------- content_views: hela toppklippen ----------


def test_the_campaign_page_keeps_the_whole_top_clips(monkeypatch) -> None:
    clip = page_clip()
    monkeypatch.setattr(
        content_views.examples, "fetch", lambda url: {"clips": [clip], "earners": [], "geo": None}
    )

    page = content_views.campaign_page(CR)

    assert page is not None and page["clip_views"] == [5000]
    assert page["top_clips"] == [
        {
            "post_url": clip["post_url"],
            "title": "Toppklipp",
            "platform": "tiktok",
            "views": 5000,
            "video_url": MP4,
            "name": "klippare",
        }
    ]


# ---------- viral.collect: kontraktet till del B ----------


@pytest.fixture
def root(settings, monkeypatch):
    monkeypatch.setenv("KLIPP_ROOT", str(settings.root))
    monkeypatch.setattr(viral, "_now", lambda: NOW)
    monkeypatch.setattr(
        viral,
        "load_secrets",
        lambda: SimpleNamespace(twitch_client_id=None, twitch_client_secret=None),
    )
    return settings.root


def test_collect_gives_source_video_url_views_and_platform(root, monkeypatch) -> None:
    no_mp4 = page_clip(post_url="https://youtube.com/shorts/x", video_url=None, platform="youtube")
    monkeypatch.setattr(
        viral.examples,
        "fetch",
        lambda url: {"clips": [page_clip(), no_mp4], "earners": [], "geo": None},
    )
    profile = Profile(name="testkamp", streamer="Test", raw={"links": {"content_rewards": CR}})

    clips = {c["url"]: c for c in viral.collect(profile)}

    tiktok = clips["https://www.tiktok.com/@k/video/1"]
    assert (tiktok["source"], tiktok["video_url"], tiktok["views"], tiktok["platform"]) == (
        "content_rewards",
        MP4,
        5000,
        "tiktok",
    )
    youtube = clips["https://youtube.com/shorts/x"]
    assert youtube["video_url"] == "https://youtube.com/shorts/x"  # utan mp4: sidans länk
    assert youtube["platform"] == "youtube"
    saved = json.loads((root / "klippdata" / "viral" / "testkamp.json").read_text(encoding="utf-8"))
    assert {c["url"] for c in saved} == set(clips)


def test_a_clip_without_mp4_has_its_page_as_video_url() -> None:
    assert viral._clip("https://clips.twitch.tv/a", 10, None, source="twitch")["video_url"] == (
        "https://clips.twitch.tv/a"
    )


# ---------- den allmänna listan ----------


def test_load_general_is_empty_without_the_file(tmp_path) -> None:
    assert viral.load_general(tmp_path) == []


def _row(db, ref: str, data: dict) -> None:
    db.execute(
        "INSERT INTO scout_campaigns (ref, data, first_seen, updated) VALUES (?, ?, ?, ?)",
        (ref, json.dumps(data), "2026-11-26T00:00:00Z", "2026-11-26T00:00:00Z"),
    )


def test_the_scout_saves_top_clips_from_streamer_and_game_campaigns(settings) -> None:
    s = scout.Scout(settings)
    stream_clip = {
        k: page_clip()[k] for k in ("post_url", "title", "platform", "views", "video_url", "name")
    }
    with s._db() as db:
        _row(db, "a/stream", {"search": {"niche": "streams"}, "top_clips": [stream_clip]})
        _row(
            db,
            "b/game",
            {
                "campaign": {"niche": "gaming"},
                "top_clips": [{**stream_clip, "post_url": None, "views": 900}],
            },
        )
        _row(
            db,
            "c/twitch",
            {"twitch_login": "kanal", "top_clips": [{**stream_clip, "post_url": "https://x.y/z"}]},
        )
        _row(
            db,
            "d/brand",
            {"search": {"niche": "brand"}, "top_clips": [{**stream_clip, "post_url": "https://q"}]},
        )
        _row(
            db, "e/old", {"search": {"niche": "streams"}, "clip_views": [10]}
        )  # läst före top_clips

    s._save_general(NOW)

    general = viral.load_general(settings.data_dir)
    by_campaign = {c["campaign"]: c for c in general}
    assert set(by_campaign) == {"a/stream", "b/game", "c/twitch"}
    a = by_campaign["a/stream"]
    assert (a["source"], a["url"], a["video_url"], a["views"], a["platform"], a["title"]) == (
        "content_rewards",
        stream_clip["post_url"],
        MP4,
        5000,
        "tiktok",
        "Toppklipp",
    )
    assert set(viral._clip("u", 0, None)) <= set(a)  # samma fält som i profilens lista
    assert by_campaign["b/game"]["url"] == MP4  # utan post_url: mp4-länken


def test_the_scout_writes_the_general_list_after_each_run(settings, monkeypatch) -> None:
    s = scout.Scout(settings)
    called: list[str] = []
    monkeypatch.setattr(s, "_refresh_clip_views", lambda now: called.append("views"))
    monkeypatch.setattr(s, "_rescore", lambda now: called.append("score"))
    monkeypatch.setattr(s, "_save_general", lambda now: called.append("general"))

    s._after_alpha(NOW, alpha_failed=False)

    assert called == ["views", "score", "general"]


# ---------- Fixrunda 1 ----------


def test_an_error_in_the_general_list_never_stops_the_notices(
    settings, monkeypatch, caplog
) -> None:
    s = scout.Scout(settings)
    monkeypatch.setattr(s, "_refresh_clip_views", lambda now: None)
    monkeypatch.setattr(s, "_rescore", lambda now: None)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(viral, "save_general", boom)

    s._after_alpha(NOW, alpha_failed=False)  # kastar inte, så _notify körs efteråt

    assert "disk full" in caplog.text


def test_the_general_list_is_written_only_when_it_changed(tmp_path, monkeypatch) -> None:
    writes: list[int] = []
    real = viral._write
    monkeypatch.setattr(viral, "_write", lambda path, clips: writes.append(1) or real(path, clips))
    campaigns = {"a/stream": [page_clip()]}

    viral.save_general(tmp_path, campaigns)
    viral.save_general(tmp_path, campaigns)
    assert len(writes) == 1

    viral.save_general(tmp_path, {"a/stream": [page_clip(views=9000)]})
    assert len(writes) == 2


def test_a_broken_general_list_is_written_again(tmp_path) -> None:
    path = viral._general_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ trasig", encoding="utf-8")

    viral.save_general(tmp_path, {"a/stream": [page_clip()]})

    assert [c["campaign"] for c in viral.load_general(tmp_path)] == ["a/stream"]
