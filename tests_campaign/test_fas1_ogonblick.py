"""Fas 1: läget "Visa ögonblicken". Körningen stannar efter Claudes urval, ögonblicken sparas i klipp.db,
och Robin klipper de han väljer. Inga riktiga anrop till Claude, Twitch eller ffmpeg."""

from __future__ import annotations

import json
import shutil
import sqlite3

import pytest

from campaign import api, moments, pipeline
from campaign.cliplog import ClipLog
from campaign.memory import selection_memory
from campaign.moments import Moments
from campaign.profile import load_profile
from clipsmith.db.session import init_db
from clipsmith.llm.base import ClipPick
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.selection.selector import PickResult

from .conftest import PAKET
from .test_api import client  # noqa: F401  (fixture)
from .test_natt_lage import _run

VOD = "2925991945"
SEGMENTS = [
    {"start": 100.0, "end": 110.0, "text": " He jumps off the roof", "words": []},
    {"start": 110.0, "end": 120.0, "text": " and lands in the pool", "words": []},
    {"start": 500.0, "end": 510.0, "text": " Thanks for watching", "words": []},
]


def _pick(
    start: float,
    end: float,
    title: str,
    *,
    score: int = 80,
    scores: dict | None = None,
    sources: tuple = ("chat", "twitch_clip"),
    hook: int = 20,
) -> PickResult:
    candidate = CandidateMoment(
        t_center=(start + end) / 2,
        score=50.0,
        sources=list(sources),
        reasons=[],
        signal_scores=scores or {},
    )
    return PickResult(
        candidate=candidate,
        pick=ClipPick(
            include=True,
            start_offset_s=start,
            end_offset_s=end,
            title=title,
            reason=f"why {title}",
            score=score,
            hook=hook,
            engagement=15,
            value=10,
            shareability=5,
        ),
    )


def _transcript() -> Transcript:
    return Transcript.from_json(
        json.dumps({"video_id": VOD, "language": "en", "segments": SEGMENTS})
    )


def _work(settings, video: bool = True) -> None:
    folder = settings.work_dir / VOD
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": VOD, "language": "en", "segments": SEGMENTS}), encoding="utf-8"
    )
    if video:
        (folder / f"{VOD}.mp4").write_bytes(b"video")


