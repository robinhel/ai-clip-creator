"""Fälten som schemat (Schedule.add) vill ha per plattform för ett klipp. Bara regler, inga Claude-anrop."""

from __future__ import annotations

import re

from .caption import _has, build_caption, check_caption, forbidden_problems
from .cliplog import ClipLog
from .config import Settings
from .editor import _game
from .profile import Profile, load_profile
from .tiktok import TITLE_MAX as TIKTOK_MAX
from .rubrik import SWEAR
from .youtube import TAG_MAX, TAGS_MAX, tags_length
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


def _tag(text: str) -> str:
    """En tagg utan <, >, komma och radbrytning. YouTube tar inte dem."""
    return _plain(str(text).replace(",", " "))


def _clip_tags(clip: dict, profile: Profile) -> list[str]:
    """Klippets taggar rensade, utan dem med kampanjens förbjudna ord eller en svordom."""
    tags = (_tag(tag) for tag in clip.get("tags") or [])
    return [tag for tag in tags if _allowed(tag, profile)]


def _allowed(tag: str, profile: Profile) -> bool:
    """Kollar också den hopskrivna formen, eftersom hashtagen blir "#giveaway" av "give away"."""
    return not any(SWEAR.search(text) or forbidden_problems(text, profile)
                   for text in (tag, re.sub(r"[\W_]", "", tag)))


def _title_tags(clip: dict, profile: Profile) -> list[str]:
    """Profilens hashtags och sedan klippets taggar som # och bara bokstäver och siffror (även å, ä, ö och é),
    utan tomma och dubbletter."""
    tags = ["#" + re.sub(r"[\W_]", "", str(tag).lower()) for tag in [*profile.hashtags, *_clip_tags(clip, profile)]]
    return [tag for tag in _unique(tags) if tag != "#"]


def _hashtag_title(clip: dict, profile: Profile, count: int) -> str:
    """E3: titeln, profilens hashtags och klippets taggar som hashtags, högst count och högst 100 tecken.
    " #Shorts" bara när det får plats."""
    title = _plain(clip["title"] or "")[:YOUTUBE_MAX].rstrip()
    tags = _title_tags(clip, profile)[:count]
    while tags and len(" ".join([title, *tags])) > YOUTUBE_MAX:
        tags.pop()
    return _with_shorts(" ".join([title, *tags]).strip())


def _with_shorts(text: str) -> str:
    """" #Shorts" sist, bara när det får plats och inte redan står där."""
    if "#shorts" in text.lower().split() or len(text + SHORTS) > YOUTUBE_MAX:
        return text
    return (text + SHORTS).strip()


def youtube_tags(clip: dict, profile: Profile) -> list[str]:
    """E5: streamern, profilens hashtags utan # och klippets taggar, högst TAGS_MAX tecken som YouTube räknar."""
    tags = _unique([_tag(profile.streamer or ""), *(_tag(tag).lstrip("#") for tag in profile.hashtags),
                    *_clip_tags(clip, profile)])
    tags = [tag for tag in tags if len(tag) <= TAG_MAX]
    while tags_length(tags) > TAGS_MAX:
        tags.pop()
    return tags


def with_tags(settings: Settings, clip: dict, video: dict) -> dict:
    """Valen till YouTube.upload. Utan taggar (None): klippets taggar. En kampanjfil som inte går att läsa ger inga
    taggar, så att uppladdningen ändå går."""
    if video.get("tags") is not None:
        return video
    try:
        profile = load_profile(clip["profile"], settings.profiles_dir)
    except (SystemExit, Exception):  # trasig eller borttagen kampanjfil
        return video
    return {**video, "tags": youtube_tags(clip, profile)}


def _lines(title: str, profile: Profile) -> tuple[list[str], list[str]]:
    """Orden på första raden och på raden efter. Utan taggrad: titeln, och det som saknas av must_include efter.
    Med taggrad står titelns hashtags på taggraden, eftersom kontrollen inte tar hashtags på första raden, och
    must_include hör då till första raden."""
    words = title.split()
    if not profile.caption_tag_line:
        return words, [must for must in profile.caption_must_include if not _has(title, must)]
    text = [word for word in words if not word.startswith("#")]
    must = [must for must in profile.caption_must_include if not _has(" ".join(text), must)]
    return text + must, [*profile.caption_tag_line.split(), *(word for word in words if word.startswith("#"))]


def _description(title: str, profile: Profile) -> str:
    """E4: titeln, och det som regelkontrollen kräver och som saknas på en egen rad efter (_lines). ValueError om
    kontrollen inte är grön."""
    first, line = _lines(title, profile)
    line += [tag for tag in profile.hashtags if tag.lower() not in " ".join(first + line).lower()]
    description = "\n".join(" ".join(part) for part in (first, _unique(line)) if part)
    problems = check_caption(description, profile)
    if problems:
        raise ValueError(" ".join(problems))
    return description


def youtube_text(clip: dict, profile: Profile, caption: str) -> dict:
    """Titel, beskrivning och taggar till YouTube. Utan caption.title_hashtags: titeln med " #Shorts" och
    captionen som beskrivning, som förut. Med den: E3 och E4 (_description). ValueError om beskrivningen inte
    följer kampanjens regler."""
    tags = youtube_tags(clip, profile)
    if profile.caption_title_hashtags is None:
        return {"title": _youtube_title(clip), "description": caption.replace("<", "").replace(">", ""),
                "tags": tags}
    title = _hashtag_title(clip, profile, profile.caption_title_hashtags)
    return {"title": title, "description": _description(title, profile), "tags": tags}


def platform_fields(clip: dict, platform: str, caption: str, profile: Profile) -> dict:
    """Fälten till Schedule.add, med klippets caption (caption ovan, en gång per klipp): YouTubes som YouTubeBody,
    TikToks som UploadBody och Instagrams som knappens body. TikTok får inget privacy_level: schemats post blir
    en påminnelse och Robin väljer själv vem som får se det (TikTok kräver att användaren väljer)."""
    if platform == "youtube":
        return {**youtube_text(clip, profile, caption), "privacy": YOUTUBE_PRIVACY, "notify_subscribers": True}
    if platform == "tiktok":
        if len(caption.encode("utf-16-le")) // 2 > TIKTOK_MAX:
            raise ValueError(
                f"The caption is too long. TikTok takes at most {TIKTOK_MAX} characters."
            )
        return {
            "title": caption,
            "allow_comment": True,
            "allow_duet": False,
            "allow_stitch": False,
            "brand_organic": False,
            "brand_content": False,
        }
    if platform == "instagram":
        if len(caption) > INSTAGRAM_MAX:
            raise ValueError(
                f"The caption is too long. Instagram takes at most {INSTAGRAM_MAX} characters."
            )
        return {"caption": caption}
    raise ValueError(f"Unknown platform: {platform}")
