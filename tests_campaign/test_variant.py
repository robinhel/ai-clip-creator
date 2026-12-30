"""Varianter: samma ögonblick med egen start, eget slut, egna bitar i mitten, egen hook och egen rubrik. Utan konto
och utan krav på godkänt klipp. Ingen riktig Claude."""

from __future__ import annotations

import pytest

from campaign import editor, versions
from campaign.brain import Brain
from campaign.profile import load_profile

from .conftest import FakeClient, needs_ffmpeg, needs_subtitles, set_profile
from .test_ny_version import _make, vclip  # noqa: F401

GOOD = {"start": 0.4, "end": 6.8, "cuts": [[2.7, 5.8]],
        "headlines": [{"headline": "Nobody saw that coming", "question": "What happened?", "answer": "wow"}],
        "title": "Wild bodycam moment"}


def _claude(monkeypatch, answer: dict) -> FakeClient:
    from campaign import variant

    fake = FakeClient(answer)
    monkeypatch.setattr(variant, "Brain", lambda settings, budget: Brain(settings, budget, client=fake))
    return fake


def _spy_prepare(monkeypatch) -> list:
    seen: list = []
    real = versions.prepare

    def spy(src, data, in_s, out_s, profile, ass):
        seen.append({"data": data, "in_s": in_s, "out_s": out_s})
        return real(src, data, in_s, out_s, profile, ass)

    monkeypatch.setattr(versions, "prepare", spy)
    return seen


def _profile(settings):
    return load_profile("skiimasktimmy", settings.profiles_dir)


WORDS = [{"start": 0.5, "end": 0.9, "word": "Bro,"}, {"start": 4.0, "end": 4.2, "word": "cut"},
         {"start": 4.3, "end": 4.5, "word": "away"}, {"start": 6.0, "end": 6.5, "word": "wow"},
         {"start": 7.5, "end": 7.7, "word": "too"}, {"start": 7.8, "end": 8.0, "word": "late"}]


def _cut(settings, monkeypatch, answer, siblings=(), **kwargs):
    from campaign import variant

    _claude(monkeypatch, answer)
    return variant.suggest_cut(settings, _profile(settings), WORDS, (0.0, 10.0), list(siblings), 10.0,
                               **kwargs)


def test_a_good_answer_is_kept(settings, monkeypatch) -> None:
    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    cut = _cut(settings, monkeypatch, GOOD)
    assert (cut["start"], cut["end"], cut["cuts"]) == (0.4, 6.8, [[2.7, 5.8]])
    assert cut["title"] == "Wild bodycam moment"


@pytest.mark.parametrize("answer", [
    {"start": -5, "end": 50, "cuts": []},  # utanför råklippet
    {"start": 0.0, "end": 10.0, "cuts": []},  # samma som originalet
    {"start": 0.4, "end": 6.8, "cuts": [[1, 1.5], [2, 2.5], [3, 3.5]]},  # tre bitar
    {"start": 0.4, "end": 6.8, "cuts": [[1, 5.5]]},  # för kort efter bitarna
    {"start": 0.4, "end": 6.8, "cuts": [[5, 9]]},  # biten går utanför klippet
    {"start": "x"},  # trasigt svar
])
def test_a_bad_answer_gives_a_simple_own_cut(settings, monkeypatch, answer) -> None:
    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    cut = _cut(settings, monkeypatch, answer)
    assert 0.0 <= cut["start"] < cut["end"] <= 10.0 and cut["cuts"] == []
    assert 3 <= cut["end"] - cut["start"] <= 60
    assert abs(cut["start"] - 0.0) >= versions.NEW_START_S or abs(cut["end"] - 10.0) >= versions.NEW_START_S


def test_the_campaigns_rules_follow_with_both_questions(settings, monkeypatch) -> None:
    """Första frågan och det nya försöket får kampanjens regler, och hookarna som redan finns."""
    from campaign import variant

    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    monkeypatch.setattr(variant.fraga, "campaign_rules", lambda *a: "Say Bodycam.")
    fake = _claude(monkeypatch, {**GOOD, "headlines": [{"headline": "wow", "question": "", "answer": ""}]})
    variant.suggest_cut(settings, _profile(settings), WORDS, (0.0, 10.0), [], 10.0, fits=lambda text: True,
                        hooks=["No way"])
    assert len(fake.messages.calls) == 2
    assert all("Say Bodycam." in str(call["system"]) and "No way" in str(call) for call in fake.messages.calls)


