"""Delen Kreatören i kampanjbetyget (campaign/creator.py): Claudes bedömning av en Twitch-kreatör.

Twitch, nedladdning, whisper och Claude är mockade. Inga riktiga anrop.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from campaign import content_views, creator
from campaign.ai_engine import CliFailed
from campaign.budget import BudgetExceeded

from .test_content_views import helix  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
REAL_TOP_CLIPS = content_views.twitch_top_clips  # innan chain byter ut den
KEYS = ["stories", "experiences", "emotions", "attention"]


def _clips(n: int = 6) -> list[dict]:
    return [
        {
            "id": f"Slug{i}",
            "url": f"https://clips.twitch.tv/Slug{i}",
            "title": f"Clip {i}",
            "view_count": 100 * i,
            "duration": 30.0,
        }
        for i in range(n)
    ]


def _tw(*logins: str) -> list[dict]:
    """Twitch-kandidater till assess_next."""
    return [{"key": login, "sources": [{"source": "twitch", "login": login}]} for login in logins]


def _answer(points: tuple[int, ...] = (4, 3, 5, 2)) -> dict:
    return {
        "questions": [{"key": k, "points": p, "why": f"Because {k}."} for k, p in zip(KEYS, points)]
    }


class FakeBrain:
    calls: list[dict] = []
    answer: dict | Exception = {}

    def __init__(self, settings, budget):
        pass

    def ask(self, **kwargs):
        FakeBrain.calls.append(kwargs)
        if isinstance(FakeBrain.answer, Exception):
            raise FakeBrain.answer
        return FakeBrain.answer


@pytest.fixture
def chain(monkeypatch, settings):
    """Mockar Twitch, nedladdning, whisper och Brain. Ger en dict där testet kan ändra svaren."""
    state: dict = {
        "clips": _clips(),
        "downloaded": [],
        "tmp_dirs": [],
        "models": 0,
        "broken": set(),
        "broken_moments": set(),
        "keys": True,  # Twitch-nycklarna finns
        "languages": [],
        "blank": set(),
    }
    FakeBrain.calls = []
    FakeBrain.answer = _answer()

    def top_clips(login, now):
        state["top_login"] = login
        return state["clips"]

    def download(url, out):
        assert (
            out.parent.parent == settings.data_dir
        )  # den tillfälliga mappen ligger under data_dir
        state["downloaded"].append(url)
        state["tmp_dirs"].append(out.parent)
        out.write_bytes(b"x")
        return out

    def moment(clip, out):
        assert out.parent.parent == settings.data_dir
        state["downloaded"].append(clip["url"])
        if (clip["url"], clip["start"]) in state["broken_moments"]:
            raise RuntimeError("twitch-dl failed")
        out.write_bytes(b"x")
        return out

    def whisper():
        state["models"] += 1
        return "model"

    def transcribe(model, path, deadline, language):
        assert model == "model"
        state["languages"].append(language)
        if path.name in state["broken"]:
            raise IndexError("list index out of range")  # som find_alignment i faster-whisper
        return "  " if path.name in state["blank"] else f"words from {path.name}"

    monkeypatch.setattr(content_views, "twitch_top_clips", top_clips)
    monkeypatch.setattr(creator, "_download_clip", download)
    monkeypatch.setattr(creator, "_download_cr", download, raising=False)
    monkeypatch.setattr(creator, "_download_vod", moment)
    monkeypatch.setattr(creator, "_download_youtube", moment)
    monkeypatch.setattr(creator, "_whisper", whisper)
    monkeypatch.setattr(creator, "_transcribe", transcribe)
    monkeypatch.setattr(creator, "_twitch_keys", lambda: state["keys"])
    monkeypatch.setattr(creator, "Brain", FakeBrain)
    return state


def _set(settings, login: str, **fields) -> None:
    """Skriv en rad direkt i tabellen, för att ställa upp ett läge."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(creator.TABLE)
        db.execute("INSERT OR IGNORE INTO scout_creators (login) VALUES (?)", (login,))
        for key, value in fields.items():
            db.execute(f"UPDATE scout_creators SET {key} = ? WHERE login = ?", (value, login))


def test_load_is_empty_without_assessments(settings) -> None:
    assert creator.load(settings) == {}


def test_assess_next_takes_the_first_without_an_assessment(settings, chain) -> None:
    _set(settings, "first", assessed_at=(NOW - timedelta(days=2)).isoformat(), points=10)
    assert creator.assess_next(settings, _tw("first", "second", "third"), NOW) == "second"
    assert chain["top_login"] == "second"
    assert len(FakeBrain.calls) == 1  # högst en per anrop
    assert set(creator.load(settings)) == {"first", "second"}


def test_a_fresh_assessment_and_a_recent_error_are_skipped(settings, chain) -> None:
    _set(settings, "fresh", assessed_at=(NOW - timedelta(days=29)).isoformat(), points=8)
    _set(settings, "failed", error_at=(NOW - timedelta(hours=23)).isoformat())
    assert creator.assess_next(settings, _tw("fresh", "failed"), NOW) is None
    assert FakeBrain.calls == []


