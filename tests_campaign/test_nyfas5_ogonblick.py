"""Ny fas 5: ögonblick som sparas medan Claude väljer, eget ögonblick och att öppna ögonblick i editorn.
Inga riktiga anrop till Claude, Twitch eller ffmpeg."""

from __future__ import annotations

import json
import shutil

from fastapi import HTTPException

from campaign import editor_api, fraga, moments_api, pipeline
from campaign.cliplog import ClipLog
from campaign.moments import Moments
from clipsmith.db.models import Run, RunStatus
from clipsmith.db.session import get_session
from clipsmith.models.transcript import Segment, Transcript, Word

from .conftest import PAKET, set_profile
from .test_api import client  # noqa: F401  (fixture)
from .test_fas1_ogonblick import VOD, _make_clips_setup, _moment_run, _pick, _transcript, _work
from .test_natt_lage import _run


def _set_status(run_id: int, status: str) -> None:
    db = get_session()
    db.get(Run, run_id).status = RunStatus(status)
    db.commit()
    db.close()


# ---------- del 2: ögonblick under körningen ----------


def test_m1_each_pick_is_saved_at_once_and_replaced_by_the_final_ones(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    early = [_pick(100, 120, "Roof jump", score=50), _pick(500, 530, "Outro", score=40)]
    final = [_pick(100, 118, "Roof jump", score=90), _pick(500, 530, "Outro", score=60)]
    _make_clips_setup(settings, monkeypatch, final)
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="ogonblick")
    store = Moments(log.db_path)
    store.add(run_id, VOD, [_pick(300, 320, "Mine")], _transcript(), source="manuell")
    store.add(run_id, VOD, [_pick(700, 720, "Found")], _transcript(), source="sok")
    seen: list[int] = []

    def select(*a, on_pick=None, **k):
        for result in early:
            on_pick(result)
            seen.append(len([r for r in store.of_run(run_id) if r["source"] == "auto"]))
        return final

    monkeypatch.setattr(pipeline, "select_clips", select)
    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")

    assert seen == [1, 2]  # sparad direkt, före nästa val
    rows = store.of_run(run_id)
    auto = [(r["start_s"], r["end_s"], r["score"]) for r in rows if r["source"] == "auto"]
    assert auto == [(100.0, 118.0, 90), (500.0, 530.0, 60)]  # de slutliga, inga dubbletter
    assert sorted(r["source"] for r in rows) == ["auto", "auto", "manuell", "sok"]
    assert all(json.loads(r["why"]) is not None for r in rows if r["source"] == "auto")


def test_m1b_a_moment_saved_during_the_choice_has_its_checked_headline(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    pick = _pick(100, 120, "Roof jump")
    pick.pick.headlines = [
        {"headline": "he lands in the pool", "question": "", "answer": ""},
        {"headline": "what he jumps into", "question": "Into what?", "answer": "the pool"},
    ]
    pick.pick.headline = "he lands in the pool"
    _make_clips_setup(settings, monkeypatch, [pick])
    set_profile(settings, on_screen_text={"text": "", "required": False, "hook_text": True})
    said = "He jumps off the roof and lands in the pool".split()
    words = [Word(101.0 + i, 101.5 + i, word, 1.0) for i, word in enumerate(said)]
    text = Transcript(VOD, "en", [Segment(100.0, 112.0, " ".join(said), words)])
    (settings.work_dir / VOD / "transcript.json").write_text(text.to_json(), encoding="utf-8")
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="ogonblick")
    seen = []

    def select(*a, on_pick=None, **k):
        on_pick(pick)
        (row,) = Moments(log.db_path).of_run(run_id)
        seen.append(json.loads(row["pick"])["pick"]["headline"])
        return [pick]

    asked, settle = [], fraga.settle_picks
    monkeypatch.setattr(
        fraga,
        "settle_picks",
        lambda picks, *a, **k: (
            asked.extend(p for p in picks if p.pick.headlines),
            settle(picks, *a, **k),
        ),
    )
    monkeypatch.setattr(pipeline, "select_clips", select)
    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")
    assert seen == ["what he jumps into"]
    assert len(asked) == 1  # samma klipp kontrolleras, och kan kosta ett nytt försök, bara en gång


