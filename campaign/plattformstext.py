"""Fälten som schemat (Schedule.add) vill ha per plattform för ett klipp. Bara regler, inga Claude-anrop."""

from __future__ import annotations

from .caption import build_caption, check_caption
from .cliplog import ClipLog
from .config import Settings
from .editor import _game
from .profile import load_profile
from .tiktok import TITLE_MAX as TIKTOK_MAX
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


def _youtube_title(clip: dict) -> str:
    title = " ".join((clip["title"] or "").replace("<", "").replace(">", "").split())
    return (title[: YOUTUBE_MAX - len(SHORTS)].rstrip() + SHORTS).strip()


def platform_fields(clip: dict, platform: str, caption: str) -> dict:
    """Fälten till Schedule.add, med klippets caption (caption ovan, en gång per klipp): YouTubes som YouTubeBody,
    TikToks som UploadBody och Instagrams som knappens body. TikTok får inget privacy_level: schemats post blir
    en påminnelse och Robin väljer själv vem som får se det (TikTok kräver att användaren väljer)."""
    if platform == "youtube":
        return {
            "title": _youtube_title(clip),
            "description": caption.replace("<", "").replace(">", ""),
            "privacy": YOUTUBE_PRIVACY,
            "made_for_kids": False,
            "notify_subscribers": True,
        }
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
