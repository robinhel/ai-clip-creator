"""Egna versioner av virala moment ur streamerns VOD. Inga riktiga Claude-anrop och ingen riktig klippning."""

from __future__ import annotations

import json

import pytest
import yaml

from campaign import efterlikna
from campaign.budget import BudgetExceeded
from campaign.cliplog import ClipLog
from campaign.profile import load_profile
from campaign.workflow import load_picks

VOD = "2925991945"


class FakeBrain:
    available = True

    def __init__(self, answer: dict | None = None, error: Exception | None = None):
        self.answer, self.error, self.calls = answer, error, []

    def ask(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.answer


def moment(start: float, end: float, views: int, slug: str) -> dict:
    url = f"https://www.tiktok.com/@x/video/{slug}"
    return {"time": "0:00:00", "start": start, "end": end, "note": f"Titel {slug} ({views} visningar) {url}"}


@pytest.fixture
def vod(settings):
    """facit.yaml med fyra moment och ett transkript där varje sekund 0-999 har ett ord."""
    folder = settings.work_dir / VOD
    (folder / "viral").mkdir(parents=True)
    moments = [moment(100, 110, 500, "a"), moment(300, 310, 9000, "b"),
               moment(500, 510, 200, "c"), moment(700, 710, 4000, "d")]
    (folder / "viral" / "facit.yaml").write_text(yaml.safe_dump({"vod": VOD, "moments": moments}), encoding="utf-8")
    words = [{"start": float(t), "end": t + 0.5, "word": f" ord{t}", "probability": 1.0} for t in range(1000)]
    (folder / "transcript.json").write_text(json.dumps(
        {"video_id": VOD, "language": "en", "segments": [{"start": 0.0, "end": 1000.0, "text": "x", "words": words}]}))
    return folder


def fake_steps(settings, log: ClipLog):
    """Falsk klippning (tomma filer) och falsk finish som lägger klippen i loggen som appen gör."""
    def cut(picks, clip_dir):
        clip_dir.mkdir(parents=True, exist_ok=True)
        for n, _ in enumerate(picks, 1):
            (clip_dir / f"clip_{n:02d}_x.mp4").write_bytes(b"")

    def finish(subdir):
        clip_dir = settings.out_dir / VOD / subdir
        results = []
        for n, pick in enumerate(load_picks(clip_dir / "picks.json"), 1):
            clip_id = log.add(vod_id=VOD, profile="skiimasktimmy", file=str(clip_dir / f"clip_{n:02d}_x.mp4"),
                              title=pick["title"], caption="", start_s=pick["start"], end_s=pick["end"],
                              headline=pick["headline"])
            results.append({"id": clip_id, "file": f"clip_{n:02d}_x.mp4", "problems": [], "warnings": []})
        return results

    return cut, finish


def run(settings, brain, log, **kwargs):
    cut, finish = fake_steps(settings, log)
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    return efterlikna.run(VOD, profile, settings, log=log, brain=brain, cut=cut, finish=finish, **kwargs)


def test_start_and_end_move_and_the_length_stays_within_min_and_max() -> None:
    assert efterlikna.own_span(100.0, 102.0, 7, 60, 1000.0) == (98.0, 105.0)  # 5,5 s är för kort: slutet förlängs
    assert efterlikna.own_span(100.0, 200.0, 7, 60, 1000.0) == (98.0, 158.0)  # 101,5 s är för långt: slutet kortas
    assert efterlikna.own_span(1.0, 3.0, 7, 60, 1000.0) == (0.0, 7.0)  # klämt till 0
    assert efterlikna.own_span(990.0, 999.0, 7, 60, 1000.0) == (988.0, 1000.0)  # och till VOD:ens längd


def test_max_two_of_four_gives_the_two_with_most_views(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "Egen rubrik", "title": "Egen titel"}), log, max_n=2)
    assert [(c["start_s"], c["end_s"]) for c in log.list()] == [(298.0, 311.5), (698.0, 711.5)]


def test_overlapping_moments_become_one(settings, vod) -> None:
    facit = vod / "viral" / "facit.yaml"
    data = yaml.safe_load(facit.read_text(encoding="utf-8"))
    data["moments"].append(moment(305, 315, 100, "e"))  # samma del som b
    facit.write_text(yaml.safe_dump(data), encoding="utf-8")
    chosen = efterlikna.choose(efterlikna.load_moments(vod), 10)
    assert [m["url"].rsplit("/", 1)[1] for m in chosen] == ["b", "d", "a", "c"]


def test_the_note_has_the_model_clips_url_and_the_headline_comes_from_haiku(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = FakeBrain({"headline": '"Egen rubrik"', "title": "Egen titel"})
    run(settings, brain, log, max_n=1)
    clip = log.list()[0]
    assert clip["note"] == "Förebild: https://www.tiktok.com/@x/video/b (9000 visningar)"
    assert (clip["headline"], clip["title"]) == ('"Egen rubrik"', "Egen titel")
    assert len(brain.calls) == 1 and "haiku" in brain.calls[0]["model"]
    assert "ord300" in str(brain.calls[0]["content"])  # transkriptet för momentet


def test_without_budget_a_line_from_the_transcript_is_the_headline(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain(error=BudgetExceeded("slut")), log, max_n=1)
    clip = log.list()[0]
    assert clip["title"].startswith("Ord298 ord299")
    assert clip["title"] != "Titel b"


def test_the_model_clips_title_is_never_used_as_it_is(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "titel b", "title": "Titel b"}), log, max_n=1)
    assert log.list()[0]["title"].startswith("Ord298")


def test_dry_run_calls_no_brain_and_writes_nothing(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = FakeBrain({"headline": "x", "title": "y"})
    assert run(settings, brain, log, max_n=2, dry_run=True) == 0
    shown = capsys.readouterr().out
    assert "video/b" in shown and "video/d" in shown and "video/a" not in shown
    assert brain.calls == [] and log.list() == []
    assert not (settings.out_dir / VOD).exists()


def test_without_facit_the_error_says_to_run_viral_first(settings) -> None:
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    with pytest.raises(SystemExit, match="python -m campaign viral"):
        efterlikna.run(VOD, profile, settings, dry_run=True)
