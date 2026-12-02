"""Etapp 2 del A: appen hämtar visningar för postade klipp en gång per dygn. Inga riktiga nätanrop."""

from __future__ import annotations

import json
import logging
import subprocess
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from campaign import api, schedule, visningar, youtube  # noqa: F401  api först: schedule har en cirkelimport
from campaign.cliplog import ClipLog

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
TT = "https://www.tiktok.com/@robin/video/111"
TT2 = "https://www.tiktok.com/@robin/video/222"
YT = "https://www.youtube.com/shorts/abcDEF12345"


def _log(settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def _clip(settings) -> int:
    return _log(settings).add(
        vod_id="123",
        profile="skiimasktimmy",
        file="x.mp4",
        title="t",
        caption="c",
        status="godkand",
        clip_format="funny",
        problems=[],
        start_s=1.0,
        end_s=20.0,
    )


def _post(settings, platform: str, url: str, days_old: int = 2, account: str | None = None) -> int:
    clip_id = _clip(settings)
    created = (NOW - timedelta(days=days_old)).isoformat(timespec="seconds")
    return _log(settings).add_post(clip_id, platform, url, created=created, account=account)


class FakeYtDlp:
    """Låtsas-yt-dlp: varningar först, JSON på sista raden. answers: url -> dict, eller str för ett fel."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        assert kwargs.get("timeout"), "yt-dlp ska ha en timeout"
        answer = self.answers[cmd[-1]]
        if callable(
            answer
        ):  # något som händer medan yt-dlp läser, till exempel att Robin skriver in en siffra
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            return subprocess.CompletedProcess(cmd, 1, "", f"ERROR: {answer}")
        return subprocess.CompletedProcess(
            cmd, 0, "WARNING: något\n" + json.dumps(answer) + "\n", ""
        )


@pytest.fixture
def ytdlp(monkeypatch):
    fake = FakeYtDlp({})
    monkeypatch.setattr(visningar.subprocess, "run", fake)
    return fake


# ---------- TikTok ----------


def test_tiktok_views_and_likes_are_saved(settings, ytdlp):
    post_id = _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = {
        "view_count": 2500,
        "like_count": 30,
        "comment_count": 4,
        "repost_count": 2,
    }
    visningar.fetch(settings, now=NOW)
    post = _log(settings).get_post(post_id)
    assert (post["views"], post["likes"], post["comments"], post["shares"]) == (2500, 30, 4, 2)
    assert _log(settings).views_history(post_id)[-1][0] == 2500


def test_a_blocked_post_is_skipped_and_the_others_are_saved(settings, ytdlp):
    blocked = _post(settings, "tiktok", TT)
    ok = _post(settings, "tiktok", TT2)
    ytdlp.answers[TT] = "Your IP address is blocked from accessing this post"
    ytdlp.answers[TT2] = {"view_count": 900, "like_count": 9}
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(blocked)["views"] is None
    assert _log(settings).get_post(ok)["views"] == 900


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("yt-dlp", 60), OSError("nät")])
def test_timeout_or_network_error_is_skipped(settings, ytdlp, error):
    first = _post(settings, "tiktok", TT)
    second = _post(settings, "tiktok", TT2)
    ytdlp.answers[TT] = error
    ytdlp.answers[TT2] = {"view_count": 5}
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(first)["views"] is None
    assert _log(settings).get_post(second)["views"] == 5


def test_never_overwrite_with_none_or_a_lower_value(settings, ytdlp):
    post_id = _post(settings, "tiktok", TT)
    _log(settings).update_post(post_id, views=3000, likes=50, comments=7)
    ytdlp.answers[TT] = {"view_count": 2000, "like_count": None, "comment_count": 8}
    visningar.fetch(settings, now=NOW)
    post = _log(settings).get_post(post_id)
    assert (post["views"], post["likes"], post["comments"]) == (3000, 50, 8)


def test_an_equal_value_is_not_saved_again(settings, ytdlp):
    post_id = _post(settings, "tiktok", TT)
    _log(settings).update_post(post_id, views=3000)
    ytdlp.answers[TT] = {"view_count": 3000}
    visningar.fetch(settings, now=NOW)
    assert len(_log(settings).views_history(post_id)) == 1  # ingen ny rad utan ny information


def test_a_float_is_saved_as_an_int(settings, ytdlp):
    post_id = _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = {"view_count": 2500.0, "like_count": 30.7}
    visningar.fetch(settings, now=NOW)
    post = _log(settings).get_post(post_id)
    assert (post["views"], post["likes"]) == (2500, 30)
    assert isinstance(post["views"], int)


def test_a_value_typed_in_by_hand_during_the_fetch_is_kept(settings, ytdlp):
    post_id = _post(settings, "tiktok", TT)

    def robin_types_while_ytdlp_reads():
        _log(settings).update_post(post_id, views=5000)
        return {"view_count": 3000}

    ytdlp.answers[TT] = robin_types_while_ytdlp_reads
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(post_id)["views"] == 5000


def test_a_post_removed_during_the_fetch_does_not_stop_the_others(settings, ytdlp):
    removed = _post(settings, "tiktok", TT)
    ok = _post(settings, "tiktok", TT2)

    def robin_removes_the_post():
        _log(settings).delete_post(removed)
        return {"view_count": 100}

    ytdlp.answers[TT] = robin_removes_the_post
    ytdlp.answers[TT2] = {"view_count": 7}
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(ok)["views"] == 7


@pytest.mark.parametrize("url", ["-x", "--version", "http://www.tiktok.com/@robin/video/1"])
def test_a_url_that_is_not_https_never_reaches_ytdlp(settings, ytdlp, url):
    tiktok = _post(settings, "tiktok", url)
    _post(settings, "youtube_shorts", url)
    assert visningar.fetch(settings, now=NOW) == (0, 0)
    assert ytdlp.calls == []
    assert _log(settings).get_post(tiktok)["views"] is None


def test_ytdlp_gets_the_url_after_double_dash_and_no_playlist(settings, ytdlp):
    _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = {"view_count": 1}
    visningar.fetch(settings, now=NOW)
    cmd = ytdlp.calls[0]
    assert cmd[-2:] == ["--", TT]
    assert "--no-playlist" in cmd


def test_an_error_is_logged_on_one_line_without_traceback(settings, ytdlp, caplog):
    _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = "Your IP address is blocked"
    with caplog.at_level(logging.WARNING, logger="campaign.visningar"):
        visningar.fetch(settings, now=NOW)
    errors = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(errors) == 1
    assert errors[0].exc_info is None
    assert "\n" not in errors[0].getMessage()
    assert "blocked" in errors[0].getMessage()


def test_fetch_answers_tried_and_read(settings, ytdlp):
    _post(settings, "tiktok", TT)
    _post(settings, "tiktok", TT2)
    ytdlp.answers[TT] = "blocked"
    ytdlp.answers[TT2] = {"view_count": 5}
    assert visningar.fetch(settings, now=NOW) == (2, 1)


def test_broken_json_is_skipped(settings, monkeypatch):
    post_id = _post(settings, "tiktok", TT)
    monkeypatch.setattr(
        visningar.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "WARNING: x\nnot json\n", ""),
    )
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(post_id)["views"] is None


def test_old_posts_and_instagram_are_skipped(settings, ytdlp):
    old = _post(settings, "tiktok", TT, days_old=31)
    insta = _post(settings, "instagram_reels", "https://www.instagram.com/reel/x/")
    visningar.fetch(settings, now=NOW)
    assert ytdlp.calls == []
    assert _log(settings).get_post(old)["views"] is None
    assert _log(settings).get_post(insta)["views"] is None


# ---------- YouTube ----------

KEYS = ("cid_test.apps.googleusercontent.com", "GOCSPX-test_secret")


def _connect(settings, channel_id: str = "UC1") -> None:
    settings.youtube_client_id, settings.youtube_client_secret = KEYS
    youtube.YouTube(settings).save_account(
        {
            "access_token": "ya29.a",
            "refresh_token": "1//r",
            "channel_id": channel_id,
            "title": "Kanal",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }
    )


def _google(monkeypatch, answer) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return answer(request)

    monkeypatch.setattr(
        youtube, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(handle))
    )
    return requests


def test_youtube_views_are_read_with_the_api(settings, ytdlp, monkeypatch):
    _connect(settings)
    post_id = _post(settings, "youtube_shorts", YT, account="UC1")
    stats = {"viewCount": "4100", "likeCount": "120", "commentCount": "6"}
    requests = _google(
        monkeypatch, lambda r: httpx.Response(200, json={"items": [{"statistics": stats}]})
    )
    visningar.fetch(settings, now=NOW)
    post = _log(settings).get_post(post_id)
    assert (post["views"], post["likes"], post["comments"]) == (4100, 120, 6)
    assert requests[0].url.params["part"] == "statistics"
    assert requests[0].url.params["id"] == "abcDEF12345"
    assert ytdlp.calls == []


def test_youtube_without_a_channel_is_read_with_ytdlp(settings, ytdlp):
    post_id = _post(settings, "youtube_shorts", YT)
    ytdlp.answers[YT] = {"view_count": 777, "like_count": 11}
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(post_id)["views"] == 777


def test_youtube_api_error_falls_back_to_ytdlp(settings, ytdlp, monkeypatch):
    _connect(settings)
    post_id = _post(settings, "youtube_shorts", YT, account="UC1")
    _google(monkeypatch, lambda r: httpx.Response(500))
    ytdlp.answers[YT] = {"view_count": 50}
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(post_id)["views"] == 50


def test_any_youtube_api_error_falls_back_to_ytdlp(settings, ytdlp, monkeypatch):
    _connect(settings)
    post_id = _post(settings, "youtube_shorts", YT, account="UC1")

    def broken(self, video_id, channel_id):
        raise KeyError("items")

    monkeypatch.setattr(youtube.YouTube, "statistics", broken)
    ytdlp.answers[YT] = {"view_count": 60}
    visningar.fetch(settings, now=NOW)
    assert _log(settings).get_post(post_id)["views"] == 60


def test_youtube_statistics_reads_counts(settings, monkeypatch):
    _connect(settings)
    _google(
        monkeypatch,
        lambda r: httpx.Response(200, json={"items": [{"statistics": {"viewCount": "9"}}]}),
    )
    assert youtube.YouTube(settings).statistics("abc", "UC1") == {
        "views": 9,
        "likes": None,
        "comments": None,
    }


def test_youtube_statistics_for_a_removed_video_is_an_error(settings, monkeypatch):
    _connect(settings)
    _google(monkeypatch, lambda r: httpx.Response(200, json={"items": []}))
    with pytest.raises(youtube.YouTubeError):
        youtube.YouTube(settings).statistics("abc", None)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/shorts/abcDEF12345",
        "https://youtu.be/abcDEF12345",
        "https://www.youtube.com/watch?v=abcDEF12345&t=3",
    ],
)
def test_video_id_from_url(url):
    assert visningar.video_id(url) == "abcDEF12345"


# ---------- en gång per dygn ----------


def test_runs_once_per_day_also_after_a_restart(settings):
    morning = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    assert visningar.claim_today(settings, now=morning) is True
    visningar.fetch(settings, now=morning)  # klar: inga inlägg att läsa
    assert visningar.claim_today(settings, now=morning + timedelta(hours=3)) is False
    # en omstart läser samma fil
    assert visningar.claim_today(settings, now=morning + timedelta(hours=5)) is False
    assert visningar.claim_today(settings, now=morning + timedelta(days=1)) is True


def test_the_day_follows_stockholm_time(settings):
    assert visningar.claim_today(settings, now=datetime(2026, 12, 1, 22, 30, tzinfo=UTC)) is True
    # 23:30 UTC är 00:30 i Stockholm, ett nytt dygn
    assert visningar.claim_today(settings, now=datetime(2026, 12, 1, 23, 30, tzinfo=UTC)) is True


def test_a_failed_day_is_tried_again_at_most_three_times_ten_minutes_apart(settings, ytdlp):
    _post(settings, "tiktok", TT)
    _post(settings, "tiktok", TT2)
    ytdlp.answers[TT] = ytdlp.answers[TT2] = OSError("nätet är nere")
    start = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    assert visningar.claim_today(settings, now=start) is True
    assert (
        visningar.claim_today(settings, now=start + timedelta(minutes=1)) is False
    )  # hämtningen pågår
    visningar.fetch(settings, now=start)  # inget lyckas
    assert visningar.claim_today(settings, now=start + timedelta(minutes=5)) is False  # för tidigt
    assert visningar.claim_today(settings, now=start + timedelta(minutes=10)) is True  # försök 2
    visningar.fetch(settings, now=start + timedelta(minutes=10))
    assert visningar.claim_today(settings, now=start + timedelta(minutes=20)) is True  # försök 3
    visningar.fetch(settings, now=start + timedelta(minutes=20))
    assert (
        visningar.claim_today(settings, now=start + timedelta(hours=2)) is False
    )  # högst 3 per dygn
    assert visningar.claim_today(settings, now=start + timedelta(days=1)) is True


def test_a_day_where_something_was_read_is_not_tried_again(settings, ytdlp):
    _post(settings, "tiktok", TT)
    _post(settings, "tiktok", TT2)
    ytdlp.answers[TT] = "blocked"
    ytdlp.answers[TT2] = {"view_count": 5}
    start = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    assert visningar.claim_today(settings, now=start) is True
    visningar.fetch(settings, now=start)
    assert visningar.claim_today(settings, now=start + timedelta(hours=1)) is False


def test_a_retry_after_failure_succeeds_and_stops(settings, ytdlp):
    _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = OSError("nät")
    start = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    assert visningar.claim_today(settings, now=start) is True
    visningar.fetch(settings, now=start)
    assert visningar.claim_today(settings, now=start + timedelta(minutes=15)) is True
    ytdlp.answers[TT] = {"view_count": 9}
    visningar.fetch(settings, now=start + timedelta(minutes=15))
    assert visningar.claim_today(settings, now=start + timedelta(minutes=30)) is False


def test_a_fetch_stopped_by_a_restart_counts_as_failed_after_15_minutes(settings):
    start = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    assert (
        visningar.claim_today(settings, now=start) is True
    )  # appen startas om, fetch blir aldrig klar
    assert (
        visningar.claim_today(settings, now=start + timedelta(minutes=14)) is False
    )  # pågår kanske än
    assert visningar.claim_today(settings, now=start + timedelta(minutes=15)) is True  # försök 2
    assert visningar.claim_today(settings, now=start + timedelta(minutes=30)) is True  # försök 3
    assert (
        visningar.claim_today(settings, now=start + timedelta(hours=2)) is False
    )  # högst 3 per dygn


def test_a_long_fetch_keeps_its_pulse_and_is_not_counted_as_dead(settings, ytdlp, monkeypatch):
    start = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    clock = [start]
    monkeypatch.setattr(visningar, "_utcnow", lambda: clock[0], raising=False)
    _post(settings, "tiktok", TT)
    _post(settings, "tiktok", TT2)
    seen: list[bool] = []

    def answer():
        if not seen and clock[0] == start:  # första inlägget tar 16 minuter
            clock[0] = start + timedelta(minutes=16)
        else:  # mitt i hämtningen, 20 minuter efter start: den lever, ingen ny ska starta
            seen.append(visningar.claim_today(settings, now=start + timedelta(minutes=20)))
        return {"view_count": 5}

    ytdlp.answers[TT] = answer
    ytdlp.answers[TT2] = answer
    assert visningar.claim_today(settings, now=start) is True
    visningar.fetch(settings, now=start)
    assert seen == [False]


class _Stop(Exception):
    pass


def test_the_schedule_thread_starts_the_daily_fetch(settings, monkeypatch):
    started: list[object] = []
    monkeypatch.setattr(schedule.Schedule, "run_due", lambda self: None)
    monkeypatch.setattr(schedule.Instagram, "follow", lambda self: None)
    monkeypatch.setattr(schedule.visningar, "fetch", lambda s: started.append(s))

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
    assert started == [settings]  # två varv samma dygn: en hämtning


# ---------- etapp 3: Apify som reserv när TikTok blockerar ----------


@pytest.fixture
def by_apify(monkeypatch):
    from campaign import samling

    calls: list[str] = []
    answers: dict = {}

    def fake(settings, url, **kwargs):
        calls.append(url)
        answer = answers.get(url, 0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(samling, "apify_views", fake)
    return {"calls": calls, "answers": answers}


def test_a_blocked_tiktok_post_is_read_with_apify(settings, ytdlp, by_apify):
    post_id = _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = "[TikTok] 111: Your IP address is blocked from accessing this post"
    by_apify["answers"][TT] = 4321
    assert visningar.fetch(settings, now=NOW) == (1, 1)
    assert by_apify["calls"] == [TT]
    post = _log(settings).get_post(post_id)
    assert post["views"] == 4321 and post["likes"] is None


def test_other_tiktok_errors_and_blocked_youtube_do_not_use_apify(settings, ytdlp, by_apify):
    _post(settings, "tiktok", TT)
    _post(settings, "youtube_shorts", YT)
    ytdlp.answers[TT] = "Video unavailable"
    ytdlp.answers[YT] = "Your IP address is blocked"
    assert visningar.fetch(settings, now=NOW) == (2, 0)
    assert by_apify["calls"] == []


def test_when_apify_also_fails_the_post_is_skipped(settings, ytdlp, by_apify, caplog):
    from campaign import apify

    post_id = _post(settings, "tiktok", TT)
    ytdlp.answers[TT] = "Your IP address is blocked"
    by_apify["answers"][TT] = apify.Stopped("APIFY_TOKEN is not set.")
    caplog.set_level(logging.WARNING, logger="campaign.visningar")
    assert visningar.fetch(settings, now=NOW) == (1, 0)
    assert _log(settings).get_post(post_id)["views"] is None
    assert "APIFY_TOKEN" in caplog.text