def test_an_old_assessment_and_an_old_error_are_taken_again(settings, chain) -> None:
    _set(settings, "old", assessed_at=(NOW - timedelta(days=31)).isoformat(), points=8)
    assert creator.assess_next(settings, _tw("old"), NOW) == "old"
    _set(settings, "failed", error_at=(NOW - timedelta(hours=25)).isoformat())
    assert creator.assess_next(settings, _tw("failed"), NOW) == "failed"
    assert creator.load(settings)["failed"]["points"] == 14


def test_invalid_logins_are_skipped(settings, chain) -> None:
    assert creator.assess_next(settings, _tw("Not valid!", "ok_name"), NOW) == "ok_name"


def test_the_assessment_is_saved_with_the_sum_and_the_questions(settings, chain) -> None:
    creator.assess_next(settings, _tw("timmy"), NOW)
    saved = creator.load(settings)["timmy"]
    assert saved["points"] == 14.0
    assert saved["clips"] == 5
    assert saved["assessed_at"] == NOW.isoformat()
    assert saved["override"] is None
    assert saved["questions"][0] == {
        "key": "stories",
        "label": "Tells stories",
        "points": 4,
        "max": 5,
        "why": "Because stories.",
    }
    assert [q["label"] for q in saved["questions"]] == [
        "Tells stories",
        "Has experiences",
        "Creates emotions",
        "Holds attention",
    ]


def test_the_five_best_clips_are_downloaded_into_a_temporary_folder_that_is_removed(
    settings, chain
) -> None:
    creator.assess_next(settings, _tw("timmy"), NOW)
    assert chain["downloaded"] == [f"https://clips.twitch.tv/Slug{i}" for i in (5, 4, 3, 2, 1)]
    assert not chain["tmp_dirs"][0].exists()


def test_claude_gets_the_schema_title_views_and_transcript(settings, chain) -> None:
    creator.assess_next(settings, _tw("timmy"), NOW)
    (call,) = FakeBrain.calls
    assert call["purpose"] == "kreatoren"
    assert call["model"] == settings.review_model
    item = call["schema"]["properties"]["questions"]["items"]
    assert item["properties"]["key"]["enum"] == KEYS
    assert (item["properties"]["points"]["minimum"], item["properties"]["points"]["maximum"]) == (
        0,
        5,
    )
    assert item["properties"]["why"]["maxLength"] == 200
    assert (
        "Clip 5" in call["content"] and "500" in call["content"] and "words from" in call["content"]
    )
    assert all(
        word in call["system"].lower()
        for word in ("stories", "experiences", "emotions", "attention")
    )


def test_a_long_why_is_cut_to_200_characters(settings, chain) -> None:
    FakeBrain.answer = {"questions": [{"key": k, "points": 1, "why": "x" * 300} for k in KEYS]}
    creator.assess_next(settings, _tw("timmy"), NOW)
    assert all(len(q["why"]) == 200 for q in creator.load(settings)["timmy"]["questions"])


def test_too_few_clips_is_saved_as_an_error_without_claude(settings, chain) -> None:
    chain["clips"] = _clips(2)
    assert creator.assess_next(settings, _tw("timmy"), NOW) is None
    assert FakeBrain.calls == []
    assert chain["downloaded"] == []
    saved = creator.load(settings)["timmy"]
    assert saved["points"] is None
    assert (
        creator.assess_next(settings, _tw("timmy"), NOW + timedelta(hours=1)) is None
    )  # inget nytt försök i dag


@pytest.mark.parametrize(
    "error", [BudgetExceeded("over"), CliFailed("no cli"), RuntimeError("boom")]
)
def test_an_error_saves_error_at_and_is_not_raised(settings, chain, error) -> None:
    _set(settings, "timmy", assessed_at=(NOW - timedelta(days=40)).isoformat(), points=9)
    FakeBrain.answer = error
    assert creator.assess_next(settings, _tw("timmy"), NOW) is None
    saved = creator.load(settings)["timmy"]
    assert saved["points"] == 9  # den gamla bedömningen står kvar
    assert creator.assess_next(settings, _tw("timmy"), NOW + timedelta(hours=2)) is None
    assert len(FakeBrain.calls) == 1


def test_twitch_errors_and_a_wrong_answer_are_saved_as_errors(settings, chain) -> None:
    chain["clips"] = None
    assert creator.assess_next(settings, _tw("a_user"), NOW) is None
    chain["clips"] = _clips()
    FakeBrain.answer = {
        "questions": [{"key": "stories", "points": 3, "why": "x"}]
    }  # tre frågor saknas
    assert creator.assess_next(settings, _tw("b_user"), NOW) is None
    assert {login: row["points"] for login, row in creator.load(settings).items()} == {
        "a_user": None,
        "b_user": None,
    }


def test_a_new_assessment_clears_the_error(settings, chain) -> None:
    _set(settings, "timmy", error_at=(NOW - timedelta(days=2)).isoformat())
    creator.assess_next(settings, _tw("timmy"), NOW)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        assert db.execute("SELECT error_at FROM scout_creators").fetchone() == (None,)


@pytest.mark.parametrize("points", [0, 20, None])
def test_set_override(settings, points) -> None:
    creator.set_override(settings, "timmy", points)
    assert creator.load(settings)["timmy"]["override"] == points
    assert creator.load(settings)["timmy"]["points"] is None


