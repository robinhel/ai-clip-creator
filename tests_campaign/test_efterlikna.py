"""Egna versioner av virala moment ur streamerns VOD. Inga riktiga Claude-anrop och ingen riktig klippning."""

from __future__ import annotations

import json
import re

import pytest
import yaml

from clipsmith.llm.prompts import HEADLINE_RULES, SPLIT_HEADLINE_RULES

from campaign import efterlikna
from campaign.budget import BudgetExceeded
from campaign.cliplog import ClipLog
from campaign.profile import load_profile
from campaign.workflow import load_picks

from .conftest import PAKET

VOD = "2925991945"


class FakeBrain:
    available = True

    def __init__(self, answer: dict | None = None, error: Exception | None = None):
        if answer and "headline" in answer:  # ett förslag som öppnar en fråga, med ett svar som sägs i momentet
            option = {"headline": answer["headline"], "question": "What happens?", "answer": "ord305"}
            answer = {"headlines": [option], **{k: v for k, v in answer.items() if k != "headline"}}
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


def fake_steps(settings, log: ClipLog, skip: int | None = None):
    """Falsk klippning (tomma filer) och falsk finish som lägger klippen i loggen som appen gör. Klipp nummer
    skip hoppas över, som finish_vod gör med ett moment som redan är klippt."""
    def cut(picks, clip_dir):
        clip_dir.mkdir(parents=True, exist_ok=True)
        for n, _ in enumerate(picks, 1):
            (clip_dir / f"clip_{n:02d}_x.mp4").write_bytes(b"")

    def finish(subdir):
        clip_dir = settings.out_dir / VOD / subdir
        results = []
        for n, pick in enumerate(load_picks(clip_dir / "picks.json"), 1):
            if n == skip:
                results.append({"file": f"clip_{n:02d}_x.mp4", "skipped": "samma del av VOD:en är redan klippt"})
                continue
            clip_id = log.add(vod_id=VOD, profile="skiimasktimmy", file=str(clip_dir / f"clip_{n:02d}_x.mp4"),
                              title=pick["title"], caption="", start_s=pick["start"], end_s=pick["end"],
                              headline=pick["headline"], score=pick.get("score"))  # som finish_vod: valets 0
            results.append({"id": clip_id, "file": f"clip_{n:02d}_x.mp4", "problems": [], "warnings": ["varm"]})
        return results

    return cut, finish


def run(settings, brain, log, skip: int | None = None, **kwargs):
    cut, finish = fake_steps(settings, log, skip)
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    return efterlikna.run(VOD, profile, settings, log=log, brain=brain, cut=cut, finish=finish, **kwargs)


def test_start_and_end_move_and_the_length_stays_within_min_and_max() -> None:
    own = efterlikna.own_span
    assert own([(100.0, 102.0)], 7, 60, 1000.0) == [(99.5, 106.5)]  # 3,5 s är för kort: slutet förlängs
    # 102 s är för långt: mitten tas bort, de första och sista 29,7 s blir kvar (marginal till max)
    assert own([(100.0, 200.0)], 7, 60, 1000.0) == [(99.5, 129.2), (171.8, 201.5)]
    assert own([(0.2, 3.0)], 7, 60, 1000.0) == [(0.0, 7.0)]  # klämt till 0
    assert own([(995.0, 999.0)], 7, 60, 1000.0) == [(993.0, 1000.0)]  # och till VOD:ens längd


def test_the_gap_between_the_model_clips_pieces_goes_and_a_short_clip_gets_a_longer_end() -> None:
    assert efterlikna.own_span([(100.0, 103.0), (120.0, 122.0)], 9, 60, 1000.0) == [(99.5, 103.0), (120.0, 125.5)]


def test_a_too_long_clip_loses_its_middle_and_keeps_the_question_and_the_answer() -> None:
    """Bitar 100–110 och 140–160 blir 99,5–110 och 140–161,5, alltså 32 s. Max 25: de första och sista 12,2 s (marginal till max)."""
    assert efterlikna.own_span([(100.0, 110.0), (140.0, 160.0)], 7, 25, 1000.0) == [
        (99.5, 110.0), (140.0, 141.7), (149.3, 161.5)]


