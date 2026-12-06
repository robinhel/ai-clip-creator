"""B24: en live-bevakning kan visa ögonblicken (mode ogonblick) i stället för att göra klipp."""

from __future__ import annotations

import json
import shutil

from campaign import pipeline
from campaign.cliplog import ClipLog
from campaign.live import LiveState
from campaign.moments import Moments

from .conftest import PAKET
from .test_api import client  # noqa: F401  (fixture)
from .test_fas1_ogonblick import SEGMENTS, _pick, moments_api_module
from .test_live import PROFILE, _one_peak, world  # noqa: F401  (fixture)
from .test_live_api import KEY
from .test_live_api import client as live_client  # noqa: F401  (fixture)
from .test_natt_lage import _run

PART = "777_live_1"


# ---------- valet sparas ----------


def test_a_watch_is_klipp_by_default_and_saves_ogonblick(live_client, settings) -> None:  # noqa: F811
    url = "/campaign/live/skiimasktimmy"
    assert live_client.put(url, json={"watching": True}, headers=KEY).json()["mode"] == "klipp"
    answer = live_client.put(url, json={"watching": True, "mode": "ogonblick"}, headers=KEY)
    assert answer.json()["mode"] == "ogonblick"
    # Av och på utan mode behåller valet.
    live_client.put(url, json={"watching": False}, headers=KEY)
    assert live_client.put(url, json={"watching": True}, headers=KEY).json()["mode"] == "ogonblick"
    assert LiveState(settings).channel("skiimasktimmy")["mode"] == "ogonblick"
    assert (
        live_client.put(url, json={"watching": True, "mode": "annat"}, headers=KEY).status_code
        == 422
    )


def test_a_free_channel_saves_its_mode(live_client) -> None:  # noqa: F811
    url = "/campaign/live/channel/ishowspeed"
    answer = live_client.put(url, json={"watching": True, "mode": "ogonblick"}, headers=KEY)
    assert answer.json()["mode"] == "ogonblick"
    listed = live_client.get("/campaign/live", headers=KEY).json()
    assert [w["mode"] for w in listed if w["channel"] == "ishowspeed"] == ["ogonblick"]


def test_an_old_saved_watch_without_mode_is_klipp(live_client, settings) -> None:  # noqa: F811
    old = {
        "watching": ["skiimasktimmy"],
        "channels": {"skiimasktimmy": {"live": False, "vod_id": "777", "error": None, "peaks": []}},
    }
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "live.json").write_text(json.dumps(old), encoding="utf-8")
    listed = live_client.get("/campaign/live", headers=KEY).json()
    assert listed[0]["mode"] == "klipp"


# ---------- körningen ----------


def test_a_moments_watch_runs_the_peak_as_a_moments_run(world, settings) -> None:  # noqa: F811
    LiveState(settings).set_watching(PROFILE, True, mode="ogonblick")
    plain_run = world.watcher.run

    def run_with_a_moment(*args, **kwargs) -> None:
        plain_run(*args, **kwargs)
        Moments(settings.data_dir / "klipp.db").add(args[0], args[1], [_pick(10, 30, "Jump")], None)

    world.watcher.run = run_with_a_moment
    world.watcher.handle(_one_peak(world, settings))
    run = world.runs[0]
    assert run["mode"] == "ogonblick"
    meta = ClipLog(settings.data_dir / "klipp.db").run(run["run_id"])
    assert meta["mode"] == "ogonblick"
    peak = LiveState(settings).channel(PROFILE)["peaks"][0]
    assert (peak["status"], peak["mode"]) == ("klar", "ogonblick")
    # En notis, till ögonblickslistan, inte en per klipp till Att granska.
    assert world.notes == [
        (
            "New live moments from SkiiMaskTimmy: 1 moment to choose from",
            f"{settings.web_url}/runs/{run['run_id']}/moments",
        )
    ]


def test_a_klipp_watch_still_makes_clips(world, settings) -> None:  # noqa: F811
    world.watcher.handle(_one_peak(world, settings))
    assert world.runs[0]["mode"] == "klipp"
    assert LiveState(settings).channel(PROFILE)["peaks"][0]["mode"] == "klipp"
    assert all(url.endswith("/queue?tab=granska") for _, url in world.notes)


# ---------- Klipp dessa på en live-del ----------


def test_clip_these_works_for_a_moment_from_a_live_part(client, settings, monkeypatch) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    folder = settings.work_dir / PART
    folder.mkdir(parents=True)
    (folder / f"{PART}.mp4").write_bytes(
        b"mp4"
    )  # delen som live hämtade, med tider från delens början
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": PART, "language": "en", "segments": SEGMENTS}), encoding="utf-8"
    )
    run_id = _run("done", PART)
    ClipLog(settings.data_dir / "klipp.db").add_run(
        run_id, PART, "skiimasktimmy", "Bodycam", title="Stream (live, topp 1)", mode="ogonblick"
    )
    Moments(settings.data_dir / "klipp.db").add(run_id, PART, [_pick(10, 30, "Jump")], None)
    seen: dict = {}
    monkeypatch.setattr(
        pipeline, "cut_picks", lambda mp4, *a, **k: seen.update(mp4=mp4, picks=a[1])
    )
    monkeypatch.setattr(pipeline, "finish", lambda *a, **k: [{"file": "clip_01_jump.mp4", "id": 5}])
    moments_api_module()  # vägarna läggs i api.router när modulen läses
    rows = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": [rows[0]["id"]]}
    )
    assert answer.status_code == 202, answer.text
    assert seen["mp4"] == folder / f"{PART}.mp4"  # ingen nedladdning från Twitch
    assert (seen["picks"][0].pick.start_offset_s, seen["picks"][0].pick.end_offset_s) == (10, 30)
    after = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    assert (after["status"], after["clip_id"]) == ("klippt", 5)
