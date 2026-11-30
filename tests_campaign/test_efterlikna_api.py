"""Efterlikna i ett format från appen: listan med format, starten som bakgrundsjobb och läget efteråt.
efterlikna.run och formatrenders steg är låtsasfunktioner här, så inget klipps och inget går mot nätet eller Claude.

formatrender.blocked styrs av fixturen `steps`, så att testerna inte beror på vilka format kampanjen tillåter.
Run.uncut sätts av låtsas-efterlikna, som make_cut gör när ett val inte går att skära."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from campaign import efterlikna, formatjobb, formatmall, formatrender, taste_api

from .test_viral_api import BASE, client, fake  # noqa: F401  (fixtures)
from .test_viralformat import broken_mall  # noqa: F401  (fixture)

VOD = "123456789"
FORMAT = "rubrik-over-bilden"  # en av mallarna i format/
MADE = [{"id": 1, "file": "clip_01_a.mp4", "problems": []},
        {"id": 2, "file": "clip_02_b.mp4", "problems": ["The caption lacks the hashtag."]},
        {"file": "clip_03_c.mp4", "skipped": "already in the clip log"}]
TITLE = formatmall.load(FORMAT).title  # formatets namn som appen visar det, till exempel i listan
RUNNING = {"vod_id": VOD, "format": FORMAT, "title": TITLE, "state": "running", "made": 0, "uncut": 0,
           "error": None}


@pytest.fixture
def vod(settings) -> None:
    """VOD:en finns på disken, med transkript och virala moment."""
    folder = settings.work_dir / VOD
    (folder / "viral").mkdir(parents=True)
    for name in (f"{VOD}.mp4", "transcript.json", "viral/facit.yaml"):
        (folder / name).write_text("", encoding="utf-8")


@pytest.fixture
def steps(settings, vod, monkeypatch) -> SimpleNamespace:
    """Låtsas-efterlikna. `run` är det efterlikna.run fick, `cut` och `finish` mallen och körningen som stegen
    byggdes med, och `during` appens läge medan jobbet körs. `uncut`, `blocked` och `stop` styr hur det går."""
    seen = SimpleNamespace(run=None, cut=None, finish=None, during=None, uncut=1, blocked=None, stop=None)

    def run(vod_id, profile, settings, **how) -> int:
        seen.run = {"vod_id": vod_id, "profile": profile.name, **how}
        seen.during = deepcopy(taste_api.get_taste(profile.name, settings))  # läget just nu, inte en referens
        if seen.stop:
            raise seen.stop
        seen.cut[1].uncut = seen.uncut  # som make_cut räknar valen som inte gick att skära
        how["finish"]("123456789/efterlikna")
        return 0

    def make_cut(mall, job):
        seen.cut = (mall, job)
        return "cut"

    def make_finish(mall, job):
        seen.finish = (mall, job)

        def finish(subdir):
            job.made += sum("id" in result for result in MADE)  # som make_finish räknar klippen i klipploggen
            return MADE

        return finish

    monkeypatch.setattr(efterlikna, "run", run)
    monkeypatch.setattr(formatjobb, "make_cut", make_cut)
    monkeypatch.setattr(formatjobb, "make_finish", make_finish)
    monkeypatch.setattr(formatrender, "blocked", lambda mall, profile: seen.blocked)
    return seen


def start(client, **body):  # noqa: F811
    return client.post(f"{BASE}/efterlikna", json={"vod_id": VOD, "format": FORMAT, **body})


def test_the_formats_are_listed_for_the_campaign(client, steps) -> None:  # noqa: F811
    steps.blocked = "Kampanjen tillåter ingen rubrik."
    formats = client.get(f"{BASE}/formats").json()
    assert [f["name"] for f in formats] == [mall.name for mall in formatmall.all_malls()]
    assert FORMAT in [f["name"] for f in formats]
    assert all(f["title"] and f["blocked"] is True for f in formats)

    steps.blocked = None
    assert [f["blocked"] for f in client.get(f"{BASE}/formats").json()] == [False] * len(formats)


def test_start_runs_efterlikna_in_the_format_as_a_background_job(client, steps) -> None:  # noqa: F811
    response = start(client)
    assert response.status_code == 202 and response.json()["running"] is True
    # appen visar det nya jobbet direkt, inte det förra tills nästa GET
    assert response.json()["efterlikna"] == RUNNING

    run = steps.run
    assert (run["vod_id"], run["profile"], run["max_n"], run["cut"]) == (VOD, "skiimasktimmy", 5, "cut")
    assert run["brain"] is not None and "dry_run" not in run
    for mall, job in (steps.cut, steps.finish):
        assert mall == formatmall.load(FORMAT)
        assert (job.vod_id, job.profile.name) == (VOD, "skiimasktimmy")
        assert job.log is run["log"]  # klippen hamnar i samma klipplogg som efterlikna.run skriver förebilden i


def test_the_status_says_running_and_then_done_with_made_and_uncut(client, steps) -> None:  # noqa: F811
    assert client.get(f"{BASE}/taste").json()["efterlikna"] is None  # inget jobb har körts
    start(client)

    during = steps.during
    assert during["running"] is True
    assert during["efterlikna"] == RUNNING
    after = client.get(f"{BASE}/taste").json()
    assert (after["running"], after["error"]) == (False, None)
    # två av tre råklipp blev klipp i klipploggen, och ett val gick inte att skära
    assert after["efterlikna"] == {**RUNNING, "state": "done", "made": 2, "uncut": 1}


def test_the_status_has_the_title_the_list_shows_for_the_format(client, steps) -> None:  # noqa: F811
    listed = {f["name"]: f["title"] for f in client.get(f"{BASE}/formats").json()}
    assert listed[FORMAT] != FORMAT  # titeln är inte filens namn

    assert start(client).json()["efterlikna"]["title"] == listed[FORMAT]
    assert client.get(f"{BASE}/taste").json()["efterlikna"]["title"] == listed[FORMAT]


@pytest.mark.parametrize(("sent", "game"), [({"game": "Arc Raiders"}, "Arc Raiders"), ({"game": "  Arc Raiders "}, "Arc Raiders"),
                                            ({}, None), ({"game": None}, None), ({"game": "   "}, None)])
def test_the_game_is_passed_on_like_game_in_the_terminal(client, steps, sent, game) -> None:  # noqa: F811
    assert start(client, **sent).status_code == 202

    assert steps.run["game"] == game  # till efterlikna.run, som --game
    assert steps.cut[1].game == game and steps.finish[1].game == game  # och till körningen, för captionens hashtag


def test_a_game_name_that_is_too_long_is_refused(client, steps) -> None:  # noqa: F811
    assert start(client, game="x" * 81).status_code == 422
    assert steps.run is None


def test_max_clips_is_passed_on_and_must_be_at_least_one(client, steps) -> None:  # noqa: F811
    assert start(client, max=2).status_code == 202
    assert steps.run["max_n"] == 2
    steps.run = None
    assert start(client, max=0).status_code == 422
    assert steps.run is None


def test_a_second_start_while_a_job_runs_is_409(client, steps) -> None:  # noqa: F811
    taste_api.JOBS["skiimasktimmy"] = {"running": True, "error": None}
    response = start(client)
    assert response.status_code == 409 and "already running" in response.json()["detail"]
    assert steps.run is None


@pytest.mark.parametrize("name", ["finns-inte", "../hemlig"])
def test_an_unknown_format_is_400_and_lists_the_formats(client, steps, name) -> None:  # noqa: F811
    response = start(client, format=name)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert name in detail
    for mall in formatmall.all_malls():
        assert mall.name in detail
    assert steps.run is None and taste_api.JOBS == {}


def test_an_unknown_format_is_400_also_when_another_mall_is_broken(client, steps, broken_mall) -> None:  # noqa: F811
    response = start(client, format="finns-inte")
    assert response.status_code == 400  # inte 500 från den trasiga mallen
    assert FORMAT in response.json()["detail"]


def test_a_broken_mall_is_left_out_of_the_formats_and_the_others_are_listed(client, steps, tmp_path,  # noqa: F811
                                                                           monkeypatch) -> None:
    folder = tmp_path / formatmall.FOLDER
    folder.mkdir()
    (folder / f"{FORMAT}.yaml").write_bytes((formatmall.REPO / formatmall.FOLDER / f"{FORMAT}.yaml").read_bytes())
    (folder / "a-trasig.yaml").write_text("title: [", encoding="utf-8")
    monkeypatch.setattr(formatmall, "REPO", tmp_path)

    response = client.get(f"{BASE}/formats")

    assert response.status_code == 200  # inte 500 från den trasiga mallen
    assert [f["name"] for f in response.json()] == [FORMAT]


def test_a_mall_with_a_field_that_is_not_a_number_is_left_out_of_the_formats(client, steps,  # noqa: F811
                                                                             tmp_path, monkeypatch) -> None:
    folder = tmp_path / formatmall.FOLDER
    folder.mkdir()
    real = formatmall.REPO / formatmall.FOLDER
    (folder / f"{FORMAT}.yaml").write_bytes((real / f"{FORMAT}.yaml").read_bytes())
    text = (real / "ett-ord-i-taget.yaml").read_text(encoding="utf-8")
    (folder / "ett-ord-i-taget.yaml").write_text(text.replace("words_per_chunk: 1", "words_per_chunk: two"),
                                                 encoding="utf-8")
    monkeypatch.setattr(formatmall, "REPO", tmp_path)

    response = client.get(f"{BASE}/formats")

    assert response.status_code == 200
    assert [f["name"] for f in response.json()] == [FORMAT]


def test_a_blocked_format_is_400_before_the_job_starts(client, steps) -> None:  # noqa: F811
    steps.blocked = "Mallen kräver en rubrik, och kampanjen tillåter ingen."
    response = start(client)
    assert response.status_code == 400
    # formatet heter som i listan (titeln), inte som filen
    assert f"The format {TITLE} " in response.json()["detail"] and "headline" in response.json()["detail"]
    assert steps.run is None and taste_api.JOBS == {}
    assert client.get(f"{BASE}/taste").json()["efterlikna"] is None


@pytest.mark.parametrize("missing", ["viral/facit.yaml", "transcript.json", f"{VOD}.mp4"])
def test_a_vod_that_is_not_ready_is_400_and_starts_no_job(client, steps, settings, missing) -> None:  # noqa: F811
    (settings.work_dir / VOD / missing).unlink()
    response = start(client)
    assert response.status_code == 400 and missing.split("/")[-1] in response.json()["detail"]
    assert steps.run is None and taste_api.JOBS == {}


@pytest.mark.parametrize("vod_id", ["", "../123", "a b", "1" * 81])
def test_a_vod_id_that_is_not_a_plain_name_is_refused(client, steps, vod_id) -> None:  # noqa: F811
    assert start(client, vod_id=vod_id).status_code == 422
    assert steps.run is None


@pytest.mark.parametrize("stop", [SystemExit("work/123456789/transcript.json saknas."), RuntimeError("ffmpeg dog")])
def test_a_job_that_stops_is_an_error_and_not_left_running(client, steps, stop) -> None:  # noqa: F811
    steps.stop = stop
    assert start(client).status_code == 202
    after = client.get(f"{BASE}/taste").json()
    # felet står på efterlikna-jobbet, inte som smakjobbets fel: appen visar det under knappen det hör till
    assert (after["running"], after["error"]) == (False, None)
    assert after["efterlikna"] == {**RUNNING, "state": "error", "error": str(stop)}
    assert start(client, max=1).status_code == 202  # ett nytt jobb får starta efter felet


def test_starting_needs_the_api_key_and_the_campaign(client, steps, monkeypatch) -> None:  # noqa: F811
    assert client.post("/campaign/profiles/finns_inte/efterlikna",
                       json={"vod_id": VOD, "format": FORMAT}).status_code == 404
    assert client.get("/campaign/profiles/finns_inte/formats").status_code == 404
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    assert start(client).status_code == 401
    assert client.get(f"{BASE}/formats").status_code == 200
    assert steps.run is None
