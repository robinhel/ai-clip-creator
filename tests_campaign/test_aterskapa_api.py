"""Etapp 4 del A i appen: POST /viral/recreate och fältet recreated i GET /learning.
viral och taste är låtsasmoduler (test_viral_api.fake), och efterlikna.run_one är en låtsasfunktion."""

from __future__ import annotations

import pytest

from campaign import efterlikna
from campaign.cliplog import ClipLog

from .test_viral_api import BASE, CLIP, client, fake  # noqa: F401  (fixtures)


@pytest.fixture
def local(settings) -> None:
    """VOD:en där CLIP ligger finns på disken, med transkript."""
    folder = settings.work_dir / CLIP["location"]["vod_id"]
    folder.mkdir(parents=True)
    for name in (f"{folder.name}.mp4", "transcript.json"):
        (folder / name).write_text("", encoding="utf-8")


@pytest.fixture
def runs(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(
        efterlikna,
        "run_one",
        lambda settings, log, profile, clip, **kw: calls.append((profile.name, clip["url"])) or 5,
    )
    return calls


def test_recreate_starts_a_job_for_the_top_clip(client, local, runs):  # noqa: F811
    response = client.post(f"{BASE}/viral/recreate", json={"url": CLIP["url"]})
    assert response.status_code == 202
    assert response.json() == {"started": True}
    assert runs == [("skiimasktimmy", CLIP["url"])]


def test_recreate_gives_404_for_a_url_that_is_not_in_the_list(client, local, runs):  # noqa: F811
    assert client.post(f"{BASE}/viral/recreate", json={"url": "https://x.com/1"}).status_code == 404
    assert runs == []


def test_recreate_gives_409_when_the_vod_is_not_local(client, runs):  # noqa: F811
    assert client.post(f"{BASE}/viral/recreate", json={"url": CLIP["url"]}).status_code == 409
    assert runs == []


def test_learning_counts_recreated_clips_on_their_own(client, settings):  # noqa: F811
    log = ClipLog(settings.data_dir / "klipp.db")
    model = log.add(
        vod_id="1", profile="skiimasktimmy", file="", title="a", caption="", status="godkand"
    )
    log.update(model, note="Förebild: https://x (20000 visningar)")
    log.add(vod_id="1", profile="skiimasktimmy", file="", title="b", caption="", status="nekad")
    body = client.get(f"{BASE}/learning").json()
    assert body["recreated"] == {"made": 1, "yes": 1, "rejected": 0}
    assert sum(week["yes"] for week in body["yes_rate_weeks"]) == 0
    assert sum(week["no"] for week in body["yes_rate_weeks"]) == 1


def test_the_taste_marks_top_clips_that_are_already_recreated(client, settings):  # noqa: F811
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id="1", profile="skiimasktimmy", file="", title="a", caption="")
    log.update(clip_id, note=f"Förebild: {CLIP['url']} (90000 visningar)")
    assert client.get(f"{BASE}/taste").json()["clips"][0]["recreated"] is True


# ---------- fixrunda 1 ----------


def test_a_job_that_exits_is_not_left_running(monkeypatch):  # F1
    from campaign import taste_api

    monkeypatch.setattr(taste_api, "JOBS", {})

    def work():
        raise SystemExit("No clips found")

    taste_api._run("skiimasktimmy", work)
    assert taste_api.JOBS["skiimasktimmy"] == {"running": False, "error": "No clips found"}


def test_recreate_gives_409_when_a_project_is_running(client, local, runs):  # noqa: F811  F3
    client.app.state.active_run_id = 7
    response = client.post(f"{BASE}/viral/recreate", json={"url": CLIP["url"]})
    assert response.status_code == 409 and "project" in response.json()["detail"]
    assert runs == []


def test_recreate_without_a_clip_tells_why(client, local, monkeypatch):  # noqa: F811  F9
    monkeypatch.setattr(efterlikna, "run_one", lambda *a, **kw: None)
    assert client.post(f"{BASE}/viral/recreate", json={"url": CLIP["url"]}).status_code == 202
    body = client.get(f"{BASE}/taste").json()
    assert body["running"] is False
    assert body["error"].startswith("Nothing made:")
