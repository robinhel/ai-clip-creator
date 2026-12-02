"""Mått i Statistik som appen räknar själv: om ett inlägg nådde kampanjens gräns inom 7 dagar, klippets
längd och siffrorna per viralt format. Robin skriver in de andra måtten för hand från TikTok Studio.
Fliken Learning får härifrån andel ja per vecka, nej-orsakerna och kampanjens inlägg med visningar."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import fmean, median

from .cliplog import POST_STATUSES, ClipLog
from .schedule import clip_seconds
from .scout import STOCKHOLM

VIRAL_VIEWS = 2000  # målet: ett klipp som når 2 000 visningar
YES_STATUSES = frozenset({"godkand", "postad_utan_lank", *POST_STATUSES})  # Robin sa ja
WEEKS = 8
RECREATED = "Förebild:"  # anteckningen på ett klipp som efterlikna eller återskapa gjorde ur en förebild
_MODEL = re.compile(r"Förebild: (\S+) \(")


def _moment(value: str) -> datetime:
    """En ISO-tid som _now() skriver den. Utan tidszon räknas den som UTC."""
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def reached_min_7d(
    created: str | None, views_history: list[tuple[int, str]], min_views: int
) -> bool | None:
    """Nådde inlägget min_views inom 7 dagar från created? True: ett sparat värde senast dag 7 når gränsen.
    False: ett värde från dag 7 eller senare ligger under gränsen. True vinner om båda gäller. None när
    det inte går att säga än, när inget är sparat eller när kampanjen saknar gräns."""
    if min_views <= 0 or not created:
        return None
    deadline = _moment(created) + timedelta(days=7)
    history = [(views, _moment(at)) for views, at in views_history]
    in_time = [views for views, at in history if at <= deadline]  # senast dag 7
    after = [views for views, at in history if at >= deadline]  # dag 7 eller senare
    if max(in_time, default=0) >= min_views:
        return True
    if min(after, default=min_views) < min_views:
        return False
    return None


def _times(clip: dict) -> float | None:
    """Klippets längd enligt loggens tider, None när de saknas."""
    if clip["start_s"] is None or clip["end_s"] is None:
        return None
    return clip["end_s"] - clip["start_s"]


def clip_length(log: ClipLog, clip: dict) -> float | None:
    """Klippets längd i sekunder, för ett klipp med inlägg. Räknas en gång ur filen (eller loggens tider när
    filen saknas eller inte går att läsa) och sparas. Utan ffprobe: loggens tider, men inget sparas. None när
    båda saknas; då sparas inget och filen prövas igen nästa gång. Ett klipp utan inlägg: radens värde."""
    if clip["length_s"] is not None or clip["status"] not in POST_STATUSES:
        return clip["length_s"]
    try:
        length = clip_seconds(clip, Path(clip["file"])) if clip["file"] else _times(clip)
    except SystemExit:  # ffprobe saknas
        return _times(clip)
    except RuntimeError:  # filen går inte att läsa och tiderna saknas
        return None
    if length is not None:
        log.set_length(clip["id"], length, clip["updated"])
    return length


def _format_row(name: str | None, clips: list[dict], min_views: int) -> dict:
    """Siffrorna för ett format. Median, medel och andel gäller klippen som har visningar ifyllda."""
    views = [clip["views"] for clip in clips if clip["views"] is not None]
    reached = sum(count >= min_views for count in views)
    reactions = sum(
        clip[key] or 0 for clip in clips if clip["views"] for key in ("likes", "comments", "shares")
    )
    return {
        "viral_format": name,
        "posted": len(clips),
        "with_views": len(views),
        "median_views": median(views) if views else None,
        "avg_views": fmean(views) if views else None,
        "reached": reached,
        "reached_pct": 100.0 * reached / len(views) if views else None,
        "engagement": 100.0 * reactions / sum(views) if sum(views) else None,
    }


def format_stats(clips: list[dict], min_views: int = VIRAL_VIEWS) -> list[dict]:
    """Per viralt format (klippets viral_format): antal postade klipp, median och medel av visningarna, hur
    många klipp som når min_views och engagemanget i procent. Bara klipp med inlägg räknas, och klippets
    visningar är summan av dess inlägg. Klipp utan format är en egen grupp med viral_format None.
    Engagemanget är formatets alla gilla, kommentarer och delningar delat med formatets alla visningar, så
    att ett klipp med få visningar inte styr talet. Högst median först, gruppen utan format sist."""
    groups: dict[str | None, list[dict]] = {}
    for clip in clips:
        if clip["status"] in POST_STATUSES:
            groups.setdefault((clip["viral_format"] or "").strip() or None, []).append(clip)
    rows = [_format_row(name, group, min_views) for name, group in groups.items()]
    return sorted(
        rows,
        key=lambda row: (
            row["viral_format"] is None,
            row["median_views"] is None,
            -(row["median_views"] or 0),
            row["viral_format"] or "",
        ),
    )


def yes_rate_weeks(clips: list[dict], today: date | None = None, weeks: int = WEEKS) -> list[dict]:
    """Robins ja och nej per vecka (måndag till söndag i svensk tid), de senaste weeks veckorna, äldst först. Veckan är
    den då klippet gjordes (clips.created): loggen har ingen egen tid för svaret, och updated ändras när
    klippet postas. yes_pct är None en vecka utan svar."""
    today = today or datetime.now(STOCKHOLM).date()
    monday = today - timedelta(days=today.weekday())
    starts = [monday - timedelta(weeks=n) for n in range(weeks - 1, -1, -1)]
    counts = {start: [0, 0] for start in starts}
    for clip in clips:
        yes, no = clip["status"] in YES_STATUSES, clip["status"] == "nekad"
        if not (yes or no) or not clip["created"]:
            continue
        day = _moment(clip["created"]).astimezone(STOCKHOLM).date()
        week = counts.get(day - timedelta(days=day.weekday()))
        if week is not None:
            week[0 if yes else 1] += 1
    return [
        {
            "week": start.isoformat(),
            "yes": y,
            "no": n,
            "yes_pct": 100.0 * y / (y + n) if y + n else None,
        }
        for start, (y, n) in counts.items()
    ]


def reject_reasons(clips: list[dict]) -> list[dict]:
    """Antal nej per orsak, flest först och sedan i bokstavsordning. "Other: <text>" räknas som Other. Nej utan
    orsak räknas inte."""
    counts = Counter(
        clip["reject_reason"].partition(":")[0]
        for clip in clips
        if clip["status"] == "nekad" and clip["reject_reason"]
    )
    return [
        {"reason": reason, "count": count}
        for reason, count in sorted(counts.items(), key=lambda i: (-i[1], i[0]))
    ]


def campaign_views(clips: list[dict], posts: list[dict]) -> list[dict]:
    """Inläggen för clips (kampanjens klipp) med klippets titel, nyast först. Inlägg för andra klipp tas inte med."""
    titles = {clip["id"]: clip["title"] for clip in clips}
    rows = [
        {
            "clip_id": post["clip_id"],
            "title": titles[post["clip_id"]],
            "platform": post["platform"],
            "url": post["url"],
            "views": post["views"],
            "likes": post["likes"],
            "created": post["created"],
        }
        for post in posts
        if post["clip_id"] in titles
    ]
    return sorted(rows, key=lambda row: row["created"] or "", reverse=True)


def model_note(url: str, views: int) -> str:
    """Anteckningen på ett klipp gjort ur förebilden url."""
    return f"{RECREATED} {url} ({views} visningar)"


def model_url(note: str | None) -> str | None:
    """Förebildens länk i anteckningen, eller None när klippet inte är gjort ur en förebild."""
    found = _MODEL.match(note or "")
    return found.group(1) if found else None


def is_recreated(clip: dict) -> bool:
    return model_url(clip.get("note")) is not None


def own(clips: list[dict]) -> list[dict]:
    """Klippen som inte är återskapade ur en förebild. De räknas för sig i recreated."""
    return [clip for clip in clips if not is_recreated(clip)]


def recreated(clips: list[dict]) -> dict:
    """Återskapade klipp: hur många som gjordes, hur många Robin sa ja till och hur många han nekade."""
    made = [clip for clip in clips if is_recreated(clip)]
    return {"made": len(made), "yes": sum(clip["status"] in YES_STATUSES for clip in made),
            "rejected": sum(clip["status"] == "nekad" for clip in made)}