@pytest.mark.parametrize(
    ("login", "points"),
    [
        ("Timmy", 5),
        ("bad login", 5),
        ("", 5),
        ("a" * 26, 5),
        ("timmy", 21),
        ("timmy", -1),
        ("timmy", True),
        ("timmy", 2.5),
    ],
)
def test_set_override_rejects_a_wrong_login_or_points(settings, login, points) -> None:
    with pytest.raises(ValueError):
        creator.set_override(settings, login, points)


def test_the_override_keeps_the_old_assessment(settings, chain) -> None:
    creator.assess_next(settings, _tw("timmy"), NOW)
    creator.set_override(settings, "timmy", 17)
    saved = creator.load(settings)["timmy"]
    assert (saved["override"], saved["points"]) == (17, 14.0)
    creator.set_override(settings, "timmy", None)
    assert creator.load(settings)["timmy"]["override"] is None
    assert creator.load(settings)["timmy"]["points"] == 14.0


def test_download_falls_back_to_the_next_quality(monkeypatch, tmp_path) -> None:
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        assert (kwargs["stdin"], kwargs["timeout"]) == (
            subprocess.DEVNULL,
            creator.DOWNLOAD_TIMEOUT_S,
        )
        calls.append(cmd)
        quality = cmd[cmd.index("--quality") + 1]
        if quality == "360":
            return subprocess.CompletedProcess(cmd, 1, stdout="Quality '360' not found", stderr="")
        Path(cmd[cmd.index("--output") + 1]).write_bytes(b"x")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(creator.subprocess, "run", run)
    out = creator._download_clip("https://clips.twitch.tv/Slug", tmp_path / "0.mp4")
    assert out.exists()
    assert [cmd[cmd.index("--quality") + 1] for cmd in calls] == ["360", "480"]
    assert all("twitchdl" in cmd and "https://clips.twitch.tv/Slug" in cmd for cmd in calls)


def test_a_broken_clip_is_skipped_and_the_model_is_loaded_once(settings, chain) -> None:
    chain["broken"] = {"1.mp4"}  # det näst bästa klippet, Slug4
    assert creator.assess_next(settings, _tw("timmy"), NOW) == "timmy"
    assert chain["models"] == 1
    (call,) = FakeBrain.calls
    assert "words from 1.mp4" not in call["content"] and "words from 0.mp4" in call["content"]
    assert creator.load(settings)["timmy"]["clips"] == 4


def test_too_few_clips_with_text_is_an_error(settings, chain) -> None:
    chain["broken"] = {"0.mp4", "1.mp4", "2.mp4"}
    assert creator.assess_next(settings, _tw("timmy"), NOW) is None
    assert FakeBrain.calls == []
    assert creator.load(settings)["timmy"]["points"] is None
    assert (
        creator.assess_next(settings, _tw("timmy"), NOW + timedelta(hours=1)) is None
    )  # felet sparades


def test_a_link_that_is_not_twitch_is_not_downloaded(settings, monkeypatch) -> None:
    called: list = []
    monkeypatch.setattr(creator.subprocess, "run", lambda *a, **k: called.append(a))
    for url in (
        "https://evil.example/x",
        "http://clips.twitch.tv/Slug",
        "file:///etc/passwd",
        None,
    ):
        with pytest.raises(ValueError):
            creator._download_clip(url, settings.data_dir / "0.mp4")
    assert called == []


def test_the_time_limit_stops_the_assessment(settings, chain, monkeypatch) -> None:
    clock = iter([0, 10, creator.ASSESS_LIMIT_S + 1])
    monkeypatch.setattr(creator, "monotonic", lambda: next(clock))
    assert creator.assess_next(settings, _tw("timmy"), NOW) is None
    assert len(chain["downloaded"]) == 1
    assert FakeBrain.calls == []
    assert (
        creator.assess_next(settings, _tw("timmy"), NOW + timedelta(hours=1)) is None
    )  # felet sparades


def test_a_naive_time_counts_as_utc_and_a_broken_row_does_not_stop_the_others(
    settings, chain
) -> None:
    _set(
        settings,
        "naive",
        assessed_at=(NOW - timedelta(days=2)).replace(tzinfo=None).isoformat(),
        points=8,
    )
    _set(settings, "broken", error_at="not a time")
    assert creator.assess_next(settings, _tw("naive", "broken", "next_one"), NOW) == "next_one"


def test_a_creator_that_robin_has_set_is_not_assessed(settings, chain) -> None:
    creator.set_override(settings, "timmy", 12)
    assert creator.assess_next(settings, _tw("timmy", "other"), NOW) == "other"
    assert chain["top_login"] == "other"


def test_a_locked_database_when_saving_the_error_is_not_raised(
    settings, chain, monkeypatch
) -> None:
    chain["clips"] = None  # Twitch svarar inte: felet ska sparas
    real = creator._db
    calls = {"n": 0}

    def db(settings):
        calls["n"] += 1
        if calls["n"] > 1:  # den första läser raderna, nästa sparar felet
            raise sqlite3.OperationalError("database is locked")
        return real(settings)

    monkeypatch.setattr(creator, "_db", db)
    assert creator.assess_next(settings, _tw("timmy"), NOW) is None
    assert calls["n"] == 2


