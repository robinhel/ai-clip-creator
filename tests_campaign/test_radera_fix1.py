"""Radera och städa, fixrunda 1: delade VOD:er, alla poster i 409, raderade/<id>.yaml skrivs aldrig över,
live.json, dry_run som standard, raderade kampanjer i Översikt och Arkiv, och API-nyckeln. Allt i tmp-mappar
med falska databaser. Inga riktiga anrop."""

# ruff: noqa: F811  (fixturerna importeras)
from __future__ import annotations

import sqlite3
import time

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from campaign import api, cleanup, profiles_api
from campaign.live import LiveState

from .test_cleanup import (
    OLD,
    SHARED,
    _backups,
    _campaign,
    _clip,
    _log,
    _old_campaign,
    _posted,
    _project,
    _scheduled,
    _vod,
    client,  # noqa: F401  (fixture)
)
from .test_profiles_api import twitch  # noqa: F401  (fixture)


def _delete(client, name: str = "gammal"):
    return client.delete(f"/campaign/profiles/{name}", params={"confirm": name})


# ---------- API-nyckeln ----------


def test_every_deleting_route_needs_the_api_key(client, settings, monkeypatch) -> None:
    client.app.include_router(profiles_api.router)
    case = _old_campaign(settings)
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    calls = [
        client.delete("/campaign/profiles/gammal", params={"confirm": "gammal"}),
        client.delete(f"/campaign/clips/{case['loose']}"),
        client.delete(f"/campaign/runs/{case['runs'][0]}"),
        client.post("/campaign/cleanup/vods", json={"profile": "gammal", "force": True}),
        client.post("/campaign/cleanup/backups", json={"dry_run": False}),
        client.post("/campaign/cleanup/scheduled", json={"dry_run": False}),
        client.post("/campaign/cleanup/scout", json={"dry_run": False}),
        client.put("/campaign/profiles/gammal/archived", json={"archived": False}),
    ]
    assert [r.status_code for r in calls] == [401] * len(calls)
    assert (settings.profiles_dir / "gammal.yaml").exists()
    assert (settings.work_dir / OLD / f"{OLD}.mp4").exists()
    assert [c["id"] for c in _log(settings).list() if c["id"] == case["loose"]]
    assert "archived: true" in (settings.profiles_dir / "gammal.yaml").read_text()


# ---------- dry_run ----------


def test_cleanup_without_dry_run_never_deletes(client, settings) -> None:
    made = _backups(settings)
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, _ = _clip(settings, "skiimasktimmy", OLD, run_id)
    _scheduled(settings, clip_id, "done", days_ago=40)
    for what in ("backups", "scheduled", "scout"):
        body = client.post(f"/campaign/cleanup/{what}", json={}).json()
        assert body["dry_run"] is True, what
    assert all(p.exists() for group in made.values() for p in group)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        assert db.execute("SELECT COUNT(*) FROM scheduled_posts").fetchone()[0] == 1


