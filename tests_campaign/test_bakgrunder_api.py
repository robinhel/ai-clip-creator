"""API:t för delad skärm: bakgrunderna, kampanjens bildläge och felet när biblioteket är tomt."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, bakgrunder, editor_api, profiles_api
from clipsmith.config.loaders import load_config

from .conftest import PAKET, needs_ffmpeg
from .test_bakgrunder import make_video

LAYOUT = "/campaign/profiles/skiimasktimmy/clip-layout"
EMPTY = "There are no background videos"


@pytest.fixture
def client(settings, monkeypatch) -> TestClient:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    settings.anthropic_api_key = settings.opper_api_key = "test"
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.state.active_run_id = None
    for module in (api, editor_api, profiles_api):
        app.include_router(module.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


@pytest.fixture
def film(settings) -> Path:
    return make_video(bakgrunder.folder(settings.root) / "min film.mp4")


@needs_ffmpeg
def test_list_and_play_a_background(client, film) -> None:
    (found,) = client.get("/campaign/backgrounds").json()
    assert (found["file"], found["title"], found["duration_s"]) == ("min film.mp4", "min film", 0.4)
    part = client.get(found["url"], headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and part.content == film.read_bytes()[:10]
    assert part.headers["content-type"] == "video/mp4"
    assert client.get("/campaign/backgrounds/borta.mp4/file").status_code == 404


@needs_ffmpeg
def test_a_link_out_of_the_library_is_never_shown(client, film, tmp_path) -> None:
    outside = make_video(tmp_path / "hemlig.mp4")
    (film.parent / "ute.mp4").symlink_to(outside)
    assert client.get("/campaign/backgrounds/ute.mp4/file").status_code == 404
    assert [f["file"] for f in client.get("/campaign/backgrounds").json()] == ["min film.mp4"]


@needs_ffmpeg
def test_upload_a_background(client, film) -> None:
    made = client.post(
        "/campaign/backgrounds", files={"file": ("ny.mp4", film.read_bytes(), "video/mp4")}
    )
    assert made.status_code == 200 and made.json() in client.get("/campaign/backgrounds").json()
    bad = client.post("/campaign/backgrounds", files={"file": ("bild.png", b"x", "image/png")})
    assert bad.status_code == 400 and "not supported" in bad.json()["detail"]


def test_writing_needs_the_key(client, settings, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    before = (settings.root / "config.timmy.yaml").read_bytes()
    assert client.post("/campaign/backgrounds", files={"file": ("a.mp4", b"x")}).status_code in (
        401,
        403,
    )
    assert client.put(LAYOUT, json={"mode": "split"}).status_code in (401, 403)
    assert (settings.root / "config.timmy.yaml").read_bytes() == before


def test_layout_changes_only_the_mode_line(client, settings) -> None:
    path = settings.root / "config.timmy.yaml"
    before = path.read_text().splitlines()
    rects = load_config(path).reframe
    for mode in ("split", "stacked", "zoom", "square", "fit", "center"):
        answer = client.put(LAYOUT, json={"mode": mode})
        assert answer.status_code == 200 and answer.json()["mode"] == mode
        assert answer.json() == client.get("/campaign/profiles/skiimasktimmy/reframe").json()
        cfg = load_config(path).reframe
        assert cfg == rects.model_copy(update={"mode": mode})
        changed = [
            new
            for old, new in zip(before, path.read_text().splitlines(), strict=True)
            if old != new
        ]
        assert all(line.strip().startswith("mode:") for line in changed)
        assert len(changed) <= 1


@pytest.mark.parametrize("mode", ["webcam", "none", "", None])
def test_other_layouts_are_refused(client, settings, mode) -> None:
    before = (settings.root / "config.timmy.yaml").read_bytes()
    assert client.put(LAYOUT, json={"mode": mode}).status_code == 422
    assert (
        client.put("/campaign/profiles/finnsinte/clip-layout", json={"mode": "fit"}).status_code
        == 404
    )
    assert (settings.root / "config.timmy.yaml").read_bytes() == before


@needs_ffmpeg
def test_split_with_an_empty_library_stops_the_campaign(client, settings) -> None:
    def problems() -> tuple[bool, bool]:
        (listed,) = [
            p for p in client.get("/campaign/profiles").json() if p["name"] == "skiimasktimmy"
        ]
        detail = client.get("/campaign/profiles/skiimasktimmy").json()
        assert listed["problems"] == detail["problems"]
        return listed["ready"], any(EMPTY in p for p in listed["problems"])

    ready, empty = problems()
    assert not empty  # andra lägen bryr sig inte om biblioteket
    client.put(LAYOUT, json={"mode": "split"})
    assert problems() == (False, True)
    make_video(bakgrunder.folder(settings.root) / "a.mp4")
    assert problems()[1] is False
    client.put(LAYOUT, json={"mode": "square"})
    assert problems() == (True, False)