def test_m1c_a_moment_is_kept_without_its_headline_when_robin_cancels(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    pick = _pick(100, 120, "Roof jump")
    pick.pick.headline = "he lands in the pool"
    pick.pick.headlines = [{"headline": "he lands in the pool", "question": "", "answer": ""}]
    _make_clips_setup(settings, monkeypatch, [pick])
    set_profile(settings, on_screen_text={"text": "", "required": False, "hook_text": True})
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="ogonblick")

    def select(*a, on_pick=None, **k):
        pipeline.cancel(run_id)  # Avbryt medan Claude väljer
        on_pick(pick)
        raise AssertionError("the run went on after cancel")

    monkeypatch.setattr(pipeline, "select_clips", select)
    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")
    (row,) = Moments(log.db_path).of_run(run_id)
    saved = json.loads(row["pick"])["pick"]
    # rubriken är inte kontrollerad: den visas inte, och ögonblicket säger varför
    assert (saved["headline"], saved["headlines"]) == ("", [])
    assert saved["headline_warning"] == fraga.WARNING


def test_m2_replace_auto_keeps_other_runs_and_sources(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = Moments(settings.data_dir / "klipp.db")
    store.add(1, VOD, [_pick(100, 120, "old")], _transcript())
    store.add(2, VOD, [_pick(100, 120, "other run")], _transcript())
    store.add(1, VOD, [_pick(300, 320, "Mine")], None, source="manuell")
    ids = store.replace_auto(1, VOD, [_pick(100, 110, "new")], _transcript(), [["a reason"]])
    assert len(ids) == 1
    rows = store.of_run(1)
    assert [(r["title"], r["source"]) for r in rows] == [("new", "auto"), ("Mine", "manuell")]
    assert json.loads(rows[0]["why"]) == ["a reason"]
    assert [r["title"] for r in store.of_run(2)] == ["other run"]


def test_m3_the_list_says_if_the_run_is_running(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    url = f"/campaign/runs/{run_id}/moments"
    assert client.get(url).json()["running"] is False
    _set_status(run_id, "running")
    assert client.get(url).json()["running"] is True
    _set_status(run_id, "pending")
    assert client.get(url).json()["running"] is True


def test_m4_nothing_changes_while_claude_chooses(client, settings) -> None:  # noqa: F811
    _work(settings)
    run_id = _moment_run(settings)
    roof = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    _set_status(run_id, "running")
    answer = client.patch(f"/campaign/moments/{roof['id']}", json={"status": "avfardad"})
    assert answer.status_code == 409 and "still choosing" in answer.json()["detail"]
    answer = client.post(f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": [roof["id"]]})
    assert answer.status_code == 409 and "still choosing" in answer.json()["detail"]
    assert Moments(settings.data_dir / "klipp.db").get(roof["id"])["status"] == "ny"


# ---------- del 3: eget ögonblick ----------


def test_m5_own_moment_is_saved_with_source_manuell(client, settings) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(settings)
    url = f"/campaign/runs/{run_id}/moments"
    answer = client.post(url, json={"start_s": 100, "end_s": 120, "title": "  "})
    assert answer.status_code == 201, answer.text
    row = answer.json()
    listed = {m["id"]: m for m in client.get(url).json()["moments"]}
    assert row == listed[row["id"]]  # samma form som i listan
    assert (row["source"], row["status"], row["title"]) == ("manuell", "ny", "Own moment")
    assert row["quote"] == "He jumps off the roof and lands in the pool"
    named = client.post(url, json={"start_s": 500, "end_s": 530, "title": "Outro again"}).json()
    assert named["title"] == "Outro again"
    stored = Moments(settings.data_dir / "klipp.db").get(row["id"])
    assert json.loads(stored["pick"])["candidate"]["sources"] == ["manuell"]


def test_m6_own_moment_is_checked(client, settings) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(settings)  # VOD:en är 4000 s, kampanjen 15-45 s
    url = f"/campaign/runs/{run_id}/moments"
    assert (
        client.post("/campaign/runs/999/moments", json={"start_s": 0, "end_s": 20}).status_code
        == 404
    )
    for start, end in ((-1, 20), (50, 40), (100, 105), (100, 200), (3990, 4010)):
        answer = client.post(url, json={"start_s": start, "end_s": end})
        assert answer.status_code == 400, (start, end, answer.text)
        assert answer.json()["detail"]
    assert Moments(settings.data_dir / "klipp.db").count(run_id) == 2


# ---------- del 4 och 5: öppna i editorn ----------


def test_m7_template_without_edit_is_refused(client, settings) -> None:  # noqa: F811
    _work(settings)
    run_id = _moment_run(settings)
    roof = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip",
        json={"moment_ids": [roof["id"]], "template_id": "1"},
    )
    assert answer.status_code == 400


def test_m8_edit_moves_the_clips_to_editing_and_puts_the_template_on(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(
        settings,
        [_pick(100, 120, "Roof jump"), _pick(300, 320, "Middle"), _pick(500, 530, "Outro")],
    )
    rows = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    monkeypatch.setattr(pipeline, "cut_picks", lambda *a, **k: None)
    monkeypatch.setattr(
        pipeline,
        "finish",
        lambda *a, **k: [
            {"file": "clip_01_roof.mp4", "id": 41},
            {"file": "clip_02_middle.mp4", "id": 42},
            {"file": "clip_03_outro.mp4", "id": 43},
        ],
    )
    opened: list[int] = []

    def start_editing(clip_id, settings):
        if clip_id == 42:
            raise HTTPException(400, "The raw clip is missing.")
        opened.append(clip_id)
        return {}

    applied: list = []

    def apply_template(template_id, body, settings):
        applied.append((template_id, body.clip_ids))
        return {"applied": [41], "skipped": [{"clip_id": 43, "reason": "Bad template."}]}

    monkeypatch.setattr(editor_api, "start_editing", start_editing)
    monkeypatch.setattr(editor_api, "apply_template", apply_template)
    monkeypatch.setattr(moments_api, "_template_exists", lambda template_id, settings: True)
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip",
        json={"moment_ids": [r["id"] for r in rows], "edit": True, "template_id": "7"},
    )
    assert answer.status_code == 202, answer.text
    assert opened == [41, 43]
    assert applied == [(7, [41, 43])]
    after = {r["title"]: r for r in Moments(settings.data_dir / "klipp.db").of_run(run_id)}
    assert (after["Roof jump"]["status"], after["Roof jump"]["problem"]) == ("klippt", None)
    assert (
        after["Middle"]["status"] == "klippt"
        and "raw clip is missing" in after["Middle"]["problem"]
    )
    assert "Bad template" in after["Outro"]["problem"]
    assert client.app.state.active_run_id is None


def test_m9_clip_without_edit_does_not_open_the_editor(client, settings, monkeypatch) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(settings, [_pick(100, 120, "Roof jump")])
    rows = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    monkeypatch.setattr(pipeline, "cut_picks", lambda *a, **k: None)
    monkeypatch.setattr(
        pipeline, "finish", lambda *a, **k: [{"file": "clip_01_roof.mp4", "id": 41}]
    )
    monkeypatch.setattr(
        editor_api, "start_editing", lambda *a: (_ for _ in ()).throw(AssertionError)
    )
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": [rows[0]["id"]]}
    )
    assert answer.status_code == 202
    assert Moments(settings.data_dir / "klipp.db").of_run(run_id)[0]["status"] == "klippt"


def test_m10_an_unknown_template_is_404(client, settings) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(settings)
    roof = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip",
        json={"moment_ids": [roof["id"]], "edit": True, "template_id": "999"},
    )
    assert answer.status_code == 404


