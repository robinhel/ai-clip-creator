"""Snabba vinnare bland Robins egna inlägg: fart och kvot de första timmarna, varianter av vinnare och vilka
egenskaper som ger vinnare.

Farten räknas som i samlingen (samling.MIN_GAP_H), ur inläggets sparade visningar i post_views. Publiceringen är
en punkt med 0 visningar. Kvoten räknas med samling._compare, mot inlägg i samma kampanj (clips.profile).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from .cliplog import STOCKHOLM, ClipLog
from .config import Settings
from .samling import MIN_GAP_H, _compare
from .visningar import _created

log = logging.getLogger(__name__)

WINNER_RATIO = 2.0  # minst dubbelt så snabb som kampanjens median
# shortcut: ett inlägg utan mätning inom WINDOW_H timmar (Macen sov) bedöms aldrig; spara den tidiga punkten om det blir vanligt
WINDOW_H = 4.0  # bara mätningar så här tidigt räknas, för alla inlägg: tidig fart mot tidig fart
MIN_TRAITS = 30  # egna inlägg med dom innan traits räknar andelar
MIN_PER_VALUE = 3  # ett värde med färre inlägg visas inte i traits (2 av 2 hamnar annars överst)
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


def _speed(
    created: datetime | None, history: list, now: datetime
) -> tuple[float | None, float | None]:
    """(fart i visningar per timme, ålder i timmar vid sista mätningen) med samling._speeds-regeln: senaste
    mätningen mot den senaste minst MIN_GAP_H timmar före. Bara mätningar högst WINDOW_H timmar efter
    publiceringen. None utan två sådana punkter."""
    if created is None:
        return None, None
    limit = min(now, created + timedelta(hours=WINDOW_H))
    series = [(created, 0)] + [
        (at, views)
        for views, at in ((v, datetime.fromisoformat(a)) for v, a in history)
        if at <= limit
    ]
    last_at, last_views = series[-1]
    earlier = [m for m in series[:-1] if (last_at - m[0]).total_seconds() >= MIN_GAP_H * 3600]
    if not earlier:
        return None, None
    first_at, first_views = earlier[-1]
    speed = (last_views - first_views) / ((last_at - first_at).total_seconds() / 3600)
    return speed, (last_at - created).total_seconds() / 3600


def measure(clips: ClipLog, profile: str | None = None, now: datetime | None = None) -> list[dict]:
    """Ett objekt per inlägg (i kampanjen profile, annars alla) med tidig fart, kvot och om det är en vinnare.
    ratio är None när inlägget saknar tidiga mätningar eller det är för få att jämföra med i samma kampanj."""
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
        speed, age = _speed(_created(post), clips.views_history(post["id"]), now)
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
        row["winner"] = row["ratio"] is not None and row["ratio"] >= WINNER_RATIO
    for row in rows:
        row["account"] = row["account"] or None
        row["age_h"] = row.pop("age")
    return rows


def check(settings: Settings, now: datetime | None = None) -> str:
    """Spara nya vinnare i fast_winners, fyll i features för gamla inlägg och gör VARIANTS varianter av högst
    DAILY_VARIANTS vinnare per dygn (Stockholm): vinnare från de senaste 24 timmarna utan varianter, högst kvot
    först. En plats räknas när minst en variant lyckades. Körs ett projekt eller en redigering väntar
    varianterna till nästa varv. Ett fel i en variant loggas och stoppar inte nästa. Svarar med ett kort besked."""
    # cirkelimporten schedule -> editor -> drafts -> versions
    from . import aterskapa, editor, versions

    now = (now or datetime.now(UTC)).astimezone(UTC)  # at jämförs som text: alltid UTC
    at = now.isoformat(timespec="seconds")
    clips = ClipLog(settings.data_dir / "klipp.db")
    clips.fill_features()
    # ett gammalt inlägg vars jämförelser sjönk blir ingen ny vinnare
    young = now - timedelta(hours=24)
    new = [
        row
        for row in measure(clips, now=now)
        if row["winner"]
        and (_created(clips.get_post(row["post_id"])) or now) >= young
        and clips.add_fast_winner(row, at)
    ]
    day = now.astimezone(STOCKHOLM).replace(hour=0, minute=0, second=0, microsecond=0)
    places = DAILY_VARIANTS - clips.variants_started_since(int(day.timestamp()))
    waiting = clips.winners_without_variants(young.isoformat(timespec="seconds"))
    made = 0
    for clip_id in waiting:
        if places <= 0 or aterskapa._busy():
            break
        done, busy = 0, False
        for _ in range(VARIANTS):
            if not editor.lock.acquire(blocking=False):
                busy = True
                break
            try:
                editor.editing = clip_id
                versions.variant(settings, clips, clip_id)
                done += 1
            except (Exception, SystemExit) as error:  # noqa: BLE001  Haiku, rendering eller ett borttaget klipp
                log.warning("Ingen variant av vinnaren %s: %s", clip_id, error)
            finally:
                editor.editing = None
                editor.lock.release()
        if done:
            clips.start_variants(clip_id, int(now.timestamp()))
            places -= 1
            made += done
        elif busy:  # editorn var upptagen: samma vinnare nästa varv, utan att platsen gick åt
            break
        else:  # alla varianter föll: ingen plats, och inget nytt försök
            clips.start_variants(clip_id, -1)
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


def _trait_values(row: dict, f: dict) -> dict:
    """Ett inläggs värde per egenskap."""
    return {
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
        "recipe": f.get("recipe"),
    }


def _counts(rows: list[tuple[dict, dict]], saved: set) -> dict[tuple[str, str], list[int]]:
    """[vinnare, alla] per (egenskap, värde)."""
    counts: dict[tuple[str, str], list[int]] = {}
    # utan recept i kampanjen blir recept bara "unknown" för alla: då visas det inte
    skip = set() if any(f.get("recipe") for _, f in rows) else {"recipe"}
    for row, f in rows:
        values = {k: v for k, v in _trait_values(row, f).items() if k not in skip}
        won = row["ratio"] >= WINNER_RATIO or row["clip_id"] in saved
        for feature, value in values.items():
            count = counts.setdefault((feature, _value(value)), [0, 0])
            count[0] += won
            count[1] += 1
    return counts


def traits(clips: ClipLog, profile: str) -> dict:
    """Andel vinnare per egenskap bland kampanjens egna inlägg med dom (ratio). Tom lista under MIN_TRAITS.
    share är en andel 0-1. En vinnare är ett inlägg med kvot minst WINNER_RATIO eller ett sparat i fast_winners."""
    judged = [row for row in measure(clips, profile) if row["ratio"] is not None]
    result: dict = {"n": len(judged), "needed": MIN_TRAITS, "traits": []}
    if len(judged) < MIN_TRAITS:
        return result
    saved = {w["clip_id"] for w in clips.fast_winners(profile)}
    rows = [(row, clips.post_features(row["post_id"]) or {}) for row in judged]  # läser bara
    counts = _counts(rows, saved)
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
        if total >= MIN_PER_VALUE
    ]
    return result