def test_a_cut_like_a_sibling_gives_another_cut(settings, monkeypatch) -> None:
    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    cut = _cut(settings, monkeypatch, GOOD, siblings=[(0.5, 7.0)])
    assert (cut["start"], cut["end"]) != (0.4, 6.8)
    for start, end in ((0.0, 10.0), (0.5, 7.0)):
        assert abs(cut["start"] - start) >= versions.NEW_START_S or abs(cut["end"] - end) >= versions.NEW_START_S


@pytest.mark.parametrize("quote, warning", [
    ("wow", False),  # 6,0 s i källan är 2,5 s in i varianten: 0,4-2,7 och 5,8-6,8
    ("Bro", True),  # 0,1 s in: i första sekunden
    ("cut away", True),  # i den bortklippta biten
    ("too late", True),  # efter slutet
])
def test_the_answer_must_be_heard_in_the_variant(settings, monkeypatch, quote, warning) -> None:
    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    answer = {**GOOD, "headlines": [{**GOOD["headlines"][0], "answer": quote}]}
    cut = _cut(settings, monkeypatch, answer, fits=lambda text: True)
    assert cut["hook"] == "Nobody saw that coming" and bool(cut["hook_warning"]) is warning


def test_a_used_hook_gives_the_originals_without_a_warning(settings, monkeypatch) -> None:
    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    cut = _cut(settings, monkeypatch, GOOD, fits=lambda text: True, hooks=["nobody SAW that coming"])
    assert (cut["hook"], cut["hook_warning"]) == (None, "")


def test_split_lets_the_hook_be_a_sentence(settings, monkeypatch) -> None:
    set_profile(settings, clip={"min_seconds": 3, "max_seconds": 60})
    long = "Bodycam shows what he was HIDING behind the door 😳"
    answer = {**GOOD, "headlines": [{**GOOD["headlines"][0], "headline": long}]}
    assert _cut(settings, monkeypatch, answer, fits=lambda text: True)["hook"] is None
    assert _cut(settings, monkeypatch, answer, fits=lambda text: True, frame="split")["hook"] == long


@needs_subtitles
def test_a_variant_needs_no_account_and_no_approved_clip(vclip, settings, monkeypatch) -> None:  # noqa: F811
    _, log, clip_id = vclip
    set_profile(settings, accounts={"tiktok": ["openA"]})  # ett konto räcker
    log.update(clip_id, status="renderad", start_s=100.0, end_s=110.0)  # råklippet 0-10 s är 100-110 s i VOD:en
    _claude(monkeypatch, GOOD)
    seen = _spy_prepare(monkeypatch)
    new_id = versions.variant(settings, log, clip_id)
    clip = log.get(new_id)
    assert clip["version_of"] == clip_id and clip["status"] in ("renderad", "underkand")
    assert clip["title"] == "Wild bodycam moment" and clip["headline"] == "Nobody saw that coming"
    assert (seen[-1]["in_s"], seen[-1]["out_s"]) == (0.4, 6.8)
    assert seen[-1]["data"]["keep"] == [[0.4, 2.7], [5.8, 6.8]]  # högst 2 bortklippta bitar, som efterlikna
    assert seen[-1]["data"].get("hook") is None  # ny start: ingen cold open
    original = log.get(clip_id)
    assert clip["start_s"] == pytest.approx(original["start_s"] + 0.4)
    assert clip["end_s"] == pytest.approx(original["end_s"] - 3.2)


@needs_subtitles
def test_a_bad_answer_still_gives_a_variant(vclip, settings, monkeypatch) -> None:  # noqa: F811
    _, log, clip_id = vclip
    _claude(monkeypatch, {"start": 99, "end": 100, "cuts": [], "headlines": [], "title": ""})
    seen = _spy_prepare(monkeypatch)
    new_id = versions.variant(settings, log, clip_id)
    assert log.get(new_id)["version_of"] == clip_id
    assert "keep" not in seen[-1]["data"] or not seen[-1]["data"]["keep"]
    assert (seen[-1]["in_s"], seen[-1]["out_s"]) != (0.0, 10.0)


@needs_ffmpeg
def test_a_clip_without_a_word_file_gets_no_variant(vclip, settings) -> None:  # noqa: F811
    from campaign import subtitles

    from .test_ny_version import RAW

    _, log, clip_id = vclip
    subtitles.words_path(settings.out_dir / "123" / RAW).unlink()
    with pytest.raises(versions.VersionError):
        versions.variant(settings, log, clip_id)


@needs_subtitles
def test_make_still_needs_an_approved_clip(vclip) -> None:  # noqa: F811
    client, log, clip_id = vclip
    log.update(clip_id, status="renderad")
    assert _make(client, clip_id).status_code == 400


def _variants(client, clip_id, n):
    return client.post(f"/campaign/clips/{clip_id}/variants", json={"n": n})