# ---------- fixrunda 1 ----------


def test_m11_a_failed_save_during_the_choice_does_not_stop_the_run(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    final = [_pick(100, 118, "Roof jump", score=90)]
    _make_clips_setup(settings, monkeypatch, final)
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="ogonblick")

    def broken_add(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(Moments, "add", broken_add)

    def select(*a, on_pick=None, **k):
        on_pick(final[0])
        return final

    monkeypatch.setattr(pipeline, "select_clips", select)
    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")
    rows = Moments(log.db_path).of_run(run_id)
    assert [(r["title"], r["source"]) for r in rows] == [("Roof jump", "auto")]


def test_m12_any_error_in_the_editor_step_is_written_per_moment(
    client,  # noqa: F811
    settings,
    monkeypatch,
) -> None:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    run_id = _moment_run(settings, [_pick(100, 120, "Roof jump"), _pick(300, 320, "Middle")])
    rows = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    monkeypatch.setattr(pipeline, "cut_picks", lambda *a, **k: None)
    monkeypatch.setattr(
        pipeline,
        "finish",
        lambda *a, **k: [
            {"file": "clip_01_roof.mp4", "id": 41},
            {"file": "clip_02_middle.mp4", "id": 42},
        ],
    )

    def start_editing(clip_id, settings):
        if clip_id == 41:
            raise OSError("disk full")
        return {}

    def apply_template(template_id, body, settings):
        raise RuntimeError("template broke")

    monkeypatch.setattr(editor_api, "start_editing", start_editing)
    monkeypatch.setattr(editor_api, "apply_template", apply_template)
    monkeypatch.setattr(moments_api, "_template_exists", lambda template_id, settings: True)
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip",
        json={"moment_ids": [r["id"] for r in rows], "edit": True, "template_id": "7"},
    )
    assert answer.status_code == 202, answer.text
    after = {r["title"]: r for r in Moments(settings.data_dir / "klipp.db").of_run(run_id)}
    assert after["Roof jump"]["status"] == "klippt" and "disk full" in after["Roof jump"]["problem"]
    assert after["Middle"]["status"] == "klippt" and "template broke" in after["Middle"]["problem"]
    db = get_session()
    assert db.get(Run, run_id).status == RunStatus.done
    db.close()