def test_many_pieces_with_odd_times_stay_under_max_after_rounding() -> None:
    """Varje bit avrundas till tiondelar och sedan till hela bildrutor. Med fem bitar kan det bli 0,3 s över max,
    och då blir regelkontrollen röd. Klippet ska ha marginal till max."""
    pieces = [(40.1202, 48.2626), (50.9312, 55.6607), (57.8339, 88.1596), (89.3189, 103.1632)]
    out = efterlikna.own_span(pieces, 15, 45, 10000.0)
    assert out[0][0] == 39.6 and out[-1][1] == 104.7  # början och slutet är kvar
    assert sum(b - a for a, b in out) <= 45 - 0.2


def test_the_radio_clip_102_keeps_both_pieces_or_loses_its_middle() -> None:
    pieces = [(5276.0, 5310.0), (5319.0, 5346.0)]
    assert efterlikna.own_span(pieces, 7, 75, 9000.0) == [(5275.5, 5310.0), (5319.0, 5347.5)]
    assert efterlikna.own_span(pieces, 7, 45, 9000.0) == [(5275.5, 5297.7), (5325.3, 5347.5)]


def test_the_pieces_are_read_in_time_order_and_an_old_facit_is_one_span(settings, vod) -> None:
    facit = vod / "viral" / "facit.yaml"
    data = yaml.safe_load(facit.read_text(encoding="utf-8"))
    data["moments"].append({**moment(600, 660, 99999, "e"), "pieces": [[640, 660], [600, 610]]})  # cold open
    facit.write_text(yaml.safe_dump(data), encoding="utf-8")
    moments = efterlikna.load_moments(vod)
    assert moments[0]["pieces"] == [(100.0, 110.0)]
    assert moments[-1]["pieces"] == [(600.0, 610.0), (640.0, 660.0)]
    chosen = efterlikna.choose(moments, 1, 7, 60, 1000.0)
    assert chosen[0]["own"] == (599.5, 661.5) and chosen[0]["keep"] == [(599.5, 610.0), (640.0, 661.5)]


def test_the_raw_clip_is_one_span_and_its_word_file_gets_the_pieces_to_keep(settings, vod) -> None:
    facit = vod / "viral" / "facit.yaml"
    data = yaml.safe_load(facit.read_text(encoding="utf-8"))
    data["moments"] = [{**moment(300, 360, 9000, "b"), "pieces": [[300, 310], [340, 360]]}]
    facit.write_text(yaml.safe_dump(data), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    _, finish = fake_steps(settings, log)

    def cut(picks, clip_dir):
        assert [(p.pick.start_offset_s, p.pick.end_offset_s) for p in picks] == [(299.5, 361.5)]
        (clip_dir / "clip_01_x.mp4").write_bytes(b"")
        (clip_dir / "clip_01_x.words.json").write_text(json.dumps({"words": [], "raw_size": 0}), encoding="utf-8")

    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    efterlikna.run(VOD, profile, settings, log=log, brain=FakeBrain({"headline": "x", "title": "y"}), cut=cut,
                   finish=finish)
    words = json.loads(next(settings.out_dir.glob(f"{VOD}/efterlikna/*/clip_01_x.words.json")).read_text())
    assert words == {"words": [], "raw_size": 0, "keep": [[0.0, 10.5], [40.5, 62.0]]}  # från råklippets start


def test_max_two_of_four_gives_the_two_with_most_views(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "Egen rubrik", "title": "Egen titel"}), log, max_n=2)
    clips = log.list()
    assert [(c["start_s"], c["end_s"]) for c in clips] == [(299.5, 311.5), (699.5, 711.5)]
    assert [c["note"] for c in clips] == ["Förebild: https://www.tiktok.com/@x/video/b (9000 visningar)",
                                          "Förebild: https://www.tiktok.com/@x/video/d (4000 visningar)"]
    assert "    obs: varm" in capsys.readouterr().out


def test_a_skipped_clip_does_not_move_the_notes(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "Egen rubrik", "title": "Egen titel"}), log, max_n=2, skip=1)
    clips = log.list()
    assert [(c["start_s"], c["note"]) for c in clips] == [
        (699.5, "Förebild: https://www.tiktok.com/@x/video/d (4000 visningar)")]
    assert "HOPPAR ÖVER clip_01_x.mp4" in capsys.readouterr().out


def test_picks_are_saved_before_cutting(settings, vod) -> None:
    def cut(picks, clip_dir):
        assert len(load_picks(clip_dir / "picks.json")) == 2
        raise RuntimeError("ffmpeg föll")

    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        efterlikna.run(VOD, profile, settings, log=ClipLog(settings.data_dir / "klipp.db"),
                       brain=FakeBrain({"headline": "x", "title": "y"}), cut=cut, max_n=2)


