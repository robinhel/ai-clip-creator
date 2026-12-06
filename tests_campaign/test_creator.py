"""Delen Kreatören i kampanjbetyget (campaign/creator.py): Claudes bedömning av en Twitch-kreatör.

Twitch, nedladdning, whisper och Claude är mockade. Inga riktiga anrop.
"""

from __future__ import annotations

import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from campaign import content_views, creator
from campaign.ai_engine import CliFailed
from campaign.budget import BudgetExceeded

from .test_content_views import helix  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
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

    def whisper():
        state["models"] += 1
        return "model"

    def transcribe(model, path):
        assert model == "model"
        if path.name in state["broken"]:
            raise IndexError("list index out of range")  # som find_alignment i faster-whisper
        return f"words from {path.name}"

    monkeypatch.setattr(content_views, "twitch_top_clips", top_clips)
    monkeypatch.setattr(creator, "_download_clip", download)
    monkeypatch.setattr(creator, "_whisper", whisper)
    monkeypatch.setattr(creator, "_transcribe", transcribe)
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
    assert creator.assess_next(settings, ["first", "second", "third"], NOW) == "second"
    assert chain["top_login"] == "second"
    assert len(FakeBrain.calls) == 1  # högst en per anrop
    assert set(creator.load(settings)) == {"first", "second"}


def test_a_fresh_assessment_and_a_recent_error_are_skipped(settings, chain) -> None:
    _set(settings, "fresh", assessed_at=(NOW - timedelta(days=29)).isoformat(), points=8)
    _set(settings, "failed", error_at=(NOW - timedelta(hours=23)).isoformat())
    assert creator.assess_next(settings, ["fresh", "failed"], NOW) is None
    assert FakeBrain.calls == []


def test_an_old_assessment_and_an_old_error_are_taken_again(settings, chain) -> None:
    _set(settings, "old", assessed_at=(NOW - timedelta(days=31)).isoformat(), points=8)
    assert creator.assess_next(settings, ["old"], NOW) == "old"
    _set(settings, "failed", error_at=(NOW - timedelta(hours=25)).isoformat())
    assert creator.assess_next(settings, ["failed"], NOW) == "failed"
    assert creator.load(settings)["failed"]["points"] == 14


def test_invalid_logins_are_skipped(settings, chain) -> None:
    assert creator.assess_next(settings, ["Not valid!", "ok_name"], NOW) == "ok_name"


def test_the_assessment_is_saved_with_the_sum_and_the_questions(settings, chain) -> None:
    creator.assess_next(settings, ["timmy"], NOW)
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
    creator.assess_next(settings, ["timmy"], NOW)
    assert chain["downloaded"] == [f"https://clips.twitch.tv/Slug{i}" for i in (5, 4, 3, 2, 1)]
    assert not chain["tmp_dirs"][0].exists()


def test_claude_gets_the_schema_title_views_and_transcript(settings, chain) -> None:
    creator.assess_next(settings, ["timmy"], NOW)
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
    creator.assess_next(settings, ["timmy"], NOW)
    assert all(len(q["why"]) == 200 for q in creator.load(settings)["timmy"]["questions"])


def test_too_few_clips_is_saved_as_an_error_without_claude(settings, chain) -> None:
    chain["clips"] = _clips(2)
    assert creator.assess_next(settings, ["timmy"], NOW) is None
    assert FakeBrain.calls == []
    assert chain["downloaded"] == []
    saved = creator.load(settings)["timmy"]
    assert saved["points"] is None
    assert (
        creator.assess_next(settings, ["timmy"], NOW + timedelta(hours=1)) is None
    )  # inget nytt försök i dag


@pytest.mark.parametrize(
    "error", [BudgetExceeded("over"), CliFailed("no cli"), RuntimeError("boom")]
)
def test_an_error_saves_error_at_and_is_not_raised(settings, chain, error) -> None:
    _set(settings, "timmy", assessed_at=(NOW - timedelta(days=40)).isoformat(), points=9)
    FakeBrain.answer = error
    assert creator.assess_next(settings, ["timmy"], NOW) is None
    saved = creator.load(settings)["timmy"]
    assert saved["points"] == 9  # den gamla bedömningen står kvar
    assert creator.assess_next(settings, ["timmy"], NOW + timedelta(hours=2)) is None
    assert len(FakeBrain.calls) == 1


def test_twitch_errors_and_a_wrong_answer_are_saved_as_errors(settings, chain) -> None:
    chain["clips"] = None
    assert creator.assess_next(settings, ["a_user"], NOW) is None
    chain["clips"] = _clips()
    FakeBrain.answer = {
        "questions": [{"key": "stories", "points": 3, "why": "x"}]
    }  # tre frågor saknas
    assert creator.assess_next(settings, ["b_user"], NOW) is None
    assert {login: row["points"] for login, row in creator.load(settings).items()} == {
        "a_user": None,
        "b_user": None,
    }


def test_a_new_assessment_clears_the_error(settings, chain) -> None:
    _set(settings, "timmy", error_at=(NOW - timedelta(days=2)).isoformat())
    creator.assess_next(settings, ["timmy"], NOW)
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
    creator.assess_next(settings, ["timmy"], NOW)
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
    assert creator.assess_next(settings, ["timmy"], NOW) == "timmy"
    assert chain["models"] == 1
    (call,) = FakeBrain.calls
    assert "words from 1.mp4" not in call["content"] and "words from 0.mp4" in call["content"]
    assert creator.load(settings)["timmy"]["clips"] == 4


def test_too_few_clips_with_text_is_an_error(settings, chain) -> None:
    chain["broken"] = {"0.mp4", "1.mp4", "2.mp4"}
    assert creator.assess_next(settings, ["timmy"], NOW) is None
    assert FakeBrain.calls == []
    assert creator.load(settings)["timmy"]["points"] is None
    assert (
        creator.assess_next(settings, ["timmy"], NOW + timedelta(hours=1)) is None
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
    assert creator.assess_next(settings, ["timmy"], NOW) is None
    assert len(chain["downloaded"]) == 1
    assert FakeBrain.calls == []
    assert (
        creator.assess_next(settings, ["timmy"], NOW + timedelta(hours=1)) is None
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
    assert creator.assess_next(settings, ["naive", "broken", "next_one"], NOW) == "next_one"


def test_a_creator_that_robin_has_set_is_not_assessed(settings, chain) -> None:
    creator.set_override(settings, "timmy", 12)
    assert creator.assess_next(settings, ["timmy", "other"], NOW) == "other"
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
    assert creator.assess_next(settings, ["timmy"], NOW) is None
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


def test_twitch_top_clips_gives_none_for_an_unknown_channel_or_a_wrong_answer(helix) -> None:  # noqa: F811
    assert content_views.twitch_top_clips("nobody_here", NOW) is None
    helix.clips = [{"id": "Slug"}]
    assert content_views.twitch_top_clips("irubyana", NOW) is None
