"""POST /campaign/runs/{id}/short-clips, jobbet campaign.montage.run_job, MCP-verktyget make_short_clips och
kommandot short-clips. Inga riktiga klipp: montage.make byts mot en falsk."""

from __future__ import annotations

import pytest

from campaign import api, cli, mcp_server, montage
from campaign.cliplog import ClipLog

from .test_api import client  # noqa: F401  (fixture)
from .test_mcp_server import _call, _tools, app  # noqa: F401  (fixtures)
from .test_natt_lage import _run, _status

VOD = "tjr1"


@pytest.fixture
def run_id(settings) -> int:
    run_id = _run("done", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(run_id, VOD, "skiimasktimmy", None)
    return run_id


def test_the_job_starts_in_the_background(client, run_id, monkeypatch) -> None:  # noqa: F811
    started = []
    monkeypatch.setattr(api, "short_clips_job", lambda *a, **k: started.append(a))
    response = client.post(f"/campaign/runs/{run_id}/short-clips")
    assert (response.status_code, response.json()) == (202, {"started": True})
    assert started and started[0][:3] == (run_id, VOD, "skiimasktimmy")
    assert client.app.state.active_run_id == run_id  # låset hålls tills jobbet släpper det


def test_409_while_a_project_is_running(client, run_id, monkeypatch) -> None:  # noqa: F811
    started = []
    monkeypatch.setattr(api, "short_clips_job", lambda *a, **k: started.append(a))
    client.app.state.active_run_id = 99
    response = client.post(f"/campaign/runs/{run_id}/short-clips")
    assert response.status_code == 409 and started == []
    assert client.app.state.active_run_id == 99


def test_a_failed_project_and_an_unknown_one_are_refused(client, settings) -> None:  # noqa: F811
    failed = _run("failed", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(failed, VOD, "skiimasktimmy", None)
    assert client.post(f"/campaign/runs/{failed}/short-clips").status_code == 400
    assert client.post("/campaign/runs/999/short-clips").status_code == 404
    assert client.app.state.active_run_id is None


def test_an_error_in_the_job_leaves_the_project_as_it_was(
    client,  # noqa: F811
    settings,
    run_id,
    monkeypatch,
) -> None:  # noqa: F811
    def broken(*a, **k):
        raise RuntimeError("ffmpeg broke")

    monkeypatch.setattr(montage, "make", broken)
    client.app.state.active_run_id = run_id
    montage.run_job(run_id, VOD, "skiimasktimmy", None, settings, app=client.app)
    status, error = _status(run_id)
    assert (status, error) == ("done", None)
    run = client.get(f"/campaign/runs/{run_id}").json()
    assert "ffmpeg broke" in run["message"]
    assert client.app.state.active_run_id is None


def test_the_job_tells_how_many_clips_it_made(client, settings, run_id, monkeypatch) -> None:  # noqa: F811
    seen = []

    def fake(vod_id, profile, settings, **kwargs):
        seen.append((vod_id, profile.name))
        kwargs["say"]("Making short clip 1 of 2")
        return [{"id": 1, "problems": []}, {"skipped": "already clipped"}]

    monkeypatch.setattr(montage, "make", fake)
    montage.run_job(run_id, VOD, "skiimasktimmy", None, settings)
    assert seen == [(VOD, "skiimasktimmy")]
    run = client.get(f"/campaign/runs/{run_id}").json()
    assert run["status"] == "done" and run["message"].startswith("1 short clip was made")


def test_the_mcp_tool_calls_the_endpoint_and_says_it_costs(app) -> None:  # noqa: F811
    result = _call("make_short_clips", {"run_id": 8})
    assert not result.is_error, result.content
    request = app.requests[-1]
    assert (request.method, request.url.path) == ("POST", "/campaign/runs/8/short-clips")
    assert _tools()["make_short_clips"].description.startswith("Costs money")


def test_the_command_calls_the_endpoint(app, capsys) -> None:  # noqa: F811
    assert cli.main(["short-clips", "8"]) == 0
    assert app.requests[-1].url.path == "/campaign/runs/8/short-clips"
    app.answer = mcp_server.httpx.Response(409, json={"detail": "A project is running."})
    assert cli.main(["short-clips", "8"]) == 1
    assert "A project is running." in capsys.readouterr().err


# Fixrunda 3


def test_the_run_shows_the_job_while_it_runs(client, settings, run_id, monkeypatch) -> None:  # noqa: F811
    """D1: GET /runs/<id> har job "short-clips" medan jobbet pågår, annars null."""
    seen = []

    def fake(vod_id, profile, settings, **kwargs):
        run = client.get(f"/campaign/runs/{run_id}").json()
        seen.append((run["job"], run["cancellable"]))
        return []

    monkeypatch.setattr(montage, "make", fake)
    assert client.get(f"/campaign/runs/{run_id}").json()["job"] is None
    montage.run_job(run_id, VOD, "skiimasktimmy", None, settings)
    assert seen == [("short-clips", True)]  # webben visar Cancel
    run = client.get(f"/campaign/runs/{run_id}").json()
    assert (run["job"], run["cancellable"]) == (None, False)


def test_cancel_stops_the_job_and_keeps_the_project_done(
    client,  # noqa: F811
    settings,
    run_id,
    monkeypatch,
) -> None:
    """D1: Cancel godtas under jobbet fast videon är done. Jobbet stannar vid nästa stopp."""
    answers = []

    def fake(vod_id, profile, settings, **kwargs):
        answers.append(client.post(f"/campaign/runs/{run_id}/cancel").status_code)
        kwargs["stop"]()
        return [{"id": 1, "problems": []}]

    monkeypatch.setattr(montage, "make", fake)
    montage.run_job(run_id, VOD, "skiimasktimmy", None, settings)
    assert answers == [202]
    run = client.get(f"/campaign/runs/{run_id}").json()
    assert run["status"] == "done" and run["message"].startswith("You cancelled")
    assert _status(run_id)[0] == "done"
    assert client.post(f"/campaign/runs/{run_id}/cancel").status_code == 409  # inget jobb längre