def test_overlapping_moments_become_one(settings, vod) -> None:
    facit = vod / "viral" / "facit.yaml"
    data = yaml.safe_load(facit.read_text(encoding="utf-8"))
    data["moments"].append(moment(305, 315, 100, "e"))  # samma del som b
    facit.write_text(yaml.safe_dump(data), encoding="utf-8")
    chosen = efterlikna.choose(efterlikna.load_moments(vod), 10, 7, 60, 1000.0)
    assert [m["url"].rsplit("/", 1)[1] for m in chosen] == ["b", "d", "a", "c"]


def test_overlap_is_judged_on_the_own_times() -> None:
    moments = [{"start": 100.0, "end": 102.0, "views": 9}, {"start": 103.0, "end": 105.0, "views": 5}]
    chosen = efterlikna.choose(moments, 5, 7, 60, 1000.0)  # egna tider 99,5-106,5 och 102,5-109,5 överlappar
    assert [(m["start"], m["own"]) for m in chosen] == [(100.0, (99.5, 106.5))]


def test_the_note_has_the_model_clips_url_and_the_headline_comes_from_haiku(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = FakeBrain({"headline": "she said ord300 ord301 twice", "title": "Egen titel"})
    run(settings, brain, log, max_n=1)
    clip = log.list()[0]
    assert clip["note"] == "Förebild: https://www.tiktok.com/@x/video/b (9000 visningar)"
    assert (clip["headline"], clip["title"]) == ("she said ord300 ord301 twice", "Egen titel")
    assert HEADLINE_RULES in brain.calls[0]["system"]
    assert [c["purpose"] for c in brain.calls] == ["efterlikna", "viralpoang"]  # rubriken, sedan viralpoängen
    assert "haiku" in brain.calls[0]["model"]
    assert "ord300" in str(brain.calls[0]["content"])  # transkriptet för momentet
    assert "Titel b" not in str(brain.calls[0]["content"]) + brain.calls[0]["system"]  # inte förebildens titel


def test_a_headline_with_a_quote_that_is_not_said_in_the_clip_is_not_used(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": 'she said "ord900 ord901" twice', "title": "her own good title"}), log,
        max_n=1)
    assert (log.list()[0]["headline"], log.list()[0]["title"]) == ("", "her own good title")


def _shown(settings) -> None:
    """Kampanjen visar rubriken i bilden. Timmys profil gör det inte."""
    from .test_ny_version import _hook_on

    _hook_on(settings)


def _headlines(*options: tuple) -> FakeBrain:
    keys = ("headline", "question", "answer")
    return FakeBrain({"headlines": [dict(zip(keys, o, strict=True)) for o in options], "title": "her own good title"})


def test_the_headline_that_opens_a_question_is_used(settings, vod) -> None:
    _shown(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = _headlines(("she said it all", "", "ord305"), ("why she said it", "Why?", "ord300 ord301"),
                       ("what she said next", "What?", "ord305 ord306"))
    run(settings, brain, log, max_n=1)
    assert log.list()[0]["headline"] == "what she said next"
    assert [c["purpose"] for c in brain.calls] == ["efterlikna", "viralpoang"]


def test_no_open_question_gives_one_new_try_and_then_a_warning_in_the_picks(settings, vod) -> None:
    _shown(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = _headlines(("she said it all", "", "ord305"))
    run(settings, brain, log, max_n=1)
    assert log.list()[0]["headline"] == "she said it all"
    assert [c["purpose"] for c in brain.calls] == ["efterlikna", "headline_question", "viralpoang"]
    (picks,) = (settings.out_dir / VOD).rglob("picks.json")
    assert "open a question" in json.loads(picks.read_text(encoding="utf-8"))[0]["pick"]["headline_warning"]


@pytest.mark.parametrize("in_a_format", [True, False])
def test_the_campaigns_layout_and_rules_reach_haiku_but_a_format_has_its_own_layout(settings, vod, monkeypatch,
                                                                                   in_a_format) -> None:
    """Ett format skär klippet i sitt eget bildläge och kapar en lång rubrik. Då gäller de korta reglerna."""
    _shown(settings)
    config = (PAKET / "config.timmy.yaml").read_text(encoding="utf-8")
    config = re.sub(r"(?m)^  mode: \w+", "  mode: split", config).replace("\nllm:\n", "\nllm:\n  instructions: Say Bodycam.\n")
    (settings.root / "config.timmy.yaml").write_text(config, encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = _headlines(("What she said to her BROTHER in the old car 😳", "What?", "ord305"),
                       ("what she said next", "What?", "ord305"))
    cut, finish = fake_steps(settings, log)
    if not in_a_format:
        monkeypatch.setattr(efterlikna, "_default_cut", lambda *a: cut)
    efterlikna.run(VOD, load_profile("skiimasktimmy", settings.profiles_dir), settings, log=log, brain=brain,
                   cut=cut if in_a_format else None, finish=finish, max_n=1)
    system = brain.calls[0]["system"]
    assert (SPLIT_HEADLINE_RULES in system) is not in_a_format and "Say Bodycam." in system
    assert (log.list()[0]["headline"] == "what she said next") is in_a_format


def test_a_title_with_problems_is_not_used_either(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": 'she said "ord900 ord901" twice', "title": 'he said "ord902" again'}),
        log, max_n=1)
    assert (log.list()[0]["headline"], log.list()[0]["title"][:6]) == ("", "Ord300")  # reserven: repliken
    out = capsys.readouterr().out
    assert "klarade rubrikkontrollen" in out and "förebildens titel" not in out


def test_without_budget_a_line_from_the_transcript_is_the_headline(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain(error=BudgetExceeded("slut")), log, max_n=1)
    clip = log.list()[0]
    assert clip["title"].startswith("Ord300 ord301")
    assert clip["title"] != "Titel b"


def test_the_model_clips_title_is_never_used_as_it_is(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "titel b", "title": "Titel b"}), log, max_n=1)
    assert log.list()[0]["title"].startswith("Ord300")


def test_a_headline_that_contains_the_model_clips_title_is_not_used(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "Wow, TITEL B!", "title": "Egen titel"}), log, max_n=1)
    assert (log.list()[0]["headline"], log.list()[0]["title"][:6]) == ("", "Ord300")


