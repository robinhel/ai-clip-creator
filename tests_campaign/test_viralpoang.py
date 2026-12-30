"""Viralpoäng: vilka klipp som behöver betyg, meningen om poängen, Haikus betyg (fejkad), --jamfor och API:t."""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace

import pytest

from campaign import statistik, viralpoang
from campaign.brain import Brain
from campaign.cliplog import ClipLog

from .conftest import PAKET, FakeClient, set_profile
from .test_api import client  # noqa: F401  samma app som API-testerna

SUBS = {"hook": 22, "engagement": 15, "value": 16, "shareability": 12}


def test_needs_grade() -> None:
    assert viralpoang.needs_grade({"score": None, "subscores": None})
    assert viralpoang.needs_grade({"score": 0, "subscores": None})
    assert not viralpoang.needs_grade({"score": 0, "subscores": {"hook": 0}})
    assert not viralpoang.needs_grade({"score": 55, "subscores": None})


@pytest.mark.parametrize(
    ("length", "end"),
    [
        (15.0, "15 s, kortare än virala klipp (16–32 s)."),
        (16.0, "16 s som virala klipp."),
        (32.0, "32 s som virala klipp."),
        (33.0, "33 s, längre än virala klipp (16–32 s)."),
        (15.4, "15 s, kortare än virala klipp (16–32 s)."),
        (15.6, "16 s som virala klipp."),
        (32.4, "32 s som virala klipp."),
        (32.6, "33 s, längre än virala klipp (16–32 s)."),
    ],
)
def test_why_names_best_and_worst_part_and_length(length, end) -> None:
    text = viralpoang.why({"subscores": SUBS, "headline": "No way", "length_s": length})
    assert text == f"Stark hook (22/25), svag delbarhet (12/25). Rubrik finns, {end}"


def test_why_without_headline_or_subscores() -> None:
    clip = {
        "subscores": {"hook": 8, "engagement": 20, "value": 14, "shareability": 14},
        "headline": "",
        "start_s": 10.0,
        "end_s": 37.0,
    }
    assert (
        viralpoang.why(clip)
        == "Starkt engagemang (20/25), svag hook (8/25). Ingen rubrik, 27 s som virala klipp."
    )
    assert viralpoang.why({"subscores": None, "headline": "x"}) == ""


def test_why_names_no_weak_part_when_all_are_strong() -> None:
    strong = {"hook": 24, "engagement": 18, "value": 20, "shareability": 19}
    text = viralpoang.why({"subscores": strong, "headline": "x", "length_s": 20.0})
    assert text == "Stark hook (24/25), inga svaga delar. Rubrik finns, 20 s som virala klipp."
    almost = {**strong, "engagement": 17}
    assert "okej engagemang (17/25)" in viralpoang.why({"subscores": almost, "headline": "x"})


def test_why_counts_the_title_as_headline_when_headline_is_empty() -> None:
    clip = {"subscores": SUBS, "headline": "", "title": "He got banned", "length_s": 20.0}
    assert "Rubrik finns" in viralpoang.why(clip)
    assert "Ingen rubrik" in viralpoang.why({**clip, "title": ""})


def test_why_does_not_change_the_score() -> None:
    clip = {"score": 65, "subscores": SUBS, "headline": "", "length_s": 50.0}
    viralpoang.why(clip)
    assert clip["score"] == 65


def _transcript(settings, vod_id="123") -> None:
    folder = settings.work_dir / vod_id
    folder.mkdir(parents=True, exist_ok=True)
    words = [
        {"word": " I", "start": 9.0},
        {"word": " got", "start": 11.0},
        {"word": " banned", "start": 12.0},
        {"word": " again", "start": 41.0},
    ]
    (folder / "transcript.json").write_text(
        json.dumps({"segments": [{"start": 9.0, "text": "", "words": words}]})
    )


