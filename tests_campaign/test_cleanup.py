"""Radera och städa: kampanj, klipp, körning, VOD-filer, backupfiler, gamla schemalagda poster och dolda
scout-förslag. Allt i tmp-mappar med falska databaser. Inga riktiga anrop."""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, cleanup_api
from campaign.cliplog import ClipLog
from campaign.scout import Scout

from .conftest import PAKET
from .test_natt_lage import _run

MB = 1024 * 1024
OLD = "2900000001"  # VOD för den gamla kampanjen
SHARED = "2900000002"  # VOD som både den gamla kampanjen och Timmy har klippt


@pytest.fixture
def client(settings, tmp_path, monkeypatch, fake_twitch):
    from clipsmith.db.session import init_db

    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    init_db(tmp_path / "clipsmith.db")
    app = FastAPI()
    app.state.active_run_id = None
    app.include_router(api.router)
    app.include_router(cleanup_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def _log(settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def _campaign(settings, name: str = "gammal", archived: bool = True) -> None:
    text = (PAKET / "profiles" / "skiimasktimmy.yaml").read_text(encoding="utf-8")
    text = text.replace("name: skiimasktimmy", f"name: {name}").replace(
        "config.timmy.yaml", f"config.{name}.yaml"
    )
    (settings.profiles_dir / f"{name}.yaml").write_text(
        text + f"\narchived: {str(archived).lower()}\n", encoding="utf-8"
    )
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / f"config.{name}.yaml")


def _project(settings, profile: str, vod_id: str, status: str = "done") -> int:
    run_id = _run(status, vod_id)
    _log(settings).add_run(run_id, vod_id, profile, "Bodycam", title="T", duration_s=600)
    return run_id


def _vod(settings, vod_id: str, size: int = 3 * MB) -> None:
    folder = settings.work_dir / vod_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{vod_id}.mp4").write_bytes(b"v" * size)
    (folder / "transcript.json").write_text("{}", encoding="utf-8")


def _clip(
    settings, profile: str, vod_id: str, run_id: int, name: str = "clip_01_a", **fields
) -> tuple[int, list]:
    """Ett klipp med filerna som finish gör: klara/<namn>.mp4, .txt och bilden, och clipsmiths råa klipp."""
    run_dir = settings.out_dir / vod_id / f"run_{run_id}"
    files = [
        run_dir / "klara" / f"{name}.mp4",
        run_dir / "klara" / f"{name}.txt",
        run_dir / "klara" / f".{name}.poster.jpg",
        run_dir / f"{name}.mp4",
        run_dir / f"{name}.ass",
        run_dir / "original" / f"{name}.mp4",
    ]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"c" * 1000)
    clip_id = _log(settings).add(
        vod_id=vod_id, profile=profile, file=str(files[0]), title=name, caption="c", **fields
    )
    return clip_id, files


def _posted(settings, clip_id: int, views: int = 500) -> int:
    log = _log(settings)
    post_id = log.add_post(clip_id, "tiktok", f"https://www.tiktok.com/@a/video/{clip_id}")
    log.update_post(post_id, views=views)
    return post_id


def _sql(settings, query: str, args: tuple = ()) -> list:
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        rows = db.execute(query, args).fetchall()
    return rows


SCHEDULED = """CREATE TABLE IF NOT EXISTS scheduled_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER, platform TEXT, account TEXT, at TEXT,
    fields TEXT, status TEXT, error TEXT, result TEXT, created TEXT, updated TEXT)"""
TIKTOK = """CREATE TABLE IF NOT EXISTS tiktok_uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER, publish_id TEXT, status TEXT, error TEXT,
    created TEXT, checked TEXT, open_id TEXT, mode TEXT DEFAULT 'draft', privacy_level TEXT, post_id TEXT,
    title TEXT)"""


def _scheduled(settings, clip_id: int, status: str, days_ago: float = 0) -> None:
    at = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(SCHEDULED)
        db.execute(
            "INSERT INTO scheduled_posts (clip_id, platform, at, status, created, updated) "
            "VALUES (?, 'tiktok', ?, ?, ?, ?)",
            (clip_id, at, status, at, at),
        )


def _clipsmith_run(run_id: int):
    from clipsmith.db.models import Run
    from clipsmith.db.session import get_session

    db = get_session()
    try:
        return db.get(Run, run_id)
    finally:
        db.close()


