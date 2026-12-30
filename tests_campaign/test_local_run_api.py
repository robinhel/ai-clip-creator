"""POST /campaign/runs/local: ett projekt från en mp4 på datorn. Själva körningen är utbytt, inga riktiga anrop."""

from __future__ import annotations

import os
import shutil
import threading
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from campaign import api
from campaign.budget import BudgetExceeded, budget_from_settings, session_scope
from campaign.cli import main
from campaign.cliplog import ClipLog
from campaign.kampanjsession import Sessions
from campaign.kampanjsession_api import SessionGuard
from clipsmith.api.deps import get_db
from clipsmith.db.models import Base

from .conftest import PAKET


@pytest.fixture
def app(settings, monkeypatch) -> FastAPI:
    shutil.copy(PAKET / "profiles" / "blizzard_nordics.yaml", settings.profiles_dir)
    for config in PAKET.glob("config.*.yaml"):
        shutil.copy(config, settings.root)
    object.__setattr__(settings, "opper_api_key", "test")
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    monkeypatch.setattr(api, "probe", lambda path: {"duration": 61.0})
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(engine)

    def db():
        with make() as session:
            yield session

    app = FastAPI()
    app.state.active_run_id = None
    app.include_router(api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    app.dependency_overrides[get_db] = db
    return app


@pytest.fixture
def started(app, monkeypatch) -> list[dict]:
    """Körningarna som startades. Varje körning är klar direkt."""
    runs: list[dict] = []

    def run(run_id, vod_id, profile, game, settings, **kwargs):
        runs.append({"vod_id": vod_id, "profile": profile, "game": game, **kwargs})
        app.state.active_run_id = None

    monkeypatch.setattr(api, "run_campaign_vod", run)
    return runs


@pytest.fixture
def client(app, started) -> TestClient:
    return TestClient(app)


def _file(folder, name: str = "Trailer 1.mp4", content: bytes = b"video"):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    return path


def _start(client, path, profile: str = "blizzard_nordics", **body):
    return client.post("/campaign/runs/local", json={"profile": profile, "path": str(path), **body})


def test_a_file_on_the_computer_becomes_a_running_project(client, settings, started, tmp_path) -> None:
    src = _file(tmp_path / "filer")
    answer = _start(client, src, game="WoW", focus="the dragon")
    assert answer.status_code == 201, answer.text
    assert answer.json()["vod_id"] == "Trailer_1"
    folder = settings.work_dir / "Trailer_1"
    assert (folder / "Trailer_1.mp4").read_bytes() == b"video"
    assert '"messages": []' in (folder / "chat.json").read_text(encoding="utf-8")
    [run] = started
    assert (run["vod_id"], run["local"], run["url"], run["focus"], run["game"]) == (
        "Trailer_1", True, "", "the dragon", "WoW")
    [meta] = ClipLog(settings.data_dir / "klipp.db").runs()
    assert (meta["title"], meta["duration_s"], meta["project_id"] is not None) == ("Trailer 1", 61, True)
    assert src.exists()


def test_a_campaign_with_a_twitch_channel_takes_own_files_like_the_terminal(client, tmp_path) -> None:
    assert _start(client, _file(tmp_path / "filer"), profile="skiimasktimmy").status_code == 201


def test_the_same_file_again_uses_the_same_project_folder(client, started, tmp_path) -> None:
    src = _file(tmp_path / "filer")
    assert [_start(client, src).status_code for _ in range(2)] == [201, 201]
    assert [run["vod_id"] for run in started] == ["Trailer_1", "Trailer_1"]


@pytest.mark.parametrize("other", [b"another video", b"VIDEO"])  # annan storlek, och samma storlek
def test_another_file_with_the_same_name_gets_its_own_project(client, settings, started, tmp_path, other) -> None:
    _start(client, _file(tmp_path / "a"))
    second = _file(tmp_path / "b", content=other)
    os.utime(second, (1, 1))
    _start(client, second)
    assert [run["vod_id"] for run in started] == ["Trailer_1", "Trailer_1_2"]
    assert (settings.work_dir / "Trailer_1" / "Trailer_1.mp4").read_bytes() == b"video"
    assert (settings.work_dir / "Trailer_1_2" / "Trailer_1_2.mp4").read_bytes() == other


def test_a_removed_video_never_lends_its_transcript_to_another_file(client, settings, started, tmp_path) -> None:
    """Ta bort VOD-filen lämnar transkriptet kvar i work/<id>/."""
    src = _file(tmp_path / "a")
    _start(client, src)
    (settings.work_dir / "Trailer_1" / "Trailer_1.mp4").unlink()
    _start(client, _file(tmp_path / "b", content=b"another video"))
    _start(client, src)  # samma fil igen: samma projekt, transkriptet används
    assert [run["vod_id"] for run in started] == ["Trailer_1", "Trailer_1_2", "Trailer_1"]


@pytest.mark.parametrize(("name", "vod_id"), [
    ("2925991945.mp4", "file_2925991945"),  # bara siffror är en Twitch-VOD
    ("2925991945_live_1.mp4", "file_2925991945_live_1"),  # en del från live-klipparen
    ("upload.mp4", "file_upload"),  # mappen för Egna videor
    ("...mp4", "file"), ("..hemlig..klipp.MP4", "hemlig_klipp"), ("Åsa & co.mp4", "sa_co"),
])
def test_the_file_name_becomes_a_safe_id(client, started, tmp_path, name, vod_id) -> None:
    answer = _start(client, _file(tmp_path / "filer", name))
    assert answer.status_code == 201, answer.text
    assert started[0]["vod_id"] == vod_id


def _nothing_copied(settings) -> bool:
    return not settings.work_dir.exists() or not list(settings.work_dir.rglob("*.mp4*"))


@pytest.mark.parametrize("name", ["saknas.mp4", "film.mov", "mapp.mp4"])
def test_only_an_mp4_that_exists_is_taken(client, settings, tmp_path, name) -> None:
    _file(tmp_path / "filer", "film.mov")
    (tmp_path / "filer" / "mapp.mp4").mkdir()
    answer = _start(client, tmp_path / "filer" / name)
    assert answer.status_code == 400 and ".mp4" in answer.json()["detail"] and _nothing_copied(settings)


def test_a_relative_path_is_refused(client, tmp_path, monkeypatch) -> None:
    _file(tmp_path, "a.mp4")
    monkeypatch.chdir(tmp_path)
    assert _start(client, "a.mp4").status_code == 400


def test_a_file_that_is_not_a_video_is_refused(client, settings, tmp_path, monkeypatch) -> None:
    def broken(path):
        raise RuntimeError("ffprobe")

    monkeypatch.setattr(api, "probe", broken)
    assert _start(client, _file(tmp_path / "filer")).status_code == 400 and _nothing_copied(settings)


@pytest.mark.parametrize("profile", ["finns-inte", "_dold", "../profiles/blizzard_nordics"])
def test_an_unknown_campaign_is_refused(client, settings, tmp_path, profile) -> None:
    assert _start(client, _file(tmp_path / "filer"), profile=profile).status_code == 404
    assert _nothing_copied(settings)


def test_a_campaign_that_is_not_ready_is_refused(client, settings, tmp_path) -> None:
    object.__setattr__(settings, "opper_api_key", "")  # Opper är valt men nyckeln saknas
    object.__setattr__(settings, "transcribe_engine", "opper")
    assert _start(client, _file(tmp_path / "filer")).status_code == 400 and _nothing_copied(settings)


def test_wrong_clip_lengths_are_refused_before_the_copy(client, settings, tmp_path) -> None:
    assert _start(client, _file(tmp_path / "filer"), min_s=1).status_code == 400 and _nothing_copied(settings)


def test_only_one_project_at_a_time(client, app, settings, tmp_path) -> None:
    app.state.active_run_id = 7
    assert _start(client, _file(tmp_path / "filer")).status_code == 429 and _nothing_copied(settings)


def test_the_disk_must_have_room_for_the_copy(client, settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(api.estimate, "disk_gb", lambda path: (0.5, 100.0))
    answer = _start(client, _file(tmp_path / "filer"))
    assert answer.status_code == 400 and "disk" in answer.json()["detail"] and _nothing_copied(settings)


def test_a_full_budget_stops_before_the_copy(client, settings, tmp_path, monkeypatch) -> None:
    def full():
        raise BudgetExceeded("The cap is reached.")

    monkeypatch.setattr(api, "budget_from_settings", lambda settings: SimpleNamespace(check=full))
    answer = _start(client, _file(tmp_path / "filer"))
    assert answer.status_code == 400 and "cap" in answer.json()["detail"] and _nothing_copied(settings)
    assert "raise it in .env" in answer.json()["detail"]


@pytest.mark.parametrize("spent", [False, True])
def test_a_campaign_session_without_a_frame_points_to_robins_approve(app, client, settings, tmp_path, spent) -> None:
    app.add_middleware(SessionGuard)
    sessions = Sessions(settings)
    session_id = sessions.open("a/b", "A", "A", "agare")["id"]
    if spent:
        sessions.update(session_id, "agare", {"budget_usd": 1})
        sessions.approve_budget(session_id, 1)
        with session_scope(session_id):
            budget_from_settings(settings).record_apify(1, "test")
    client.headers.update({"X-Kampanj-Owner": "agare", "X-Kampanj-Session": str(session_id)})
    answer = _start(client, _file(tmp_path / "filer"))
    detail = answer.json()["detail"]
    assert answer.status_code == 400 and "cost frame" in detail and _nothing_copied(settings)
    assert "Robin approves" in detail and "start page" in detail and ".env" not in detail


def test_the_name_of_the_game_has_a_longest_length(client, settings, tmp_path) -> None:
    video = _file(tmp_path / "filer")
    assert _start(client, video, game="x" * 301).status_code == 422 and _nothing_copied(settings)
    assert _start(client, video, game="x" * 300).status_code == 201


def test_the_route_needs_the_api_key(client, settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    assert _start(client, _file(tmp_path / "filer")).status_code in (401, 403) and _nothing_copied(settings)


def test_a_failed_copy_leaves_no_half_video(client, settings, tmp_path, monkeypatch) -> None:
    def half(src, target):
        target.write_bytes(b"vi")
        raise OSError("No space left on device")

    monkeypatch.setattr(api.shutil, "copy2", half)
    answer = _start(client, _file(tmp_path / "filer"))
    assert answer.status_code == 500 and _nothing_copied(settings)


def test_two_calls_at_once_never_spoil_each_others_copy(client, settings, tmp_path, monkeypatch) -> None:
    """Den andra nekas medan den första kopierar, och låset för körningar hålls inte under tiden."""
    copying, go_on, real = threading.Event(), threading.Event(), shutil.copy2

    def slow(src, target):
        copying.set()
        assert go_on.wait(5)
        return real(src, target)

    monkeypatch.setattr(api.shutil, "copy2", slow)
    first: list = []
    thread = threading.Thread(target=lambda: first.append(_start(client, _file(tmp_path / "a"))))
    thread.start()
    assert copying.wait(5)
    assert not api._start_lock.locked()
    second = _start(client, _file(tmp_path / "b", content=b"another video"))
    go_on.set()
    thread.join(5)
    assert (first[0].status_code, second.status_code) == (201, 429)
    assert (settings.work_dir / "Trailer_1" / "Trailer_1.mp4").read_bytes() == b"video"


def test_only_register_finds_the_folder_of_a_file_with_spaces(client, settings, tmp_path, monkeypatch) -> None:
    src = _file(tmp_path / "filer", "My Clip.mp4")
    assert _start(client, src).json()["vod_id"] == "My_Clip"
    monkeypatch.setenv("KLIPP_ROOT", str(settings.root))
    monkeypatch.chdir(settings.root)
    assert main(["local", str(src), "--profile", "blizzard_nordics", "--only-register"]) == 0
    assert {run["vod_id"] for run in ClipLog(settings.data_dir / "klipp.db").runs()} == {"My_Clip"}