def test_twitch_top_clips_gives_the_fields(helix) -> None:  # noqa: F811
    helix.clips = [
        {
            "id": "Slug",
            "url": "https://clips.twitch.tv/Slug",
            "title": "Wow",
            "view_count": 900,
            "duration": 28.5,
            "creator_name": "x",
        }
    ]
    assert content_views.twitch_top_clips("irubyana", NOW) == [
        {
            "id": "Slug",
            "url": "https://clips.twitch.tv/Slug",
            "title": "Wow",
            "view_count": 900,
            "duration": 28.5,
        }
    ]
    (clips,) = helix.paths("/helix/clips")
    assert clips.url.params["first"] == "10"


def test_twitch_top_clips_gives_none_for_a_wrong_answer(helix) -> None:  # noqa: F811
    helix.clips = [{"id": "Slug"}]
    assert content_views.twitch_top_clips("irubyana", NOW) is None


# ---------- Content Rewards: kreatören ur kampanjens toppklipp (B19-B23) ----------

CDN = "https://cdn.contentrewards.com/"


def _top(views: list) -> list[dict]:
    """Kampanjens data["top_clips"], som content_views.campaign_page sparar dem."""
    return [
        {
            "post_url": f"https://www.tiktok.com/@x/video/{i}",
            "title": f"Clipper title {i}",
            "platform": "tiktok",
            "views": view,
            "video_url": f"{CDN}clips/{i}.mp4",
            "name": "x",
        }
        for i, view in enumerate(views)
    ]


def _cr(key: str = "cr-timmy-brand", clips: list[dict] | None = None) -> list[dict]:
    return [
        {
            "key": key,
            "sources": [
                {
                    "source": "content_rewards",
                    "clips": _top([10, 20, 30]) if clips is None else clips,
                }
            ],
        }
    ]


@pytest.mark.parametrize("key", ["timmy", "cr-timmy", "cr-timmy-brand", "cr-9", "cr-" + "a" * 100])
def test_set_override_takes_a_login_or_a_content_rewards_key(settings, key) -> None:
    creator.set_override(settings, key, 7)
    assert creator.load(settings)[key]["override"] == 7


@pytest.mark.parametrize(
    "key", ["cr-", "cr--x", "cr-Timmy", "cr-a_b", "timmy-brand", "cr-" + "a" * 101, "CR-x"]
)
def test_set_override_rejects_other_keys(settings, key) -> None:
    with pytest.raises(ValueError):
        creator.set_override(settings, key, 7)


def test_the_source_is_saved_with_the_assessment(settings, chain) -> None:
    creator.assess_next(settings, _tw("timmy"), NOW)
    assert creator.load(settings)["timmy"]["source"] == "twitch"
    creator.set_override(settings, "other", 3)
    assert creator.load(settings)["other"]["source"] is None