# ---------- radera kampanj ----------


def _old_campaign(settings) -> dict:
    """Den gamla kampanjen med ett klipp utan poster, ett med poster, två körningar och lärandets filer.
    Timmy har en körning på den delade VOD:en."""
    _campaign(settings)
    old_run = _project(settings, "gammal", OLD)
    shared_run = _project(settings, "gammal", SHARED)
    timmy_run = _project(settings, "skiimasktimmy", SHARED)
    _vod(settings, OLD)
    _vod(settings, SHARED)
    loose, loose_files = _clip(settings, "gammal", OLD, old_run, "clip_01_loose")
    posted, posted_files = _clip(settings, "gammal", SHARED, shared_run, "clip_02_posted")
    post_id = _posted(settings, posted, views=2500)
    timmy, timmy_files = _clip(settings, "skiimasktimmy", SHARED, timmy_run, "clip_03_timmy")
    _log(settings).project("gammal", "Gammal")
    for folder in ("viral", "smak"):
        (settings.data_dir / folder).mkdir(parents=True, exist_ok=True)
        (settings.data_dir / folder / "gammal.json").write_text("{}", encoding="utf-8")
        (settings.data_dir / folder / "skiimasktimmy.json").write_text("{}", encoding="utf-8")
    return {
        "runs": [old_run, shared_run],
        "timmy_run": timmy_run,
        "loose": loose,
        "loose_files": loose_files,
        "posted": posted,
        "posted_files": posted_files,
        "post_id": post_id,
        "timmy": timmy,
        "timmy_files": timmy_files,
    }


def test_delete_campaign_that_is_on_and_not_archived(client, settings) -> None:
    _campaign(settings, archived=False)
    path = settings.profiles_dir / "gammal.yaml"
    path.write_text(path.read_text() + "active: true\n", encoding="utf-8")

    response = client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"})

    assert response.status_code == 200, response.text
    assert not path.exists()
    assert (settings.data_dir / "raderade" / "gammal.yaml").exists()


def test_delete_campaign_needs_the_name_as_confirm(client, settings) -> None:
    _campaign(settings, archived=True)
    assert client.delete("/campaign/profiles/gammal").status_code == 400
    assert (
        client.delete("/campaign/profiles/gammal", params={"confirm": "Gammal"}).status_code == 400
    )
    assert (
        client.delete("/campaign/profiles/finns_inte", params={"confirm": "finns_inte"}).status_code
        == 404
    )
    assert (
        client.delete("/campaign/profiles/_ingen", params={"confirm": "_ingen"}).status_code == 404
    )
    assert client.delete("/campaign/profiles/..", params={"confirm": ".."}).status_code in (
        400,
        404,
    )
    assert (settings.profiles_dir / "gammal.yaml").exists()


def test_delete_campaign_removes_clips_runs_files_and_keeps_posts_and_payment(
    client, settings
) -> None:
    case = _old_campaign(settings)

    response = client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["profile"] == "gammal"
    assert body["clips_deleted"] == [case["loose"]]
    assert body["clips_kept"] == [case["posted"]]
    assert sorted(body["runs_deleted"]) == sorted(case["runs"])
    assert body["projects_deleted"] == 1
    assert body["freed_bytes"] > 3 * MB
    assert body["saved"] == "klippdata/raderade/gammal.yaml"
    assert "profiles/gammal.yaml" in body["files_deleted"]
    # Klipp utan poster: rad och filer bort. Klipp med poster: raden, posten och visningarna kvar, filerna bort.
    log = _log(settings)
    assert [c["id"] for c in log.list() if c["profile"] == "gammal"] == [case["posted"]]
    assert not any(path.exists() for path in case["loose_files"] + case["posted_files"])
    assert [p["id"] for p in log.posts(case["posted"])] == [case["post_id"]]
    assert log.views_history(case["post_id"])
    # Körningar och projekt bort i klipp.db och clipsmith.db.
    assert [r["run_id"] for r in log.runs()] == [case["timmy_run"]]
    assert all(_clipsmith_run(run_id) is None for run_id in case["runs"])
    assert _clipsmith_run(case["timmy_run"]) is not None
    assert [p["profile"] for p in log.projects()] == []
    # VOD-filen bort, men inte den som Timmy också använder.
    assert not (settings.work_dir / OLD / f"{OLD}.mp4").exists()
    assert (settings.work_dir / SHARED / f"{SHARED}.mp4").exists()
    # Profilen, config-filen och lärandets filer bort. Timmys filer kvar.
    assert not (settings.profiles_dir / "gammal.yaml").exists()
    assert not (settings.root / "config.gammal.yaml").exists()
    assert (settings.root / "config.timmy.yaml").exists()
    for folder in ("viral", "smak"):
        assert not (settings.data_dir / folder / "gammal.json").exists()
        assert (settings.data_dir / folder / "skiimasktimmy.json").exists()
    assert all(path.exists() for path in case["timmy_files"])
    # Betalningsreglerna sparas, så att intjänat fortsätter stämma.
    saved = yaml.safe_load(
        (settings.data_dir / "raderade" / "gammal.yaml").read_text(encoding="utf-8")
    )
    assert saved["payment"]["cpm_usd"] == 1.0 and saved["payment"]["min_views"] == 2000
    assert saved["id"] == "gammal"