@needs_subtitles
def test_the_route_makes_n_variants_in_the_background(vclip, monkeypatch) -> None:  # noqa: F811
    client, log, clip_id = vclip
    log.update(clip_id, start_s=100.0, end_s=110.0)  # syskonens snitt räknas ur VOD-tiderna
    _claude(monkeypatch, {"start": 99})  # dåligt svar: egna snitt, olika för varje variant
    answer = _variants(client, clip_id, 2)
    assert (answer.status_code, answer.json()) == (202, {"started": True, "n": 2})
    made = [c for c in log.list() if c["version_of"] == clip_id]
    assert len(made) == 2
    assert (made[0]["start_s"], made[0]["end_s"]) != (made[1]["start_s"], made[1]["end_s"])
    assert not editor.lock.locked()


@needs_ffmpeg
def test_the_route_refuses_unknown_clips_wrong_n_and_a_running_job(vclip) -> None:  # noqa: F811
    from campaign import versions_api

    client, _, clip_id = vclip
    assert _variants(client, 9999, 1).status_code == 404
    assert _variants(client, clip_id, 0).status_code == 422
    assert _variants(client, clip_id, 4).status_code == 422
    assert versions_api._variant_job.acquire(blocking=False)
    try:
        assert _variants(client, clip_id, 1).status_code == 409
    finally:
        versions_api._variant_job.release()


# ---------- fixrunda 1 ----------


@needs_ffmpeg
def test_an_unexpected_error_before_the_job_releases_the_lock(vclip, monkeypatch) -> None:  # noqa: F811  F2
    from campaign import versions_api

    client, _, clip_id = vclip

    def broken(*args, **kwargs):
        raise RuntimeError("probe")

    monkeypatch.setattr(versions, "_ready", broken)
    with pytest.raises(RuntimeError):
        _variants(client, clip_id, 1)
    assert not versions_api._variant_job.locked()


def test_the_job_stops_when_a_project_starts(settings, monkeypatch) -> None:  # F3
    from types import SimpleNamespace

    from campaign import versions_api

    made: list = []
    monkeypatch.setattr(versions, "variant", lambda settings, log, clip_id: made.append(clip_id))
    app = SimpleNamespace(state=SimpleNamespace(active_run_id=4))
    assert versions_api._variant_job.acquire(blocking=False)
    versions_api._make_variants(settings, 1, 2, app)
    assert made == [] and not versions_api._variant_job.locked() and not editor.lock.locked()


def test_the_length_counts_only_the_originals_pieces(settings) -> None:  # F13
    from campaign import variant

    set_profile(settings, clip={"min_seconds": 5, "max_seconds": 60})
    answer = {"start": 0.0, "end": 8.0, "cuts": []}
    keep = [[0.0, 2.0], [6.0, 8.0]]  # originalet hoppar över 2-6: bara 4 s blir kvar
    assert variant._checked(answer, _profile(settings), [(3.0, 9.5)], 10.0) is not None
    assert variant._checked(answer, _profile(settings), [(3.0, 9.5)], 10.0, keep) is None


# ---------- etapp 2: YouTube-varianten följer title_hashtags ----------


def _suggest_youtube(settings, monkeypatch, caption_rules: dict | None) -> dict:
    from campaign import variant
    from campaign.cliplog import ClipLog

    if caption_rules is not None:
        set_profile(settings, caption={**_profile(settings).raw["caption"], **caption_rules})
    _claude(monkeypatch, {"title": "Timmy reads the lobby"})
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(1, "v", "skiimasktimmy", "Bodycam")
    clip = log.get(log.add(vod_id="v", profile="skiimasktimmy", file="x.mp4", title="Old", caption="",
                              status="godkand"))
    clip["tags"] = ["lobby"]
    return variant.suggest(settings, clip, "youtube", "UC2")


def test_a_youtube_variant_without_title_hashtags_is_as_before(settings, monkeypatch) -> None:
    body = _suggest_youtube(settings, monkeypatch, None)
    assert body["title"] == "Timmy reads the lobby" and body["description"] == body["caption"]


def test_a_youtube_variant_with_title_hashtags_follows_the_same_rule(settings, monkeypatch) -> None:
    body = _suggest_youtube(settings, monkeypatch, {"title_hashtags": 5})
    assert body["title"] == "Timmy reads the lobby #skiimasktimmy #twitchclips #fps #gaming #lobby #Shorts"
    assert body["description"] == body["title"] + "\ntwitch.tv/skiimasktimmy"
    assert body["caption"].startswith("Timmy reads the lobby")  # captionen för andra plattformar är som förut
