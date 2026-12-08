"""Korta poängklipp i editorn och jobbets status: auto-cuts rör inte montaget (mute), och jobbet
campaign.montage.run_job lämnar aldrig videon i running och släpper alltid körningslåset."""

from __future__ import annotations

from campaign import editor_api, montage, recipe
from campaign.profile import load_profile

from .test_api import client  # noqa: F401  (fixture)
from .test_korta_api import VOD, run_id  # noqa: F401  (fixture)
from .test_natt_lage import _status
from .test_recipe_api import _fake_render, _open, _put, setup  # noqa: F401  (fixture)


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


def _short_clip(settings, log, clip_id) -> dict:
    """Ett kort klipp: receptet har mute (montaget) redan när det öppnas."""
    clip = log.get(clip_id)
    r = recipe.default_recipe(clip, load_profile(clip["profile"], settings.profiles_dir), settings)
    r["mute"] = [[5.0, 9.0]]
    recipe.save(r, settings)
    return r


def test_cancel_in_the_editor_gives_back_the_montage_as_it_was(setup, settings) -> None:  # noqa: F811
    web, log, clip_id = setup
    before = _short_clip(settings, log, clip_id)
    r = _open(web, clip_id)["recipe"]
    r["source"]["in"] = 0.5
    assert _put(web, clip_id, r).status_code == 200
    assert web.delete(f"/campaign/clips/{clip_id}/editing").status_code == 200
    again = _open(web, clip_id)["recipe"]
    assert again["version"] == before["version"] and again["source"]["in"] == before["source"]["in"]
    assert again["mute"] == [[5.0, 9.0]]


def test_done_in_the_editor_keeps_the_change(setup, settings, monkeypatch) -> None:  # noqa: F811
    web, log, clip_id = setup
    _fake_render(settings, monkeypatch)
    _short_clip(settings, log, clip_id)
    r = _open(web, clip_id)["recipe"]
    r["source"]["in"] = 0.5
    r = _put(web, clip_id, r).json()["recipe"]
    assert web.post(f"/campaign/clips/{clip_id}/edit/done").status_code == 200
    again = _open(web, clip_id)["recipe"]
    assert again["version"] == r["version"] and again["source"]["in"] == 0.5


# Fixrunda 3


def test_the_editor_shows_no_headline_for_a_short_clip(setup, settings, monkeypatch) -> None:  # noqa: F811
    """D4: korta klipp renderas utan rubrik, så editorn visar ingen heller (TJR-profilen har hook_text: true)."""
    web, log, clip_id = setup
    monkeypatch.setattr(recipe, "headline_shown", lambda profile: True)
    assert web.get(f"/campaign/clips/{clip_id}/edit").json()["headline_shown"] is True
    log.update(clip_id, note=montage.NOTE)
    assert web.get(f"/campaign/clips/{clip_id}/edit").json()["headline_shown"] is False


def test_done_keeps_the_points_own_span_for_a_short_clip(setup, settings, monkeypatch) -> None:  # noqa: F811
    """D6: Klar i editorn ändrar inte start_s/end_s för ett kort klipp (poängens eget spann, inte montaget)."""
    web, log, clip_id = setup
    _fake_render(settings, monkeypatch)
    _short_clip(settings, log, clip_id)
    log.update(clip_id, note=montage.NOTE, start_s=100.0, end_s=104.0)
    r = _open(web, clip_id)["recipe"]
    r["source"]["in"] = 0.5
    _put(web, clip_id, r)
    assert web.post(f"/campaign/clips/{clip_id}/edit/done").status_code == 200
    clip = log.get(clip_id)
    assert (clip["start_s"], clip["end_s"]) == (100.0, 104.0)
