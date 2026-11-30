"""Viralpoäng: vilka klipp som behöver betyg, meningen om poängen, Haikus betyg (fejkad), --jamfor och API:t."""

from __future__ import annotations

import json
import shutil

import pytest

from campaign import viralpoang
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


def test_spearman_with_known_values() -> None:
    assert viralpoang.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert viralpoang.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    # rangerna 1,2,3,4 mot 2,1,4,3: d² = 4, rho = 1 - 6*4/(4*15) = 0.6
    assert viralpoang.spearman([50, 60, 70, 80], [200, 100, 4000, 3000]) == pytest.approx(0.6)
    assert viralpoang.spearman([1], [1]) is None
    assert viralpoang.spearman([5, 5, 5], [1, 2, 3]) is None


def test_compare_uses_posted_clips_with_a_real_score() -> None:
    clips = [
        {"id": 1, "score": 80, "subscores": SUBS, "views": 3000},
        {"id": 2, "score": 40, "subscores": SUBS, "views": 500},
        {"id": 3, "score": 0, "subscores": None, "views": 9000},  # inget riktigt betyg
        {"id": 4, "score": 60, "subscores": SUBS, "views": None},
    ]  # inte postat
    rows, rho = viralpoang.compare(clips)
    assert [c["id"] for c in rows] == [1, 2]
    assert rho == pytest.approx(1.0)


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
