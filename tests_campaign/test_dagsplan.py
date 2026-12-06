"""Dagens plan per kanalpaket, schemaläggningen och datan till Idag. Påhittade konton, fejkad tid, fejkade
uppladdningar som aldrig får anropas. Inga nätverksanrop."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from campaign import api, dagsplan, plattformstext  # noqa: F401  (api först: annars en cirkulär import)
from campaign.cliplog import ClipLog
from campaign.instagram import Instagram
from campaign.kanalpaket import Packs
from campaign.schedule import Schedule
from campaign.tiktok import TikTok
from campaign.youtube import YouTube

from .conftest import set_profile
from .test_kanalpaket import NOW, connect_accounts

P = "skiimasktimmy"


@pytest.fixture
def now(monkeypatch):
    from campaign import schedule

    monkeypatch.setattr(schedule, "_now", lambda: NOW)

    def never(*args, **kwargs):
        raise AssertionError("Planen får aldrig ladda upp själv.")

    monkeypatch.setattr(YouTube, "upload", never)
    monkeypatch.setattr(TikTok, "upload", never)
    monkeypatch.setattr(Instagram, "upload", never)
    return NOW


@pytest.fixture
def packs(settings, now) -> Packs:
    connect_accounts(settings)
    return Packs(settings)


def add_clip(
    settings,
    title: str,
    score: int | None = 50,
    status: str = "godkand",
    version_of: int | None = None,
    problems: list | None = None,
) -> int:
    path = settings.out_dir / "x" / f"{title}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"mp4")
    return ClipLog(settings.data_dir / "klipp.db").add(
        vod_id="v",
        profile=P,
        file=str(path),
        title=title,
        caption="",
        status=status,
        start_s=10.0,
        end_s=40.0,
        score=score,
        version_of=version_of,
        problems=problems,
    )


def _slots(settings, date=None) -> dict:
    return {slot["pack_name"]: slot for slot in dagsplan.plan(settings, P, date)["slots"]}


def test_one_clip_per_pack_variants_of_posted_clips_first_then_highest_score(settings, packs):
    packs.create(P, {"name": "One", "youtube": "UC1"})
    packs.create(P, {"name": "Two", "youtube": "UC2"})
    log = ClipLog(settings.data_dir / "klipp.db")
    best = add_clip(settings, "best", 90)
    add_clip(settings, "middle", 50)
    add_clip(settings, "broken", 99, problems=["Caption is missing #fps."])
    add_clip(settings, "waiting", 99, status="renderad")
    posted = add_clip(settings, "posted", 80)
    log.add_post(posted, "youtube_shorts", "https://youtube.com/shorts/x", account="UC1")
    variant = add_clip(settings, "variant", 10, version_of=posted)

    slots = _slots(settings)
    assert [(s["state"], s["clip_id"]) for s in slots.values()] == [
        ("proposed", variant),
        ("proposed", best),
    ]
    assert slots["One"]["title"] == "variant" and slots["Two"]["score"] == 90
    assert all(
        p["status"] is None and p["post_id"] is None for s in slots.values() for p in s["posts"]
    )


def test_no_clip_when_nothing_is_approved(settings, packs):
    packs.create(P, {"name": "One", "youtube": "UC1"})
    slot = _slots(settings)["One"]
    assert slot["state"] == "no_clip" and slot["clip_id"] is None and slot["posts"] == []


def test_warming_accounts_are_skipped(settings, packs):
    packs.create(P, {"name": "New", "youtube": "UC1", "tiktok": "tt1", "instagram": "ig1"})
    packs.create(
        P,
        {
            "name": "Old",
            "youtube": "UC2",
            "tiktok": "tt1",
            "instagram": "ig1",
            "tiktok_start": "2026-11-20",
            "instagram_start": "2026-11-20",
        },
    )
    add_clip(settings, "a", 90)
    add_clip(settings, "b", 80)
    slots = _slots(settings)
    assert [p["platform"] for p in slots["New"]["posts"]] == ["youtube"]
    assert [p["platform"] for p in slots["Old"]["posts"]] == ["youtube", "tiktok", "instagram"]
    assert slots["Old"]["posts"][1]["label"] == "timmytok"
    # Om fem dagar är Instagram fortfarande inte redo för det nya paketet, om sex dagar är det redo.
    assert [p["platform"] for p in _slots(settings, "2026-12-10")["New"]["posts"]] == [
        "youtube",
        "tiktok",
    ]
    assert len(_slots(settings, "2026-12-11")["New"]["posts"]) == 3


def test_tiktok_three_and_instagram_five_hours_after_youtube(settings, packs):
    packs.create(
        P,
        {
            "name": "Later",
            "youtube": "UC1",
            "tiktok": "tt1",
            "instagram": "ig1",
            "post_time": "11:00",
            "tiktok_start": "2026-11-01",
            "instagram_start": "2026-11-01",
        },
    )
    packs.create(
        P,
        {
            "name": "Passed",
            "youtube": "UC2",
            "tiktok": "tt1",
            "instagram": "ig1",
            "post_time": "08:00",
            "tiktok_start": "2026-11-01",
            "instagram_start": "2026-11-01",
        },
    )
    add_clip(settings, "a", 90)
    add_clip(settings, "b", 80)
    slots = _slots(settings)
    # Förslaget: TikTok utan privacy_level blir en påminnelse, som i schemat.
    assert [p["reminder"] for p in slots["Later"]["posts"]] == [False, True, False]
    # 11:00 svensk tid är 10:00 UTC i december.
    assert [p["at"] for p in slots["Later"]["posts"]] == [
        "2026-12-06T11:00:00+01:00",
        "2026-12-06T14:00:00+01:00",
        "2026-12-06T16:00:00+01:00",
    ]
    # 08:00 har passerat (klockan är 09:00): nu plus 15 minuter, och samma avstånd efter.
    assert [p["at"] for p in slots["Passed"]["posts"]] == [
        "2026-12-06T09:15:00+01:00",
        "2026-12-06T12:15:00+01:00",
        "2026-12-06T14:15:00+01:00",
    ]


def test_pack_with_a_post_today_gets_nothing_more_when_the_cap_is_1(settings, packs):
    packs.create(P, {"name": "One", "youtube": "UC1"})
    add_clip(settings, "a", 90)
    with YouTube(settings)._db() as db:  # Robin laddade upp med knappen i morse
        db.execute(
            "INSERT INTO youtube_uploads (clip_id, channel_id, status, created) VALUES (99, 'UC1', 'done', ?)",
            ((NOW - timedelta(hours=1)).isoformat(),),
        )
    slot = _slots(settings)["One"]
    assert slot["state"] == "full" and slot["clip_id"] is None

    set_profile(settings, posting={"channel_max_per_day": 2})
    slots = dagsplan.plan(settings, P)["slots"]
    assert [s["state"] for s in slots] == ["full", "proposed"]


def test_a_cap_of_2_gives_two_slots_per_pack_four_hours_apart(settings, packs):
    """N3: plats k har YouTube på post_time + k * 4 timmar, TikTok och Instagram samma avstånd efter."""
    set_profile(settings, posting={"channel_max_per_day": 2})
    packs.create(
        P, {"name": "One", "youtube": "UC1", "tiktok": "tt1", "tiktok_start": "2026-11-01"}
    )
    a, b = add_clip(settings, "a", 90), add_clip(settings, "b", 80)
    slots = dagsplan.plan(settings, P)["slots"]
    assert [(s["pack_name"], s["state"], s["clip_id"]) for s in slots] == [
        ("One", "proposed", a),
        ("One", "proposed", b),
    ]
    assert [[p["at"] for p in s["posts"]] for s in slots] == [
        ["2026-12-06T11:00:00+01:00", "2026-12-06T14:00:00+01:00"],
        ["2026-12-06T15:00:00+01:00", "2026-12-06T18:00:00+01:00"],
    ]
    answer = dagsplan.schedule_plan(settings, P)
    assert answer["skipped"] == [] and len(answer["scheduled"]) == 4
    assert [s["state"] for s in dagsplan.plan(settings, P)["slots"]] == ["scheduled", "scheduled"]


def test_warming_youtube_and_too_late_give_no_clip_with_a_reason(settings, packs):
    """N6: platsen förbrukar inget klipp."""
    set_profile(settings, posting={"channel_max_per_day": 2})
    packs.create(P, {"name": "Warm", "youtube": "UC1", "youtube_start": "2026-12-07"})
    packs.create(P, {"name": "Late", "youtube": "UC2", "post_time": "21:00"})
    a = add_clip(settings, "a", 90)
    slots = dagsplan.plan(settings, P)["slots"]
    assert [(s["pack_name"], s["state"], s["clip_id"], s["reason"]) for s in slots] == [
        ("Warm", "no_clip", None, "YouTube is warming up until 2026-12-07."),
        ("Warm", "no_clip", None, "YouTube is warming up until 2026-12-07."),
        ("Late", "proposed", a, None),
        ("Late", "no_clip", None, "Too late today."),
    ]
    assert all(s["posts"] == [] for s in slots if s["state"] == "no_clip")


def test_a_refused_youtube_post_tries_the_next_clip_in_the_same_slot(settings, packs):
    """N7: dagens förslag. Klippet som inte kom in står i skipped med skäl."""
    packs.create(P, {"name": "One", "youtube": "UC1"})
    broken = add_clip(settings, "broken", 90)
    (settings.out_dir / "x" / "broken.mp4").unlink()
    good = add_clip(settings, "good", 80)
    answer = dagsplan.schedule_plan(settings, P)
    assert [(s["clip_id"], s["pack_id"]) for s in answer["scheduled"]] == [(good, 1)]
    assert [s["clip_id"] for s in answer["skipped"]] == [broken]
    assert "file does not exist" in answer["skipped"][0]["reason"]


def test_schedule_with_expected_refuses_a_changed_plan(settings, packs):
    """N2: förslaget som visades skickas med. Skiljer det sig schemaläggs inget."""
    packs.create(P, {"name": "One", "youtube": "UC1"})
    a = add_clip(settings, "a", 50)
    shown = [{"pack_id": 1, "clip_id": a}]
    better = add_clip(settings, "better", 90)  # kom in efter att planen visades
    with pytest.raises(dagsplan.PlanChanged, match="The plan changed. Look at it again."):
        dagsplan.schedule_plan(settings, P, expected=shown)
    assert Schedule(settings).list() == []
    answer = dagsplan.schedule_plan(settings, P, expected=[{"pack_id": 1, "clip_id": better}])
    assert [s["clip_id"] for s in answer["scheduled"]] == [better]


def test_the_caption_is_made_once_per_clip(settings, packs, monkeypatch):
    packs.create(
        P,
        {
            "name": "One",
            "youtube": "UC1",
            "tiktok": "tt1",
            "instagram": "ig1",
            "tiktok_start": "2026-11-01",
            "instagram_start": "2026-11-01",
        },
    )
    add_clip(settings, "a", 90)
    calls = []
    real = plattformstext.caption
    monkeypatch.setattr(plattformstext, "caption", lambda *args: calls.append(1) or real(*args))
    assert len(dagsplan.schedule_plan(settings, P)["scheduled"]) == 3
    assert len(calls) == 1


def test_dates_more_than_365_days_ahead_are_refused(settings, packs):
    """N8. 9999-12-31 gav förut 500 i _times."""
    packs.create(P, {"name": "One", "youtube": "UC1"})
    assert dagsplan.plan(settings, P, "2027-12-06")["date"] == "2027-12-06"
    for day in ("2027-12-07", "9999-12-31"):
        with pytest.raises(ValueError, match="365"):
            dagsplan.plan(settings, P, day)
    with pytest.raises(ValueError, match="campaign"):
        dagsplan.plan(settings, "../profiles/skiimasktimmy")


def test_schedule_creates_waiting_posts_and_uploads_nothing(settings, packs):
    packs.create(
        P, {"name": "One", "youtube": "UC1", "tiktok": "tt1", "tiktok_start": "2026-11-01"}
    )
    packs.create(P, {"name": "Empty", "youtube": "UC2"})
    clip = add_clip(settings, "a", 90)

    answer = dagsplan.schedule_plan(settings, P)
    assert answer["skipped"] == []
    assert [(s["clip_id"], s["platform"], s["account"]) for s in answer["scheduled"]] == [
        (clip, "youtube", "UC1"),
        (clip, "tiktok", "tt1"),
    ]
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        rows = db.execute(
            "SELECT clip_id, platform, account, status FROM scheduled_posts ORDER BY id"
        ).fetchall()
    assert rows == [(clip, "youtube", "UC1", "waiting"), (clip, "tiktok", "tt1", "waiting")]
    tiktok = [p for p in Schedule(settings).list() if p["platform"] == "tiktok"][0]
    assert tiktok["reminder"] is True  # N1: Robin väljer själv vem som får se det på TikTok
    assert not tiktok["fields"]["privacy_level"]

    slots = _slots(settings)
    assert slots["One"]["state"] == "scheduled" and slots["One"]["clip_id"] == clip
    assert [p["status"] for p in slots["One"]["posts"]] == ["waiting", "waiting"]
    assert all(p["post_id"] for p in slots["One"]["posts"])
    assert [p["reminder"] for p in slots["One"]["posts"]] == [False, True]  # schemats värde
    assert slots["Empty"]["state"] == "no_clip"
    # Samma knapp en gång till schemalägger inget nytt.
    assert dagsplan.schedule_plan(settings, P)["scheduled"] == []


def test_schedule_chosen_clips_fills_free_slots_day_by_day(settings, packs):
    packs.create(P, {"name": "One", "youtube": "UC1"})
    packs.create(P, {"name": "Two", "youtube": "UC2"})
    a, b, c = (add_clip(settings, name, 50) for name in "abc")
    refused = add_clip(settings, "waiting", 99, status="renderad")

    answer = dagsplan.schedule_plan(settings, P, clip_ids=[a, refused, b, c])
    assert answer["skipped"] == [
        {"clip_id": refused, "reason": "Only approved clips can be scheduled."}
    ]
    assert [(s["clip_id"], s["pack_id"], s["at"][:10]) for s in answer["scheduled"]] == [
        (a, 1, "2026-12-06"),
        (b, 2, "2026-12-06"),
        (c, 1, "2026-12-07"),
    ]


def test_schedule_chosen_clips_without_packs_skips_them(settings, packs):
    a = add_clip(settings, "a", 50)
    assert dagsplan.schedule_plan(settings, P, clip_ids=[a])["skipped"][0]["reason"].startswith(
        "No free slot"
    )


def test_instagram_is_planned_after_youtube_and_scheduled(settings, packs):
    packs.create(
        P, {"name": "One", "youtube": "UC1", "instagram": "ig1", "instagram_start": "2026-11-01"}
    )
    clip = add_clip(settings, "a", 90)
    posts = _slots(settings)["One"]["posts"]
    assert [(p["platform"], p["account"], p["label"]) for p in posts] == [
        ("youtube", "UC1", "Timmy Clips"),
        ("instagram", "ig1", "timmyig"),
    ]
    answer = dagsplan.schedule_plan(settings, P)
    assert answer["skipped"] == []
    assert [(s["clip_id"], s["platform"]) for s in answer["scheduled"]] == [
        (clip, "youtube"),
        (clip, "instagram"),
    ]


def test_today_collects_goal_review_submit_warming_and_winners(settings, packs):
    packs.create(P, {"name": "One", "youtube": "UC1", "tiktok": "tt1"})
    log = ClipLog(settings.data_dir / "klipp.db")
    add_clip(settings, "approved", 90)
    add_clip(settings, "review1", status="renderad")
    add_clip(settings, "review2", status="underkand")
    add_clip(settings, "other", status="nekad")
    views = {}
    for n, count in enumerate([100, 5000, 300, 9000]):
        clip = add_clip(settings, f"posted{n}", status="godkand")
        post = log.add_post(
            clip,
            "tiktok",
            f"https://tiktok.com/{n}",
            created=(NOW - timedelta(days=n)).isoformat(),
            account=f"acc{n}",
        )
        log.update_post(post, views=count)
        views[clip] = (post, count)
    old = add_clip(settings, "old", status="godkand")  # för gammalt för vinnarna
    log.update_post(
        log.add_post(
            old, "tiktok", "https://tiktok.com/old", created=(NOW - timedelta(days=9)).isoformat()
        ),
        views=99999,
    )
    first = next(iter(views))
    log.update_post(views[first][0], status="inskickad")
    fresh = add_clip(settings, "fresh", status="godkand")
    log.add_post(
        fresh,
        "tiktok",
        "https://tiktok.com/fresh",
        created=(NOW - timedelta(minutes=10)).isoformat(),
    )

    data = dagsplan.today(settings, P)
    assert data["date"] == "2026-12-06"
    assert data["goal"] == {"planned": 1, "posted": 0}
    assert [s["state"] for s in data["plan"]] == ["proposed"]
    assert data["to_review"] == 2
    # Bara inlägg vars deadline passerade för högst 24 timmar sedan, närmast deadline först.
    assert [s["url"] for s in data["to_submit"]] == [
        "https://tiktok.com/1",
        "https://tiktok.com/fresh",
    ]
    submit = data["to_submit"][0]
    assert submit["platform"] == "tiktok" and submit["deadline"] == "2026-12-05T08:30:00+00:00"
    assert data["warming"] == [
        {
            "platform": "tiktok",
            "account": "tt1",
            "label": "timmytok",
            "pack_name": "One",
            "ready_on": "2026-12-07",
        }
    ]
    assert [(w["title"], w["views"]) for w in data["winners"]] == [
        ("posted3", 9000),
        ("posted1", 5000),
        ("posted2", 300),
    ]
    assert data["winners"][0]["url"] == "https://tiktok.com/3"


def test_unknown_campaign_and_past_date_are_refused(settings, packs):
    with pytest.raises(ValueError, match="campaign"):
        dagsplan.plan(settings, "finnsinte")
    with pytest.raises(ValueError, match="date"):
        dagsplan.schedule_plan(settings, P, day="2026-12-05")
    with pytest.raises(ValueError, match="date"):
        dagsplan.plan(settings, P, day="igår")