def test_delete_campaign_is_refused_while_a_project_runs(client, settings) -> None:
    _campaign(settings)
    run_id = _project(settings, "gammal", OLD, status="running")
    _vod(settings, OLD)
    response = client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"})
    assert response.status_code == 409
    assert response.json()["detail"]["reasons"]
    assert (settings.profiles_dir / "gammal.yaml").exists()
    assert (settings.work_dir / OLD / f"{OLD}.mp4").exists()
    assert _log(settings).run(run_id) is not None


def test_delete_campaign_is_refused_while_a_clip_waits_for_upload(client, settings) -> None:
    _campaign(settings)
    run_id = _project(settings, "gammal", OLD)
    clip_id, files = _clip(settings, "gammal", OLD, run_id)
    _scheduled(settings, clip_id, "waiting")
    response = client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"})
    assert response.status_code == 409
    assert any("scheduled" in r for r in response.json()["detail"]["reasons"])
    assert all(path.exists() for path in files)


# ---------- radera klipp ----------


def test_delete_clip_removes_the_row_and_its_files_only(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, files = _clip(settings, "skiimasktimmy", OLD, run_id, "clip_01_a")
    other, other_files = _clip(settings, "skiimasktimmy", OLD, run_id, "clip_01_ab")

    response = client.delete(f"/campaign/clips/{clip_id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clip_id"] == clip_id
    assert body["freed_bytes"] == 6000
    assert len(body["files_deleted"]) == 6
    assert not any(path.exists() for path in files)
    assert all(path.exists() for path in other_files)
    assert [c["id"] for c in _log(settings).list()] == [other]
    assert client.delete(f"/campaign/clips/{clip_id}").status_code == 404


def test_delete_clip_lists_every_reason_it_is_refused(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, files = _clip(settings, "skiimasktimmy", OLD, run_id, "clip_01_a")
    post_id = _posted(settings, clip_id)
    _scheduled(settings, clip_id, "waiting")
    _scheduled(settings, clip_id, "running")
    _clip(settings, "skiimasktimmy", OLD, run_id, "clip_01_v", version_of=clip_id)

    response = client.delete(f"/campaign/clips/{clip_id}")

    assert response.status_code == 409
    detail = response.json()["detail"]
    reasons = " ".join(detail["reasons"]).lower()
    assert (
        "post" in reasons
        and "scheduled" in reasons
        and "uploaded" in reasons
        and "version" in reasons
    )
    assert [p["id"] for p in detail["posts"]] == [post_id]
    assert detail["posts"][0]["url"].startswith("https://www.tiktok.com/")
    assert all(path.exists() for path in files)


def test_delete_clip_is_refused_while_tiktok_uploads_it(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, _ = _clip(settings, "skiimasktimmy", OLD, run_id)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(TIKTOK)
        db.execute(
            "INSERT INTO tiktok_uploads (clip_id, status, mode) VALUES (?, 'processing', 'direct')",
            (clip_id,),
        )
    response = client.delete(f"/campaign/clips/{clip_id}")
    assert response.status_code == 409
    assert any("TikTok" in r for r in response.json()["detail"]["reasons"])


def test_delete_clip_never_removes_files_outside_out(client, settings) -> None:
    outside = settings.root / "egen" / "clip.mp4"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    clip_id = _log(settings).add(
        vod_id="upload", profile="skiimasktimmy", file=str(outside), title="t", caption="c"
    )
    response = client.delete(f"/campaign/clips/{clip_id}")
    assert response.status_code == 200
    assert response.json()["files_deleted"] == []
    assert outside.exists()


def test_delete_clip_keeps_files_another_clip_points_to(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, files = _clip(settings, "skiimasktimmy", OLD, run_id)
    twin = _log(settings).add(
        vod_id=OLD, profile="skiimasktimmy", file=str(files[0]), title="t", caption="c"
    )
    assert client.delete(f"/campaign/clips/{clip_id}").json()["files_deleted"] == []
    assert all(path.exists() for path in files)
    assert [c["id"] for c in _log(settings).list()] == [twin]


# ---------- radera körning ----------


def test_delete_run_removes_it_in_both_databases_with_clips_and_files(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    other_run = _project(settings, "skiimasktimmy", OLD)
    _vod(settings, OLD)
    clip_id, files = _clip(settings, "skiimasktimmy", OLD, run_id)
    kept, kept_files = _clip(settings, "skiimasktimmy", OLD, other_run)
    (settings.out_dir / OLD / f"run_{run_id}" / "picks.json").write_text("[]", encoding="utf-8")

    response = client.delete(f"/campaign/runs/{run_id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == run_id and body["clips_deleted"] == [clip_id]
    assert body["vod_deleted"] is False  # den andra körningen använder VOD:en
    assert _log(settings).run(run_id) is None and _clipsmith_run(run_id) is None
    assert not (settings.out_dir / OLD / f"run_{run_id}").exists()
    assert all(path.exists() for path in kept_files)
    assert (settings.work_dir / OLD / f"{OLD}.mp4").exists()
    assert [c["id"] for c in _log(settings).list()] == [kept]

    assert client.delete(f"/campaign/runs/{other_run}").json()["vod_deleted"] is True
    assert not (settings.work_dir / OLD / f"{OLD}.mp4").exists()
    assert client.delete(f"/campaign/runs/{other_run}").status_code == 404


@pytest.mark.parametrize("status", ["pending", "running"])
def test_delete_run_is_refused_while_it_runs(client, settings, status) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD, status=status)
    clip_id, files = _clip(settings, "skiimasktimmy", OLD, run_id)
    response = client.delete(f"/campaign/runs/{run_id}")
    assert response.status_code == 409
    assert _log(settings).run(run_id) is not None
    assert all(path.exists() for path in files)


def test_delete_run_is_refused_when_a_clip_has_posts(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, files = _clip(settings, "skiimasktimmy", OLD, run_id)
    _posted(settings, clip_id)
    response = client.delete(f"/campaign/runs/{run_id}")
    assert response.status_code == 409
    assert any(f"#{clip_id}" in r for r in response.json()["detail"]["reasons"])
    assert all(path.exists() for path in files)
    assert _clipsmith_run(run_id) is not None


# ---------- städa ----------


def _backups(settings) -> dict:
    """Fem backuper av klipp.db, två av en profil och en config-backup. Äldst först."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    made = {
        "klipp": [
            settings.data_dir / name
            for name in (
                "klipp.db.bak-2026-11-12",
                "klipp.db.fore-projekt-20261118",
                "klipp.db.backup-20261129",
                "klipp.db.backup-20261130",
                "klipp.db.backup-20261130-2",
            )
        ],
        "profile": [
            settings.profiles_dir / "skiimasktimmy.yaml.backup-20261129",
            settings.profiles_dir / "skiimasktimmy.yaml.bak-2026-11-30",
        ],
        "config": [settings.root / "config.timmy.yaml.backup-20261129"],
    }
    now = time.time()
    for group in made.values():
        for n, path in enumerate(group):
            path.write_bytes(b"b" * 100)
            os.utime(path, (now - 1000 + n, now - 1000 + n))
    return made


def test_backups_keep_the_three_newest_per_file(client, settings) -> None:
    made = _backups(settings)
    names = {p.name for group in made.values() for p in group}

    dry = client.post("/campaign/cleanup/backups", json={"dry_run": True}).json()

    assert dry["dry_run"] is True
    assert sorted(dry["removed"]) == [
        "klippdata/klipp.db.bak-2026-11-12",
        "klippdata/klipp.db.fore-projekt-20261118",
    ]
    assert dry["freed_bytes"] == 200
    assert all(p.exists() for group in made.values() for p in group)

    done = client.post("/campaign/cleanup/backups", json={"dry_run": False}).json()

    assert done["dry_run"] is False and sorted(done["removed"]) == sorted(dry["removed"])
    left = {p.name for group in made.values() for p in group if p.exists()}
    assert names - left == {"klipp.db.bak-2026-11-12", "klipp.db.fore-projekt-20261118"}
    assert (settings.profiles_dir / "skiimasktimmy.yaml").exists()


def test_old_scheduled_posts_and_hidden_scout_suggestions(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, _ = _clip(settings, "skiimasktimmy", OLD, run_id)
    _scheduled(settings, clip_id, "done", days_ago=40)
    _scheduled(settings, clip_id, "cancelled", days_ago=31)
    _scheduled(settings, clip_id, "cancelled", days_ago=5)
    _scheduled(settings, clip_id, "failed", days_ago=40)
    _scheduled(settings, clip_id, "waiting", days_ago=40)
    Scout(settings)
    old = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(timespec="seconds")
    new = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.executemany(
            "INSERT INTO scout_campaigns (ref, data, updated, dismissed) VALUES (?, '{}', ?, ?)",
            [("a", old, 1), ("b", new, 1), ("c", old, 0)],
        )

    overview = client.get("/campaign/cleanup").json()
    assert overview["scheduled_old"] == 2
    assert overview["scout_hidden"] == 1

    dry = client.post("/campaign/cleanup/scheduled", json={"dry_run": True}).json()
    assert (dry["removed"], dry["dry_run"]) == (2, True)
    assert len(_sql(settings, "SELECT id FROM scheduled_posts")) == 5
    assert (
        client.post("/campaign/cleanup/scheduled", json={"dry_run": False}).json()["removed"] == 2
    )
    assert sorted(r[0] for r in _sql(settings, "SELECT status FROM scheduled_posts")) == [
        "cancelled",
        "failed",
        "waiting",
    ]

    assert client.post("/campaign/cleanup/scout", json={"dry_run": True}).json()["removed"] == 1
    assert client.post("/campaign/cleanup/scout", json={"dry_run": False}).json()["removed"] == 1
    assert sorted(r[0] for r in _sql(settings, "SELECT ref FROM scout_campaigns")) == ["b", "c"]


def test_cleanup_works_before_the_tables_exist(client, settings) -> None:
    overview = client.get("/campaign/cleanup").json()
    assert (overview["scheduled_old"], overview["scout_hidden"]) == (0, 0)
    assert client.post("/campaign/cleanup/scheduled", json={}).json()["removed"] == 0
    assert client.post("/campaign/cleanup/scout", json={}).json()["removed"] == 0
    assert client.post("/campaign/cleanup/backups", json={}).json()["removed"] == []


def test_overview_shows_disk_and_vods_per_campaign_and_backups(client, settings) -> None:
    case = _old_campaign(settings)
    _backups(settings)

    body = client.get("/campaign/cleanup").json()

    old = next(c for c in body["campaigns"] if c["profile"] == "gammal")
    assert old["archived"] is True and old["active"] is True
    assert old["work_bytes"] >= 6 * MB
    assert old["out_bytes"] == 12000
    vods = {v["vod_id"]: v for v in old["vods"]}
    assert set(vods) == {OLD, SHARED}
    assert vods[OLD]["bytes"] == 3 * MB and vods[OLD]["in_use"] is False
    assert vods[SHARED]["other_campaigns"] == ["skiimasktimmy"]
    assert sorted(vods[OLD]["run_ids"]) == [case["runs"][0]]
    klipp = next(b for b in body["backups"] if b["file"] == "klippdata/klipp.db")
    assert len(klipp["keep"]) == 3 and len(klipp["remove"]) == 2
    assert klipp["keep"][0]["path"] == "klippdata/klipp.db.backup-20261130-2"  # nyast först
    assert body["backups_remove_bytes"] == 200


def test_cleanup_vods_removes_a_campaigns_vods_but_warns_for_top_clips(client, settings) -> None:
    _campaign(settings)
    done = _project(settings, "gammal", OLD)
    top = _project(settings, "gammal", SHARED)
    running = _project(settings, "gammal", "2900000003", status="running")
    for vod in (OLD, SHARED, "2900000003"):
        _vod(settings, vod)
    clip_id, _ = _clip(settings, "gammal", SHARED, top)
    _posted(settings, clip_id, views=12000)

    body = client.post("/campaign/cleanup/vods", json={"profile": "gammal"}).json()

    assert [v["vod_id"] for v in body["removed"]] == [OLD]
    assert body["freed_bytes"] == 3 * MB
    assert [
        (v["vod_id"], v["clips"][0]["id"], v["clips"][0]["views"]) for v in body["warnings"]
    ] == [(SHARED, clip_id, 12000)]
    assert [v["vod_id"] for v in body["skipped"]] == ["2900000003"]
    assert (settings.work_dir / SHARED / f"{SHARED}.mp4").exists()
    assert (settings.work_dir / "2900000003" / "2900000003.mp4").exists()
    assert (settings.work_dir / OLD / "transcript.json").exists()  # bara VOD-filen och delarna

    forced = client.post("/campaign/cleanup/vods", json={"profile": "gammal", "force": True}).json()
    assert [v["vod_id"] for v in forced["removed"]] == [SHARED]
    assert not (settings.work_dir / SHARED / f"{SHARED}.mp4").exists()
    assert _log(settings).run(done) is not None and _log(settings).run(running) is not None


def test_cleanup_vods_needs_a_known_campaign(client, settings) -> None:
    assert client.post("/campaign/cleanup/vods", json={"profile": "finns_inte"}).status_code == 404
    assert client.post("/campaign/cleanup/vods", json={"profile": "../x"}).status_code == 400


def test_delete_run_from_before_run_folders_takes_the_vods_clips_only_when_alone(
    client, settings
) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    old_file = settings.out_dir / OLD / "clip_01_old.mp4"
    old_file.parent.mkdir(parents=True)
    old_file.write_bytes(b"o" * 10)
    clip_id = _log(settings).add(
        vod_id=OLD, profile="skiimasktimmy", file=str(old_file), title="t", caption="c"
    )

    body = client.delete(f"/campaign/runs/{run_id}").json()

    assert body["clips_deleted"] == [clip_id]
    assert body["files_deleted"] == [f"out/{OLD}/clip_01_old.mp4"]
    assert not old_file.exists()


def test_delete_campaign_keeps_the_original_of_a_posted_version(client, settings) -> None:
    _campaign(settings)
    run_id = _project(settings, "gammal", OLD)
    original, original_files = _clip(settings, "gammal", OLD, run_id, "clip_01_orig")
    version, _ = _clip(settings, "gammal", OLD, run_id, "clip_01_vers", version_of=original)
    _posted(settings, version)

    body = client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"}).json()

    assert (body["clips_deleted"], body["clips_kept"]) == ([], [original, version])
    assert _log(settings).family(version) == [original, version]
    assert not any(path.exists() for path in original_files)


@pytest.mark.parametrize("vod_id", ["..", "."])
def test_delete_run_never_leaves_out_with_a_strange_vod_id(client, settings, vod_id) -> None:
    settings.out_dir.mkdir()
    run_id = _project(settings, "skiimasktimmy", vod_id)
    keep = (settings.out_dir / vod_id / f"run_{run_id}" / "picks.json").resolve()
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text("[]", encoding="utf-8")
    assert client.delete(f"/campaign/runs/{run_id}").status_code == 200
    assert keep.exists()
    assert settings.out_dir.exists()


def test_delete_campaign_frees_its_youtube_channel_for_a_new_pack(
    client, settings, monkeypatch
) -> None:
    from campaign import schedule
    from campaign.kanalpaket import Packs

    from .test_kanalpaket import NOW, connect_accounts

    monkeypatch.setattr(schedule, "_now", lambda: NOW)
    connect_accounts(settings)
    _campaign(settings, archived=False)
    Packs(settings).create("gammal", {"name": "Gammal", "youtube": "UC1"})

    assert (
        client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"}).status_code == 200
    )

    assert _sql(settings, "SELECT * FROM channel_packs WHERE profile = 'gammal'") == []
    assert (
        Packs(settings).create("skiimasktimmy", {"name": "Ny", "youtube": "UC1"})["youtube"]
        == "UC1"
    )
