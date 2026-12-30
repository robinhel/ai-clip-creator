"""Kontokollen: läsa TikTok-konton med yt-dlp, spara dem och räkna ut vad som stack ut. Inga nätanrop."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, konton, konton_api, profiles_api, viral

NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)
NAME = "skiimasktimmy"
HIDDEN = (
    "WARNING: [tiktok:user] This user's account is either private or has embedding disabled\n"
    "ERROR: [tiktok:user] emiruhighlights: Unable to extract secondary user ID. If you are able to get ..."
)
BLOCKED = "ERROR: [TikTok] 77: Your IP address is blocked from accessing this post"


def entry(views: int | None, days: float, title: str = "A clip", seconds: int = 25) -> dict:
    """Ett inlägg som yt-dlp svarar med --flat-playlist -J."""
    return {
        "url": f"https://www.tiktok.com/@tjr.clips221/video/{int(days * 100)}",
        "title": title[:70],
        "description": title,
        "view_count": views,
        "duration": seconds,
        "timestamp": int((NOW - timedelta(days=days)).timestamp()),
    }


def post(views: int, days: float, title: str = "A clip", seconds: int = 25) -> dict:
    return konton._post(entry(views, days, title, seconds))


def account(posts: list[dict]) -> dict:
    at = NOW.isoformat()
    return {"handle": "a.b", "checked_at": at, "fetched_at": at, "error": None, "posts": posts}


@pytest.fixture
def ytdlp(monkeypatch) -> SimpleNamespace:
    """Låtsas-yt-dlp: svaret går att byta, och cmds visar vad som kördes."""
    state = SimpleNamespace(cmds=[], entries=[entry(100, 10)], error="", timeout=False)

    def run(cmd, **kwargs):
        state.cmds.append((cmd, kwargs))
        if state.timeout:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        out = "null\n" if state.error else json.dumps({"entries": state.entries})
        return SimpleNamespace(returncode=int(bool(state.error)), stdout=out, stderr=state.error)

    monkeypatch.setattr(konton.subprocess, "run", run)
    return state


# ---------- namnet (K10) ----------


@pytest.mark.parametrize(
    "text",
    [
        "tjr.clips221",
        " @tjr.clips221 ",
        "@TJR.clips221",
        "https://www.tiktok.com/@tjr.clips221",
        "https://www.tiktok.com/@tjr.clips221?lang=en",
        "tiktok.com/@tjr.clips221/",
        "https://m.tiktok.com/@tjr.clips221/video/7723309727786077471?x=1",
    ],
)
def test_handle_reads_names_and_links(text: str) -> None:
    assert konton.handle(text) == "tjr.clips221"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "a",
        "a" * 25,
        "--exec",
        "a b",
        "a;b",
        "../x",
        "name.",
        "åäö",
        "abc\n--exec",
        "https://evil.com/@tjr.clips221",
        "https://tiktok.com.evil.com/@tjr.clips221",
        "https://vm.tiktok.com/ZM123/",
        "https://www.tiktok.com/video/1",
        "https://www.youtube.com/@tjr",
    ],
)
def test_bad_names_never_reach_ytdlp(text: str, settings, ytdlp) -> None:
    with pytest.raises(ValueError):
        konton.check(settings.data_dir, NAME, text, NOW)
    assert ytdlp.cmds == []


def test_the_command_is_built_from_the_name(ytdlp) -> None:
    konton.fetch("tjr.clips221")
    cmd, kwargs = ytdlp.cmds[0]
    assert cmd[1:3] == ["-m", "yt_dlp"]
    assert cmd[-2:] == ["--", "https://www.tiktok.com/@tjr.clips221"]
    assert "--ignore-config" in cmd and "--flat-playlist" in cmd
    assert not any("cookies" in part for part in cmd)
    assert kwargs["timeout"] == 60


# ---------- hämta och spara (K9) ----------


def test_posts_are_saved_newest_first_and_without_missing_views(settings, ytdlp) -> None:
    ytdlp.entries = [entry(5, 30), entry(None, 20), entry(7, 10, "x " * 100 + "end?")]
    konton.check(settings.data_dir, NAME, "@tjr.clips221", NOW)
    [saved] = konton.load(settings.data_dir, NAME)
    assert [p["views"] for p in saved["posts"]] == [7, 5]
    assert saved["posts"][0]["title"].endswith("end?")  # hela texten, inte yt-dlp:s korta titel
    assert set(saved["posts"][0]) == {"url", "title", "views", "length_s", "posted_at"}
    assert (settings.data_dir / "konton" / f"{NAME}.json").is_file()


def test_the_same_account_is_fetched_once_an_hour(settings, ytdlp) -> None:
    for minutes, runs in ((0, 1), (59, 1), (61, 2)):
        konton.check(settings.data_dir, NAME, "tjr.clips221", NOW + timedelta(minutes=minutes))
        assert len(ytdlp.cmds) == runs
    assert len(konton.load(settings.data_dir, NAME)) == 1


@pytest.mark.parametrize(
    ("stderr", "words"), [(HIDDEN, "private"), (BLOCKED, "blocks"), ("ERROR: x", "could not")]
)
def test_a_failed_fetch_keeps_the_saved_posts(settings, ytdlp, stderr: str, words: str) -> None:
    ytdlp.entries = [entry(100 + i, 8 + i) for i in range(3)]
    konton.check(settings.data_dir, NAME, "tjr.clips221", NOW)
    ytdlp.error = stderr
    konton.check(settings.data_dir, NAME, "tjr.clips221", NOW + timedelta(days=30))
    [saved] = konton.load(settings.data_dir, NAME)
    result = konton.analyse(saved)
    assert words in result["error"].lower() and "ERROR" not in result["error"]
    assert result["posts"] == 3 and result["median"] == 101
    assert result["checked_at"] == (NOW + timedelta(days=30)).isoformat()


def test_a_failed_fetch_is_not_tried_again_within_an_hour(settings, ytdlp) -> None:
    ytdlp.error = BLOCKED
    for minutes, runs in ((0, 1), (59, 1), (61, 2)):
        konton.check(settings.data_dir, NAME, "tjr.clips221", NOW + timedelta(minutes=minutes))
        assert len(ytdlp.cmds) == runs


def test_a_failed_fetch_does_not_make_young_posts_mature(settings, ytdlp) -> None:
    ytdlp.entries = [entry(100, 1)]
    konton.check(settings.data_dir, NAME, "tjr.clips221", NOW)
    ytdlp.error = BLOCKED
    konton.check(settings.data_dir, NAME, "tjr.clips221", NOW + timedelta(days=30))
    assert konton.analyse(konton.load(settings.data_dir, NAME)[0])["mature"] == 0


def test_an_account_removed_during_the_fetch_stays_removed(settings, monkeypatch) -> None:
    monkeypatch.setattr(konton, "fetch", lambda name: [post(1, 10)])
    konton.check(settings.data_dir, NAME, "aaa", NOW)

    def fetch(name: str) -> list[dict]:
        konton.remove(settings.data_dir, NAME, name)
        return [post(2, 10)]

    monkeypatch.setattr(konton, "fetch", fetch)
    konton.check(settings.data_dir, NAME, "aaa", NOW + timedelta(days=1))
    assert konton.load(settings.data_dir, NAME) == []


def test_timeout_and_an_empty_list_give_an_error_text(settings, ytdlp) -> None:
    ytdlp.timeout = True
    konton.check(settings.data_dir, NAME, "aaa", NOW)
    ytdlp.timeout, ytdlp.entries = False, []
    konton.check(settings.data_dir, NAME, "bbb", NOW)
    slow, empty = konton.load(settings.data_dir, NAME)
    assert "did not answer" in slow["error"]
    assert "no posts" in empty["error"].lower()


# ---------- analysen (K8) ----------


def test_median_and_outliers_come_from_mature_posts() -> None:
    posts = [post(100, 8 + i) for i in range(10)] + [post(300, 30), post(299, 31), post(9000, 40)]
    result = konton.analyse(account([post(50000, 6.9), *posts]))
    assert (result["posts"], result["mature"], result["median"]) == (14, 13, 100)
    assert result["enough"] is True
    assert [(o["views"], o["times"]) for o in result["outliers"]] == [(9000, 90.0), (300, 3.0)]
    assert result["url"] == "https://www.tiktok.com/@a.b"


def test_at_most_five_outliers() -> None:
    posts = [post(100, 8 + i) for i in range(20)] + [post(1000 + i, 40 + i) for i in range(7)]
    assert [o["views"] for o in konton.analyse(account(posts))["outliers"]] == [
        1006, 1005, 1004, 1003, 1002,
    ]  # fmt: skip


def test_too_few_mature_posts_give_no_outliers() -> None:
    posts = [post(100, 8 + i) for i in range(8)] + [post(9000, 30)]
    result = konton.analyse(account(posts))
    assert result["enough"] is False
    assert (result["outliers"], result["formats"], result["trend"]) == ([], [], None)


def test_exactly_ten_mature_posts_are_enough() -> None:
    result = konton.analyse(account([post(100, 8 + i) for i in range(9)] + [post(9000, 30)]))
    assert (result["mature"], result["enough"]) == (10, True)
    assert [o["views"] for o in result["outliers"]] == [9000]


@pytest.mark.parametrize(
    ("newest", "state"), [(40, "tiring"), (100, "steady"), (900, "growing")]
)
def test_trend_compares_the_ten_newest(newest: int, state: str) -> None:
    posts = [post(newest, 8 + i) for i in range(10)] + [post(100, 30 + i) for i in range(15)]
    assert konton.analyse(account(posts))["trend"] == {"state": state, "ratio": newest / 100}


def test_trend_needs_twenty_mature_posts() -> None:
    posts = [post(100, 8 + i) for i in range(19)] + [post(1, 1)]
    assert konton.analyse(account(posts))["trend"] is None


def test_an_account_without_posts_or_views() -> None:
    assert konton.analyse(account([]))["median"] is None
    zero = konton.analyse(account([post(0, 8 + i) for i in range(25)]))
    assert (zero["median"], zero["outliers"], zero["trend"]) == (0, [], None)


def test_formats_show_only_what_beats_chance() -> None:
    questions = [post(5000 + i, 8 + i, "Is he ok? 😭 #tjr #gta6", 25) for i in range(10)]
    others = [post(100 + i, 30 + i, "He did it #ad", 25) for i in range(20)]
    [found] = konton.analyse(account(questions + others))["formats"]
    assert (found["feature"], found["value"], found["n"]) == ("title", "question", 10)
    assert found["times"] > 1 and found["p"] < 0.1


def test_the_same_account_is_not_counted_again_on_every_read(monkeypatch) -> None:
    saved = account([post(100 + i, 8 + i, "Is he ok?" if i % 2 else "He did it") for i in range(20)])
    first = konton.analyse(saved)
    monkeypatch.setattr(konton.statistik, "p_value", None)  # ett nytt slumptest skulle krascha
    assert konton.analyse(saved) == first


def test_formats_are_empty_for_a_flat_account() -> None:
    posts = [post(100 + i * 7 % 31, 8 + i, "Is he ok?" if i % 2 else "He did it", 15 + 10 * (i % 3))
             for i in range(40)]  # fmt: skip
    assert konton.analyse(account(posts))["formats"] == []


def test_formats_need_a_higher_rank_and_not_only_a_higher_median() -> None:
    """Frågorna har en median strax över kontots, men nästan alla andra inlägg över mitten går bättre."""
    views = [*range(1, 11), *range(1000, 1011)]
    others = [*range(100, 131), *range(5000, 5029)]
    posts = [post(v, 8 + i, "Is he ok?") for i, v in enumerate(views)]
    posts += [post(v, 40 + i, "He did it") for i, v in enumerate(others)]
    middle = konton.median(views + others)
    [question] = [f for f in konton._compared("title", [konton._title_type(p["title"]) for p in posts], posts, middle)
                  if f["value"] == "question"]  # fmt: skip
    assert question["times"] > 1 and question["p"] < 0.05  # provet når fram till regeln
    assert konton.analyse(account(posts))["formats"] == []


def test_titles_with_only_hashtags_do_not_count() -> None:
    assert konton._title_type("#ad #gta6 😭") is None
    assert konton._title_type("He is crying #2026") == "statement"
    assert konton._title_type("Top 5 moments") == "number"


# ---------- förslagen ----------


def test_suggestions_come_from_the_campaign_and_the_streamers_clips(settings, monkeypatch) -> None:
    def clip(name: str, title: str = "", views: int = 1) -> dict:
        return {"url": f"https://www.tiktok.com/@{name}/video/1", "title": title, "views": views}

    monkeypatch.setattr(viral, "load", lambda profile: [clip("own"), clip("Added"), {"url": None}])
    general = [clip("other", "Something else", 99), clip("timmyfan", "SkiiMask Timmy wins", 5),
               clip("skiimasktimmy_clips", "", 9)]  # fmt: skip
    monkeypatch.setattr(viral, "load_general", lambda data_dir: general)
    profile = SimpleNamespace(name=NAME, streamer="SkiiMaskTimmy")
    assert konton.suggestions(settings.data_dir, profile, {"added"}) == [
        "own", "skiimasktimmy_clips", "timmyfan",
    ]  # fmt: skip
    general.extend(clip(f"skiimasktimmy{i}") for i in range(9))
    assert len(konton.suggestions(settings.data_dir, profile, set())) == 6


def test_suggestions_match_the_streamer_as_a_whole_word_in_the_title(settings, monkeypatch) -> None:
    titles = {
        "a1": "best jr moment", "a2": "tjrs new car", "b1": "TJR loses it", "b2": "He is back #tjr",
        "tjr.clips221": "",
    }  # fmt: skip
    clips = [{"url": f"https://www.tiktok.com/@{n}/video/1", "title": t} for n, t in titles.items()]
    monkeypatch.setattr(viral, "load", lambda profile: [])
    monkeypatch.setattr(viral, "load_general", lambda data_dir: clips)
    profile = SimpleNamespace(name="tjr", streamer="TJR")
    assert konton.suggestions(settings.data_dir, profile, set()) == ["b1", "b2", "tjr.clips221"]


# ---------- API ----------


BASE = f"/campaign/profiles/{NAME}/accounts"


@pytest.fixture
def client(settings, ytdlp, monkeypatch) -> TestClient:
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    monkeypatch.setattr(konton_api, "suggestions", lambda *args: ["someone"])
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def test_add_read_and_remove_an_account(client, ytdlp) -> None:
    assert client.get(BASE).json() == {"accounts": [], "suggestions": ["someone"]}
    added = client.post(BASE, json={"account": "https://www.tiktok.com/@tjr.clips221/video/1"})
    assert added.status_code == 200
    assert set(added.json()["accounts"][0]) == {
        "handle", "url", "checked_at", "error", "posts", "mature", "median", "enough", "trend",
        "outliers", "formats",
    }  # fmt: skip
    assert client.get(BASE).json() == added.json()
    assert client.delete(f"{BASE}/tjr.clips221").json()["accounts"] == []


def test_a_bad_name_gives_400_and_a_hidden_account_200(client, ytdlp) -> None:
    assert client.post(BASE, json={"account": "no spaces"}).status_code == 400
    ytdlp.error = HIDDEN
    answer = client.post(BASE, json={"account": "emiruhighlights"})
    assert answer.status_code == 200 and answer.json()["accounts"][0]["error"]


def test_writing_needs_the_api_key(client, monkeypatch, ytdlp) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    assert client.post(BASE, json={"account": "abc"}).status_code in (401, 403)
    assert client.delete(f"{BASE}/abc").status_code in (401, 403)
    assert ytdlp.cmds == []


def test_learning_has_the_score_check(client) -> None:
    check = client.get(f"/campaign/profiles/{NAME}/learning").json()["score_check"]
    assert check["state"] == "too_few"
