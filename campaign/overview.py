"""Siffror för översikten (Overview) i appen."""

from __future__ import annotations

from datetime import date, timedelta

from .cliplog import POST_STATUSES

WEEKS = 8


def _monday(day: date) -> str:
    return (day - timedelta(days=day.weekday())).isoformat()


def _counted(clips: list[dict], posts: list[dict]) -> list[dict]:
    """Klippens inlägg med visningar och tid. Ett postat klipp utan inlägg (äldre sätt) räknas som ett inlägg."""
    ids, with_posts = {c["id"] for c in clips}, {p["clip_id"] for p in posts}
    implied = [c for c in clips if c["id"] not in with_posts and c["status"] in POST_STATUSES]
    return [
        item
        for item in [p for p in posts if p["clip_id"] in ids] + implied
        if item["views"] and item["created"]
    ]


def views_by_week(clips: list[dict], posts: list[dict], today: date | None = None) -> list[dict]:
    """Inläggens senaste visningar, summerade per vecka då inlägget gjordes, för de senaste 8 veckorna.
    week är måndagen som ISO-datum."""
    monday = date.fromisoformat(_monday(today or date.today()))
    weeks = {(monday - timedelta(weeks=n)).isoformat(): 0 for n in reversed(range(WEEKS))}
    for item in _counted(clips, posts):
        week = _monday(date.fromisoformat(item["created"][:10]))
        if week in weeks:
            weeks[week] += item["views"]
    return [{"week": week, "views": views} for week, views in weeks.items()]
