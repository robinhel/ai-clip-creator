"""Texten per plattform för schemat: regler, inga Claude-anrop."""

from __future__ import annotations

import pytest
import yaml

from campaign.caption import check_caption
from campaign.cliplog import ClipLog
from campaign.instagram_api import InstagramBody
from campaign.plattformstext import caption, platform_fields, youtube_text
from campaign.profile import load_profile
from campaign.tiktok_api import UploadBody
from campaign.youtube import YouTube, tags_length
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
    return platform_fields(clip, platform, caption(settings, clip), _profile(settings))


def _profile(settings):
    return load_profile("skiimasktimmy", settings.profiles_dir)


def test_youtube_title_has_shorts_and_at_most_100_characters(settings):
    fields = _fields(settings, _clip(settings, "Timmy " * 40), "youtube")
    assert len(fields["title"]) <= 100 and fields["title"].endswith(" #Shorts")
    assert fields["privacy"] == "public" and "made_for_kids" not in fields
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


# ---------- YouTube: titel med hashtags, samma beskrivning, taggar (etapp 2) ----------


def _title_hashtags(settings, count, **caption_rules) -> None:
    """Sätt caption.title_hashtags (och andra captionregler) i kopian av Timmys profil."""
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["caption"] = {**data["caption"], "title_hashtags": count, **caption_rules}
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def _text(settings, title: str, tags=(), caption_text: str = "Some caption") -> dict:
    clip = {"title": title, "tags": list(tags)}
    return youtube_text(clip, _profile(settings), caption_text)


def test_without_title_hashtags_youtube_is_as_before(settings):
    clip = _clip(settings, "Clutch 1v3")
    clip["tags"] = ["bodycam", "clutch"]
    fields = _fields(settings, clip, "youtube")
    assert fields["title"] == "Clutch 1v3 #Shorts"
    assert fields["description"] == caption(settings, clip)
    assert fields["tags"] == ["SkiiMaskTimmy", "twitchclips", "fps", "gaming", "bodycam", "clutch"]
    YouTube._check(YouTubeBody(**fields).model_dump(), 30)


def test_title_gets_the_campaign_hashtags_then_the_clips_tags(settings):
    _title_hashtags(settings, 5)
    text = _text(settings, "Timmy  <clutches>", ["bodycam", "Last Round!", "clutch"])
    assert text["title"] == "Timmy clutches #skiimasktimmy #twitchclips #fps #gaming #bodycam #Shorts"
    assert text["description"] == text["title"] + "\ntwitch.tv/skiimasktimmy"  # must_include på egen rad


def test_clip_tags_become_plain_hashtags_without_doubles(settings):
    _title_hashtags(settings, 5, hashtags=["#fps"])
    text = _text(settings, "Big play", ["FPS", "last round", "", "!!", "gta 5", "extra"])
    assert text["title"] == "Big play #fps #lastround #gta5 #extra #Shorts"


def test_a_long_title_drops_hashtags_from_the_end_and_shorts_only_when_it_fits(settings):
    _title_hashtags(settings, 5)
    title = "x" * 70
    text = _text(settings, title, ["bodycam"])
    assert text["title"] == f"{title} #skiimasktimmy #twitchclips"  # 98 tecken; resten och #Shorts får inte plats
    assert len(text["title"]) <= 100

    longest = "y" * 120
    assert _text(settings, longest)["title"] == "y" * 100


def test_shorts_is_added_when_it_just_fits(settings):
    _title_hashtags(settings, 1, hashtags=["#fps"])
    title = "z" * (100 - len(" #fps #Shorts"))
    assert _text(settings, title)["title"] == f"{title} #fps #Shorts"
    assert len(_text(settings, title + "z")["title"]) == 100 - len(" #Shorts") + 1


def test_the_description_has_must_include_only_when_it_is_missing(settings):
    _title_hashtags(settings, 2, hashtags=["#fps"], must_include=["#FPS", "@warcraft"])
    text = _text(settings, "Big play")
    assert text["title"] == "Big play #fps #Shorts"
    assert text["description"] == "Big play #fps #Shorts\n@warcraft"


