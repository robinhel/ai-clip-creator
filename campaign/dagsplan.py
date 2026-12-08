"""Dagens plan: upp till taket (channel_max_per_day) klipp per kanalpaket och dag, som ett förslag som räknas fram. Inget schemaläggs förrän
Robin trycker på knappen (schedule_plan), och då blir det vanliga poster i schemat (Schedule.add). Planen postar
aldrig själv. Här finns också datan till startsidan Idag.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import cast

from . import plattformstext, schedule
from .cliplog import ClipLog
from .config import Settings
from .kanalpaket import Packs, check_profile, parse_date, today as this_day
from .profile import Profile, load_profile
from .schedule import NAMES, Schedule, ScheduleError
from .scout import STOCKHOLM

HOURS_AFTER = {
    "youtube": 0,
    "tiktok": 3,
    "instagram": 5,
}  # timmar efter YouTube, inga slumpade tider
SLOT_HOURS = 4  # plats k i paketet har YouTube k * 4 timmar efter paketets tid
PASSED_MIN = 15  # har tiden passerat: nu plus så många minuter
HORIZON_DAYS = 14  # valda klipp fördelas högst så långt fram
MAX_AHEAD_DAYS = 365
LIVE = ("waiting", "running", "done", "reminded")  # poster i schemat som räknas som dagens inlägg
TO_REVIEW = ("renderad", "underkand")  # fliken To review (web/lib/steps.ts)
SUBMIT_MIN = 30  # Content Rewards vill ha länken inom 30 minuter efter postningen
SUBMIT_HOURS = 24  # inlägg vars tid gick ut för längre sedan visas inte
WINNER_DAYS = 7
WINNERS = 3
PLATFORM_OF = {key: platform for platform, (key, _) in NAMES.items()}  # youtube_shorts -> youtube


class PlanChanged(Exception):
    """Planen ändrades efter att den visades. Vägen svarar 409."""


def _profile(settings: Settings, name: str) -> Profile:
    check_profile(settings, name)
    try:
        return load_profile(name, settings.profiles_dir)
    except SystemExit:
        raise ValueError("The campaign does not exist.") from None


def _date(value: str | None) -> date:
    day = parse_date(value) if value else this_day()
    if day < this_day():
        raise ValueError("The date has passed. Choose today or a later date.")
    if day > this_day() + timedelta(days=MAX_AHEAD_DAYS):
        raise ValueError(f"Choose a date at most {MAX_AHEAD_DAYS} days ahead.")
    return day


def _youtube_at(pack: dict, day: date, k: int) -> datetime:
    """YouTube-tiden för plats k. Har den passerat: nu plus PASSED_MIN."""
    at = datetime.combine(day, time.fromisoformat(pack["post_time"]), STOCKHOLM) + timedelta(
        hours=k * SLOT_HOURS
    )
    now = schedule._now()
    if at <= now:
        at = (now + timedelta(minutes=PASSED_MIN)).replace(microsecond=0).astimezone(STOCKHOLM)
    return at


def _at(moment: datetime | str) -> str:
    moment = schedule._when(moment) if isinstance(moment, str) else moment
    return moment.astimezone(STOCKHOLM).isoformat()


class _Planner:
    def __init__(self, settings: Settings, profile: Profile):
        self.settings = settings
        self.profile = profile
        self.packs = Packs(settings)
        self.schedule: Schedule = self.packs.schedule
        self.log = ClipLog(settings.data_dir / "klipp.db")
        self.done: list[dict] = []  # det schemaläggningen lade in
        self.skipped: list[dict] = []  # {clip_id, reason}

    def places(self, pack: dict, day: date) -> list[dict]:
        """Paketets platser för dagen, lika många som taket (channel_max_per_day). state: scheduled (med
        klippets poster i schemat), full (ett inlägg utanför schemat), no_clip (med reason) eller free (med
        förslaget)."""
        start, end = schedule._day(datetime.combine(day, time(12), STOCKHOLM))
        accounts = {a["platform"]: a for a in pack["accounts"]}
        with self.schedule._db() as db:
            rows = db.execute(
                f"SELECT * FROM scheduled_posts WHERE platform = 'youtube' AND account = ? AND at >= ? "
                f"AND at < ? AND status IN ({', '.join('?' * len(LIVE))}) ORDER BY at",
                (pack["youtube"], start, end, *LIVE),
            ).fetchall()
            scheduled = [
                (
                    row["clip_id"],
                    [
                        post
                        for post in db.execute(  # klippets poster på paketets konton
                            f"SELECT * FROM scheduled_posts WHERE clip_id = ? AND status IN ({', '.join('?' * len(LIVE))}) "
                            "ORDER BY at",
                            (row["clip_id"], *LIVE),
                        )
                        if accounts.get(post["platform"], {}).get("account") == post["account"]
                    ],
                )
                for row in rows
            ]
        used = max(
            len(rows), len(self.schedule._post_times("youtube", pack["youtube"], start, end))
        )
        youtube_ready = date.fromisoformat(accounts["youtube"]["ready_on"])
        places = []
        for k in range(self.profile.channel_max_per_day):
            place: dict = {"state": "free", "clip_id": None, "posts": [], "reason": None}
            youtube = _youtube_at(pack, day, k)
            if k < len(scheduled):
                place.update(
                    state="scheduled",
                    clip_id=scheduled[k][0],
                    posts=[
                        {
                            **self.post(r["platform"], r["account"], r["at"]),
                            "status": r["status"],
                            "post_id": r["id"],
                            "reminder": self.schedule.get(r["id"])["reminder"],
                        }
                        for r in scheduled[k][1]
                    ],
                )
            elif k < used:
                place["state"] = "full"
            elif youtube_ready > day:
                place.update(
                    state="no_clip",
                    reason=f"YouTube is warming up until {youtube_ready.isoformat()}.",
                )
            elif youtube.date() != day:
                place.update(state="no_clip", reason="Too late today.")
            else:
                place["posts"] = [
                    self.post(p, a["account"], youtube + timedelta(hours=HOURS_AFTER[p]))
                    for p, a in accounts.items()
                    if date.fromisoformat(a["ready_on"]) <= day
                ]
            places.append(place)
        return places

    def candidates(self) -> list[dict]:
        """Godkända klipp utan problem, inlägg eller post i schemat. Varianter av en snabb vinnare först, sedan
        varianter av ett postat klipp, sedan högst betyg."""
        # originalet: versions.variant sätter roten i version_of, också när vinnaren är en version. Utan titel är
        # vinnarens klipp borttaget (LEFT JOIN i fast_winners).
        winners = {
            self.log.get(w["clip_id"])["version_of"] or w["clip_id"]
            for w in self.log.fast_winners(self.profile.name)
            if w["title"] is not None
        }
        with self.schedule._db() as db:
            busy = {
                row[0]
                for row in db.execute(
                    f"SELECT clip_id FROM scheduled_posts WHERE status IN ({', '.join('?' * len(LIVE))})",
                    LIVE,
                )
            }
        clips = [
            c
            for c in self.log.list("godkand")
            if c["profile"] == self.profile.name
            and not c["problems"]
            and c["id"] not in busy
            and not self.log.posts(c["id"])
        ]

        def order(clip: dict) -> tuple:
            variant = bool(clip["version_of"] and self.log.posts(clip["version_of"]))
            return (
                clip["version_of"] not in winners,
                not variant,
                -(clip["score"] if clip["score"] is not None else -1),
                clip["id"],
            )

        return sorted(clips, key=order)

    def post(self, platform: str, account: str, at: datetime | str) -> dict:
        """En post i förslaget: inget i schemat än."""
        return {
            "platform": platform,
            "account": account,
            "label": self.schedule.label(platform, account),
            "at": _at(at),
            "status": None,
            "post_id": None,
            # Samma regel som schemat: plattformstext ger TikTok inget privacy_level, så TikTok blir en påminnelse.
            "reminder": platform == "tiktok"
            and self.schedule._reminds({"account": account, "fields": {}}),
        }

    def slots(self, day: date, queue: list[dict]) -> list[dict]:
        """Platserna för alla paket. En ledig plats tar nästa klipp ur queue."""
        slots = []
        for pack in self.packs.list(self.profile.name):
            for place in self.places(pack, day):
                clip = self.log.get(place["clip_id"]) if place["clip_id"] else None
                state, posts = place["state"], place["posts"]
                if state == "free":
                    clip = queue.pop(0) if queue else None
                    state, posts = ("proposed", posts) if clip else ("no_clip", [])
                slots.append(
                    {
                        "pack_id": pack["id"],
                        "pack_name": pack["name"],
                        "state": state,
                        "clip_id": clip and clip["id"],
                        "title": clip and clip["title"],
                        "score": clip and clip["score"],
                        "posts": posts,
                        "reason": place["reason"],
                    }
                )
        return slots

    def _clip(self, clip_id: int) -> dict:
        try:
            clip = self.log.get(clip_id)
        except SystemExit:
            raise ValueError("The clip does not exist.") from None
        if clip["profile"] != self.profile.name:
            raise ValueError("The clip belongs to another campaign.")
        return clip

    def add(self, clip_id: int, pack_id: int, posts: list[dict]) -> bool:
        """Klippets poster i schemat, YouTube först. Går inte YouTube blir inget av klippet schemalagt.
        Captionen räknas en gång för alla plattformar. Svaret: om YouTube kom in."""
        try:
            clip = self._clip(clip_id)
            text = plattformstext.caption(self.settings, clip)
        except ValueError as error:
            self.skipped.append({"clip_id": clip_id, "reason": str(error)})
            return False
        for post in posts:
            try:
                fields = plattformstext.platform_fields(clip, post["platform"], text, self.profile)
                row = self.schedule.add(
                    clip_id,
                    post["platform"],
                    datetime.fromisoformat(post["at"]),
                    post["account"],
                    fields,
                )
            except (ScheduleError, ValueError, RuntimeError) as error:
                self.skipped.append({"clip_id": clip_id, "reason": str(error)})
                if post["platform"] == "youtube":
                    return False
                continue
            self.done.append(
                {
                    "clip_id": clip_id,
                    "pack_id": pack_id,
                    "platform": post["platform"],
                    "account": post["account"],
                    "at": post["at"],
                    "post_id": row["id"],
                }
            )
        return True

    def add_chosen(self, clip_ids: list[int], first: date) -> None:
        """Valda klipp på lediga platser, dag för dag och paket för paket, högst HORIZON_DAYS fram."""
        packs = self.packs.list(self.profile.name)
        free = [
            (pack, place)
            for n in range(HORIZON_DAYS)
            for pack in packs
            for place in self.places(pack, first + timedelta(days=n))
            if place["state"] == "free"
        ]
        for clip_id in clip_ids:
            if not free:
                self.skipped.append(
                    {"clip_id": clip_id, "reason": f"No free slot in the next {HORIZON_DAYS} days."}
                )
            elif self.add(clip_id, free[0][0]["id"], free[0][1]["posts"]):
                free.pop(0)  # ett klipp som inte kom in lämnar platsen till nästa


def plan(settings: Settings, profile: str, day: str | None = None) -> dict:
    when = _date(day)
    planner = _Planner(settings, _profile(settings, profile))
    return {"date": when.isoformat(), "slots": planner.slots(when, planner.candidates())}


def schedule_plan(
    settings: Settings,
    profile: str,
    day: str | None = None,
    clip_ids: list[int] | None = None,
    expected: list[dict] | None = None,
) -> dict:
    """Utan clip_ids: dagens förslag. Skiljer det sig från expected (paren som visades) blir det PlanChanged
    och inget schemaläggs. Nekas YouTube för ett klipp provas nästa klipp i samma plats. Med clip_ids: lediga
    platser (add_chosen). Fel per klipp hamnar i skipped med schemats text."""
    when = _date(day)
    planner = _Planner(settings, _profile(settings, profile))
    if clip_ids is not None:
        planner.add_chosen(clip_ids, when)
        return {"scheduled": planner.done, "skipped": planner.skipped}
    queue = planner.candidates()
    proposed = [s for s in planner.slots(when, queue) if s["state"] == "proposed"]
    if expected is not None and sorted((e["pack_id"], e["clip_id"]) for e in expected) != sorted(
        (s["pack_id"], s["clip_id"]) for s in proposed
    ):
        raise PlanChanged("The plan changed. Look at it again.")
    for slot in proposed:
        clip_id = slot["clip_id"]
        while not planner.add(clip_id, slot["pack_id"], slot["posts"]) and queue:
            clip_id = queue.pop(0)["id"]
    return {"scheduled": planner.done, "skipped": planner.skipped}


def _to_submit(posts: list[dict]) -> list[dict]:
    """Postade inlägg som inte är inskickade, med tiden då länken ska vara inskickad. Bara de vars tid gick ut
    för högst SUBMIT_HOURS sedan, närmast tid först."""
    oldest = schedule._now() - timedelta(hours=SUBMIT_HOURS)
    due = sorted(
        (
            (schedule._when(p["created"]) + timedelta(minutes=SUBMIT_MIN), p)
            for p in posts
            if p["status"] == "postad"
        ),
        key=lambda pair: pair[0],
    )
    return [
        {
            "post_id": p["id"],
            "clip_id": p["clip_id"],
            "platform": PLATFORM_OF.get(p["platform"], p["platform"]),
            "url": p["url"],
            "deadline": schedule._iso(deadline),
        }
        for deadline, p in due
        if deadline >= oldest
    ]


def _winners(posts: list[dict], clips: dict[int, dict]) -> list[dict]:
    """De inlägg från de senaste WINNER_DAYS dagarna som har flest visningar."""
    since = schedule._now() - timedelta(days=WINNER_DAYS)
    best = sorted(
        (p for p in posts if p["views"] and schedule._when(p["created"]) >= since),
        key=lambda p: -p["views"],
    )[:WINNERS]
    return [
        {
            "clip_id": p["clip_id"],
            "title": clips[p["clip_id"]]["title"],
            "views": p["views"],
            "url": p["url"],
        }
        for p in best
    ]


def _warming(packs: list[dict]) -> list[dict]:
    return [
        {
            "platform": a["platform"],
            "account": a["account"],
            "label": a["label"],
            "pack_name": pack["name"],
            "ready_on": a["ready_on"],
        }
        for pack in packs
        for a in pack["accounts"]
        if not a["ready"]
    ]


def _done(slot: dict) -> bool:
    """Paketets inlägg i dag är gjort: med knappen (taket nått) eller av schemat."""
    return slot["state"] == "full" or (
        slot["state"] == "scheduled" and slot["posts"][0]["status"] == "done"
    )


def today(settings: Settings, profile: str) -> dict:
    """Datan till startsidan Idag."""
    planner = _Planner(settings, _profile(settings, profile))
    day = this_day()
    slots = planner.slots(day, planner.candidates())
    clips = {c["id"]: c for c in cast("list[dict]", planner.log.list()) if c["profile"] == profile}
    posts = [p for p in cast("list[dict]", planner.log.posts()) if p["clip_id"] in clips]
    return {
        "date": day.isoformat(),
        "goal": {"planned": len(slots), "posted": sum(map(_done, slots))},
        "plan": slots,
        "to_review": sum(c["status"] in TO_REVIEW for c in clips.values()),
        "to_submit": _to_submit(posts),
        "warming": _warming(planner.packs.list(profile)),
        "winners": _winners(posts, clips),
    }