def _add(log: ClipLog, **fields) -> int:
    base = {
        "vod_id": "123",
        "profile": "skiimasktimmy",
        "file": "x.mp4",
        "title": "Banned",
        "caption": "c",
        "start_s": 10.0,
        "end_s": 37.0,
        "headline": "He got banned again",
    }
    return log.add(**{**base, **fields})


def test_grade_is_saved_with_a_fake_brain(settings, budget) -> None:
    (settings.root / "smak").mkdir()
    shutil.copy(PAKET / "smak" / "gta.md", settings.root / "smak" / "gta.md")
    set_profile(settings, style="gta")
    _transcript(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = _add(log, score=0)
    fake = FakeClient(SUBS)
    brain = Brain(settings, budget, client=fake)

    result = viralpoang.grade(log.get(clip_id), brain, settings)
    log.set_grade(clip_id, result["score"], result["subscores"])

    clip = log.get(clip_id)
    assert clip["score"] == 65 and clip["subscores"] == SUBS
    assert "score_why" not in clip  # meningen sparas inte, den räknas när klippet visas
    assert not viralpoang.needs_grade(clip)
    sent = fake.messages.calls[0]
    assert sent["model"] == viralpoang.MODEL
    assert sent["messages"][0]["content"].endswith(
        "What is said in the clip:\ngot banned"
    )  # bara inom tiderna
    assert (
        "Test: would someone send this to a friend?" in sent["messages"][0]["content"]
    )  # smakfilen
    assert budget.spent_month() > 0  # anropet loggas i budgeten


def test_run_skips_clips_that_cannot_be_graded(settings, monkeypatch, capsys) -> None:
    _transcript(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    good = _add(log)
    no_transcript = _add(log, vod_id="999")
    graded = _add(log, score=70, subscores=SUBS)
    monkeypatch.setattr(viralpoang, "Brain", lambda s, b: Brain(s, b, client=FakeClient(SUBS)))

    assert viralpoang._run(log, settings, dry_run=True) == 0
    assert log.get(good)["score"] is None  # provkörningen ändrar inget
    assert viralpoang._run(log, settings, dry_run=False) == 0

    out = capsys.readouterr().out
    assert f"#{no_transcript}: hoppas över, transkript saknas" in out
    assert log.get(good)["score"] == 65
    assert log.get(no_transcript)["score"] is None
    assert log.get(graded)["score"] == 70 and f"#{graded}" not in out


NOW = datetime(2026, 12, 29, tzinfo=UTC)


def _posted(log: ClipLog, score: int | None, views: int | None, days: float = 10, **clip) -> int:
    """Ett klipp med ett inlägg som är så många dygn gammalt."""
    clip_id = _add(log, score=score, **clip)
    _post(log, clip_id, "tiktok", views, days)
    return clip_id


def _post(log: ClipLog, clip_id: int, platform: str, views: int | None, days: float) -> None:
    created = (NOW - timedelta(days=days)).isoformat()
    post_id = log.add_post(clip_id, platform, f"https://x.test/{platform}/{clip_id}", created)
    if views is not None:
        log.update_post(post_id, views=views)


@pytest.fixture
def log(settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def test_check_under_12_clips_says_too_few_and_shows_no_link(log) -> None:
    for i in range(11):
        _posted(log, 40 + i, 100 * i)
    answer = viralpoang.check(log, NOW)
    assert answer["state"] == "too_few" and (answer["n"], answer["needed"]) == (11, 12)
    assert answer["rho"] is None and answer["p"] is None and answer["bands"] == []
    assert len(answer["clips"]) == 11
    assert answer["clips"][0] == {"clip_id": 11, "title": "Banned", "score": 50, "views": 1000}


def test_check_waits_for_posts_under_7_days_or_without_views(log) -> None:
    old = _posted(log, 50, 100, days=7)
    _posted(log, 60, 9000, days=6.9)
    _posted(log, 70, None, days=30)
    answer = viralpoang.check(log, NOW)
    assert [c["clip_id"] for c in answer["clips"]] == [old]
    assert (answer["n"], answer["waiting"], answer["unscored"]) == (1, 2, 0)


def test_check_counts_unscored_clips_apart(log) -> None:
    _posted(log, None, 100)
    _posted(log, 0, 100)  # 0 utan delpoäng är inget betyg
    _posted(log, None, 100, days=1)  # varken poäng eller moget: ingenting
    _add(log, score=80)  # inte postat
    answer = viralpoang.check(log, NOW)
    assert (answer["n"], answer["waiting"], answer["unscored"]) == (0, 0, 2)


def test_check_counts_a_clip_once_with_its_best_mature_post(log) -> None:
    clip_id = _posted(log, 50, 100)
    _post(log, clip_id, "youtube_shorts", 300, 10)
    _post(log, clip_id, "instagram_reels", 9000, 1)  # för nytt
    answer = viralpoang.check(log, NOW)
    assert [c["views"] for c in answer["clips"]] == [300]
    assert (answer["n"], answer["waiting"]) == (1, 0)


def test_check_counts_versions_of_a_clip_as_one_clip(log) -> None:
    root = _posted(log, 50, 100)
    best = _posted(log, 50, 900, version_of=root)
    _posted(log, 50, 9000, days=1, version_of=root)  # för nytt, men familjen räknas redan
    waiting = _posted(log, 60, 100, days=1)
    _posted(log, 60, 100, days=1, version_of=waiting)
    unscored = _posted(log, None, 100)
    _posted(log, None, 100, version_of=unscored)
    answer = viralpoang.check(log, NOW)
    assert [(c["clip_id"], c["views"]) for c in answer["clips"]] == [(best, 900)]
    assert (answer["n"], answer["waiting"], answer["unscored"]) == (1, 1, 1)


def test_check_with_versions_and_no_link_is_wrong_in_about_10_percent(monkeypatch) -> None:
    """Versioner har samma poäng och liknande visningar. Som egna klipp gav de ett samband i 4 av 10 fall."""
    monkeypatch.setattr(viralpoang, "spearman_p", partial(statistik.spearman_p, rounds=200))
    rng, rounds, wrong = random.Random(5), 300, 0
    for _ in range(rounds):
        clips, posts = [], []
        for family in range(12):
            root, score, normal = family * 10 + 1, rng.randint(30, 90), rng.gauss(6, 1.5)
            for clip_id in range(root, root + rng.randint(1, 6)):
                version_of = root if clip_id > root else None
                clips.append({"id": clip_id, "title": "x", "score": score, "subscores": SUBS,
                              "version_of": version_of})  # fmt: skip
                created = (NOW - timedelta(days=rng.uniform(8, 60))).isoformat()
                views = int(100 * 2 ** (normal + rng.gauss(0, 0.5)))
                posts.append({"clip_id": clip_id, "views": views, "created": created})
        log = SimpleNamespace(list=lambda c=clips: c, posts=lambda p=posts: p)
        wrong += viralpoang.check(log, NOW)["state"] != "no_link"
    assert wrong / rounds <= 0.14  # 10 % och lite marginal för slumpen i provet


# visningarnas ordning när poängen stiger, och svaret
@pytest.mark.parametrize(
    ("order", "state"),
    [
        (range(12), "works"),
        (range(11, -1, -1), "backwards"),
        ([5, 9, 0, 11, 3, 7, 1, 10, 4, 8, 2, 6], "no_link"),
    ],
)
def test_check_tells_a_link_from_noise_the_same_way_every_time(log, order, state) -> None:
    days = [20, 11, 17, 8, 14, 19, 9, 16, 12, 18, 10, 15]  # datumen följer inte poängen
    for i, place in enumerate(order):
        _posted(log, 40 + i, 300 * place, days=days[i])
    answer = viralpoang.check(log, NOW)
    assert answer["state"] == state
    assert (answer["p"] <= 0.10) == (state != "no_link")
    assert viralpoang.check(log, NOW) == answer


def test_check_removes_the_post_date_from_the_link(log) -> None:
    """Både poängen och visningarna stiger med datumet. Då är det datumet som syns, inte poängen."""
    for i in range(14):
        _posted(log, 40 + i, 300 * i, days=40 - i)
    assert viralpoang.check(log, NOW)["state"] == "no_link"


def test_check_with_the_same_score_on_every_clip_finds_no_link(log) -> None:
    for i in range(12):
        _posted(log, 50, 100 * i, days=8 + i)
    answer = viralpoang.check(log, NOW)
    assert (answer["state"], answer["rho"], answer["p"]) == ("no_link", None, None)


def test_check_bands_are_three_equal_groups_lowest_score_first(log) -> None:
    for i in range(12):
        _posted(log, 40 + i, 1000 + 200 * i, days=8 + i % 5)
    bands = viralpoang.check(log, NOW)["bands"]
    assert bands[0] == {
        "score_min": 40,
        "score_max": 43,
        "count": 4,
        "median_views": 1300,
        "reached": 0,
    }
    assert [(b["score_min"], b["count"], b["reached"]) for b in bands] == [
        (40, 4, 0),
        (44, 4, 3),
        (48, 4, 4),
    ]


def test_jamfor_writes_the_same_answer_in_swedish(log, capsys) -> None:
    clip_id = _posted(log, 55, 2890, days=60)
    assert viralpoang._compare(log) == 0
    out = capsys.readouterr().out
    assert f"#{clip_id}  poäng  55  visningar 2890" in out
    assert "För få klipp: 1 av 12." in out


def test_jamfor_works_in_a_new_process(settings, log) -> None:
    """Cirkelimporter syns bara när modulen startas först, utan andra importer."""
    for i in range(12):
        _posted(log, 40 + i, 300 * i, days=30 + i % 5)
    result = subprocess.run(
        [sys.executable, "-m", "campaign.viralpoang", "--jamfor"],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "KLIPP_ROOT": str(settings.root)},
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert "Poäng 40-43: 4 klipp" in result.stdout


def test_api_sends_score_why(client, settings) -> None:  # noqa: F811  fixturen från test_api
    log = ClipLog(settings.data_dir / "klipp.db")
    graded = _add(log)
    log.set_grade(graded, 65, SUBS)
    none = _add(log)
    clips = {c["id"]: c for c in client.get("/campaign/clips").json()}
    assert clips[graded]["score_why"] == viralpoang.why(log.get(graded))
    assert clips[graded]["score_why"].startswith("Stark hook (22/25)")
    assert clips[none]["score_why"] is None


def test_api_sends_no_score_without_a_real_grade(client, settings) -> None:  # noqa: F811  fixturen från test_api
    log = ClipLog(settings.data_dir / "klipp.db")
    zero = _add(log, score=0)  # ClipPicks standardvärde, som klipp från efterlikna
    real_zero = _add(
        log, score=0, subscores={"hook": 0, "engagement": 0, "value": 0, "shareability": 0}
    )
    graded = _add(log, score=65, subscores=SUBS)
    clips = {c["id"]: c for c in client.get("/campaign/clips").json()}
    assert clips[zero]["score"] is None
    assert clips[real_zero]["score"] == 0
    assert clips[graded]["score"] == 65
    assert log.get(zero)["score"] == 0  # bara svaret ändras, inte loggen


def test_api_score_why_follows_a_new_length(client, settings) -> None:  # noqa: F811  fixturen från test_api
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = _add(log)
    log.set_grade(clip_id, 65, SUBS)
    log.update(clip_id, end_s=60.0)
    clip = next(c for c in client.get("/campaign/clips").json() if c["id"] == clip_id)
    assert "50 s, längre än virala klipp" in clip["score_why"]