def _moment_run(settings, picks: list[PickResult] | None = None) -> int:
    """En klar körning i läget ogonblick med två ögonblick (det senare först i listan)."""
    init_db(settings.root / "clipsmith.db")  # samma fil som client, så att testet också går ensamt
    run_id = _run("done", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(
        run_id,
        VOD,
        "skiimasktimmy",
        "Bodycam",
        title="Stream",
        channel_name="skiimasktimmy",
        duration_s=4000,
        mode="ogonblick",
    )
    Moments(settings.data_dir / "klipp.db").add(
        run_id,
        VOD,
        picks
        or [
            _pick(500, 530, "Outro"),
            _pick(100, 120, "Roof jump", scores={"chat": 3, "twitch_clip": 1}),
        ],
        _transcript(),
    )
    return run_id


# ---------- start och körning ----------


def test_k1_the_mode_is_klipp_by_default_and_ogonblick_reaches_the_runner(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    started: list[dict] = []
    monkeypatch.setattr(api, "run_campaign_vod", lambda *args, **kwargs: started.append(kwargs))
    body = {"profile": "skiimasktimmy", "vod_id": VOD}
    assert client.post("/campaign/runs", json={**body, "mode": "sok"}).status_code == 422
    first = client.post("/campaign/runs", json=body).json()
    client.app.state.active_run_id = None
    second = client.post("/campaign/runs", json={**body, "mode": "ogonblick"}).json()
    assert [kwargs["mode"] for kwargs in started] == ["klipp", "ogonblick"]
    log = ClipLog(settings.data_dir / "klipp.db")
    assert (log.run(first["id"])["mode"], log.run(second["id"])["mode"]) == ("klipp", "ogonblick")


def test_k2_an_old_clip_log_gets_the_mode_column(settings) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(1, VOD, "skiimasktimmy", None)
    with sqlite3.connect(log.db_path) as db:
        db.execute("ALTER TABLE runs DROP COLUMN mode")
    assert ClipLog(log.db_path).run(1)["mode"] == "klipp"


def _make_clips_setup(settings, monkeypatch, picks: list[PickResult]) -> dict:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    mp4 = settings.work_dir / VOD / f"{VOD}.mp4"
    calls: dict = {"cut": 0, "finish": 0}
    monkeypatch.setattr(pipeline, "download_vod", lambda vod_id, work_dir, **k: mp4)
    monkeypatch.setattr(pipeline, "_twitch_ids", lambda *a: ("", ""))
    candidates = [p.candidate.to_dict() for p in picks]
    monkeypatch.setattr(
        pipeline,
        "process_vod",
        lambda *a, **k: (mp4.parent / "candidates.json").write_text(
            json.dumps(candidates), encoding="utf-8"
        ),
    )
    monkeypatch.setattr(pipeline, "get_provider", lambda *a, **k: object())
    monkeypatch.setattr(pipeline, "_whole_transcript", lambda *a: None)
    monkeypatch.setattr(pipeline, "select_clips", lambda *a, **k: picks)
    monkeypatch.setattr(pipeline, "cut_picks", lambda *a, **k: calls.update(cut=calls["cut"] + 1))
    monkeypatch.setattr(
        pipeline, "finish", lambda *a, **k: calls.update(finish=calls["finish"] + 1) or []
    )
    return calls


def test_k3_k4_moments_mode_stops_after_the_selection_and_saves_the_moments(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    picks = [
        _pick(500, 530, "Outro", score=40, sources=("audio",), hook=0),
        _pick(100, 120, "Roof jump", scores={"chat": 3.0, "twitch_clip": 1.0}),
    ]
    picks[0].pick.hook = picks[0].pick.engagement = picks[0].pick.value = picks[
        0
    ].pick.shareability = 0
    picks[1].pick.format = "finnsinte"  # formatrensningen gäller också ögonblicken
    calls = _make_clips_setup(settings, monkeypatch, picks)
    (settings.work_dir / VOD / "picks.json").write_text(
        '[{"pick": {"title_es": "old"}}]'
    )  # förra körningen
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="ogonblick")

    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")

    assert calls == {"cut": 0, "finish": 0}
    detail = client.get(f"/campaign/runs/{run_id}").json()
    assert detail["status"] == "done", detail
    assert "2 moments" in detail["message"]
    from clipsmith.db.models import Clip
    from clipsmith.db.session import get_session

    db = get_session()
    assert (
        db.query(Clip).filter(Clip.run_id == run_id).count() == 0
    )  # förra körningens picks.json skördas inte
    db.close()
    rows = Moments(log.db_path).of_run(run_id)
    assert [(r["start_s"], r["end_s"]) for r in rows] == [
        (100.0, 120.0),
        (500.0, 530.0),
    ]  # efter start
    roof, outro = rows
    assert (roof["source"], roof["status"], roof["score"], roof["title"]) == (
        "auto",
        "ny",
        80,
        "Roof jump",
    )
    assert json.loads(roof["signals"]) == {"chat": 0.75, "twitch_clip": 0.25}
    assert json.loads(outro["signals"]) == {"audio": 1.0}  # utan signal_scores: lika över källorna
    assert json.loads(roof["subscores"]) == {
        "hook": 20,
        "engagement": 15,
        "value": 10,
        "shareability": 5,
    }
    assert outro["subscores"] is None
    assert roof["quote"] == "He jumps off the roof and lands in the pool"
    saved = json.loads(roof["pick"])
    assert saved["pick"]["start_offset_s"] == 100.0 and saved["pick"]["format"] is None


def test_k5_klipp_mode_cuts_and_finishes_as_today(client, settings, monkeypatch) -> None:  # noqa: F811
    calls = _make_clips_setup(settings, monkeypatch, [_pick(100, 120, "Roof jump")])
    run_id = _run("pending", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(run_id, VOD, "skiimasktimmy", None)
    pipeline.make_clips(
        VOD,
        load_profile("skiimasktimmy", settings.profiles_dir),
        settings,
        game=None,
        emit=lambda *e: None,
        run_id=run_id,
    )
    assert calls == {"cut": 1, "finish": 1}
    assert Moments(settings.data_dir / "klipp.db").count(run_id) == 0


def test_k6_run_again_keeps_the_mode(client, settings, monkeypatch) -> None:  # noqa: F811
    started: list[dict] = []
    monkeypatch.setattr(api, "run_campaign_vod", lambda *args, **kwargs: started.append(kwargs))
    run_id = _run("failed", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(
        run_id, VOD, "skiimasktimmy", None, mode="ogonblick"
    )
    answer = client.post(f"/campaign/runs/{run_id}/retry")
    assert answer.status_code == 201, answer.text
    assert started[0]["mode"] == "ogonblick"
    assert ClipLog(settings.data_dir / "klipp.db").run(answer.json()["id"])["mode"] == "ogonblick"


def test_k7_the_run_detail_has_the_mode_and_the_number_of_moments(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    detail = client.get(f"/campaign/runs/{run_id}").json()
    assert (detail["mode"], detail["moments"]) == ("ogonblick", 2)
    plain = _run("done", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(plain, VOD, "skiimasktimmy", None)
    assert (
        client.get(f"/campaign/runs/{plain}").json()["mode"],
        client.get(f"/campaign/runs/{plain}").json()["moments"],
    ) == ("klipp", 0)


# ---------- listan ----------


def test_k8_the_list_follows_the_contract_sorted_by_start(client, settings) -> None:  # noqa: F811
    _work(settings, video=False)
    run_id = _moment_run(settings)
    answer = client.get(f"/campaign/runs/{run_id}/moments")
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert {k: data[k] for k in ("run_id", "vod_id", "game", "mode")} == {
        "run_id": run_id,
        "vod_id": VOD,
        "game": "Bodycam",
        "mode": "ogonblick",
    }
    roof, outro = data["moments"]
    assert set(roof) == {
        "id",
        "run_id",
        "vod_id",
        "start_s",
        "end_s",
        "score",
        "signals",
        "subscores",
        "title",
        "reason",
        "quote",
        "source",
        "status",
        "clip_id",
        "clip_status",
        "problem",
        "has_video",
        "why",  # fas 2
    }
    assert (roof["start_s"], outro["start_s"]) == (100.0, 500.0)
    assert roof["signals"] == {"chat": 0.75, "twitch_clip": 0.25}
    assert roof["subscores"] == {"hook": 20, "engagement": 15, "value": 10, "shareability": 5}
    assert (roof["reason"], roof["status"], roof["clip_id"], roof["has_video"]) == (
        "why Roof jump",
        "ny",
        None,
        False,
    )
    (settings.work_dir / VOD / f"{VOD}.mp4").write_bytes(b"video")
    assert client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]["has_video"] is True
    assert client.get("/campaign/runs/999/moments").status_code == 404


def test_k9_dismiss_and_undo(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    roof = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    answer = client.patch(f"/campaign/moments/{roof['id']}", json={"status": "avfardad"})
    assert answer.status_code == 200 and answer.json()["status"] == "avfardad"
    assert (
        client.patch(f"/campaign/moments/{roof['id']}", json={"status": "ny"}).json()["status"]
        == "ny"
    )
    assert (
        client.patch(f"/campaign/moments/{roof['id']}", json={"status": "klippt"}).status_code
        == 400
    )
    assert client.patch("/campaign/moments/999", json={"status": "ny"}).status_code == 404
    Moments(settings.data_dir / "klipp.db").update([roof["id"]], status="vald")
    assert (
        client.patch(f"/campaign/moments/{roof['id']}", json={"status": "avfardad"}).status_code
        == 400
    )


# ---------- klipp dessa ----------


def test_k10_clip_these_validates_and_locks(client, settings, monkeypatch) -> None:  # noqa: F811
    _work(settings)
    run_id = _moment_run(settings)
    roof, outro = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    url = f"/campaign/runs/{run_id}/moments/clip"
    assert client.post(url, json={"moment_ids": []}).status_code == 400
    assert client.post(url, json={"moment_ids": [999]}).status_code == 400
    Moments(settings.data_dir / "klipp.db").update([outro["id"]], status="avfardad")
    assert client.post(url, json={"moment_ids": [roof["id"], outro["id"]]}).status_code == 400
    client.app.state.active_run_id = 77
    assert client.post(url, json={"moment_ids": [roof["id"]]}).status_code == 409
    client.app.state.active_run_id = None

    started: list[tuple] = []
    monkeypatch.setattr(
        moments_api_module(), "clip_moments", lambda *args, **kwargs: started.append(args)
    )
    answer = client.post(url, json={"moment_ids": [roof["id"]]})
    assert answer.status_code == 202, answer.text
    new_run = answer.json()["run_id"]
    assert new_run != run_id and started[0][0] == new_run
    meta = ClipLog(settings.data_dir / "klipp.db").run(new_run)
    assert (meta["vod_id"], meta["profile"], meta["game"], meta["origin"], meta["mode"]) == (
        VOD,
        "skiimasktimmy",
        "Bodycam",
        "chat",
        "klipp",
    )
    assert Moments(settings.data_dir / "klipp.db").get(roof["id"])["status"] == "vald"
    assert (
        client.app.state.active_run_id == new_run
    )  # bakgrundsjobbet släpper låset, här är det låtsat


def moments_api_module():
    from campaign import moments_api

    return moments_api


def test_k11_clipping_marks_the_moments_clipped_or_back_to_new(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(
        settings,
        [_pick(100, 120, "Roof jump"), _pick(500, 530, "Outro"), _pick(300, 320, "Middle")],
    )
    rows = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    seen: dict = {}

    def cut(mp4, transcript, picks, run_dir, cfg, encoder):
        seen["cut"] = [
            (p.pick.start_offset_s, p.pick.end_offset_s, p.pick.title, p.pick.score) for p in picks
        ]
        seen["dir"] = run_dir

    monkeypatch.setattr(pipeline, "cut_picks", cut)
    monkeypatch.setattr(
        pipeline,
        "finish",
        lambda *a, **k: [
            {"file": "clip_01_roof.mp4", "id": 41},
            {"file": "clip_02_middle.mp4", "skipped": "you rejected the clip"},
        ],
    )
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": [r["id"] for r in rows]}
    )
    assert answer.status_code == 202, answer.text
    new_run = answer.json()["run_id"]
    assert seen["cut"] == [
        (100.0, 120.0, "Roof jump", 80),
        (300.0, 320.0, "Middle", 80),
        (500.0, 530.0, "Outro", 80),
    ]
    assert seen["dir"] == settings.out_dir / VOD / f"run_{new_run}"
    after = {
        m["title"]: m for m in client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    }
    assert (after["Roof jump"]["status"], after["Roof jump"]["clip_id"]) == ("klippt", 41)
    assert (after["Middle"]["status"], after["Middle"]["problem"]) == (
        "ny",
        "No clip: you rejected the clip.",
    )
    assert (after["Outro"]["status"], after["Outro"]["problem"]) == ("ny", "The clip was not made.")
    assert client.get(f"/campaign/runs/{new_run}").json()["status"] == "done"
    assert client.app.state.active_run_id is None


def test_k11_a_failure_puts_the_moments_back_with_a_problem(client, settings, monkeypatch) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(settings)
    roof = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]

    def broken(*a, **k):
        raise RuntimeError("ffmpeg broke")

    monkeypatch.setattr(pipeline, "cut_picks", broken)
    new_run = client.post(
        f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": [roof["id"]]}
    ).json()["run_id"]
    after = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    assert (after["status"], after["problem"]) == ("ny", "The clip could not be made: ffmpeg broke")
    assert client.get(f"/campaign/runs/{new_run}").json()["status"] == "failed"
    assert client.app.state.active_run_id is None


# ---------- minnet ----------


def test_k13_the_memory_has_picked_clipped_and_dismissed_moments(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(
        settings,
        [
            _pick(100, 120, "Roof jump"),
            _pick(200, 220, "Pool landing"),
            _pick(300, 320, "Menu talk"),
            _pick(400, 420, "Untouched"),
        ],
    )
    store = Moments(settings.data_dir / "klipp.db")
    ids = {r["title"]: r["id"] for r in store.of_run(run_id)}
    store.update([ids["Roof jump"]], status="vald")
    store.update([ids["Pool landing"]], status="klippt", clip_id=3)
    store.update([ids["Menu talk"]], status="avfardad")
    text = selection_memory(ClipLog(settings.data_dir / "klipp.db"), "skiimasktimmy")
    assert (
        "The user picked these moments:" in text
        and "'Roof jump'" in text
        and "'Pool landing'" in text
    )
    assert "The user dismissed these moments: 'Menu talk'." in text
    assert "Untouched" not in text
    assert selection_memory(ClipLog(settings.data_dir / "klipp.db"), "annan") == ""


def test_moments_public_has_no_pick_json(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    row = Moments(settings.data_dir / "klipp.db").of_run(run_id)[0]
    assert "pick" not in moments.public(row, has_video=True)
    again = moments.pick_result(row)
    assert (again.pick.start_offset_s, again.pick.title, again.candidate.sources) == (
        100.0,
        "Roof jump",
        ["chat", "twitch_clip"],
    )


@pytest.mark.parametrize("status", ["ny", "avfardad"])
def test_patch_accepts_only_new_and_dismissed(client, settings, status) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    roof = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    assert (
        client.patch(f"/campaign/moments/{roof['id']}", json={"status": status}).status_code == 200
    )


# ---------- fixrunda 1 ----------


def test_b1_restart_puts_chosen_moments_back_but_a_new_store_does_not(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    store = Moments(settings.data_dir / "klipp.db")
    roof, outro = store.of_run(run_id)
    store.update([roof["id"]], status="vald")
    store.update([outro["id"]], status="klippt", clip_id=7)
    Moments(settings.data_dir / "klipp.db")  # en ny Moments under en pågående klippning rör inget
    assert store.get(roof["id"])["status"] == "vald"

    moments_api_module().start(settings)  # serverstarten

    assert (store.get(roof["id"])["status"], store.get(roof["id"])["problem"]) == (
        "ny",
        "Interrupted. Try again.",
    )
    assert (store.get(outro["id"])["status"], store.get(outro["id"])["clip_id"]) == ("klippt", 7)


def test_b2_a_failure_keeps_moments_that_were_already_clipped(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    run_id = _moment_run(settings)
    store = Moments(settings.data_dir / "klipp.db")
    roof, outro = store.of_run(run_id)
    store.update([roof["id"], outro["id"]], status="vald")

    def half(*a, **k):
        store.update([roof["id"]], status="klippt", clip_id=5)
        raise RuntimeError("broke")

    monkeypatch.setattr(moments_api_module().chat, "clip_picks", half)
    moments_api_module().clip_moments(
        _run("running", VOD), VOD, [roof["id"], outro["id"]], "skiimasktimmy", settings
    )
    assert (store.get(roof["id"])["status"], store.get(roof["id"])["clip_id"]) == ("klippt", 5)
    assert store.get(outro["id"])["status"] == "ny"


@pytest.mark.parametrize("broken", ["_store", "get_session"])
def test_b3_the_lock_is_released_when_the_start_of_the_job_breaks(
    settings, monkeypatch, broken
) -> None:
    from types import SimpleNamespace

    def boom(*a, **k):
        raise RuntimeError("no database")

    monkeypatch.setattr(moments_api_module(), broken, boom)
    app = SimpleNamespace(state=SimpleNamespace(active_run_id=12))
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with pytest.raises(RuntimeError):
        moments_api_module().clip_moments(12, VOD, [1], "skiimasktimmy", settings, app)
    assert app.state.active_run_id is None


def test_b4_moments_mode_saves_the_picks_in_the_run_folder_only(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    _make_clips_setup(settings, monkeypatch, [_pick(100, 120, "Roof jump")])
    old = '[{"pick": {"title_es": "old"}}]'
    (settings.work_dir / VOD / "picks.json").write_text(old)  # förra körningen
    run_id = _run("pending", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(
        run_id, VOD, "skiimasktimmy", None, mode="ogonblick"
    )

    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")

    own = json.loads((settings.out_dir / VOD / f"run_{run_id}" / "picks.json").read_text())
    assert [p["pick"]["title"] for p in own] == ["Roof jump"]
    assert (settings.work_dir / VOD / "picks.json").read_text() == old
    from campaign import timeline_api

    timeline = timeline_api.get_timeline(run_id, settings)
    assert [p["title"] for p in timeline["picks"]] == ["Roof jump"]


def test_b5_finish_refuses_a_moments_project(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    answer = client.post(f"/campaign/runs/{run_id}/finish")
    assert answer.status_code == 400
    assert "moments" in answer.json()["detail"]
    assert client.app.state.active_run_id is None


def test_b6_deleting_a_project_deletes_its_moments(settings) -> None:
    from campaign import cleanup
    from clipsmith.db.session import get_session

    run_id = _moment_run(settings)
    other = _moment_run(settings)
    db = get_session()
    try:
        cleanup.delete_run(settings, run_id, lambda vod_id, run: False, db)
    finally:
        db.close()
    store = Moments(settings.data_dir / "klipp.db")
    assert store.of_run(run_id) == [] and len(store.of_run(other)) == 2


def test_b7_the_memory_skips_empty_titles(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings, [_pick(100, 120, ""), _pick(200, 220, "Pool landing")])
    store = Moments(settings.data_dir / "klipp.db")
    store.update([r["id"] for r in store.of_run(run_id)], status="avfardad")
    text = selection_memory(ClipLog(settings.data_dir / "klipp.db"), "skiimasktimmy")
    assert "The user dismissed these moments: 'Pool landing'." in text


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("patch", "/campaign/moments/{moment}", {"status": "avfardad"}),
        ("post", "/campaign/runs/{run}/moments/clip", {"moment_ids": [1]}),
    ],
)
def test_b8_the_new_routes_need_the_api_key(
    client,  # noqa: F811
    settings,
    monkeypatch,
    method,
    path,
    body,
) -> None:
    run_id = _moment_run(settings)
    moment = Moments(settings.data_dir / "klipp.db").of_run(run_id)[0]["id"]
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    url = path.format(moment=moment, run=run_id)
    assert getattr(client, method)(url, json=body).status_code == 401
    assert (
        getattr(client, method)(url, json=body, headers={"X-Api-Key": "hemlig"}).status_code != 401
    )


def test_w1_a_clipped_moment_has_the_clip_status(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(
        vod_id=VOD,
        profile="skiimasktimmy",
        file="clip_01_roof.mp4",
        title="Roof jump",
        caption="",
        status="godkand",
    )
    store = Moments(settings.data_dir / "klipp.db")
    roof, outro = store.of_run(run_id)
    store.update([roof["id"]], status="klippt", clip_id=clip_id)
    store.update([outro["id"]], status="klippt", clip_id=9999)  # klippet är borta
    listed = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    assert [m["clip_status"] for m in listed] == ["godkand", None]


def test_start_never_stops_the_server_on_a_missing_or_broken_db(settings) -> None:
    from campaign.moments_api import start

    assert not settings.data_dir.exists()
    start(settings)  # tom mapp: datamappen skapas
    assert settings.data_dir.is_dir()

    (settings.data_dir / "klipp.db").unlink(missing_ok=True)
    (settings.data_dir / "klipp.db").mkdir()  # trasig: en mapp där db-filen ska ligga
    start(settings)
