"""Korta poängklipp i editorn och jobbets status: auto-cuts rör inte montaget (mute), och jobbet
campaign.montage.run_job lämnar aldrig videon i running och släpper alltid körningslåset."""

from __future__ import annotations

from campaign import editor_api, montage

from .test_api import client  # noqa: F401  (fixture)
from .test_korta_api import VOD, run_id  # noqa: F401  (fixture)
from .test_natt_lage import _status


def _recipe(words: list[tuple[float, float, str]], mute: list | None = None) -> dict:
    r = {
        "tracks": [
            {
                "id": "captions",
                "type": "captions",
                "words": [{"text": t, "start": a, "end": b} for a, b, t in words],
            }
        ]
    }
    if mute is not None:
        r["mute"] = mute
    return r


def test_auto_cuts_skip_the_words_under_the_montage() -> None:
    words = [(0.2, 0.5, "money"), (0.6, 0.9, "um"), (4.0, 4.3, "um"), (6.0, 6.3, "later")]
    pauses = editor_api._auto_cuts(_recipe(words, [[3.0, 9.0]]), "pauses")
    # pausen före montaget och pausen inne i det räknas inte
    assert [(c["start"], c["end"]) for c in pauses] == []
    fillers = editor_api._auto_cuts(_recipe(words, [[3.0, 9.0]]), "fillers")
    assert [c["start"] for c in fillers] == [0.6]
    assert len(editor_api._auto_cuts(_recipe(words), "pauses")) == 2  # utan mute som förut


def test_the_job_does_not_leave_the_project_running(client, settings, run_id, monkeypatch) -> None:  # noqa: F811
    seen = []

    def fake(vod_id, profile, settings, **kwargs):
        kwargs["say"]("Making short clip 1 of 2")
        seen.append(_status(run_id)[0])
        return []

    monkeypatch.setattr(montage, "make", fake)
    montage.run_job(run_id, VOD, "skiimasktimmy", None, settings)
    assert seen == ["done"]  # en omstart av servern gör den då inte failed
    assert _status(run_id)[0] == "done"


def test_an_error_before_the_job_starts_releases_the_lock(
    client,  # noqa: F811
    settings,
    run_id,  # noqa: F811
    monkeypatch,
) -> None:
    def locked():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(montage, "get_session", locked)
    client.app.state.active_run_id = run_id
    montage.run_job(run_id, VOD, "skiimasktimmy", None, settings, app=client.app)
    assert client.app.state.active_run_id is None
    assert _status(run_id)[0] == "done"
