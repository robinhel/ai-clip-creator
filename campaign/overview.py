"""Siffror för översikten (Overview) i appen."""

from __future__ import annotations

from datetime import date, timedelta

from .cliplog import POST_STATUSES

WEEKS = 8


def views_by_week(clips: list[dict], posts: list[dict], today: date | None = None) -> list[dict]:
    """Inläggens senaste visningar, summerade per vecka då inlägget gjordes, för de senaste 8 veckorna.
    week är måndagen som ISO-datum. Ett postat klipp utan inlägg (äldre sätt) räknas som ett inlägg."""
    today = today or date.today()
    monday = today - timedelta(days=today.weekday())
    weeks = {(monday - timedelta(weeks=n)).isoformat(): 0 for n in reversed(range(WEEKS))}
    with_posts = {post["clip_id"] for post in posts}
    implied = [c for c in clips if c["id"] not in with_posts and c["status"] in POST_STATUSES]
    ids = {clip["id"] for clip in clips}
    for item in [p for p in posts if p["clip_id"] in ids] + implied:
        if not item["views"] or not item["created"]:
            continue
        day = date.fromisoformat(item["created"][:10])
        week = (day - timedelta(days=day.weekday())).isoformat()
        if week in weeks:
            weeks[week] += item["views"]
    return [{"week": week, "views": views} for week, views in weeks.items()]