def test_title_hashtags_go_through_the_schedule_check(settings):
    _title_hashtags(settings, 5)
    clip = _clip(settings, "Clutch 1v3")
    clip["tags"] = ["bodycam"]
    fields = _fields(settings, clip, "youtube")
    assert fields["title"].startswith("Clutch 1v3 #skiimasktimmy") and fields["description"].startswith(fields["title"])
    YouTube._check(YouTubeBody(**fields).model_dump(), 30)


def test_youtube_tags_are_the_streamer_the_hashtags_and_the_clips_tags(settings):
    tags = _text(settings, "x", ["Gaming", "last round", "<bad>"])["tags"]
    assert tags == ["SkiiMaskTimmy", "twitchclips", "fps", "gaming", "last round", "bad"]


def test_youtube_tags_stop_at_500_characters_as_youtube_counts(settings):
    many = [f"long tag number {n:03d}" for n in range(60)]  # 20 tecken + 2 för citattecken
    tags = _text(settings, "x", many)["tags"]
    assert tags_length(tags) <= 500 < tags_length(tags + [many[len(tags) - 4]])
    assert tags[:4] == ["SkiiMaskTimmy", "twitchclips", "fps", "gaming"]
    assert tags_length(["a b", "c"]) == 3 + 2 + 1 + 1


# ---------- fixrunda 1 ----------


def test_with_title_hashtags_tiktok_and_instagram_are_unchanged(settings):  # E7
    clip = _clip(settings, "Clutch 1v3")
    clip["tags"] = ["bodycam"]
    before = {platform: _fields(settings, clip, platform) for platform in ("tiktok", "instagram")}
    _title_hashtags(settings, 5)
    assert {platform: _fields(settings, clip, platform) for platform in ("tiktok", "instagram")} == before


def test_a_sixth_campaign_hashtag_goes_to_the_description_and_it_passes_the_check(settings):
    hashtags = ["#one", "#two", "#three", "#four", "#five", "#six"]
    _title_hashtags(settings, 5, hashtags=hashtags)
    text = _text(settings, "Big play")
    assert text["title"] == "Big play #one #two #three #four #five #Shorts"
    assert text["description"] == text["title"] + "\ntwitch.tv/skiimasktimmy #six"
    assert check_caption(text["description"], _profile(settings)) == []


def test_with_a_tag_line_the_hashtags_go_on_the_tag_line(settings):
    _title_hashtags(settings, 2, hashtags=["#fps"], tag_line="#ad #partner")
    text = _text(settings, "Big play", ["ad"])
    assert text["title"] == "Big play #fps #ad #Shorts"
    assert text["description"] == "Big play twitch.tv/skiimasktimmy\n#ad #partner #fps #Shorts"
    assert check_caption(text["description"], _profile(settings)) == []


def test_clip_tags_with_a_forbidden_word_or_a_swear_word_are_dropped(settings):
    _title_hashtags(settings, 5, hashtags=["#fps"])
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["forbidden_words"] = ["giveaway"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    text = _text(settings, "Big play", ["free giveaway", "bullshit", "clutch"])
    assert text["title"] == "Big play #fps #clutch #Shorts"
    assert text["tags"] == ["SkiiMaskTimmy", "fps", "clutch"]


def test_a_description_that_breaks_the_rules_is_a_value_error(settings):
    _title_hashtags(settings, 5, max_extra_hashtags=1)
    with pytest.raises(ValueError, match="hashtags"):
        _text(settings, "Big play", ["clutch"])


def test_hashtags_keep_letters_like_a_with_ring_and_e_with_accent(settings):
    _title_hashtags(settings, 5, hashtags=["#tjr trading"])
    text = _text(settings, "Big play", ["fjällräven", "café", "x_y!"])
    assert text["title"] == "Big play #tjrtrading #fjällräven #café #xy #Shorts"


def test_youtube_tags_have_no_commas_line_breaks_or_empty_tags(settings):
    tags = _text(settings, "x", ["a,b", "two\nlines", " ", ","])["tags"]
    assert tags == ["SkiiMaskTimmy", "twitchclips", "fps", "gaming", "a b", "two lines"]