def test_a_spoken_line_that_is_the_model_clips_title_becomes_moment(settings, vod) -> None:
    facit = vod / "viral" / "facit.yaml"
    data = yaml.safe_load(facit.read_text(encoding="utf-8"))
    data["moments"] = [{**moment(300, 310, 9000, "b"), "note": "ord300 ord301 (9000 visningar) https://x/b"}]
    facit.write_text(yaml.safe_dump(data), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain(error=BudgetExceeded("slut")), log, max_n=1)
    assert log.list()[0]["title"] == "Moment 0:04:59"


def test_dry_run_calls_no_brain_and_writes_nothing(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = FakeBrain({"headline": "x", "title": "y"})
    assert run(settings, brain, log, max_n=2, dry_run=True) == 0
    shown = capsys.readouterr().out
    assert "video/b" in shown and "video/d" in shown and "video/a" not in shown
    assert brain.calls == [] and log.list() == []
    assert not (settings.out_dir / VOD).exists()


def already_cut(log: ClipLog) -> None:
    """b (flest visningar) är redan klippt: samma egna tider som efterlikna ger b."""
    log.add(vod_id=VOD, profile="skiimasktimmy", file="gammalt.mp4", title="Gammalt", caption="",
            start_s=299.5, end_s=311.5)


def test_max_counts_only_moments_that_are_not_already_cut(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    already_cut(log)
    run(settings, FakeBrain({"headline": "Egen rubrik", "title": "Egen titel"}), log, max_n=2)
    new = [c for c in log.list() if c["file"] != "gammalt.mp4"]
    assert sorted(c["start_s"] for c in new) == [99.5, 699.5]  # d och a, inte bara d
    shown = capsys.readouterr().out
    assert "video/b" in shown and "HOPPAR ÖVER: samma del av VOD:en är redan klippt" in shown


def test_dry_run_counts_the_same_way(settings, vod, capsys) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    already_cut(log)
    run(settings, FakeBrain({"headline": "x", "title": "y"}), log, max_n=2, dry_run=True)
    shown = capsys.readouterr().out
    assert "HOPPAR ÖVER" in shown and "video/a" in shown and "video/c" not in shown
    assert "Provkörning: 2 klipp skulle göras." in shown


def test_max_zero_gives_no_clips(settings, vod) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = FakeBrain({"headline": "x", "title": "y"})
    run(settings, brain, log, max_n=0)
    assert log.list() == [] and brain.calls == []


def test_without_facit_the_error_says_to_run_viral_first(settings) -> None:
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    with pytest.raises(SystemExit, match=f"python -m campaign viral vod {VOD} <källor>"):
        efterlikna.run(VOD, profile, settings, dry_run=True)


def test_a_quote_from_the_cut_middle_is_not_said_in_the_clip(settings, vod) -> None:
    """Radiofallet: förebilden har bitarna 100–105 och 140–150, så 105–140 kapas bort. Ett citat därifrån
    (\"ord120 ord121\") hörs inte i klippet och ska underkännas, och Haiku ska bara få orden i bitarna."""
    path = vod / "viral" / "facit.yaml"
    m = {**moment(100, 150, 9000, "radio"), "pieces": [[100.0, 105.0], [140.0, 150.0]]}
    path.write_text(yaml.safe_dump({"vod": VOD, "moments": [m]}), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = FakeBrain({"headline": 'she said "ord120 ord121" twice', "title": "her own good title"})
    run(settings, brain, log, max_n=1)
    assert (log.list()[0]["headline"], log.list()[0]["title"]) == ("", "her own good title")
    content = str(brain.calls[0]["content"])
    assert "ord100" in content and "ord145" in content and "ord120" not in content


def test_without_haiku_the_spoken_line_comes_only_from_the_pieces(settings, vod) -> None:
    """Reservvägen: utan Haiku blir en replik ur transkriptet titeln. Bitarna är 99,5–102 och 140–151,5, så
    repliken får bara ord100 och ord101, inte ord102 och framåt ur den kapade mitten."""
    path = vod / "viral" / "facit.yaml"
    m = {**moment(100, 150, 9000, "radio"), "pieces": [[100.0, 102.0], [140.0, 150.0]]}
    path.write_text(yaml.safe_dump({"vod": VOD, "moments": [m]}), encoding="utf-8")
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain(error=BudgetExceeded("slut")), log, max_n=1)
    title = log.list()[0]["title"]
    assert title.startswith("Ord100 ord101") and "ord102" not in title and "ord120" not in title


def test_each_clip_gets_a_viral_score_or_none_when_it_is_missing(settings, vod, monkeypatch) -> None:
    """Efter finish får varje klipp viralpoängen (viralpoang.grade). Saknas den blir score None, inte valets 0."""
    from campaign import viralpoang

    seen = []

    def grade(clip, brain, settings_):
        seen.append(clip)
        if clip["start_s"] > 600:  # momentet vid 700 s: inget betyg
            raise ValueError("inget sägs i klippet")
        return {"score": 73, "subscores": {"hook": 20, "engagement": 18, "value": 17, "shareability": 18}}

    monkeypatch.setattr(viralpoang, "grade", grade)
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "", "title": "Egen titel"}), log, max_n=2)
    clips = {c["start_s"] < 600: c for c in log.list()}
    assert clips[True]["score"] == 73 and clips[True]["subscores"]["hook"] == 20
    assert clips[False]["score"] is None
    assert {c["vod_id"] for c in seen} == {VOD} and all(c["title"] for c in seen)


def test_a_network_error_or_no_key_gives_no_score_and_the_run_goes_on(settings, vod, monkeypatch, capsys) -> None:
    """Ett nätverksfel från Claude (här ConnectionError) får inte stoppa körningen: alla klipp får sin anteckning
    och score None. Utan Claude-nyckel blir score också None, utan anrop."""
    from campaign import viralpoang

    def down(clip, brain, settings_):
        raise ConnectionError("nätet är nere")

    monkeypatch.setattr(viralpoang, "grade", down)
    log = ClipLog(settings.data_dir / "klipp.db")
    run(settings, FakeBrain({"headline": "", "title": "Egen titel"}), log, max_n=2)
    assert [(c["score"], bool(c["note"])) for c in log.list()] == [(None, True), (None, True)]
    assert "Råklippen ligger i" in capsys.readouterr().out
    no_key = FakeBrain({"headline": "", "title": "x"})
    no_key.available = False
    log2 = ClipLog(settings.data_dir / "klipp2.db")
    run(settings, no_key, log2, max_n=1)
    assert log2.list()[0]["score"] is None and no_key.calls == []
