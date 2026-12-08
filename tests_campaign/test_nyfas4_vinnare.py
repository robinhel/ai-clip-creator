"""Ny fas 4 del A: tät mätning de första timmarna, vinnare, varianter och egenskaper per inlägg. Inga nätanrop."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from campaign import api, schedule, versions, vinnare, visningar  # noqa: F401  api först: cirkelimporten
from campaign.cliplog import ClipLog

from .conftest import PAKET, make_clip, needs_ffmpeg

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


def test_a_post_first_measured_after_four_hours_has_no_ratio(settings):
    log = _log(settings)
    for i, speed in enumerate((200, 100, 100, 100)):
        post_id = _post(log, account=f"x{i}", created=NOW - timedelta(hours=6))
        _views(log, post_id, (5, 2 * speed))
    rows = vinnare.measure(log, now=NOW)
    assert all(r["ratio"] is None and r["winner"] is False for r in rows)


def test_later_measurements_do_not_change_the_early_ratio(settings):
    """Fixrunda 1, punkt 1: dygnets hämtning efter 13 timmar flyttar inte inlägget ur fönstret."""
    log = _log(settings)
    ids = _campaign(log)
    for post_id in ids:
        _views(log, post_id, (13, 5000))
    rows = {r["post_id"]: r for r in vinnare.measure(log, now=NOW + timedelta(hours=11))}
    assert rows[ids[0]]["ratio"] == pytest.approx(2.0)
    assert rows[ids[0]]["age_h"] == pytest.approx(3)
    assert rows[ids[0]]["winner"] is True


def test_the_mac_slept_and_the_first_measurement_came_after_three_hours(settings):
    log = _log(settings)
    ids = []
    for i, views in enumerate((1200, 600, 600, 600, 600)):
        post_id = _post(log, account=f"s{i}")
        _views(log, post_id, (3, views))
        ids.append(post_id)
    rows = {r["post_id"]: r for r in vinnare.measure(log, now=NOW)}
    assert rows[ids[0]]["ratio"] == pytest.approx(2.0)
    assert rows[ids[0]]["winner"] is True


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


def test_a_post_two_days_old_with_a_high_early_ratio_is_not_saved_as_a_new_winner(
    settings, variants
):
    calls, _ = variants
    log = _log(settings)
    for i, speed in enumerate((200, 100, 100, 100, 100)):
        post_id = _post(log, account=f"acc{i}", created=NOW - timedelta(days=2))
        _views(log, post_id, (1, 50), (3, 50 + 2 * speed))
    assert any(r["winner"] for r in vinnare.measure(log, now=NOW))
    vinnare.check(settings, now=NOW)
    assert log.fast_winners() == []
    assert calls == []


def _winners(log: ClipLog, tops: dict[str, int]) -> dict[str, int]:
    """En vinnare per kampanj (kvot tops[k] / 100). Klippets id per kampanj."""
    clips = {}
    for profile, top in tops.items():
        ids = _campaign(log, speeds=(top, 100, 100, 100, 100), profile=profile)
        clips[profile] = log.get_post(ids[0])["clip_id"]
    return clips


def test_three_places_a_day_highest_ratio_first_and_the_fourth_waits_for_the_next_day(
    settings, variants
):
    calls, _ = variants
    log = _log(settings)
    clips = _winners(log, {"k4": 200, "k1": 300, "k2": 300, "k3": 300})
    vinnare.check(settings, now=NOW)
    assert len(log.fast_winners()) == 4
    assert sorted(calls) == sorted([clips["k1"], clips["k2"], clips["k3"]] * 2)
    vinnare.check(settings, now=NOW + timedelta(minutes=10))
    assert len(calls) == 6  # samma dygn: platserna är tagna
    vinnare.check(
        settings, now=NOW + timedelta(hours=13)
    )  # 02:00 nästa dygn i Stockholm, k4 under 24 h
    assert calls[6:] == [clips["k4"], clips["k4"]]
    vinnare.check(settings, now=NOW + timedelta(hours=13, minutes=10))
    assert len(calls) == 8


def test_a_winner_whose_variants_all_fail_takes_no_place_and_is_not_tried_again(settings, variants):
    calls, fail = variants
    fail.update({1, 2})  # båda varianterna av den första vinnaren faller
    log = _log(settings)
    clips = _winners(log, {"k1": 400, "k2": 300, "k3": 300, "k4": 300})
    vinnare.check(settings, now=NOW)
    assert calls[:2] == [clips["k1"], clips["k1"]]
    assert len(calls) == 8  # k1 tog ingen plats: k2, k3 och k4 fick sina
    vinnare.check(settings, now=NOW + timedelta(minutes=10))
    assert len(calls) == 8


def test_a_winner_older_than_a_day_gets_no_variants(settings, variants):
    calls, _ = variants
    log = _log(settings)
    _campaign(log)
    row = next(r for r in vinnare.measure(log, now=NOW) if r["winner"])
    assert log.add_fast_winner(row, _iso(NOW - timedelta(hours=25)))
    vinnare.check(settings, now=NOW)
    assert calls == []


class _BusyLock:
    def acquire(self, blocking=True):
        if blocking:
            raise AssertionError("check får inte vänta på editorn")
        return False

    def locked(self):
        return True

    def __enter__(self):
        raise AssertionError("check får inte vänta på editorn")

    def __exit__(self, *exc):
        return False


def test_check_waits_while_a_project_runs_or_the_editor_is_busy(settings, variants, monkeypatch):
    from campaign import aterskapa, editor

    calls, _ = variants
    log = _log(settings)
    _campaign(log)
    monkeypatch.setattr(aterskapa, "_busy", lambda: True)
    vinnare.check(settings, now=NOW)
    assert calls == []
    assert len(log.fast_winners()) == 1  # vinnaren sparas ändå
    monkeypatch.setattr(aterskapa, "_busy", lambda: False)
    real = editor.lock
    monkeypatch.setattr(editor, "lock", _BusyLock())
    vinnare.check(settings, now=NOW + timedelta(minutes=10))
    assert calls == []
    monkeypatch.setattr(editor, "lock", real)
    vinnare.check(settings, now=NOW + timedelta(minutes=20))
    assert len(calls) == 2  # platsen gick inte åt när editorn var upptagen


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


def _loop_twice(settings, monkeypatch, fetch=None) -> list[str]:
    done: list[str] = []
    monkeypatch.setattr(schedule.Schedule, "run_due", lambda self: None)
    monkeypatch.setattr(schedule.Instagram, "follow", lambda self: None)
    monkeypatch.setattr(schedule.visningar, "claim_today", lambda s: False)
    monkeypatch.setattr(schedule.aterskapa, "due", lambda s: False)
    monkeypatch.setattr(
        schedule.visningar, "fetch_early", fetch or (lambda s: done.append("fetch") or "")
    )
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
    return done


def test_the_schedule_thread_starts_the_early_fetch_and_check(settings, monkeypatch):
    assert _loop_twice(settings, monkeypatch) == [
        "fetch",
        "check",
    ]  # två varv inom 10 minuter: en gång


def test_the_early_thread_does_nothing_while_the_last_one_runs(settings, monkeypatch):
    assert schedule._early_lock.acquire(blocking=False)
    try:
        assert _loop_twice(settings, monkeypatch) == []
    finally:
        schedule._early_lock.release()


def test_check_runs_even_when_fetch_early_fails(settings, monkeypatch):
    def broken(_s):
        raise RuntimeError("nätet")

    assert _loop_twice(settings, monkeypatch, fetch=broken) == ["check"]
    assert not schedule._early_lock.locked()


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
    log.save_features(post_id)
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
        "recipe": None,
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


def test_a_key_error_in_features_saves_no_empty_features(settings, monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("kodfel")

    monkeypatch.setattr(vinnare, "hook_type", broken)
    log = _log(settings)
    _post(log)
    with sqlite3.connect(log.db_path) as db:
        assert db.execute("SELECT features FROM posts").fetchone()[0] is None


def test_a_post_whose_clip_is_deleted_gets_empty_features_without_a_traceback(settings, caplog):
    log = _log(settings)
    post_id = _post(log)
    with sqlite3.connect(log.db_path) as db:
        db.execute("UPDATE posts SET features = NULL")
        db.execute("DELETE FROM clips")
    log.fill_features()
    assert log.post_features(post_id) == {}
    assert not any(record.exc_info for record in caplog.records)
    log.fill_features()  # {} är sparat: inget görs om


def test_length_s_is_the_files_length(settings, monkeypatch):
    from campaign import metrics

    monkeypatch.setattr(metrics, "clip_seconds", lambda clip, path: 27.5)
    log = _log(settings)
    post_id = _post(log)
    assert log.post_features(post_id)["length_s"] == 30.0  # filen saknas: loggens tider
    film = settings.root / "klar.mp4"
    film.write_bytes(b"")
    log.update(log.get_post(post_id)["clip_id"], file=str(film))
    log.save_features(post_id)
    assert log.post_features(post_id)["length_s"] == 27.5


def test_check_fills_in_old_posts_and_reading_features_writes_nothing(settings, variants):
    log = _log(settings)
    _campaign(log, speeds=(400, 400, *[100] * 28))
    with sqlite3.connect(log.db_path) as db:
        db.execute("UPDATE posts SET features = NULL")
    vinnare.traits(log, "skiimasktimmy")
    assert log.post_features(1) is None  # traits läser bara
    with sqlite3.connect(log.db_path) as db:
        assert (
            db.execute("SELECT COUNT(*) FROM posts WHERE features IS NOT NULL").fetchone()[0] == 0
        )
    vinnare.check(settings, now=NOW)
    with sqlite3.connect(log.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM posts WHERE features IS NULL").fetchone()[0] == 0


def test_an_old_database_gets_the_new_columns_and_table(settings):
    log = _log(settings)
    with sqlite3.connect(log.db_path) as db:
        db.execute("ALTER TABLE posts DROP COLUMN features")
        db.execute("ALTER TABLE clips DROP COLUMN cold_open")
        db.execute("DROP TABLE fast_winners")
    log = _log(settings)
    with sqlite3.connect(log.db_path) as db:
        assert "features" in {r[1] for r in db.execute("PRAGMA table_info(posts)")}
        assert "cold_open" in {r[1] for r in db.execute("PRAGMA table_info(clips)")}
        assert db.execute("SELECT COUNT(*) FROM fast_winners").fetchone()[0] == 0
    assert log.fast_winners() == []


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
        "platform",
    }  # recipe syns inte när inget klipp i kampanjen har ett recept
    length = [t for t in result["traits"] if t["feature"] == "length"]
    assert [t["value"] for t in length] == ["20-34"]
    # ett konto per inlägg: färre än MIN_PER_VALUE inlägg per värde visas inte
    assert not [t for t in result["traits"] if t["feature"] == "account"]
    assert all(t["total"] >= vinnare.MIN_PER_VALUE for t in result["traits"])


def test_traits_show_the_recipe_when_a_post_has_one(settings):
    log = _log(settings)
    ids = _campaign(log, speeds=(400, 400, *[100] * 28))
    with sqlite3.connect(log.db_path) as db:  # add_post har fyllt i features
        db.execute(
            "UPDATE posts SET features = json_set(features, '$.recipe', 'Rich at a young age') "
            "WHERE id IN (?, ?, ?)",
            ids[:3],
        )
    recipe = {
        t["value"]: t["total"]
        for t in vinnare.traits(log, "skiimasktimmy")["traits"]
        if t["feature"] == "recipe"
    }
    assert recipe == {"Rich at a young age": 3, "unknown": 27}


def test_traits_judge_only_posts_with_an_early_ratio(settings):
    log = _log(settings)
    _campaign(log)
    late = _post(log, account="late", created=NOW - timedelta(hours=6))
    _views(log, late, (5, 1000))
    assert vinnare.traits(log, "skiimasktimmy")["n"] == 5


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


def test_a_winner_that_is_a_version_counts_the_variants_of_its_original(settings):
    """Fixrunda 1, punkt 2: versions.variant sätter version_of till originalet (roten)."""
    log = _log(settings)
    root = log.add(vod_id="123", profile="skiimasktimmy", file="r.mp4", title="r", caption="c")
    ids = _campaign(log)
    winner_clip = log.get_post(ids[0])["clip_id"]
    with sqlite3.connect(log.db_path) as db:
        db.execute("UPDATE clips SET version_of = ? WHERE id = ?", (root, winner_clip))
    row = next(r for r in vinnare.measure(log, now=NOW) if r["winner"])
    assert log.add_fast_winner(row, _iso(NOW))
    for _ in range(2):
        log.add(
            vod_id="123",
            profile="skiimasktimmy",
            file="v.mp4",
            title="v",
            caption="c",
            version_of=root,
        )
    [winner] = log.fast_winners()
    assert winner["variants"] == 2  # vinnaren själv räknas inte


# ---------- fixrunda 1, punkt 8-9: cold_open när klippet görs klart ----------


@needs_ffmpeg
@pytest.mark.parametrize(("cold_open_s", "saved"), [(1.2, 1), (0.0, 0), (None, 0)])
def test_finish_vod_saves_cold_open(settings, monkeypatch, cold_open_s, saved):
    import shutil

    from campaign import workflow
    from campaign.profile import load_profile

    real = workflow.finish_clip
    monkeypatch.setattr(
        workflow, "finish_clip", lambda *a, **k: {**real(*a, **k), "cold_open_s": cold_open_s}
    )
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    make_clip(settings.out_dir / "123" / "clip_01_no_way.mp4")
    picks = settings.work_dir / "123" / "picks.json"
    picks.parent.mkdir(parents=True)
    picks.write_text(
        json.dumps(
            [
                {
                    "candidate": {},
                    "pick": {"start_offset_s": 10, "end_offset_s": 30, "title_es": "No way"},
                }
            ]
        )
    )
    log = _log(settings)
    workflow.finish_vod(
        "123", load_profile("skiimasktimmy", settings.profiles_dir), settings, log, review=False
    )
    with sqlite3.connect(log.db_path) as db:
        assert db.execute("SELECT cold_open FROM clips").fetchone()[0] == saved
