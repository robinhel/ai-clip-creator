"""Fälten som schemat (Schedule.add) vill ha per plattform för ett klipp. Bara regler, inga Claude-anrop."""

from __future__ import annotations

import re

from .caption import build_caption, check_caption
from .cliplog import ClipLog
from .config import Settings
from .editor import _game
from .profile import Profile, load_profile
from .tiktok import TITLE_MAX as TIKTOK_MAX
from .youtube import TAGS_MAX, tags_length
from .youtube import TITLE_MAX as YOUTUBE_MAX

SHORTS = " #Shorts"
INSTAGRAM_MAX = 2200  # tecken i en Reels-caption
# Kampanjen betalar bara för visningar på offentliga inlägg, och hjälpen skickar bara in offentliga.
YOUTUBE_PRIVACY = "public"


def caption(settings: Settings, clip: dict) -> str:
    """Klippets caption om den följer kampanjens regler, annars en ny från mallen. ValueError om ingen går."""
    profile = load_profile(clip["profile"], settings.profiles_dir)
    if clip["caption"] and not check_caption(clip["caption"], profile):
        return clip["caption"]
    built = build_caption(
        clip["title"] or "", profile, _game(ClipLog(settings.data_dir / "klipp.db"), clip)
    )
    problems = check_caption(built, profile)
    if problems:
        raise ValueError(" ".join(problems))
    return built


def _plain(text: str) -> str:
    """Utan < och > (YouTube tar dem inte) och med ett blanksteg mellan orden."""
    return " ".join(str(text).replace("<", "").replace(">", "").split())


def _unique(items: list[str]) -> list[str]:
    """Utan tomma och utan dubbletter, oavsett stora och små bokstäver. Första förekomsten behålls."""
    found: dict[str, str] = {}
    for item in items:
        if item:
            found.setdefault(item.lower(), item)
    return list(found.values())


def _youtube_title(clip: dict) -> str:
    title = _plain(clip["title"] or "")
    return (title[: YOUTUBE_MAX - len(SHORTS)].rstrip() + SHORTS).strip()


def _title_tags(clip: dict, profile: Profile) -> list[str]:
    """Profilens hashtags och sedan klippets taggar som # och bara a-z0-9, utan tomma och dubbletter."""
    own = ["#" + re.sub(r"[^a-z0-9]", "", str(tag).lower()) for tag in clip.get("tags") or []]
    return [tag for tag in _unique(["#" + _plain(tag).lstrip("#") for tag in profile.hashtags] + own) if tag != "#"]


def _hashtag_title(clip: dict, profile: Profile, count: int) -> str:
    """E3: titeln, profilens hashtags och klippets taggar som hashtags, högst count och högst 100 tecken.
    " #Shorts" bara när det får plats."""
    title = _plain(clip["title"] or "")[:YOUTUBE_MAX].rstrip()
    tags = _title_tags(clip, profile)[:count]
    while tags and len(" ".join([title, *tags])) > YOUTUBE_MAX:
        tags.pop()
    text = " ".join([title, *tags]).strip()
    if "#shorts" not in text.lower().split() and len(text + SHORTS) <= YOUTUBE_MAX:
        text = (text + SHORTS).strip()
    return text


def youtube_tags(clip: dict, profile: Profile) -> list[str]:
    """E5: streamern, profilens hashtags utan # och klippets taggar, högst TAGS_MAX tecken som YouTube räknar."""
    tags = _unique([_plain(profile.streamer or ""), *(_plain(tag).lstrip("#") for tag in profile.hashtags),
                    *(_plain(tag) for tag in clip.get("tags") or [])])
    while tags_length(tags) > TAGS_MAX:
        tags.pop()
    return tags


def youtube_text(clip: dict, profile: Profile, caption: str) -> dict:
    """Titel, beskrivning och taggar till YouTube. Utan caption.title_hashtags: titeln med " #Shorts" och
    captionen som beskrivning, som förut. Med den: E3 och E4, beskrivningen är titeln plus det som saknas av
    must_include på en egen rad."""
    tags = youtube_tags(clip, profile)
    if profile.caption_title_hashtags is None:
        return {"title": _youtube_title(clip), "description": caption.replace("<", "").replace(">", ""),
                "tags": tags}
    title = _hashtag_title(clip, profile, profile.caption_title_hashtags)
    missing = [_plain(text) for text in profile.caption_must_include if _plain(text).lower() not in title.lower()]
    description = "\n".join([title, " ".join(missing)]) if missing else title
    return {"title": title, "description": description, "tags": tags}


def platform_fields(clip: dict, platform: str, caption: str, profile: Profile) -> dict:
    """Fälten till Schedule.add, med klippets caption (caption ovan, en gång per klipp): YouTubes som YouTubeBody,
    TikToks som UploadBody och Instagrams som knappens body. TikTok får inget privacy_level: schemats post blir
    en påminnelse och Robin väljer själv vem som får se det (TikTok kräver att användaren väljer)."""
    if platform == "youtube":
        return {**youtube_text(clip, profile, caption), "privacy": YOUTUBE_PRIVACY, "notify_subscribers": True}
    if platform == "tiktok":
        _fits(len(caption.encode("utf-16-le")) // 2, TIKTOK_MAX, "TikTok")
        return {
            "title": caption,
            "allow_comment": True,
            "allow_duet": False,
            "allow_stitch": False,
            "brand_organic": False,
            "brand_content": False,
        }
    if platform == "instagram":
        _fits(len(caption), INSTAGRAM_MAX, "Instagram")
        return {"caption": caption}
    raise ValueError(f"Unknown platform: {platform}")


def _fits(length: int, limit: int, name: str) -> None:
    if length > limit:
        raise ValueError(f"The caption is too long. {name} takes at most {limit} characters.")