def test_a_dry_run_reads_while_something_else_holds_the_write_lock(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    clip_id, _ = _clip(settings, "skiimasktimmy", OLD, run_id)
    _scheduled(settings, clip_id, "done", days_ago=40)
    other = sqlite3.connect(settings.data_dir / "klipp.db", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        assert cleanup.remove_old(settings, "scheduled", dry_run=True)["removed"] == 1
        assert time.monotonic() - started < 2
    finally:
        other.execute("ROLLBACK")
        other.close()


# ---------- radera kampanj ----------


def test_a_shared_vod_is_skipped_also_with_force(client, settings) -> None:
    _old_campaign(settings)
    for force in (False, True):
        body = client.post(
            "/campaign/cleanup/vods", json={"profile": "gammal", "force": force}
        ).json()
        skipped = {v["vod_id"]: v["reason"] for v in body["skipped"]}
        assert "skiimasktimmy" in skipped[SHARED]
        assert SHARED not in [v["vod_id"] for v in body["removed"]]
    assert (settings.work_dir / SHARED / f"{SHARED}.mp4").exists()
    assert not (settings.work_dir / OLD / f"{OLD}.mp4").exists()


def test_delete_campaign_stops_watching_it_live(client, settings) -> None:
    _old_campaign(settings)
    state = LiveState(settings)
    state.set_watching("gammal", True)
    state.set_watching("skiimasktimmy", True)
    assert _delete(client).status_code == 200
    assert state.watching() == ["skiimasktimmy"]


def test_a_saved_deleted_campaign_is_never_written_over(client, settings) -> None:
    _old_campaign(settings)
    saved = settings.data_dir / "raderade" / "gammal.yaml"
    saved.parent.mkdir(parents=True)
    saved.write_text("payment:\n  cpm_usd: 9.0\n", encoding="utf-8")

    response = _delete(client)

    assert response.status_code == 409
    assert "raderade" in " ".join(response.json()["detail"]["reasons"])
    assert saved.read_text(encoding="utf-8") == "payment:\n  cpm_usd: 9.0\n"
    assert (settings.profiles_dir / "gammal.yaml").exists()
    assert [r["profile"] for r in _log(settings).runs()].count("gammal") == 2


def _create(settings, monkeypatch, deleted: tuple[str, ...], channel: str = "nykanal"):
    """POST /campaign/profiles med raderade/<id>.yaml för varje id i deleted."""
    import shutil

    from .conftest import PAKET

    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    (settings.data_dir / "raderade").mkdir(parents=True, exist_ok=True)
    for profile_id in deleted:
        (settings.data_dir / "raderade" / f"{profile_id}.yaml").write_text(
            f"id: {profile_id}\n", encoding="utf-8"
        )
    return TestClient(app).post("/campaign/profiles", json={"channel": channel, "streamer": "Ny"})


def test_a_new_campaign_for_a_deleted_id_gets_the_next_free_id(
    settings, twitch, monkeypatch
) -> None:
    response = _create(settings, monkeypatch, ("nykanal",))

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["name"], body["channel"]) == (
        "nykanal_2",
        "nykanal",
    )  # kanalen är kvar, bara id:t byts
    assert not (settings.profiles_dir / "nykanal.yaml").exists()
    profile = yaml.safe_load((settings.profiles_dir / "nykanal_2.yaml").read_text(encoding="utf-8"))
    assert profile["name"] == "nykanal_2"
    assert profile["clipsmith_config"] == "config.nykanal_2.yaml"
    assert profile["caption"]["must_include"] == ["twitch.tv/nykanal"]
    assert profile["caption"]["hashtags"][0] == "#nykanal"
    config = yaml.safe_load((settings.root / "config.nykanal_2.yaml").read_text(encoding="utf-8"))
    assert config["channels"] == ["nykanal"]
    assert (settings.data_dir / "raderade" / "nykanal.yaml").read_text(
        encoding="utf-8"
    ) == "id: nykanal\n"


def test_with_id_2_also_deleted_the_new_campaign_gets_id_3(settings, twitch, monkeypatch) -> None:
    response = _create(settings, monkeypatch, ("nykanal", "nykanal_2"))

    assert response.status_code == 201, response.text
    assert response.json()["name"] == "nykanal_3"


def test_a_live_campaign_on_the_free_id_still_gives_409(settings, twitch, monkeypatch) -> None:
    """Som i dag: finns kampanjen redan blir det 409, så webben kan länka till den."""
    (settings.profiles_dir / "nykanal_2.yaml").write_text("name: nykanal_2\n", encoding="utf-8")

    response = _create(settings, monkeypatch, ("nykanal",))

    assert response.status_code == 409
    assert "nykanal_2" in response.json()["detail"]
    assert not (settings.root / "config.nykanal_3.yaml").exists()


def test_a_long_id_stays_inside_40_characters(settings, twitch, monkeypatch) -> None:
    long = "a" * 40
    twitch.channels[long] = "Long"

    response = _create(settings, monkeypatch, (long,), channel=long)

    assert response.status_code == 201, response.text
    assert response.json()["name"] == "a" * 38 + "_2"


def test_a_clipsmith_config_that_is_not_text_does_not_stop_the_delete(client, settings) -> None:
    _campaign(settings)
    _campaign(settings, "trasig", archived=False)
    path = settings.profiles_dir / "trasig.yaml"
    path.write_text(
        path.read_text().replace("clipsmith_config: config.trasig.yaml", "clipsmith_config: [a]")
    )
    assert "clipsmith_config: [a]" in path.read_text()
    assert _delete(client).status_code == 200


def test_clipsmith_db_failing_after_klipp_db_still_removes_the_files(
    client, settings, monkeypatch
) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    _, files = _clip(settings, "skiimasktimmy", OLD, run_id)

    def broken(self) -> None:
        raise OperationalError("COMMIT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(Session, "commit", broken)

    response = client.delete(f"/campaign/runs/{run_id}")

    assert response.status_code == 200, response.text
    assert not any(path.exists() for path in files)
    assert _log(settings).run(run_id) is None


# ---------- radera körning ----------


def test_delete_run_sends_the_posts_of_every_clip(client, settings) -> None:
    run_id = _project(settings, "skiimasktimmy", OLD)
    first, _ = _clip(settings, "skiimasktimmy", OLD, run_id, "clip_01_a")
    second, _ = _clip(settings, "skiimasktimmy", OLD, run_id, "clip_02_b")
    posts = [_posted(settings, first), _posted(settings, second)]

    response = client.delete(f"/campaign/runs/{run_id}")

    assert response.status_code == 409
    assert sorted(p["id"] for p in response.json()["detail"]["posts"]) == sorted(posts)


# ---------- siffrorna ----------


def test_summary_for_an_unknown_campaign_is_empty(client) -> None:
    response = client.get("/campaign/summary", params={"profile": "finnsinte"})
    assert response.status_code == 200
    body = response.json()
    assert (body["counts"], body["todo"]) == ({}, [])
    assert (body["earnings"]["estimated_usd"], body["earnings"]["per_clip"]) == (0, [])


def test_summary_counts_deleted_campaigns_only_in_earnings(client, settings) -> None:
    case = _old_campaign(settings)
    assert _delete(client).status_code == 200

    body = client.get("/campaign/summary").json()

    assert sum(body["counts"].values()) == 1  # bara Timmys klipp
    assert not [t for t in body["todo"] if f"#{case['posted']} " in t]
    assert case["posted"] in [c["id"] for c in body["earnings"]["per_clip"]]


def test_deleted_payment_never_reads_outside_the_folder(settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "x.yaml").write_text("payment:\n  cpm_usd: 5\n", encoding="utf-8")
    (settings.data_dir / "raderade").mkdir()
    assert api._deleted_payment("../x", settings) == {}


# ---------- GET /campaign/deleted ----------


def test_deleted_campaigns_show_what_they_earned(client, settings) -> None:
    assert client.get("/campaign/deleted").json() == {"campaigns": []}
    case = _old_campaign(settings)
    _log(settings).update_post(case["post_id"], status="betald")
    assert _delete(client).status_code == 200
    raderade = settings.data_dir / "raderade"
    (raderade / "Bad Name.yaml").write_text("id: x\n", encoding="utf-8")
    (raderade / "utan_namn.yaml").write_text("payment: {}\n", encoding="utf-8")

    body = client.get("/campaign/deleted").json()

    saved = yaml.safe_load((raderade / "gammal.yaml").read_text(encoding="utf-8"))
    assert body["campaigns"] == [
        {"id": "gammal", "name": saved["campaign"], "earned": 2.5, "paid": 2.5},
        {"id": "utan_namn", "name": "utan_namn", "earned": 0, "paid": 0},
    ]


def test_overview_counts_a_shared_vod_once(client, settings, monkeypatch) -> None:
    _campaign(settings)
    _project(settings, "gammal", OLD)
    _project(settings, "skiimasktimmy", OLD)
    _vod(settings, OLD)
    counted: list[str] = []
    size = cleanup.vodfiles.size
    monkeypatch.setattr(cleanup.vodfiles, "size", lambda v, s: counted.append(v) or size(v, s))

    campaigns = {c["profile"]: c for c in client.get("/campaign/cleanup").json()["campaigns"]}

    assert counted == [OLD]
    for name in ("gammal", "skiimasktimmy"):
        assert [v["bytes"] for v in campaigns[name]["vods"]] == [3 * 1024 * 1024]
        assert campaigns[name]["work_bytes"] >= 3 * 1024 * 1024
