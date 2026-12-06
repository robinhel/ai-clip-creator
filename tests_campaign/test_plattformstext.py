"""Texten per plattform för schemat: regler, inga Claude-anrop."""

from __future__ import annotations

from campaign.caption import check_caption
from campaign.cliplog import ClipLog
from campaign.instagram_api import InstagramBody
from campaign.plattformstext import caption, platform_fields
from campaign.profile import load_profile
from campaign.tiktok_api import UploadBody
from campaign.youtube import YouTube
from campaign.youtube_api import YouTubeBody


def _clip(settings, title: str, caption: str = "") -> dict:
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(1, "v", "skiimasktimmy", "Bodycam")
    return log.get(
        log.add(
            vod_id="v",
            profile="skiimasktimmy",
            file="x.mp4",
            title=title,
            caption=caption,
            status="godkand",
        )
    )


def _fields(settings, clip: dict, platform: str) -> dict:
    """Captionen räknas en gång per klipp och delas av plattformarna."""
    return platform_fields(clip, platform, caption(settings, clip))


def _profile(settings):
    return load_profile("skiimasktimmy", settings.profiles_dir)


def test_youtube_title_has_shorts_and_at_most_100_characters(settings):
    fields = _fields(settings, _clip(settings, "Timmy " * 40), "youtube")
    assert len(fields["title"]) <= 100 and fields["title"].endswith(" #Shorts")
    assert fields["privacy"] == "public" and fields["made_for_kids"] is False
    YouTube._check(YouTubeBody(**fields).model_dump(), 30)  # samma kontroll som schemat gör

    short = _fields(settings, _clip(settings, "Clutch 1v3"), "youtube")
    assert short["title"] == "Clutch 1v3 #Shorts"
    assert check_caption(short["description"], _profile(settings)) == []


def test_tiktok_text_has_the_campaign_hashtags_and_leaves_the_choice_to_robin(settings):
    fields = _fields(settings, _clip(settings, "Clutch 1v3"), "tiktok")
    profile = _profile(settings)
    assert check_caption(fields["title"], profile) == []
    assert all(tag in fields["title"] for tag in profile.hashtags) and "#bodycam" in fields["title"]
    assert len(fields["title"]) <= 2200
    assert (
        "privacy_level" not in fields
    )  # N1: schemats post blir en påminnelse, Robin väljer synlighet
    UploadBody(**fields)


def test_instagram_text_has_the_campaign_hashtags(settings):
    fields = _fields(settings, _clip(settings, "Clutch 1v3"), "instagram")
    assert set(fields) == {"caption"}
    assert check_caption(fields["caption"], _profile(settings)) == []
    InstagramBody(**fields)


def test_a_valid_own_caption_is_kept_and_a_broken_one_is_rebuilt(settings):
    own = "My own text twitch.tv/skiimasktimmy #skiimasktimmy #twitchclips #fps #gaming"
    assert _fields(settings, _clip(settings, "Clutch", own), "tiktok")["title"] == own
    rebuilt = _fields(settings, _clip(settings, "Clutch", "no tags here"), "instagram")["caption"]
    assert rebuilt.startswith("Clutch") and check_caption(rebuilt, _profile(settings)) == []