def test_m13_replace_auto_only_touches_its_own_vod(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = Moments(settings.data_dir / "klipp.db")
    store.add(1, VOD, [_pick(100, 120, "this vod")], _transcript())
    store.add(1, "999", [_pick(100, 120, "other vod")], _transcript())
    store.replace_auto(1, VOD, [], _transcript())
    assert [r["title"] for r in store.of_run(1)] == ["other vod"]


def test_m14_replace_auto_with_nothing_keeps_own_and_search_rows(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = Moments(settings.data_dir / "klipp.db")
    store.add(1, VOD, [_pick(100, 120, "auto")], _transcript())
    store.add(1, VOD, [_pick(300, 320, "Mine")], None, source="manuell")
    store.add(1, VOD, [_pick(500, 520, "Found")], None, source="sok")
    assert store.replace_auto(1, VOD, [], _transcript()) == []
    assert sorted(r["source"] for r in store.of_run(1)) == ["manuell", "sok"]


def test_m15_long_title_and_too_many_ids_are_422(client, settings) -> None:  # noqa: F811
    run_id = _moment_run(settings)
    answer = client.post(
        f"/campaign/runs/{run_id}/moments", json={"start_s": 100, "end_s": 120, "title": "x" * 121}
    )
    assert answer.status_code == 422
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": list(range(1, 202))}
    )
    assert answer.status_code == 422


def test_m16_own_moment_and_search_wait_while_claude_chooses(client, settings) -> None:  # noqa: F811
    _work(settings)
    run_id = _moment_run(settings)
    _set_status(run_id, "running")
    answer = client.post(f"/campaign/runs/{run_id}/moments", json={"start_s": 100, "end_s": 120})
    assert answer.status_code == 409 and answer.json()["detail"] == moments_api.STILL_CHOOSING
    answer = client.post(f"/campaign/runs/{run_id}/moments/search", json={"query": "roof"})
    assert answer.status_code == 409 and answer.json()["detail"] == moments_api.STILL_CHOOSING
    assert Moments(settings.data_dir / "klipp.db").count(run_id) == 2
