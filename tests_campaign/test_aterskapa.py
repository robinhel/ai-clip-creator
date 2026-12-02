"""Etapp 4 del A: återskapa kampanjens toppklipp ur vår egen VOD.

efterlikna.run_one, aterskapa.daily, schedule.clip_file för en familj, Learning och POST /viral/recreate.
Ingen riktig klippning, inga Claude-anrop och inget mot nätet: klippningen är falsk, versions.variant och
viral.collect är låtsasfunktioner."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import pytest
import yaml

from campaign import aterskapa, efterlikna, metrics, schedule, versions, viral
from campaign.cliplog import ClipLog
from campaign.profile import load_profile
from campaign.workflow import load_picks

from .test_efterlikna import FakeBrain

VOD = "2925991945"
CR = "https://contentrewards.com/campaigns/timmy"
URL = "https://www.tiktok.com/@a/video/1"


def top(url: str = URL, views: int = 20000, vod: str | None = VOD, start: float = 300.0) -> dict:
    """Ett toppklipp i listans form med plats i VOD:en."""
    location = (
        {
            "vod_id": vod,
            "start_s": start,
            "end_s": start + 20,
            "method": "transcript",
            "confidence": 0.9,
        }
        if vod
        else None
    )
    return {
        "id": url,
        "url": url,
        "video_url": url,
        "title": "Insane clutch",
        "source": "content_rewards",
        "views": views,
        "location": location,
    }


@pytest.fixture
def vod(settings, monkeypatch):
    """En lokal VOD: mp4 och transkript där varje sekund 0-999 har ett ord. Längden kommer från probe."""
    folder = settings.work_dir / VOD
    folder.mkdir(parents=True)
    (folder / f"{VOD}.mp4").write_bytes(b"")
    words = [
        {"start": float(t), "end": t + 0.5, "word": f" ord{t}", "probability": 1.0}
        for t in range(1000)
    ]
    (folder / "transcript.json").write_text(
        json.dumps(
            {
                "video_id": VOD,
                "language": "en",
                "segments": [{"start": 0.0, "end": 1000.0, "text": "x", "words": words}],
            }
        )
    )
    monkeypatch.setattr(efterlikna, "probe", lambda path: {"duration": 1000.0})
    return folder


@pytest.fixture
def variants(monkeypatch) -> list:
    made: list = []

    def variant(settings, log, clip_id):
        made.append(clip_id)
        return 999

    monkeypatch.setattr(versions, "variant", variant, raising=False)
    return made


def fake_steps(settings, log: ClipLog, problems: list | None = None):
    def cut(picks, clip_dir):
        for n, _ in enumerate(picks, 1):
            (clip_dir / f"clip_{n:02d}_x.mp4").write_bytes(b"")

    def finish(subdir):
        clip_dir = settings.out_dir / VOD / subdir
        results = []
        for n, pick in enumerate(load_picks(clip_dir / "picks.json"), 1):
            clip_id = log.add(
                vod_id=VOD,
                profile="skiimasktimmy",
                file=str(clip_dir / f"clip_{n:02d}_x.mp4"),
                title=pick["title"],
                caption="",
                start_s=pick["start"],
                end_s=pick["end"],
                status="underkand" if problems else "renderad",
            )
            results.append(
                {"id": clip_id, "file": f"clip_{n:02d}_x.mp4", "problems": problems or []}
            )
        return results

    return cut, finish


def run_one(settings, log, clip, problems=None):
    cut, finish = fake_steps(settings, log, problems)
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    brain = FakeBrain({"headline": "He lands it", "title": "Timmy lands it"})
    return efterlikna.run_one(settings, log, profile, clip, brain=brain, cut=cut, finish=finish)


# ---------- efterlikna.run_one ----------


def test_a_top_clip_with_a_local_vod_becomes_a_clip_with_the_model_in_the_note_and_a_variant(
    settings, vod, variants
):
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = run_one(settings, log, top())
    clip = log.get(clip_id)
    assert clip["note"] == f"Förebild: {URL} (20000 visningar)"
    assert clip["status"] == "renderad"
    assert clip["start_s"] == pytest.approx(299.5) and clip["end_s"] >= 320
    assert variants == [clip_id]


def test_the_same_url_gives_no_second_clip(settings, vod, variants):
    log = ClipLog(settings.data_dir / "klipp.db")
    assert run_one(settings, log, top()) is not None
    assert run_one(settings, log, top(start=600.0)) is None  # annan plats, samma förebild
    assert len(log.list()) == 1


def test_the_same_part_of_the_vod_gives_no_clip(settings, vod, variants):
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add(
        vod_id=VOD,
        profile="skiimasktimmy",
        file="",
        title="x",
        caption="",
        start_s=295.0,
        end_s=325.0,
    )
    assert run_one(settings, log, top()) is None


def test_without_a_local_vod_or_place_no_clip_is_made(settings, vod, variants):
    log = ClipLog(settings.data_dir / "klipp.db")
    assert run_one(settings, log, top(vod=None)) is None
    assert run_one(settings, log, top(vod="111")) is None
    assert run_one(settings, log, top(vod="../x")) is None
    assert log.list() == [] and variants == []


def test_an_error_in_the_variant_does_not_stop_the_clip(settings, vod, monkeypatch):
    def broken(settings, log, clip_id):
        raise RuntimeError("no")

    monkeypatch.setattr(versions, "variant", broken, raising=False)
    log = ClipLog(settings.data_dir / "klipp.db")
    assert log.get(run_one(settings, log, top()))["note"].startswith("Förebild:")


def test_a_rejected_clip_gets_no_variant(settings, vod, variants):
    log = ClipLog(settings.data_dir / "klipp.db")
    assert run_one(settings, log, top(), problems=["too short"]) is not None
    assert variants == []


# ---------- aterskapa.daily ----------


@pytest.fixture
def campaign(settings, monkeypatch):
    """Timmys kampanj med en Content Rewards-länk, och appens rot i settings så att viral.load läser här."""
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["links"] = {"content_rewards": CR}
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("KLIPP_ROOT", str(settings.root))
    return load_profile("skiimasktimmy", settings.profiles_dir)


@pytest.fixture
def made(monkeypatch) -> list:
    """Låtsas-run_one: varje anrop blir ett nytt klipp-id."""
    calls: list = []

    def run_one(settings, log, profile, clip, **kwargs):
        calls.append(clip)
        return len(calls)

    monkeypatch.setattr(efterlikna, "run_one", run_one)
    monkeypatch.setattr(viral, "collect", lambda profile: pytest.fail("collect ska inte köras"))
    return calls


NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def test_daily_recreates_top_clips_over_the_limit_most_views_first(settings, campaign, made):
    viral.save(campaign, [top("u1", 12000), top("u2", 9000), top("u3", 50000)])
    answer = aterskapa.daily(settings, now=NOW)
    assert [c["url"] for c in made] == ["u3", "u1"]
    assert "2" in answer


def test_daily_runs_only_once_per_day(settings, campaign, made):
    viral.save(campaign, [top("u1", 12000)])
    aterskapa.daily(settings, now=NOW)
    viral.save(campaign, [top("u2", 12000)])
    aterskapa.daily(settings, now=NOW.replace(hour=20))
    assert [c["url"] for c in made] == ["u1"]
    assert aterskapa.due(settings, now=NOW) is False


def test_daily_makes_at_most_three_per_day(settings, campaign, made):
    viral.save(campaign, [top(f"u{n}", 20000 + n) for n in range(5)])
    aterskapa.daily(settings, now=NOW)
    assert len(made) == 3


def test_daily_skips_top_clips_already_recreated_and_other_sources(settings, campaign, made):
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id=VOD, profile="skiimasktimmy", file="", title="x", caption="")
    log.update(clip_id, note="Förebild: u1 (12000 visningar)")
    viral.save(campaign, [top("u1", 12000), {**top("u2", 30000), "source": "twitch"}])
    aterskapa.daily(settings, now=NOW)
    assert made == []


def test_daily_takes_views_from_the_scout_when_they_are_there(settings, campaign, made):
    ClipLog(settings.data_dir / "klipp.db")
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS scout_campaigns (ref TEXT PRIMARY KEY, data TEXT)")
        db.execute(
            "INSERT INTO scout_campaigns (ref, data) VALUES (?, ?)",
            ("a/b", json.dumps({"cr_url": CR, "top_clips": [{"post_url": "u1", "views": 15000}]})),
        )
    viral.save(campaign, [top("u1", 5000)])
    aterskapa.daily(settings, now=NOW)
    assert [(c["url"], c["views"]) for c in made] == [("u1", 15000)]


def test_daily_collects_when_a_top_clip_has_no_place(settings, campaign, made, monkeypatch):
    collected = []

    def collect(profile):
        collected.append(profile.name)
        clips = [top("u1", 12000)]
        viral.save(profile, clips)
        return clips

    monkeypatch.setattr(viral, "collect", collect)
    viral.save(campaign, [top("u1", 12000, vod=None)])
    aterskapa.daily(settings, now=NOW)
    assert collected == ["skiimasktimmy"]
    assert [c["url"] for c in made] == ["u1"]


def test_an_error_in_one_clip_does_not_stop_the_others(settings, campaign, monkeypatch):
    calls = []

    def run_one(settings, log, profile, clip, **kwargs):
        calls.append(clip["url"])
        if clip["url"] == "u1":
            raise SystemExit("VOD:en saknas")
        return 7

    monkeypatch.setattr(efterlikna, "run_one", run_one)
    viral.save(campaign, [top("u1", 30000), top("u2", 20000)])
    aterskapa.daily(settings, now=NOW)
    assert calls == ["u1", "u2"]


def test_the_loop_starts_daily_in_its_own_thread(settings, monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, target, args, name, daemon):
            self.target, self.name = target, name

        def start(self):
            started.append(self.name)

    monkeypatch.setattr(schedule.threading, "Thread", FakeThread)
    monkeypatch.setattr(schedule.visningar, "claim_today", lambda settings: False)
    monkeypatch.setattr(aterskapa, "due", lambda settings: True)
    monkeypatch.setattr(schedule.time, "sleep", lambda s: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        schedule._loop(settings)
    assert "aterskapa" in started


# ---------- schedule.clip_file ----------


def test_clip_file_stops_a_sibling_variant_on_the_same_single_account(settings):
    log = ClipLog(settings.data_dir / "klipp.db")
    path = settings.out_dir / "x" / "klipp.mp4"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"mp4")
    first = log.add(
        vod_id="v",
        profile="skiimasktimmy",
        file=str(path),
        title="a",
        caption="c",
        status="godkand",
    )
    second = log.add(
        vod_id="v",
        profile="skiimasktimmy",
        file=str(path),
        title="b",
        caption="c",
        status="godkand",
        version_of=first,
    )
    assert schedule.clip_file(settings, log.get(second), "youtube") == path.resolve()
    log.add_post(first, "youtube_shorts", "https://www.youtube.com/shorts/v1")
    with pytest.raises(schedule.ScheduleError):
        schedule.clip_file(settings, log.get(second), "youtube")
    assert schedule.clip_file(settings, log.get(second), "tiktok") == path.resolve()


# ---------- Learning ----------


def test_recreated_clips_are_counted_on_their_own():
    def clip(status, note):
        return {
            "status": status,
            "note": note,
            "created": "2026-12-01T10:00:00+00:00",
            "reject_reason": None,
        }

    clips = [
        clip("godkand", "Förebild: u1 (1 visningar)"),
        clip("nekad", "Förebild: u2 (1 visningar)"),
        clip("renderad", "Förebild: u3 (1 visningar)"),
        clip("godkand", None),
    ]
    assert metrics.recreated(clips) == {"made": 3, "yes": 1, "rejected": 1}
    assert [c["note"] for c in metrics.own(clips)] == [None]


# ---------- fixrunda 1 ----------


def _running_project(monkeypatch, run_id) -> None:
    """Appen i sys.modules med en körning igång (app.state.active_run_id)."""
    import sys
    from types import SimpleNamespace

    app = SimpleNamespace(state=SimpleNamespace(active_run_id=run_id))
    monkeypatch.setitem(sys.modules, "clipsmith.api.app", SimpleNamespace(app=app))


def test_daily_waits_while_a_project_runs(settings, campaign, made, monkeypatch):  # F3
    viral.save(campaign, [top("u1", 12000)])
    _running_project(monkeypatch, 3)
    aterskapa.daily(settings, now=NOW)
    assert made == [] and aterskapa.due(settings, now=NOW)  # dygnet är inte gjort
    _running_project(monkeypatch, None)
    aterskapa.daily(settings, now=NOW)
    assert [c["url"] for c in made] == ["u1"]


def test_daily_waits_while_an_edit_runs(settings, campaign, made):  # F3
    from campaign import editor

    viral.save(campaign, [top("u1", 12000)])
    with editor.lock:
        aterskapa.daily(settings, now=NOW)
    assert made == [] and aterskapa.due(settings, now=NOW)


def test_the_variant_is_made_under_the_edit_lock_with_the_model_note(settings, vod, monkeypatch):  # F3 F6
    from campaign import editor

    seen: list = []

    def variant(settings, log, clip_id):
        seen.append(editor.lock.locked())
        return log.add(vod_id=VOD, profile="skiimasktimmy", file="", title="v", caption="", version_of=clip_id)

    monkeypatch.setattr(versions, "variant", variant, raising=False)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = run_one(settings, log, top())
    (child,) = [c for c in log.list() if c["version_of"] == clip_id]
    assert seen == [True] and not editor.lock.locked()
    assert child["note"] == log.get(clip_id)["note"]
    assert metrics.recreated(log.list())["made"] == 2


def test_run_one_holds_the_recreate_lock(settings, vod, variants):  # F4
    log = ClipLog(settings.data_dir / "klipp.db")
    seen: list = []
    cut, finish = fake_steps(settings, log)

    def locked_cut(picks, clip_dir):
        seen.append(efterlikna.recreate_lock.locked())
        cut(picks, clip_dir)

    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    efterlikna.run_one(settings, log, profile, top(), brain=FakeBrain({"headline": "a", "title": "b"}),
                       cut=locked_cut, finish=finish)
    assert seen == [True] and not efterlikna.recreate_lock.locked()


def test_the_model_note_is_built_and_read_in_one_place(settings):  # F5
    note = metrics.model_note(URL, 20000)
    assert note == f"Förebild: {URL} (20000 visningar)"
    assert metrics.model_url(note) == URL and metrics.model_url("Annat") is None
    log = ClipLog(settings.data_dir / "klipp.db")
    log.update(log.add(vod_id=VOD, profile="p", file="", title="x", caption=""), note=note)
    assert efterlikna.recreated(log, URL) and not efterlikna.recreated(log, URL + "2")
    assert metrics.is_recreated({"note": note}) and not metrics.is_recreated({"note": None})


def test_top_reads_the_log_once(settings):  # F7
    class Counting(ClipLog):
        reads = 0

        def list(self, *args, **kwargs):
            Counting.reads += 1
            return super().list(*args, **kwargs)

    log = Counting(settings.data_dir / "klipp.db")
    aterskapa._top([top(f"u{n}") for n in range(4)], {}, log)
    assert Counting.reads == 1
