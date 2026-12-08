"""Receptbokens vägar. Analysen själv är låtsad: den sparar bara vad den fick."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from campaign import api, receptbok, receptbok_api

LINK = "https://www.tiktok.com/@a/video/1"


@pytest.fixture
def calls(monkeypatch):
    calls: list[dict] = []

    def analyse(settings, rid, sources, profile, tmp, brain=None):
        calls.append(
            {
                "id": rid,
                "sources": sources,
                "profile": profile,
                "tmp": tmp,
                "files": sorted(p.name for p in tmp.iterdir()),
            }
        )

    monkeypatch.setattr(receptbok, "analyse", analyse)
    return calls


@pytest.fixture
def client(settings, calls, monkeypatch) -> TestClient:
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    monkeypatch.setattr(receptbok_api, "RUNNING", {"id": None})
    monkeypatch.setattr(api, "storage", lambda settings: {"connected": True})
    monkeypatch.setattr(receptbok, "rea_installed", lambda: True)
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def test_post_links_starts_an_analysis(client, calls, settings):
    response = client.post(
        "/campaign/receptbok",
        json={"urls": [LINK, LINK.replace("1", "2")], "profile": "skiimasktimmy", "genre": None},
    )
    assert response.status_code == 202, response.text
    recipe = response.json()
    assert recipe["status"] == "running" and recipe["profile"] == "skiimasktimmy"
    assert (
        recipe["streamer"]
        and recipe["clips"] == []
        and recipe["concept"] is None
        and recipe["cost_usd"] == 0
    )
    assert calls[0]["id"] == recipe["id"] and calls[0]["sources"] == [
        {"url": LINK},
        {"url": LINK.replace("1", "2")},
    ]
    assert calls[0]["profile"].name == "skiimasktimmy"
    assert calls[0]["tmp"].parent == settings.work_dir
    assert receptbok_api.RUNNING["id"] is None  # jobbet är klart


def test_genre_alone_and_no_choice_both_work(client):
    assert (
        client.post("/campaign/receptbok", json={"urls": [LINK], "genre": "prat"}).json()["genre"]
        == "prat"
    )
    assert client.post("/campaign/receptbok", json={"urls": [LINK]}).status_code == 202


@pytest.mark.parametrize(
    "body",
    [
        {"urls": []},
        {"urls": [LINK] * 6},
        {"urls": ["http://www.tiktok.com/@a/video/1"]},
        {"urls": ["https://example.com/v.mp4"]},
        {"urls": [LINK], "genre": "sport"},
        {"urls": [LINK], "profile": "../x"},
        {"urls": [LINK], "profile": "finns-inte"},
    ],
)
def test_wrong_input_gives_400(client, calls, body, settings):
    response = client.post("/campaign/receptbok", json=body)
    assert response.status_code == 400, response.text
    assert isinstance(response.json()["detail"], str)
    assert calls == [] and receptbok.list_recipes(settings) == []


def test_only_one_analysis_at_a_time(client, calls, settings):
    receptbok_api.RUNNING["id"] = 5
    response = client.post("/campaign/receptbok", json={"urls": [LINK]})
    assert response.status_code == 409
    assert calls == [] and not list(settings.work_dir.glob("receptbok-*"))
    assert client.get("/campaign/receptbok").json()["running"] is True


def test_ssd_missing_stops_the_analysis(client, monkeypatch):
    monkeypatch.setattr(api, "storage", lambda settings: {"connected": False})
    response = client.post("/campaign/receptbok", json={"urls": [LINK]})
    assert response.status_code == 400 and response.json()["detail"] == api.SSD_MISSING


def test_upload_saves_the_files_in_the_temporary_folder(client, calls):
    files = [
        ("files", ("a.mp4", b"video-a", "video/mp4")),
        ("files", ("b.MOV", b"video-b", "video/quicktime")),
    ]
    response = client.post("/campaign/receptbok/upload", files=files, data={"genre": "fps"})
    assert response.status_code == 202, response.text
    assert response.json()["genre"] == "fps"
    sources = calls[0]["sources"]
    assert [s["filename"] for s in sources] == ["a.mp4", "b.MOV"]
    assert calls[0]["files"] == ["upload_0.mp4", "upload_1.mov"]


def test_upload_too_big_or_wrong_type_gives_400_and_leaves_nothing(
    client, calls, monkeypatch, settings
):
    monkeypatch.setattr(receptbok_api, "MAX_BYTES", 4)
    response = client.post(
        "/campaign/receptbok/upload", files=[("files", ("a.mp4", b"12345", "video/mp4"))]
    )
    assert response.status_code == 400 and "100 MB" in response.json()["detail"]
    response = client.post(
        "/campaign/receptbok/upload", files=[("files", ("a.txt", b"1", "text/plain"))]
    )
    assert response.status_code == 400
    assert calls == [] and not list(settings.work_dir.glob("receptbok-*"))
    assert receptbok.list_recipes(settings) == []


def test_get_list_one_and_404(client, settings):
    a = receptbok.create(settings, "skiimasktimmy", "timmy", "fps", 1)
    b = receptbok.create(settings, None, None, "prat", 1)
    data = client.get("/campaign/receptbok").json()
    assert data["running"] is False and [r["id"] for r in data["recipes"]] == [b["id"], a["id"]]
    assert [r["id"] for r in client.get("/campaign/receptbok?genre=prat").json()["recipes"]] == [
        b["id"]
    ]
    assert [
        r["id"] for r in client.get("/campaign/receptbok?profile=skiimasktimmy").json()["recipes"]
    ] == [a["id"]]
    assert client.get(f"/campaign/receptbok/{a['id']}").json()["genre"] == "fps"
    assert client.get("/campaign/receptbok/999").status_code == 404


def test_thumbs(client, settings):
    folder = settings.data_dir / "receptbok" / "7"
    folder.mkdir(parents=True)
    Image.new("RGB", (32, 32)).save(folder / "1_2.jpg")
    response = client.get("/campaign/receptbok/7/thumbs/1/2")
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"
    assert client.get("/campaign/receptbok/7/thumbs/1/3").status_code == 404
    assert client.get("/campaign/receptbok/7/thumbs/x/1").status_code == 422


def test_the_same_link_twice_is_analysed_once(client, calls):
    response = client.post(
        "/campaign/receptbok", json={"urls": [LINK, f" {LINK} ", LINK + "?lang=en"]}
    )
    assert response.status_code == 202, response.text
    assert calls[0]["sources"] == [{"url": LINK}]
    assert response.json()["title"] == "Analysing 1 clip"


def test_without_rea_video_nothing_starts(client, calls, monkeypatch, settings):
    monkeypatch.setattr(receptbok, "rea_installed", lambda: False)
    response = client.post("/campaign/receptbok", json={"urls": [LINK]})
    assert response.status_code == 400 and "rea-video" in response.json()["detail"]
    files = [("files", ("a.mp4", b"video-a", "video/mp4"))]
    assert client.post("/campaign/receptbok/upload", files=files).status_code == 400
    assert calls == [] and not list(settings.work_dir.glob("receptbok-*"))


def test_a_running_row_without_a_job_shows_as_failed(client, settings):
    row = receptbok.create(settings, None, None, None, 1)  # appen stängdes mitt i
    listed = client.get("/campaign/receptbok").json()["recipes"][0]
    assert listed["status"] == "failed" and listed["error"] == receptbok.STOPPED
    assert listed["step"] is None
    assert client.get(f"/campaign/receptbok/{row['id']}").json()["status"] == "failed"
    receptbok_api.RUNNING["id"] = row["id"]  # jobbet lever: raden står som running
    assert client.get(f"/campaign/receptbok/{row['id']}").json()["status"] == "running"


def test_a_new_analysis_removes_old_temporary_folders(client, calls, settings):
    old = receptbok.new_tmp(settings)
    (old / "v.mp4").write_bytes(b"video")
    assert client.post("/campaign/receptbok", json={"urls": [LINK]}).status_code == 202
    assert not old.exists() and calls[0]["tmp"].exists()