def test_an_old_table_without_source_gets_the_column(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(
            "CREATE TABLE scout_creators (login TEXT PRIMARY KEY, points REAL, questions TEXT, "
            "clips INTEGER, assessed_at TEXT, error_at TEXT, override INTEGER)"
        )
        db.execute("INSERT INTO scout_creators (login, override) VALUES ('timmy', 9)")
    assert creator.load(settings)["timmy"] == {
        "points": None,
        "questions": [],
        "clips": 0,
        "assessed_at": None,
        "override": 9,
        "source": None,
    }
    creator.set_override(settings, "cr-brand", 4)  # skriver också utan fel
    assert creator.load(settings)["cr-brand"]["override"] == 4


def test_a_content_rewards_creator_is_assessed_from_the_top_clips(
    settings, chain, monkeypatch
) -> None:
    monkeypatch.setattr(content_views, "twitch_top_clips", lambda *a: pytest.fail("Twitch asked"))
    clips = _top(["1,200", 50, "900", 7_000, None, "abc", 3_000])
    clips.append({**clips[0], "video_url": "https://evil.example/x.mp4", "views": 99_999})
    clips.append({**clips[0], "video_url": None, "views": 99_999})
    assert creator.assess_next(settings, _cr(clips=clips), NOW) == "cr-timmy-brand"
    assert chain["downloaded"] == [f"{CDN}clips/{i}.mp4" for i in (3, 6, 0, 2, 1)]
    (call,) = FakeBrain.calls
    assert call["system"] == creator.SYSTEM_CR
    assert "other clippers" in call["system"].lower() and "clipper's" in call["system"]
    assert "Clipper title 3" in call["content"] and "Views: 7000" in call["content"]
    saved = creator.load(settings)["cr-timmy-brand"]
    assert (saved["points"], saved["clips"], saved["source"]) == (14.0, 5, "content_rewards")


def test_a_twitch_channel_that_does_not_exist_goes_on_to_content_rewards(
    settings,
    chain,
    helix,  # noqa: F811
    monkeypatch,
) -> None:
    monkeypatch.setattr(content_views, "twitch_top_clips", REAL_TOP_CLIPS)  # Helix svarar via helix
    sources = [{"source": "twitch", "login": "nobody_here"}, *_cr()[0]["sources"]]
    candidate = {"key": "cr-timmy-brand", "sources": sources}
    assert creator.assess_next(settings, [candidate], NOW) == "cr-timmy-brand"
    saved = creator.load(settings)["cr-timmy-brand"]
    assert (saved["source"], saved["clips"]) == ("content_rewards", 3)


def test_a_twitch_assessment_keeps_the_twitch_prompt(settings, chain) -> None:
    creator.assess_next(settings, _tw("timmy"), NOW)
    assert FakeBrain.calls[0]["system"] == creator.SYSTEM
    assert "Twitch clips" in creator.SYSTEM and "other clippers" not in creator.SYSTEM.lower()


def test_too_few_content_rewards_clips_is_no_assessment(settings, chain) -> None:
    clips = _top([10, 20]) + [{**_top([30])[0], "video_url": "https://evil.example/x.mp4"}]
    assert creator.assess_next(settings, _cr(clips=clips), NOW) is None
    assert (FakeBrain.calls, chain["downloaded"]) == ([], [])
    assert creator.load(settings)["cr-timmy-brand"]["points"] is None


def test_a_broken_content_rewards_clip_is_skipped(settings, chain) -> None:
    chain["broken"] = {"0.mp4"}
    assert creator.assess_next(settings, _cr(clips=_top([10, 20, 30, 40])), NOW) == "cr-timmy-brand"
    assert creator.load(settings)["cr-timmy-brand"]["clips"] == 3


def test_wrong_candidates_are_skipped(settings, chain) -> None:
    wrong = [
        {"key": "Not valid!", "sources": [{"source": "twitch", "login": "ok"}]},
        {"key": "timmy", "sources": []},
        {"key": "timmy", "source": "twitch", "clips": []},  # den gamla formen
        "timmy",
        None,
    ]
    assert creator.assess_next(settings, wrong + _tw("ok_name"), NOW) == "ok_name"


def test_cr_clips_counts_views_given_as_text() -> None:
    clips = creator.cr_clips(_top(["12,345", "abc", 7, None, " 800 "]))
    assert [clip["view_count"] for clip in clips] == [12_345, 800, 7, 0, 0]
    assert clips[0] == {
        "url": f"{CDN}clips/0.mp4",
        "title": "Clipper title 0",
        "view_count": 12_345,
    }
    assert creator.cr_clips(None) == [] and creator.cr_clips("x") == []
    clips = creator.cr_clips(_top(["1200.0", "1,200.5", "nan", "inf"]))
    assert [clip["view_count"] for clip in clips] == [1_200, 1_200, 0, 0]


class FakeStream:
    def __init__(self, calls, url, kwargs):
        calls.append((url, kwargs))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_bytes(self):
        yield b"mp4"


def test_download_cr_fetches_only_from_the_content_rewards_cdn(monkeypatch, tmp_path) -> None:
    calls: list = []
    monkeypatch.setattr(
        creator.httpx,
        "stream",
        lambda method, url, **kw: FakeStream(calls, url, {"method": method, **kw}),
    )
    out = creator._download_cr(f"{CDN}clips/1.mp4", tmp_path / "0.mp4")
    assert out.read_bytes() == b"mp4"
    ((url, kwargs),) = calls
    assert url == f"{CDN}clips/1.mp4"
    assert kwargs == {
        "method": "GET",
        "timeout": creator.DOWNLOAD_TIMEOUT_S,
        "follow_redirects": False,
    }
    for bad in (
        "https://evil.example/x.mp4",
        "http://cdn.contentrewards.com/x.mp4",
        "https://cdn.contentrewards.com.evil.example/x.mp4",
        "file:///etc/passwd",
        None,
    ):
        with pytest.raises(ValueError):
            creator._download_cr(bad, tmp_path / "1.mp4")
    assert len(calls) == 1


def test_download_cr_stops_a_too_big_file_and_removes_it(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(creator.httpx, "stream", lambda method, url, **kw: FakeStream([], url, kw))
    monkeypatch.setattr(creator, "MAX_CR_BYTES", 2)
    out = tmp_path / "0.mp4"
    with pytest.raises(RuntimeError, match="too big"):
        creator._download_cr(f"{CDN}clips/1.mp4", out)
    assert not out.exists()


def test_download_cr_stops_after_the_time_limit_and_removes_the_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(creator.httpx, "stream", lambda method, url, **kw: FakeStream([], url, kw))
    monkeypatch.setattr(creator, "DOWNLOAD_TIMEOUT_S", -1)  # tiden är redan slut vid första biten
    out = tmp_path / "0.mp4"
    with pytest.raises(TimeoutError):
        creator._download_cr(f"{CDN}clips/1.mp4", out)
    assert not out.exists()


def test_download_cr_does_not_follow_a_redirect(monkeypatch, tmp_path) -> None:
    import httpx

    transport = httpx.MockTransport(
        lambda request: httpx.Response(302, headers={"location": "https://evil.example/x.mp4"})
    )
    monkeypatch.setattr(
        creator.httpx,
        "stream",
        lambda method, url, **kw: httpx.Client(transport=transport).stream(method, url, **kw),
    )
    out = tmp_path / "0.mp4"
    with pytest.raises(httpx.HTTPStatusError):
        creator._download_cr(f"{CDN}clips/1.mp4", out)
    assert not out.exists()


def test_put_override_for_a_content_rewards_creator(settings, monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from campaign import api, scout, scout_api

    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    monkeypatch.setattr(scout.Scout, "rescore", lambda self: None)
    app = FastAPI()
    app.include_router(scout_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    client = TestClient(app)
    headers = {"X-Api-Key": "nyckel"}
    answer = client.put(
        "/campaign/scout/creator/cr-timmy-brand", json={"points": 11}, headers=headers
    )
    assert (answer.status_code, answer.json()) == (200, {"login": "cr-timmy-brand", "points": 11})
    assert creator.load(settings)["cr-timmy-brand"]["override"] == 11
    answer = client.put("/campaign/scout/creator/cr-", json={"points": 11}, headers=headers)
    assert answer.status_code == 422


# ---------- Källorna i ordning: Twitch, Twitch-VOD, YouTube, Content Rewards (B24-B28) ----------

VOD = "https://www.twitch.tv/videos/2345678901"


def _moments(url: str, n: int = 3, views: int | None = None) -> list[dict]:
    """Moment ur content_views.creator_moments, som get_assets ger dem (kortade)."""
    return [
        {
            "url": f"{url}{i}" if "youtube" in url else url,
            "start": 100.0 * i + 12.5,
            "end": 100.0 * i + 80.0,
            "title": f"Moment {i}",
            "video_title": "Big video",
            "views": views,
            "score": 90 - i,
        }
        for i in range(n)
    ]


YT = "https://www.youtube.com/watch?v=abc"


def _all(clips: int = 2) -> list[dict]:
    """En kandidat med alla fyra källorna i Robins ordning."""
    return [
        {
            "key": "timmy",
            "sources": [
                {"source": "twitch", "login": "timmy"},
                {"source": "twitch_vod", "clips": _moments(VOD)},
                {"source": "youtube", "clips": _moments(YT, views=5000)},
                {"source": "content_rewards", "clips": _top([10, 20, 30])},
            ],
        }
    ]


def test_twitch_with_too_few_clips_goes_on_to_the_vod_moments(settings, chain) -> None:
    chain["clips"] = _clips(2)
    assert creator.assess_next(settings, _all(), NOW) == "timmy"
    assert chain["downloaded"] == [VOD] * 3
    saved = creator.load(settings)["timmy"]
    assert (saved["source"], saved["clips"], saved["points"]) == ("twitch_vod", 3, 14.0)
    (call,) = FakeBrain.calls
    assert call["system"] == creator.SYSTEM_MOMENTS
    assert "Moment 0" in call["content"] and "Views" not in call["content"]


def test_enough_twitch_clips_uses_twitch_only(settings, chain) -> None:
    assert creator.assess_next(settings, _all(), NOW) == "timmy"
    assert all(url.startswith("https://clips.twitch.tv/") for url in chain["downloaded"])
    assert creator.load(settings)["timmy"]["source"] == "twitch"


def test_vod_moments_without_text_go_on_to_youtube(settings, chain) -> None:
    chain["clips"], chain["keys"] = None, False  # inga Twitch-nycklar
    chain["broken_moments"] = {
        (VOD, 112.5),
        (VOD, 212.5),
    }  # två av tre VOD-moment går inte att hämta
    assert creator.assess_next(settings, _all(), NOW) == "timmy"
    assert chain["downloaded"] == [VOD] * 3 + [f"{YT}{i}" for i in range(3)]
    saved = creator.load(settings)["timmy"]
    assert (saved["source"], saved["clips"]) == ("youtube", 3)
    assert chain["models"] == 1  # modellen laddas en gång för alla källor
    (call,) = FakeBrain.calls
    assert call["system"] == creator.SYSTEM_MOMENTS and "Views: 5000" in call["content"]


def test_only_content_rewards_is_left(settings, chain) -> None:
    chain["clips"] = []
    candidate = _all()
    candidate[0]["sources"][1]["clips"] = _moments(VOD, 2)
    candidate[0]["sources"][2]["clips"] = []
    assert creator.assess_next(settings, candidate, NOW) == "timmy"
    assert creator.load(settings)["timmy"]["source"] == "content_rewards"
    assert FakeBrain.calls[0]["system"] == creator.SYSTEM_CR


def test_no_source_with_three_clips_saves_an_error(settings, chain) -> None:
    chain["clips"] = _clips(2)
    candidate = [
        {
            "key": "timmy",
            "sources": [
                {"source": "twitch", "login": "timmy"},
                {"source": "youtube", "clips": _moments(YT, 2)},
                {"source": "content_rewards", "clips": _top([1, 2])},
                {"source": "unknown", "clips": _top([1, 2, 3])},
            ],
        }
    ]
    assert creator.assess_next(settings, candidate, NOW) is None
    assert (FakeBrain.calls, chain["downloaded"]) == ([], [])
    saved = creator.load(settings)["timmy"]
    assert (saved["points"], saved["source"]) == (None, None)
    assert creator.assess_next(settings, candidate, NOW + timedelta(hours=1)) is None


def test_a_creator_that_robin_has_set_is_skipped_with_sources(settings, chain) -> None:
    creator.set_override(settings, "timmy", 12)
    assert creator.assess_next(settings, _all(), NOW) is None
    assert chain["downloaded"] == []


def test_the_moments_prompt_says_they_are_the_creators_own_videos() -> None:
    text = creator.SYSTEM_MOMENTS.lower()
    assert "own videos" in text and "other clippers" not in text


@pytest.mark.parametrize(
    "url",
    [
        "https://www.twitch.tv/videos/12x",
        "https://www.twitch.tv/videos/",
        "http://www.twitch.tv/videos/123",
        "https://www.twitch.tv/videos/123?t=1",
        "https://clips.twitch.tv/Slug",
        "https://www.twitch.tv/timmy",
        "https://evil.example/videos/123",
        None,
    ],
)
def test_download_vod_takes_only_a_twitch_video_link(monkeypatch, tmp_path, url) -> None:
    monkeypatch.setattr(creator.subprocess, "run", lambda *a, **k: pytest.fail("ran twitch-dl"))
    with pytest.raises(ValueError):
        creator._download_vod({"url": url, "start": 10, "end": 70}, tmp_path / "0.mp4")


@pytest.mark.parametrize(
    "span", [(None, 70), (10, None), (70, 10), (10, 10), (-5, 30), (True, 70), ("10", 70)]
)
def test_download_vod_needs_a_start_before_the_end(monkeypatch, tmp_path, span) -> None:
    monkeypatch.setattr(creator.subprocess, "run", lambda *a, **k: pytest.fail("ran twitch-dl"))
    with pytest.raises(ValueError):
        creator._download_vod({"url": VOD, "start": span[0], "end": span[1]}, tmp_path / "0.mp4")


def test_download_vod_gives_start_end_and_the_smallest_quality(monkeypatch, tmp_path) -> None:
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        assert (kwargs["stdin"], kwargs["timeout"]) == (
            subprocess.DEVNULL,
            creator.DOWNLOAD_TIMEOUT_S,
        )
        calls.append(cmd)
        if cmd[cmd.index("--quality") + 1] == "audio_only":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not found")
        Path(cmd[cmd.index("--output") + 1]).write_bytes(b"x")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(creator.subprocess, "run", run)
    out = tmp_path / "0.mp4"
    # 3725.4 s är 1:02:05; slutet kapas till start + 90 och avrundas uppåt
    assert creator._download_vod({"url": VOD, "start": 3725.4, "end": 4000}, out) == out
    assert [cmd[cmd.index("--quality") + 1] for cmd in calls] == ["audio_only", "160p30"]
    cmd = calls[-1]
    assert cmd[1:4] == ["-m", "twitchdl", "download"] and VOD in cmd
    assert (cmd[cmd.index("--start") + 1], cmd[cmd.index("--end") + 1]) == ("1:02:05", "1:03:36")
    # en cache-mapp per kvalitet i den tillfälliga mappen
    caches = [cmd[cmd.index("--cache-dir") + 1] for cmd in calls]
    assert all(str(tmp_path) in cache for cache in caches) and len(set(caches)) == 2


def _ytdlp(monkeypatch, fail: str = "", printed: bool = True) -> list[list[str]]:
    """Mockar subprocess.run för yt-dlp. Ger listan med kommandona."""
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        assert (kwargs["stdin"], kwargs["timeout"]) == (
            subprocess.DEVNULL,
            creator.DOWNLOAD_TIMEOUT_S,
        )
        calls.append(cmd)
        url = cmd[-1]
        if fail and url.endswith(fail):
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ERROR: unable")
        path = Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "m4a"))
        path.write_bytes(b"x")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{path}\n" if printed else "", stderr="")

    monkeypatch.setattr(creator.subprocess, "run", run)
    return calls


def test_download_youtube_takes_one_part_in_low_quality(monkeypatch, tmp_path) -> None:
    calls = _ytdlp(monkeypatch)
    out = creator._download_youtube({"url": YT, "start": 30.5, "end": 200}, tmp_path / "0.mp4")
    assert out == tmp_path / "0.m4a" and out.exists()
    (cmd,) = calls
    assert cmd[:3] == [sys.executable, "-m", "yt_dlp"]
    assert cmd[-2:] == ["--", YT]
    for flag in ("--ignore-config", "--no-playlist"):
        assert flag in cmd
    assert cmd[cmd.index("--use-extractors") + 1] == "youtube"
    assert cmd[cmd.index("--socket-timeout") + 1] == "30"
    assert cmd[cmd.index("--download-sections") + 1] == "*30-121"
    assert cmd[cmd.index("-f") + 1] == "bestaudio[abr<=130]/worstaudio/worst"
    assert cmd[cmd.index("--print") + 1] == "after_move:filepath"
    assert not any("cookie" in part for part in cmd)


def test_download_youtube_raises_on_an_error(monkeypatch, tmp_path) -> None:
    _ytdlp(monkeypatch, fail="abc")
    with pytest.raises(RuntimeError):
        creator._download_youtube({"url": YT, "start": 1, "end": 60}, tmp_path / "0.mp4")


@pytest.mark.parametrize(
    "url",
    [
        "http://www.youtube.com/watch?v=abc",
        "https://youtube.com.evil.example/watch?v=abc",
        "https://evil.example/https://www.youtube.com/",
        "https://m.youtube.com/watch?v=abc",
        "https://www.twitch.tv/videos/123",
        None,
    ],
)
def test_download_youtube_takes_only_youtube_links(monkeypatch, tmp_path, url) -> None:
    calls = _ytdlp(monkeypatch)
    with pytest.raises(ValueError):
        creator._download_youtube({"url": url, "start": 1, "end": 60}, tmp_path / "0.mp4")
    assert calls == []


def test_download_youtube_takes_a_short_link(monkeypatch, tmp_path) -> None:
    calls = _ytdlp(monkeypatch)
    creator._download_youtube(
        {"url": "https://youtu.be/abc", "start": 0, "end": 60}, tmp_path / "0.mp4"
    )
    assert calls[0][-1] == "https://youtu.be/abc"


def test_a_youtube_error_skips_only_that_moment(settings, monkeypatch) -> None:
    calls = _ytdlp(monkeypatch, fail="1")
    monkeypatch.setattr(creator, "_whisper", lambda: "model")
    monkeypatch.setattr(
        creator, "_transcribe", lambda model, path, deadline, language: f"words from {path.name}"
    )
    monkeypatch.setattr(creator, "Brain", FakeBrain)
    FakeBrain.calls, FakeBrain.answer = [], _answer()
    candidate = [{"key": "cr-brand", "sources": [{"source": "youtube", "clips": _moments(YT, 4)}]}]
    assert creator.assess_next(settings, candidate, NOW) == "cr-brand"
    assert [cmd[-1] for cmd in calls] == [f"{YT}{i}" for i in range(4)]
    saved = creator.load(settings)["cr-brand"]
    assert (saved["source"], saved["clips"]) == ("youtube", 3)


def test_a_helix_error_with_keys_is_an_error_and_twitch_is_tried_again_tomorrow(
    settings, chain
) -> None:
    chain["clips"] = None  # nycklarna finns men Helix svarar inte
    assert creator.assess_next(settings, _all(), NOW) is None
    assert (FakeBrain.calls, chain["downloaded"]) == ([], [])
    assert creator.load(settings)["timmy"]["points"] is None
    assert creator.assess_next(settings, _all(), NOW + timedelta(hours=1)) is None
    chain["clips"] = _clips()
    assert creator.assess_next(settings, _all(), NOW + timedelta(days=1)) == "timmy"


def test_the_time_limit_is_per_source(settings, chain, monkeypatch) -> None:
    clock = {"t": 0.0}
    monkeypatch.setattr(creator, "monotonic", lambda: clock["t"])
    real = creator._download_clip

    def slow(url, out):  # varje Twitch-klipp tar längre tid än gränsen
        clock["t"] += creator.ASSESS_LIMIT_S + 1
        return real(url, out)

    monkeypatch.setattr(creator, "_download_clip", slow)
    assert creator.assess_next(settings, _all(), NOW) == "timmy"
    assert chain["downloaded"] == ["https://clips.twitch.tv/Slug5"] + [VOD] * 3
    assert creator.load(settings)["timmy"]["source"] == "twitch_vod"


def test_a_transcription_past_the_time_limit_stops_the_source(settings, chain, monkeypatch) -> None:
    clock = {"t": 0.0}
    monkeypatch.setattr(creator, "monotonic", lambda: clock["t"])
    real, calls = creator._transcribe, []

    def slow(model, path, deadline, language):  # det sista Twitch-klippet går över tiden mitt i
        calls.append(path)
        if len(calls) == creator.CLIPS:
            clock["t"] = deadline + 1
            raise TimeoutError("the transcription passed the time limit")
        return real(model, path, deadline, language)

    monkeypatch.setattr(creator, "_transcribe", slow)
    assert creator.assess_next(settings, _all(), NOW) == "timmy"
    assert creator.load(settings)["timmy"]["source"] == "twitch_vod"


def test_the_language_of_a_moment_goes_to_whisper(settings, chain) -> None:
    chain["clips"] = []
    candidate = _all()
    languages = ["English", "Spanish", None]
    for clip, language in zip(candidate[0]["sources"][1]["clips"], languages):
        clip["language"] = language
    assert creator.assess_next(settings, candidate, NOW) == "timmy"
    assert chain["languages"] == ["en", "es", None]


def test_an_unknown_language_lets_whisper_guess_and_twitch_clips_have_none(settings, chain) -> None:
    candidate = _all()
    assert creator.assess_next(settings, candidate, NOW) == "timmy"
    assert set(chain["languages"]) == {None}
    assert creator._language("Klingon") is None and creator._language(None) is None
    assert creator._language("english") == "en"


def test_blank_text_does_not_count(settings, chain) -> None:
    chain["blank"] = {"0.mp4", "1.mp4", "2.mp4"}
    assert creator.assess_next(settings, _tw("timmy"), NOW) is None
    assert FakeBrain.calls == []


class FakeSegment:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeModel:
    kwargs: dict = {}

    def transcribe(self, path, **kwargs):
        FakeModel.kwargs = kwargs
        return (FakeSegment(t) for t in (" one ", "two", "three")), None


def test_transcribe_stops_at_the_deadline(monkeypatch, tmp_path) -> None:
    clock = iter([0, 5, 20])
    monkeypatch.setattr(creator, "monotonic", lambda: next(clock))
    with pytest.raises(TimeoutError):
        creator._transcribe(FakeModel(), tmp_path / "0.mp4", 10, "en")
    assert FakeModel.kwargs["language"] == "en"
    assert FakeModel.kwargs["condition_on_previous_text"] is False


def test_transcribe_gives_the_text_before_the_deadline(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(creator, "monotonic", lambda: 0)
    assert creator._transcribe(FakeModel(), tmp_path / "0.mp4", 10, None) == "one two three"
    assert FakeModel.kwargs["language"] is None


def test_creator_uses_the_url_rules_of_content_views() -> None:
    assert creator.TWITCH_VOD_URL is content_views.TWITCH_VOD_URL
    assert creator.YOUTUBE_PREFIXES is content_views.YOUTUBE_PREFIXES
    assert f"{content_views.MOMENT_MAX_S} seconds" in creator.SYSTEM_MOMENTS
