"""Minnet för Claudes val: kampanjens klipp som nådde visningar, de som inte gjorde det, och Robins ja och nej.

Texten läggs till i focus, efter "The user is especially looking for:". Den ingår i det cachade kontextblocket
och kostar tokens i varje val, så den hålls kort: några titlar per grupp, nyast först.
"""

from __future__ import annotations

from .cliplog import POST_STATUSES, ClipLog
from .moments import Moments

PER_GROUP = 3  # titlar per grupp
TITLE_MAX = 60  # tecken per titel
REASON_MAX = 40  # tecken per nej-orsak, så att Robins fritext inte gör texten lång


def _title(clip: dict) -> str:
    title = " ".join((clip["title"] or "").split())
    return f"'{title[:TITLE_MAX - 1] + '…' if len(title) > TITLE_MAX else title}'"


def _rejected(clip: dict) -> str:
    """Titeln och Robins orsak till nejet, när han gav en: 'Menu talk' (slow start)."""
    reason = " ".join((clip.get("reject_reason") or "").split()).lower()
    if len(reason) > REASON_MAX:
        reason = reason[:REASON_MAX - 1] + "…"
    return f"{_title(clip)} ({reason})" if reason else _title(clip)


def selection_memory(log: ClipLog, profile: str, min_views: int = 2000) -> str:
    """En kort engelsk text om kampanjens tidigare klipp, eller tom när det inte finns några att lära av."""
    clips = [c for c in log.list() if c["profile"] == profile]
    newest = sorted(clips, key=lambda c: (c["updated"] or "", c["id"]), reverse=True)
    counted = [c for c in clips if c["status"] in POST_STATUSES and c["views"] is not None]
    hits = sorted((c for c in counted if c["views"] >= min_views), key=lambda c: -c["views"])[:PER_GROUP]
    misses = sorted((c for c in counted if c["views"] < min_views), key=lambda c: c["views"])[:PER_GROUP]
    approved = [c for c in newest if c["status"] == "godkand"
                or (c["status"] in POST_STATUSES and c["views"] is None)][:PER_GROUP]
    rejected = [c for c in newest if c["status"] == "nekad"][:PER_GROUP]
    store = Moments(log.db_path)  # ögonblickslistan: Robin valde eller avfärdade själv
    picked = [m for m in store.for_profile(profile, ("vald", "klippt")) if (m["title"] or "").strip()][:PER_GROUP]
    dismissed = [m for m in store.for_profile(profile, ("avfardad",))  # en avfärdad sökträff: "inte det jag sökte"
                 if (m["title"] or "").strip() and m["source"] != "sok"][:PER_GROUP]

    parts = []
    if hits:
        parts.append(f"Reached {min_views} views: " + ", ".join(f"{_title(c)} ({c['views']})" for c in hits) + ".")
    if misses:
        parts.append(f"Stayed under {min_views} views: "
                     + ", ".join(f"{_title(c)} ({c['views']})" for c in misses) + ".")
    if approved:
        parts.append("The user approved: " + ", ".join(map(_title, approved)) + ".")
    if rejected:
        parts.append("The user rejected: " + ", ".join(map(_rejected, rejected)) + ".")
    if picked:
        parts.append("The user picked these moments: " + ", ".join(map(_title, picked)) + ".")
    if dismissed:
        parts.append("The user dismissed these moments: " + ", ".join(map(_title, dismissed)) + ".")
    if not parts:
        return ""
    return "Look for moments like the earlier clips that worked. The earlier clips for this campaign are a " \
           "guide, not templates. " + " ".join(parts)
