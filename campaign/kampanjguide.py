"""Guiden för nya kampanjer: ett utkast till formuläret Ny kampanj ur en Content Rewards-länk.

Letar bara i scoutens sparade kampanjer (tabellen scout_campaigns). Overlaykrav, facecam och genre tolkas med
nyckelord. Inga nätverksanrop och inga Claude-anrop. Robin bekräftar i det vanliga formuläret.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from urllib.parse import urlparse

from .aterskapa import _same_page
from .config import Settings
from .examples import HOSTS
from .profile import GENRES
from .scout_score import facts, min_views, pay_number

LINK_HOSTS = {*HOSTS, "whop.com", "www.whop.com"}
PLATFORM_ID = {"tiktok": "tiktok", "youtube": "youtube_shorts", "instagram": "instagram_reels"}  # som ScoutCard.tsx
# Ordningen räknas: GTA är inte fps, och första träffen vinner.
GENRE_WORDS = (
    ("gta", r"\bgta\b|grand theft auto|\brp\b|roleplay"),
    ("fps", r"\bfps\b|shooter|valorant|counter-strike|\bcs2\b|\bcs:?go\b|call of duty|warzone|\bcod\b|apex legends"
            r"|fortnite|overwatch|rainbow six|battlefield|tarkov|marvel rivals|arc raiders"),
    ("irl", r"\birl\b|in real life|travel|vlog"),
    ("prat", r"just chatting|podcast|talk show|\breact"),
)
OVERLAY = re.compile(r"overlay|banner")
NEGATION = re.compile(r"\b(no|not|never|without|avoid|don'?t)\b")
# Ett nekande ord före overlay i samma mening, utom "do not remove" och "don't forget the overlay" (då krävs den).
NO_OVERLAY = re.compile(NEGATION.pattern + r"(?![^.]*\b(remove|hide|cover|crop|cut|delete|forget)\b)[^.]*\b(overlay|banner)")
FACECAM = re.compile(r"face ?cam|webcam|face (must )?(be )?visible|camera (must|should) be (visible|shown|on)")
TAG = re.compile(r"(?<![\w.])[#@][\w.]*\w")
YOURSELF = "Fill in yourself: on-screen text, clip length and formats."
assert {genre for genre, _ in GENRE_WORDS} == set(GENRES)


def check_link(url: str) -> str:
    """Länken utan query, fragment och snedstreck på slutet. Bara https på contentrewards.com eller whop.com."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or parsed.hostname not in LINK_HOSTS:
        raise ValueError("Paste the campaign's https link from contentrewards.com or whop.com.")
    return url.strip().split("?")[0].split("#")[0].rstrip("/")


def guess_genre(*texts: str | None) -> str | None:
    text = " ".join(t for t in texts if t).lower()
    return next((genre for genre, words in GENRE_WORDS if re.search(words, text)), None)


def _content_rewards(*urls: str | None) -> str | None:
    """Första länken som formuläret tar: https på contentrewards.com."""
    return next((u for u in urls if u and urlparse(u).scheme == "https" and urlparse(u).hostname in HOSTS), None)


def _find(settings: Settings, url: str) -> tuple[str, dict] | None:
    try:
        with closing(sqlite3.connect(settings.data_dir / "klipp.db")) as db:
            rows = db.execute("SELECT ref, data FROM scout_campaigns").fetchall()
    except sqlite3.OperationalError:  # scouten har inte körts: ingen tabell
        return None
    for ref, raw in rows:
        data = json.loads(raw or "{}")
        f = facts(data)
        if any(_same_page(link, url) for link in (data.get("cr_url"), f["join_url"], f["page_url"])):
            return ref, data
    return None


def _rules(texts: list[str], draft: dict, notes: list[str]) -> None:
    """Overlaykrav, facecam och taggar som måste stå i captionen, ur regeltexten."""
    if not texts:
        notes.append("Scout has no rules for the campaign. Check overlay, facecam and caption on the campaign page.")
        return
    low = [text.lower() for text in texts]
    overlay = next((t for t in low if OVERLAY.search(t) and not NO_OVERLAY.search(t)), None)
    draft["overlay_required"] = overlay is not None
    if overlay:
        draft["overlay_mode"] = "top" if "top" in overlay else "bottom" if "bottom" in overlay else "full"
    draft["facecam_required"] = any(FACECAM.search(t) for t in low)
    # Taggar i en regel som nekar ("no #giveaway") ska inte stå i captionen.
    tags = list(dict.fromkeys(tag for text in texts if not NEGATION.search(text.lower()) for tag in TAG.findall(text)))
    if tags:
        draft["must_include"] = tags
        notes.append(f"Caption must include: {', '.join(tags)}.")
    notes.append(f"Overlay: {'required, ' + draft['overlay_mode'] if overlay else 'no rule asks for one'}. "
                 f"Facecam: {'required' if draft['facecam_required'] else 'no rule asks for one'}. "
                 "Read from the rules; check them on the campaign page.")


def draft(settings: Settings, url: str) -> dict:
    """{draft, genre, notes}. draft har bara de fält i NewCampaign som guiden hittade; formuläret behåller resten."""
    link = check_link(url)
    found = _find(settings, link)
    if found is None:
        cr = _content_rewards(link)
        notes = ["The campaign is not in Scout. Fill in the form yourself."]
        if cr is None:
            notes.append("Add the campaign's link from contentrewards.com. It is needed to submit clips.")
        return {"draft": {"content_rewards_url": cr} if cr else {}, "genre": None, "notes": notes}
    ref, data = found
    f = facts(data)
    texts = [text for _, text in f["rules"] if text]
    source = f"{f['title']} {f['about']} {' '.join(texts)}".lower()
    login = data.get("twitch_login")
    genre = guess_genre(f["title"], f["about"], f["niche"])
    result: dict = {
        "campaign": f["title"] or None, "scout_ref": ref, "genre": genre,
        # Nämner kampanjen inte Twitch är materialet oftast egna filer, som i ScoutCard.tsx.
        "source": "twitch" if login or "twitch" in source else "local",
        "cpm_usd": f["rate"], "min_views": min_views(f), "max_payout_per_clip_usd": pay_number(f["pay"], "maxPayoutUsd"),
        "content_rewards_url": _content_rewards(data.get("cr_url"), f["page_url"], link),
        "platforms": [PLATFORM_ID[p] for p in f["platforms"] if p in PLATFORM_ID] or None,
    }
    if f["brand"]:
        result["streamer"] = f["brand"]
    if login:
        result["channel"] = str(login)
    notes = [f"Found the campaign in Scout: {f['title'] or ref}. Filled in name, pay, platforms and rules."]
    _rules(texts, result, notes)
    notes.append(f"Genre: {genre}, guessed from keywords." if genre else "Genre: no keyword found. Choose it yourself.")
    if not login and result["source"] == "twitch":
        notes.append("Fill in yourself: the Twitch channel.")
    if not result["content_rewards_url"]:
        notes.append("Add the campaign's link from contentrewards.com. It is needed to submit clips.")
    notes.append(YOURSELF)
    return {"draft": {k: v for k, v in result.items() if v is not None}, "genre": genre, "notes": notes}
