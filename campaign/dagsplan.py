"""Dagens plan: ett klipp per kanalpaket och dag, som ett förslag som räknas fram. Inget schemaläggs förrän
Robin trycker på knappen (schedule_plan), och då blir det vanliga poster i schemat (Schedule.add). Planen postar
aldrig själv. Här finns också datan till startsidan Idag.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import cast

from . import schedule
from .cliplog import ClipLog
from .config import Settings
from .kanalpaket import Packs, parse_date, today as this_day
from .plattformstext import platform_fields
from .profile import Profile, load_profile
from .schedule import NAMES, Schedule, ScheduleError
from .scout import STOCKHOLM

HOURS_AFTER = {"youtube": 0, "tiktok": 3, "instagram": 5}  # timmar efter YouTube, inga slumpade tider
PASSED_MIN = 15  # har tiden passerat: nu plus så många minuter
HORIZON_DAYS = 14  # valda klipp fördelas högst så långt fram
LIVE = ("waiting", "running", "done", "reminded")  # poster i schemat som räknas som dagens inlägg
TO_REVIEW = ("renderad", "underkand")  # fliken To review (web/lib/steps.ts)
SUBMIT_MIN = 30  # Content Rewards vill ha länken inom 30 minuter efter postningen
WINNER_DAYS = 7
WINNERS = 3
PLATFORM_OF = {key: platform for platform, (key, _) in NAMES.items()}  # youtube_shorts -> youtube


def _profile(settings: Settings, name: str) -> Profile:
    try:
        return load_profile(name, settings.profiles_dir)
    except SystemExit:
        raise ValueError("The campaign does not exist.") from None


def _cap(profile: Profile) -> int:
    """Högst så många inlägg per YouTube-kanal och dag. Förval 1."""
    value = getattr(profile, "channel_max_per_day", None)
    if value is None:
        value = (profile.raw.get("posting") or {}).get("channel_max_per_day", 1)
    return int(value)


def _date(value: str | None) -> date:
    day = parse_date(value) if value else this_day()
    if day < this_day():
        raise ValueError("The date has passed. Choose today or a later date.")
    return day


def _times(pack: dict, day: date) -> dict[str, datetime]:
    """Tiden per redo plattform i paketet. YouTube på paketets tid, de andra några timmar efter."""
    now = schedule._now()
    youtube = datetime.combine(day, time.fromisoformat(pack["post_time"]), STOCKHOLM)
    if youtube <= now:
        youtube = (now + timedelta(minutes=PASSED_MIN)).replace(microsecond=0).astimezone(STOCKHOLM)
    return {a["platform"]: youtube + timedelta(hours=HOURS_AFTER[a["platform"]])
            for a in pack["accounts"] if date.fromisoformat(a["ready_on"]) <= day}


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

    def state(self, pack: dict, day: date) -> tuple[str, list]:
        """scheduled (med dagens poster i schemat), full (taket nått) eller free."""
        start, end = schedule._day(datetime.combine(day, time(12), STOCKHOLM))
        with self.schedule._db() as db:
            rows = db.execute(f"SELECT * FROM scheduled_posts WHERE platform = 'youtube' AND account = ? AND at >= ? "
                              f"AND at < ? AND status IN ({', '.join('?' * len(LIVE))}) ORDER BY at",
                              (pack["youtube"], start, end, *LIVE)).fetchall()
            if rows:  # klippets poster på paketets konton, YouTube först
                accounts = [(a["platform"], a["account"]) for a in pack["accounts"]]
                posts = [row for row in db.execute(
                    f"SELECT * FROM scheduled_posts WHERE clip_id = ? AND status IN ({', '.join('?' * len(LIVE))}) "
                    "ORDER BY at", (rows[0]["clip_id"], *LIVE)) if (row["platform"], row["account"]) in accounts]
                return "scheduled", posts
        if len(self.schedule._post_times("youtube", pack["youtube"], start, end)) >= _cap(self.profile):
            return "full", []
        return "free", []

    def candidates(self) -> list[dict]:
        """Godkända klipp utan problem, inlägg eller post i schemat. Varianter av ett postat klipp först,
        sedan högst betyg."""
        with self.schedule._db() as db:
            busy = {row[0] for row in db.execute(
                f"SELECT clip_id FROM scheduled_posts WHERE status IN ({', '.join('?' * len(LIVE))})", LIVE)}
        clips = [c for c in self.log.list("godkand") if c["profile"] == self.profile.name and not c["problems"]
                 and c["id"] not in busy and not self.log.posts(c["id"])]

        def order(clip: dict) -> tuple:
            variant = bool(clip["version_of"] and self.log.posts(clip["version_of"]))
            return (not variant, -(clip["score"] if clip["score"] is not None else -1), clip["id"])

        return sorted(clips, key=order)

    def post(self, platform: str, account: str, at: datetime | str) -> dict:
        """En post i förslaget: inget i schemat än."""
        return {"platform": platform, "account": account, "label": self.schedule.label(platform, account),
                "at": _at(at), "status": None, "post_id": None}

    def proposal(self, pack: dict, day: date) -> list[dict]:
        accounts = {a["platform"]: a["account"] for a in pack["accounts"]}
        return [self.post(p, accounts[p], at) for p, at in _times(pack, day).items()]

    def slot(self, pack: dict, day: date, queue: list[dict]) -> dict:
        state, rows = self.state(pack, day)
        clip = self.log.get(rows[0]["clip_id"]) if rows else None
        posts = [{**self.post(r["platform"], r["account"], r["at"]), "status": r["status"], "post_id": r["id"]}
                 for r in rows]
        if state == "free":
            clip = queue.pop(0) if queue else None
            state = "proposed" if clip else "no_clip"
            posts = self.proposal(pack, day) if clip else []
        return {"pack_id": pack["id"], "pack_name": pack["name"], "state": state, "clip_id": clip and clip["id"],
                "title": clip and clip["title"], "score": clip and clip["score"], "posts": posts}

    def slots(self, day: date) -> list[dict]:
        queue = self.candidates()
        return [self.slot(pack, day, queue) for pack in self.packs.list(self.profile.name)]

    def _add_one(self, clip_id: int, post: dict) -> dict:
        try:
            clip = self.log.get(clip_id)
        except SystemExit:
            raise ValueError("The clip does not exist.") from None
        if clip["profile"] != self.profile.name:
            raise ValueError("The clip belongs to another campaign.")
        fields = platform_fields(self.settings, clip, post["platform"])
        return self.schedule.add(clip_id, post["platform"], datetime.fromisoformat(post["at"]), post["account"],
                                 fields)

    def add(self, clip_id: int, pack_id: int, posts: list[dict]) -> bool:
        """Klippets poster i schemat, YouTube först. Går inte YouTube blir inget av klippet schemalagt.
        Svaret: om YouTube kom in."""
        for post in posts:
            try:
                row = self._add_one(clip_id, post)
            except (ScheduleError, ValueError, RuntimeError) as error:
                self.skipped.append({"clip_id": clip_id, "reason": str(error)})
                if post["platform"] == "youtube":
                    return False
                continue
            self.done.append({"clip_id": clip_id, "pack_id": pack_id, "platform": post["platform"],
                              "account": post["account"], "at": post["at"], "post_id": row["id"]})
        return True

    def add_chosen(self, clip_ids: list[int], first: date) -> None:
        """Valda klipp på lediga platser, dag för dag och paket för paket, högst HORIZON_DAYS fram."""
        packs = self.packs.list(self.profile.name)
        free = [(first + timedelta(days=n), pack) for n in range(HORIZON_DAYS) for pack in packs]
        free = [(day, pack) for day, pack in free if self.state(pack, day)[0] == "free"]
        for clip_id in clip_ids:
            if not free:
                self.skipped.append({"clip_id": clip_id, "reason": f"No free slot in the next {HORIZON_DAYS} days."})
            elif self.add(clip_id, free[0][1]["id"], self.proposal(free[0][1], free[0][0])):
                free.pop(0)  # ett klipp som inte kom in lämnar platsen till nästa


def plan(settings: Settings, profile: str, day: str | None = None) -> dict:
    when = _date(day)
    return {"date": when.isoformat(), "slots": _Planner(settings, _profile(settings, profile)).slots(when)}


def schedule_plan(settings: Settings, profile: str, day: str | None = None,
                  clip_ids: list[int] | None = None) -> dict:
    """Utan clip_ids: dagens förslag. Med clip_ids: lediga platser (add_chosen). Fel per klipp hamnar i
    skipped med schemats text."""
    when = _date(day)
    planner = _Planner(settings, _profile(settings, profile))
    if clip_ids is not None:
        planner.add_chosen(clip_ids, when)
    else:
        for slot in (s for s in planner.slots(when) if s["state"] == "proposed"):
            planner.add(slot["clip_id"], slot["pack_id"], slot["posts"])
    return {"scheduled": planner.done, "skipped": planner.skipped}


def _to_submit(posts: list[dict]) -> list[dict]:
    """Postade inlägg som inte är inskickade, med tiden då länken ska vara inskickad."""
    return [{"post_id": p["id"], "clip_id": p["clip_id"], "platform": PLATFORM_OF.get(p["platform"], p["platform"]),
             "url": p["url"], "deadline": schedule._iso(schedule._when(p["created"]) + timedelta(minutes=SUBMIT_MIN))}
            for p in posts if p["status"] == "postad"]


def _winners(posts: list[dict], clips: dict[int, dict]) -> list[dict]:
    """De inlägg från de senaste WINNER_DAYS dagarna som har flest visningar."""
    since = schedule._now() - timedelta(days=WINNER_DAYS)
    best = sorted((p for p in posts if p["views"] and schedule._when(p["created"]) >= since),
                  key=lambda p: -p["views"])[:WINNERS]
    return [{"clip_id": p["clip_id"], "title": clips[p["clip_id"]]["title"], "views": p["views"], "url": p["url"]}
            for p in best]


def _warming(packs: list[dict]) -> list[dict]:
    return [{"platform": a["platform"], "account": a["account"], "label": a["label"], "pack_name": pack["name"],
             "ready_on": a["ready_on"]} for pack in packs for a in pack["accounts"] if not a["ready"]]


def _done(slot: dict) -> bool:
    """Paketets inlägg i dag är gjort: med knappen (taket nått) eller av schemat."""
    return slot["state"] == "full" or (slot["state"] == "scheduled" and slot["posts"][0]["status"] == "done")


def today(settings: Settings, profile: str) -> dict:
    """Datan till startsidan Idag."""
    planner = _Planner(settings, _profile(settings, profile))
    day = this_day()
    slots = planner.slots(day)
    clips = {c["id"]: c for c in cast("list[dict]", planner.log.list()) if c["profile"] == profile}
    posts = [p for p in cast("list[dict]", planner.log.posts()) if p["clip_id"] in clips]
    return {"date": day.isoformat(), "goal": {"planned": len(slots), "posted": sum(map(_done, slots))},
            "plan": slots, "to_review": sum(c["status"] in TO_REVIEW for c in clips.values()),
            "to_submit": _to_submit(posts), "warming": _warming(planner.packs.list(profile)),
            "winners": _winners(posts, clips)}
