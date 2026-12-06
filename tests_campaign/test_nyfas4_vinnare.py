"""Ny fas 4 del A: tät mätning de första timmarna, vinnare, varianter och egenskaper per inlägg. Inga nätanrop."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from campaign import api, schedule, versions, vinnare, visningar  # noqa: F401  api först: cirkelimporten
from campaign.cliplog import ClipLog

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _log(settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _post(
    log: ClipLog,
    profile="skiimasktimmy",
    platform="tiktok",
    account="a1",
    created=NOW - timedelta(hours=3),
    headline: str | None = "Han missar allt",
    url: str | None = None,
) -> int:
    clip_id = log.add(
        vod_id="123",
        profile=profile,
        file="x.mp4",
        title="t",
        caption="c",
        status="postad",
        start_s=10.0,
        end_s=40.0,
        headline=headline,
    )
    n = len(log.posts()) + 1
    return log.add_post(
        clip_id,
        platform,
        url or f"https://www.tiktok.com/@r/video/{n}",
        created=_iso(created),
        account=account,
    )


def _views(log: ClipLog, post_id: int, *points: tuple[float, int]) -> None:
    """Mätningar (timmar efter publiceringen, visningar) direkt i post_views."""
    created = datetime.fromisoformat(log.get_post(post_id)["created"])
    with sqlite3.connect(log.db_path) as db:
        for hours, views in points:
            db.execute(
                "INSERT INTO post_views (post_id, views, at) VALUES (?, ?, ?)",
                (post_id, views, _iso(created + timedelta(hours=hours))),
            )


def _campaign(log: ClipLog, speeds=(200, 100, 100, 100, 100), profile="skiimasktimmy") -> list[int]:
    """Inlägg med mätningar efter 1 och 3 timmar. Farten mellan dem är speeds[i] visningar per timme."""
    ids = []
    for i, speed in enumerate(speeds):
        post_id = _post(log, profile=profile, account=f"acc{i}")
        _views(log, post_id, (1, 50), (3, 50 + 2 * speed))
        ids.append(post_id)
    return ids


# ---------- 1-3: fart, kvot och vinnare ----------


def test_double_speed_against_the_median_is_a_winner(settings):
    log = _log(settings)
    ids = _campaign(log)
    rows = {r["post_id"]: r for r in vinnare.measure(log, now=NOW)}
    assert set(rows) == set(ids)
    assert rows[ids[0]]["speed"] == pytest.approx(200)
    assert rows[ids[0]]["ratio"] == pytest.approx(2.0)
    assert rows[ids[0]]["age_h"] == pytest.approx(3)
    assert rows[ids[0]]["winner"] is True
    for other in ids[1:]:
        assert rows[other]["ratio"] == pytest.approx(1.0)
        assert rows[other]["winner"] is False
    assert {
        "post_id",
        "clip_id",
        "profile",
        "account",
        "platform",
        "url",
        "age_h",
        "speed",
        "ratio",
        "against",
        "winner",
    } <= rows[ids[0]].keys()


def test_one_measurement_counts_from_the_publishing(settings):
    log = _log(settings)
    post_id = _post(log)
    _views(log, post_id, (3, 600))
    row = vinnare.measure(log, now=NOW)[0]
    assert row["speed"] == pytest.approx(200)  # publiceringen är en punkt med 0 visningar


def test_fewer_than_three_to_compare_with_gives_no_ratio(settings):
    log = _log(settings)
    _campaign(log, speeds=(400, 100, 100))
    rows = vinnare.measure(log, now=NOW)
    assert all(r["ratio"] is None and r["winner"] is False for r in rows)


def test_a_post_in_another_campaign_does_not_change_the_median(settings):
    log = _log(settings)
    ids = _campaign(log)
    _campaign(log, speeds=(1000, 1000, 1000), profile="annan")
    rows = {r["post_id"]: r for r in vinnare.measure(log, profile="skiimasktimmy", now=NOW)}
    assert set(rows) == set(ids)
    assert rows[ids[0]]["ratio"] == pytest.approx(2.0)


def test_a_winner_older_than_four_hours_is_not_a_winner(settings):
    log = _log(settings)
    for i, speed in enumerate((200, 100, 100, 100)):
        post_id = _post(log, account=f"x{i}", created=NOW - timedelta(hours=6))
        _views(log, post_id, (3, 0), (5, 2 * speed))
    rows = vinnare.measure(log, now=NOW)
    assert rows[0]["ratio"] == pytest.approx(2.0)
    assert rows[0]["winner"] is False


# ---------- 4: check sparar vinnare och gör varianter ----------


@pytest.fixture
def variants(monkeypatch):
    calls: list[int] = []
    fail: set[int] = set()

    def fake(settings, log, clip_id):
        calls.append(clip_id)
        if len(calls) in fail:
            raise RuntimeError("Haiku svarade inte")
        return 999

    monkeypatch.setattr(versions, "variant", fake)
    return calls, fail


def test_check_saves_a_new_winner_once_and_makes_two_variants(settings, variants):
    calls, _ = variants
    log = _log(settings)
    ids = _campaign(log)
    winner_clip = log.get_post(ids[0])["clip_id"]
    vinnare.check(settings, now=NOW)
    vinnare.check(settings, now=NOW + timedelta(minutes=10))
    assert calls == [winner_clip, winner_clip]
    saved = log.fast_winners()
    assert [w["clip_id"] for w in saved] == [winner_clip]
    assert saved[0]["ratio"] == pytest.approx(2.0)


def test_at_most_three_winners_a_day_get_variants_and_an_error_does_not_stop(settings, variants):
    calls, fail = variants
    fail.add(1)  # den första varianten faller
    log = _log(settings)
    for profile in ("k1", "k2", "k3", "k4"):
        _campaign(log, profile=profile)
    vinnare.check(settings, now=NOW)
    assert len(log.fast_winners()) == 4
    assert len(calls) == 6  # 3 vinnare x 2, och felet i den första stoppade inte den andra
    assert len(set(calls)) == 3


def test_a_new_day_in_stockholm_gives_new_variants(settings, variants):
    calls, _ = variants
    log = _log(settings)
    for profile in ("k1", "k2", "k3"):
        _campaign(log, profile=profile)
    vinnare.check(settings, now=NOW)
    assert len(calls) == 6
    _campaign(log, profile="k4")
    vinnare.check(settings, now=NOW + timedelta(minutes=5))
    assert len(calls) == 6  # samma dygn: ingen
    with sqlite3.connect(log.db_path) as db:  # gårdagens vinnare
        db.execute("UPDATE fast_winners SET at = ?", (_iso(NOW - timedelta(days=1)),))
        db.execute("DELETE FROM fast_winners WHERE profile = 'k4'")
    vinnare.check(settings, now=NOW + timedelta(minutes=10))
    assert len(calls) == 8


# ---------- 5-6: tät mätning ----------


class FakeYtDlp:
    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd[-1])
        answer = self.answers[cmd[-1]]
        if isinstance(answer, str):
            return subprocess.CompletedProcess(cmd, 1, "", f"ERROR: {answer}")
        return subprocess.CompletedProcess(cmd, 0, json.dumps(answer) + "\n", "")


@pytest.fixture
def ytdlp(monkeypatch):
    fake = FakeYtDlp({})
    monkeypatch.setattr(visningar.subprocess, "run", fake)
    return fake


@pytest.fixture
def no_apify(monkeypatch):
    from campaign import samling

    def never(*args, **kwargs):
        raise AssertionError("Apify får aldrig anropas av den tidiga mätningen")

    monkeypatch.setattr(samling, "apify_views", never)


def test_fetch_early_measures_at_one_and_three_hours(settings, ytdlp, no_apify):
    log = _log(settings)
    now = datetime.now(UTC)
    young = _post(
        log, created=now - timedelta(minutes=30), url="https://www.tiktok.com/@r/video/young"
    )
    one = _post(
        log, created=now - timedelta(hours=1, minutes=5), url="https://www.tiktok.com/@r/video/one"
    )
    three = _post(
        log,
        created=now - timedelta(hours=3, minutes=5),
        url="https://www.tiktok.com/@r/video/three",
    )
    old = _post(log, created=now - timedelta(hours=5), url="https://www.tiktok.com/@r/video/old")
    insta = _post(
        log,
        platform="instagram_reels",
        created=now - timedelta(hours=2),
        url="https://www.instagram.com/reel/abc",
    )
    _views(log, three, (1.1, 40))  # mätt efter 1 timme
    for url in ("young", "one", "three", "old"):
        ytdlp.answers[f"https://www.tiktok.com/@r/video/{url}"] = {"view_count": 40}
    visningar.fetch_early(settings, now=now)
    assert sorted(ytdlp.calls) == [
        "https://www.tiktok.com/@r/video/one",
        "https://www.tiktok.com/@r/video/three",
    ]
    assert len(log.views_history(one)) == 1
    assert len(log.views_history(three)) == 2  # lika siffra sparas ändå
    assert log.views_history(young) == log.views_history(old) == log.views_history(insta) == []
    ytdlp.calls.clear()
    visningar.fetch_early(settings, now=now + timedelta(minutes=10))
    assert ytdlp.calls == []  # båda är mätta för sin gräns


def test_fetch_early_does_not_save_a_lower_number(settings, ytdlp, no_apify):
    log = _log(settings)
    now = datetime.now(UTC)
    post_id = _post(
        log, created=now - timedelta(hours=1, minutes=5), url="https://www.tiktok.com/@r/video/low"
    )
    log.update_post(post_id, views=500)
    with sqlite3.connect(log.db_path) as db:  # Robins siffra skrevs in före 1-timmesgränsen
        db.execute("UPDATE post_views SET at = ?", (_iso(now - timedelta(hours=1, minutes=4)),))
    ytdlp.answers["https://www.tiktok.com/@r/video/low"] = {"view_count": 300}
    visningar.fetch_early(settings, now=now)
    assert log.get_post(post_id)["views"] == 500
    assert len(log.views_history(post_id)) == 1


def test_fetch_early_never_calls_apify_when_tiktok_blocks(settings, ytdlp, no_apify):
    log = _log(settings)
    now = datetime.now(UTC)
    post_id = _post(
        log, created=now - timedelta(hours=1, minutes=5), url="https://www.tiktok.com/@r/video/b"
    )
    ytdlp.answers["https://www.tiktok.com/@r/video/b"] = "Your IP address is blocked"
    visningar.fetch_early(settings, now=now)
    assert log.views_history(post_id) == []


def test_fetch_early_reads_youtube_with_the_api(settings, ytdlp, no_apify, monkeypatch):
    from campaign import youtube

    log = _log(settings)
    now = datetime.now(UTC)
    post_id = _post(
        log,
        platform="youtube_shorts",
        account="UC1",
        created=now - timedelta(hours=1, minutes=5),
        url="https://www.youtube.com/shorts/abcDEF12345",
    )
    monkeypatch.setattr(youtube.YouTube, "statistics", lambda self, vid, channel: {"views": 321})
    visningar.fetch_early(settings, now=now)
    assert log.get_post(post_id)["views"] == 321
    assert ytdlp.calls == []


def test_claim_early_says_yes_at_most_every_ten_minutes(settings):
    assert visningar.claim_early(settings, now=NOW) is True
    assert visningar.claim_early(settings, now=NOW + timedelta(minutes=9)) is False
    assert visningar.claim_early(settings, now=NOW + timedelta(minutes=10)) is True


class _Stop(Exception):
    pass


def test_the_schedule_thread_starts_the_early_fetch_and_check(settings, monkeypatch):
    done: list[str] = []
    monkeypatch.setattr(schedule.Schedule, "run_due", lambda self: None)
    monkeypatch.setattr(schedule.Instagram, "follow", lambda self: None)
    monkeypatch.setattr(schedule.visningar, "claim_today", lambda s: False)
    monkeypatch.setattr(schedule.aterskapa, "due", lambda s: False)
    monkeypatch.setattr(schedule.visningar, "fetch_early", lambda s: done.append("fetch") or "")
    monkeypatch.setattr(vinnare, "check", lambda s: done.append("check") or "")

    class Thread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(schedule.threading, "Thread", Thread)
    calls = {"n": 0}

    def sleep(_s):
        calls["n"] += 1
        if calls["n"] == 2:
            raise _Stop

    monkeypatch.setattr(schedule.time, "sleep", sleep)
    with pytest.raises(_Stop):
        schedule._loop(settings)
    assert done == ["fetch", "check"]  # två varv inom 10 minuter: en gång


# ---------- 7: egenskaper per inlägg ----------


@pytest.mark.parametrize(
    ("headline", "cold_open", "kind"),
    [
        ("Vad hände nu?", True, "cold_open"),
        ("Vad hände nu?", False, "question"),
        ("3 kills på 2 sekunder", None, "number"),
        ("Han missar allt", False, "statement"),
        ("", False, "none"),
        (None, None, "none"),
    ],
)
def test_hook_type(headline, cold_open, kind):
    assert vinnare.hook_type(headline, cold_open) == kind


def test_add_post_saves_features(settings):
    log = _log(settings)
    with sqlite3.connect(log.db_path) as db:
        db.execute(
            "INSERT INTO runs (run_id, vod_id, profile, game) VALUES (1, '123', 'skiimasktimmy', 'GTA V')"
        )
    created = datetime(2026, 12, 7, 19, 30, tzinfo=UTC)  # måndag 20:30 i Stockholm
    post_id = _post(log, headline="Vad hände?", created=created)
    clip_id = log.get_post(post_id)["clip_id"]
    log.update(clip_id, subscores={"arc_type": "build_payoff"}, cold_open=1)
    with sqlite3.connect(log.db_path) as db:  # features räknas när inlägget läggs till: räkna om
        db.execute("UPDATE posts SET features = NULL")
    features = log.post_features(post_id)
    assert features == {
        "genre": None,
        "game": "GTA V",
        "arc": "build_payoff",
        "hook_type": "cold_open",
        "length_s": 30.0,
        "cold_open": True,
        "hour": 20,
        "weekday": 0,
        "account": "a1",
        "platform": "tiktok",
    }
    with sqlite3.connect(log.db_path) as db:  # ifylld en gång
        assert json.loads(db.execute("SELECT features FROM posts").fetchone()[0]) == features


def test_add_post_fills_features_at_once(settings):
    log = _log(settings)
    post_id = _post(log, headline="Vad hände?")
    with sqlite3.connect(log.db_path) as db:
        saved = json.loads(
            db.execute("SELECT features FROM posts WHERE id = ?", (post_id,)).fetchone()[0]
        )
    assert saved["hook_type"] == "question"
    assert saved["cold_open"] is None


def test_an_error_in_features_does_not_stop_add_post(settings, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("trasig")

    monkeypatch.setattr(vinnare, "hook_type", broken)
    log = _log(settings)
    post_id = _post(log)
    assert log.get_post(post_id)["status"] == "postad"
    with sqlite3.connect(log.db_path) as db:
        assert db.execute("SELECT features FROM posts").fetchone()[0] is None


# ---------- 8: egenskaper som ger vinnare ----------


def test_traits_are_empty_under_thirty(settings):
    log = _log(settings)
    _campaign(log)
    result = vinnare.traits(log, "skiimasktimmy")
    assert result == {"n": 5, "needed": 30, "traits": []}


def test_traits_give_shares_at_thirty(settings):
    log = _log(settings)
    _campaign(log, speeds=(400, 400, *[100] * 28))
    result = vinnare.traits(log, "skiimasktimmy")
    assert result["n"] == 30
    platform = [t for t in result["traits"] if t["feature"] == "platform"]
    assert platform == [
        {
            "feature": "platform",
            "value": "tiktok",
            "winners": 2,
            "total": 30,
            "share": pytest.approx(2 / 30, abs=0.001),
        }
    ]
    features = {t["feature"] for t in result["traits"]}
    assert features == {
        "genre",
        "game",
        "arc",
        "hook_type",
        "length",
        "cold_open",
        "hour",
        "weekday",
        "account",
        "platform",
    }
    length = [t for t in result["traits"] if t["feature"] == "length"]
    assert [t["value"] for t in length] == ["20-34"]


# ---------- 9: listan med vinnare ----------


def test_fast_winners_counts_variants(settings, variants):
    log = _log(settings)
    ids = _campaign(log)
    winner_clip = log.get_post(ids[0])["clip_id"]
    vinnare.check(settings, now=NOW)
    for _ in range(2):
        log.add(
            vod_id="123",
            profile="skiimasktimmy",
            file="v.mp4",
            title="v",
            caption="c",
            version_of=winner_clip,
        )
    [winner] = log.fast_winners("skiimasktimmy")
    assert winner["variants"] == 2
    assert winner["title"] == "t"
    assert winner["account"] == "acc0"
    assert winner["platform"] == "tiktok"
    assert winner["url"] == log.get_post(ids[0])["url"]
    assert winner["speed"] == pytest.approx(200)
    assert log.fast_winners("annan") == []
