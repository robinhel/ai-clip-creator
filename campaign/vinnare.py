"""Snabba vinnare bland Robins egna inlägg: fart och kvot de första timmarna, varianter av vinnare och vilka
egenskaper som ger vinnare.

Farten räknas som i samlingen (samling.MIN_GAP_H), ur inläggets sparade visningar i post_views. Publiceringen är
en punkt med 0 visningar. Kvoten räknas med samling._compare, mot inlägg i samma kampanj (clips.profile).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from .cliplog import ClipLog
from .config import Settings
from .samling import MIN_GAP_H, _compare
from .scout import STOCKHOLM

log = logging.getLogger(__name__)

WINNER_RATIO = 2.0  # minst dubbelt så snabb som kampanjens median
WINDOW_H = (1.0, 4.0)  # åldern vid sista mätningen då ett inlägg kan bli vinnare
MIN_TRAITS = 30  # egna inlägg med dom innan traits räknar andelar
DAILY_VARIANTS = (
    3  # vinnare per dygn (Stockholm) som får automatiska varianter, alla kampanjer tillsammans
)
VARIANTS = 2  # varianter per vinnare
LENGTHS = ((20, "<20"), (35, "20-34"), (50, "35-49"))  # sekunder; längre blir "50+"
HOURS = (
    (6, "night"),
    (12, "morning"),
    (18, "afternoon"),
)  # timme i Stockholm; senare blir "evening"


def _time(value: str | None) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _speed(
    created: datetime | None, history: list, now: datetime
) -> tuple[float | None, float | None]:
    """(fart i visningar per timme, ålder i timmar vid sista mätningen) med samling._speeds-regeln: senaste
    mätningen mot den senaste minst MIN_GAP_H timmar före. None utan två sådana punkter."""
    series = [(created, 0)] if created else []
    series += [(at, views) for views, at in ((v, _time(a)) for v, a in history) if at and at <= now]
    if not series:
        return None, None
    last_at, last_views = series[-1]
    earlier = [m for m in series[:-1] if (last_at - m[0]).total_seconds() >= MIN_GAP_H * 3600]
    if not earlier:
        return None, None
    first_at, first_views = earlier[-1]
    speed = (last_views - first_views) / ((last_at - first_at).total_seconds() / 3600)
    return speed, (last_at - created).total_seconds() / 3600 if created else None


def measure(clips: ClipLog, profile: str | None = None, now: datetime | None = None) -> list[dict]:
    """Ett objekt per inlägg (i kampanjen profile, annars alla) med fart, kvot och om det är en vinnare. ratio är
    None när det är för få att jämföra med i samma kampanj."""
    now = now or datetime.now(UTC)
    profiles: dict[int, str] = {}
    rows = []
    for post in clips.posts():
        clip_id = post["clip_id"]
        if clip_id not in profiles:
            try:
                profiles[clip_id] = clips.get(clip_id)["profile"]
            except SystemExit:  # inlägget finns kvar men klippet är borttaget
                continue
        if profile is not None and profiles[clip_id] != profile:
            continue
        speed, age = _speed(_time(post["created"]), clips.views_history(post["id"]), now)
        rows.append(
            {
                "post_id": post["id"],
                "clip_id": clip_id,
                "profile": profiles[clip_id],
                "account": post["account"] or "",  # en sträng i _compare, som i samling._speeds
                "platform": post["platform"],
                "url": post["url"],
                "age": age,
                "speed": speed,
                "ratio": None,
                "against": "väntar på mätningar",
                "winner": False,
            }
        )
    for row in rows:
        if row["speed"] is None:
            continue
        # _compare jämför med is not: row finns själv i peers
        peers = [r for r in rows if r["speed"] is not None and r["profile"] == row["profile"]]
        row["ratio"], row["against"] = _compare(row, peers)
        row["winner"] = (
            row["ratio"] is not None
            and row["ratio"] >= WINNER_RATIO
            and WINDOW_H[0] <= row["age"] <= WINDOW_H[1]
        )
    for row in rows:
        row["account"] = row["account"] or None
        row["age_h"] = row.pop("age")
    return rows


def check(settings: Settings, now: datetime | None = None) -> str:
    """Spara nya vinnare i fast_winners och gör VARIANTS varianter av högst DAILY_VARIANTS nya vinnare per dygn
    (Stockholm). Ett fel i en variant loggas och stoppar inte nästa. Svarar med ett kort besked."""
    from . import editor, versions  # cirkelimporten schedule -> editor -> drafts -> versions

    now = now or datetime.now(UTC)
    at = now.astimezone(UTC).isoformat(timespec="seconds")
    clips = ClipLog(settings.data_dir / "klipp.db")
    new = [
        row for row in measure(clips, now=now) if row["winner"] and clips.add_fast_winner(row, at)
    ]
    day = now.astimezone(STOCKHOLM).replace(hour=0, minute=0, second=0, microsecond=0)
    started = clips.variants_started_since(day.astimezone(UTC).isoformat(timespec="seconds"))
    made = 0
    for row in new:
        if started >= DAILY_VARIANTS:
            break
        clips.start_variants(row["clip_id"])
        started += 1
        for _ in range(VARIANTS):
            try:
                with editor.lock:
                    editor.editing = row["clip_id"]
                    try:
                        versions.variant(settings, clips, row["clip_id"])
                    finally:
                        editor.editing = None
                made += 1
            except (Exception, SystemExit) as error:  # noqa: BLE001  Haiku, rendering eller ett borttaget klipp
                log.warning("Ingen variant av vinnaren %s: %s", row["clip_id"], error)
    return f"{len(new)} nya vinnare, {made} varianter"


def hook_type(headline: str | None, cold_open: bool | None) -> str:
    """Hookens typ utan AI: cold_open, question, number, statement, eller none utan rubrik."""
    text = (headline or "").strip()
    if cold_open:
        return "cold_open"
    if not text:
        return "none"
    if text.endswith("?"):
        return "question"
    return "number" if any(ch.isdigit() for ch in text) else "statement"


def _bucket(value: float | None, limits: tuple[tuple[int, str], ...], last: str) -> str | None:
    if value is None:
        return None
    return next((name for limit, name in limits if value < limit), last)


def _value(value: object) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def traits(clips: ClipLog, profile: str) -> dict:
    """Andel vinnare per egenskap bland kampanjens egna inlägg med dom (ratio). Tom lista under MIN_TRAITS.
    share är en andel 0-1. En vinnare är ett inlägg med kvot minst WINNER_RATIO eller ett sparat i fast_winners."""
    judged = [row for row in measure(clips, profile) if row["ratio"] is not None]
    result: dict = {"n": len(judged), "needed": MIN_TRAITS, "traits": []}
    if len(judged) < MIN_TRAITS:
        return result
    saved = {w["clip_id"] for w in clips.fast_winners(profile)}
    counts: dict[tuple[str, str], list[int]] = {}
    for row in judged:
        f = clips.post_features(row["post_id"]) or {}
        values = {
            "genre": f.get("genre"),
            "game": f.get("game"),
            "arc": f.get("arc"),
            "hook_type": f.get("hook_type"),
            "length": _bucket(f.get("length_s"), LENGTHS, "50+"),
            "cold_open": f.get("cold_open"),
            "hour": _bucket(f.get("hour"), HOURS, "evening"),
            "weekday": f.get("weekday"),
            "account": row["account"],
            "platform": row["platform"],
        }
        won = row["ratio"] >= WINNER_RATIO or row["clip_id"] in saved
        for feature, value in values.items():
            count = counts.setdefault((feature, _value(value)), [0, 0])
            count[0] += won
            count[1] += 1
    result["traits"] = [
        {
            "feature": feature,
            "value": value,
            "winners": won,
            "total": total,
            "share": round(won / total, 3),
        }
        for (feature, value), (won, total) in sorted(
            counts.items(), key=lambda kv: (kv[0][0], -kv[1][0] / kv[1][1])
        )
    ]
    return result
