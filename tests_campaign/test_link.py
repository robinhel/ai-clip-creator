# ruff: noqa: F811  (fixturerna client och started importeras)
"""Lång video från en länk var som helst (YouTube, Kick, en mp4), inte bara ett Twitch-VOD-nummer.
yt-dlp och hämtningen är låtsade: inget nätverk."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from campaign import api, link, pipeline
from campaign.cliplog import ClipLog
from campaign.workflow import RunCancelled

from .conftest import PAKET, set_profile
from .test_api import client  # noqa: F401  (fixture)
from .test_flow import VOD, _fail_run, started  # noqa: F401  (fixture)

URL = "https://www.youtube.com/watch?v=abc123"
INFO = {
    "title": "Long stream",
    "uploader": "Some Creator",
    "extractor_key": "Youtube",
    "duration": 5400.4,
    "thumbnail": "https://i.ytimg.com/abc.jpg",
    "is_live": False,
}


class FakeYdl:
    """Låtsas-yt-dlp. `info` är svaret från extract_info; `download` skriver filen i outtmpl:s mapp."""

    info: dict | Exception = INFO
    calls: list = []
    write = b"video"

    def __init__(self, options: dict) -> None:
        self.options = options
        FakeYdl.calls.append(options)

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    def extract_info(self, url: str, download: bool = False, **kwargs):
        if isinstance(FakeYdl.info, Exception):
            raise FakeYdl.info
        if download:
            target = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
            target.parent.mkdir(parents=True, exist_ok=True)
            (target.parent / "x.part").write_bytes(b"half")
            for hook in self.options.get("progress_hooks", []):
                hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100})
            (target.parent / "x.part").unlink()
            target.write_bytes(FakeYdl.write)
        return FakeYdl.info


@pytest.fixture
def ydl(monkeypatch):
    FakeYdl.info, FakeYdl.calls = dict(INFO), []
    monkeypatch.setattr(link, "_ydl", FakeYdl)
    monkeypatch.setattr(link, "_cache", {})
    return FakeYdl


# ---------- link.py ----------


def test_link_id_is_short_and_the_same_for_the_same_link() -> None:
    assert link.link_id(URL) == link.link_id(f"  {URL}\n")
    assert link.link_id(URL).startswith("link_") and len(link.link_id(URL)) == 17
    assert link.link_id(URL) != link.link_id(URL + "x")


@pytest.mark.parametrize(
    "url, vod",
    [
        ("https://www.twitch.tv/videos/2925991945", "2925991945"),
        ("https://twitch.tv/videos/2925991945?t=1h2m", "2925991945"),
        ("https://m.twitch.tv/skiimasktimmy/v/2925991945", "2925991945"),
        ("twitch.tv/videos/2925991945", "2925991945"),
        ("https://www.twitch.tv/skiimasktimmy", None),
        ("https://www.twitch.tv/skiimasktimmy/clip/Abc", None),
        ("https://nottwitch.tv/videos/123456789", None),
        (URL, None),
    ],
)
def test_twitch_vod_finds_the_vod_number_only_in_a_twitch_vod_link(url, vod) -> None:
    assert link.twitch_vod(url) == vod


def test_link_facts_from_yt_dlp(ydl) -> None:
    facts = link.link_facts(URL)
    assert facts == {
        "vod_id": link.link_id(URL),
        "url": URL,
        "title": "Long stream",
        "channel_name": "Some Creator",
        "site": "Youtube",
        "duration_s": 5400,
        "thumbnail_url": "https://i.ytimg.com/abc.jpg",
        "live": False,
    }
    assert ydl.calls[0]["noplaylist"] is True


@pytest.mark.parametrize(
    "url", ["ftp://example.com/a.mp4", "file:///etc/passwd", "example.com/a.mp4", ""]
)
def test_link_facts_needs_http(ydl, url) -> None:
    with pytest.raises(link.LinkError, match="http"):
        link.link_facts(url)
    assert ydl.calls == []


def test_a_playlist_no_video_or_no_length_is_refused(ydl) -> None:
    ydl.info = {"_type": "playlist", "title": "Many", "entries": []}
    with pytest.raises(link.LinkError, match="playlist"):
        link.link_facts(URL)
    ydl.info = None
    with pytest.raises(link.LinkError, match="video"):
        link.link_facts(URL + "1")
    ydl.info = {**INFO, "duration": None}
    with pytest.raises(link.LinkError, match="length"):
        link.link_facts(URL + "2")


def test_an_unsupported_site_is_a_link_error_but_other_errors_go_on(ydl) -> None:
    from yt_dlp.utils import DownloadError

    ydl.info = DownloadError("ERROR: Unsupported URL: https://example.com/")
    with pytest.raises(link.LinkError):
        link.link_facts("https://example.com/")
    ydl.info = DownloadError("ERROR: Unable to download webpage: timed out")
    with pytest.raises(DownloadError):
        link.link_facts("https://example.com/2")


def test_a_live_link_without_length_is_live_not_an_error(ydl) -> None:
    ydl.info = {**INFO, "duration": None, "is_live": True}
    facts = link.link_facts(URL)
    assert facts["live"] is True


def test_download_link_saves_the_mp4_and_an_empty_chat(ydl, tmp_path) -> None:
    vod_id = link.link_id(URL)
    seen: list = []
    mp4 = link.download_link(
        URL, tmp_path, vod_id, on_progress=lambda done, total: seen.append((done, total))
    )
    assert mp4 == tmp_path / vod_id / f"{vod_id}.mp4"
    assert mp4.read_bytes() == b"video"
    assert seen == [(50, 100)]
    assert sorted(p.name for p in mp4.parent.iterdir()) == [
        "chat.json",
        mp4.name,
    ]  # inget tillfälligt kvar
    assert '"messages": []' in (mp4.parent / "chat.json").read_text(encoding="utf-8")
    options = ydl.calls[0]
    assert options["merge_output_format"] == "mp4" and options["noplaylist"] is True
    assert "1080" in options["format"]
    assert Path(options["outtmpl"]).name != mp4.name  # hämtas till ett tillfälligt namn

    ydl.calls.clear()
    assert link.download_link(URL, tmp_path, vod_id) == mp4  # finns redan: ingen ny hämtning
    assert ydl.calls == []


def test_cancel_during_the_download_stops_it_and_leaves_no_half_file(ydl, tmp_path) -> None:
    vod_id = link.link_id(URL)

    def cancel(done, total):
        raise RunCancelled("Du avbröt.")

    with pytest.raises(RunCancelled):
        link.download_link(URL, tmp_path, vod_id, on_progress=cancel)
    folder = tmp_path / vod_id
    assert not (folder / f"{vod_id}.mp4").exists()
    assert [p.name for p in folder.rglob("*") if p.is_file()] == []


# ---------- klipploggen ----------


def test_an_existing_cliplog_gets_source_url_and_add_run_saves_it(tmp_path) -> None:
    path = tmp_path / "klipp.db"
    ClipLog(path).add_run(1, "123456789", "skiimasktimmy", None)
    with sqlite3.connect(
        path
    ) as db:  # som en klipplogg från före länkarna: version 3, utan kolumnen
        db.execute("ALTER TABLE runs DROP COLUMN source_url")
    log = ClipLog(path)
    assert log.run(1)["source_url"] is None
    log.add_run(2, link.link_id(URL), "skiimasktimmy", None, source_url=URL)
    assert log.run(2)["source_url"] == URL


# ---------- pipeline ----------


def test_a_link_run_downloads_the_link_and_never_asks_twitch(settings, monkeypatch) -> None:
    from campaign.profile import load_profile

    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    vod_id = link.link_id(URL)
    mp4 = settings.work_dir / vod_id / f"{vod_id}.mp4"
    calls: dict = {}

    def fake_download(url, work_dir, vid, on_progress=None):
        calls["download"] = (url, vid)
        mp4.parent.mkdir(parents=True, exist_ok=True)
        mp4.write_bytes(b"v")
        (mp4.parent / "transcript.json").write_text("{}", encoding="utf-8")
        on_progress(1, 2)
        return mp4

    monkeypatch.setattr(pipeline, "download_link", fake_download)
    monkeypatch.setattr(
        pipeline, "download_vod", lambda *a, **k: pytest.fail("a link is not a Twitch VOD")
    )
    monkeypatch.setattr(
        pipeline, "_twitch_ids", lambda *a, **k: pytest.fail("a link does not ask Twitch")
    )
    monkeypatch.setattr(
        pipeline,
        "process_vod",
        lambda video, cfg, secrets, **k: (
            calls.update(video=video) or (mp4.parent / "candidates.json").write_text("[]")
        ),
    )
    events: list = []
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    pipeline.make_clips(
        vod_id, profile, settings, game=None, emit=lambda *a: events.append(a), url=URL
    )
    assert calls["download"] == (URL, vod_id)
    assert (calls["video"].url, calls["video"].user_id) == ("", "")
    assert ("download", 10.0, "Downloading: 50 %") in events


# ---------- API ----------


def _links_on(settings) -> None:
    set_profile(settings, source={"allowed": "Anything", "links": True})


def _ingen(settings) -> None:
    shutil.copy(PAKET / "profiles" / "_ingen.yaml", settings.profiles_dir)
    shutil.copy(PAKET / "config.live.yaml", settings.root / "config.live.yaml")


def test_link_info_has_facts_estimate_and_campaigns_that_take_links(client, settings, ydl) -> None:
    _ingen(settings)
    body = client.get("/campaign/link", params={"url": URL}).json()
    assert body["vod_id"] == link.link_id(URL) and body["site"] == "Youtube"
    assert body["downloaded"] is False and body["estimate"]["fits"] is True
    assert body["campaigns"] == ["_ingen"]  # Timmy har inte source.links: true
    assert body["problems"] == []
    assert "fast_campaigns" in body

    _links_on(settings)
    assert client.get("/campaign/link", params={"url": URL}).json()["campaigns"] == [
        "skiimasktimmy",
        "_ingen",
    ]


def test_link_info_errors(client, settings, ydl) -> None:
    twitch = client.get("/campaign/link", params={"url": f"https://www.twitch.tv/videos/{VOD}"})
    assert (
        twitch.status_code == 400
        and twitch.json()["detail"] == "This is a Twitch link. Use the VOD."
    )
    ydl.info = {"_type": "playlist", "entries": []}
    assert client.get("/campaign/link", params={"url": URL}).status_code == 400
    ydl.info = OSError("down")
    assert client.get("/campaign/link", params={"url": URL + "x"}).status_code == 502
    ydl.info = {**INFO, "duration": None, "is_live": True}
    assert api.LIVE in client.get("/campaign/link", params={"url": URL + "y"}).json()["problems"]


def test_a_twitch_url_becomes_the_vod_and_keeps_the_channel_check(
    client,
    settings,
    fake_twitch,
    started,
    ydl,
) -> None:
    fake_twitch.videos["111111111"] = {
        "title": "x",
        "lengthSeconds": 60,
        "createdAt": "",
        "game": None,
        "owner": {"login": "someoneelse", "displayName": "SomeoneElse"},
    }
    wrong = client.post(
        "/campaign/runs",
        json={"profile": "skiimasktimmy", "url": "https://www.twitch.tv/videos/111111111"},
    )
    assert wrong.status_code == 400 and "SomeoneElse" in wrong.json()["detail"]
    response = client.post(
        "/campaign/runs",
        json={"profile": "skiimasktimmy", "url": f"https://www.twitch.tv/videos/{VOD}"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["vod_id"] == VOD
    ((args, kwargs),) = started
    assert args[1] == VOD and not kwargs.get("url")
    assert ydl.calls == []  # yt-dlp frågas inte om en Twitch-länk


def test_exactly_one_of_vod_and_url(client, started) -> None:
    assert client.post("/campaign/runs", json={"profile": "skiimasktimmy"}).status_code == 422
    both = {"profile": "skiimasktimmy", "vod_id": VOD, "url": URL}
    assert client.post("/campaign/runs", json=both).status_code == 422
    assert (
        client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": "   "}).status_code
        == 422
    )
    long = {"profile": "skiimasktimmy", "url": "https://x.com/" + "a" * 2000}
    assert client.post("/campaign/runs", json=long).status_code == 422
    assert started == []


def test_a_campaign_without_links_refuses_a_link(client, settings, started, ydl) -> None:
    response = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL})
    assert response.status_code == 400
    assert "own source" in response.json()["detail"]
    assert started == []


def test_a_link_run_saves_the_source_and_starts_without_twitch(
    client,
    settings,
    started,
    ydl,
    monkeypatch,
) -> None:
    _links_on(settings)
    monkeypatch.setattr(api, "_facts", lambda *a, **k: pytest.fail("a link does not ask Twitch"))
    response = client.post(
        "/campaign/runs", json={"profile": "skiimasktimmy", "url": f" {URL} ", "game": "Bodycam"}
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["vod_id"] == link.link_id(URL)
    ((args, kwargs),) = started
    assert args[1] == link.link_id(URL)
    assert kwargs["url"] == URL and kwargs["local"] is False
    meta = ClipLog(settings.data_dir / "klipp.db").run(run["id"])
    assert (meta["source_url"], meta["title"], meta["channel_name"], meta["duration_s"]) == (
        URL,
        "Long stream",
        "Some Creator",
        5400,
    )
    assert meta["thumbnail_url"] == "https://i.ytimg.com/abc.jpg"


def test_a_live_link_or_too_little_disk_is_refused(
    client, settings, started, ydl, monkeypatch
) -> None:
    _links_on(settings)
    ydl.info = {**INFO, "is_live": True}
    live = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL})
    assert live.status_code == 400 and live.json()["detail"] == api.LIVE
    ydl.info = dict(INFO)
    monkeypatch.setattr(api.estimate, "disk_gb", lambda path: (0.5, 228.0))
    full = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL + "2"})
    assert full.status_code == 400 and "disk" in full.json()["detail"]
    assert started == []


def test_no_campaign_is_allowed_with_a_link_but_not_with_a_vod(
    client, settings, started, ydl
) -> None:
    _ingen(settings)
    assert (
        client.post("/campaign/runs", json={"profile": "_ingen", "vod_id": VOD}).status_code == 404
    )
    response = client.post("/campaign/runs", json={"profile": "_ingen", "url": URL})
    assert response.status_code == 201, response.text
    ((args, kwargs),) = started
    assert args[2] == "_ingen" and kwargs["url"] == URL
    shutil.copy(PAKET / "profiles" / "_ingen.yaml", settings.profiles_dir / "_annan.yaml")
    client.app.state.active_run_id = None
    assert client.post("/campaign/runs", json={"profile": "_annan", "url": URL}).status_code == 404


def test_run_again_on_a_link_downloads_it_again_when_the_file_is_gone(
    client, settings, started, ydl
) -> None:
    _links_on(settings)
    first = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL}).json()[
        "id"
    ]
    client.app.state.active_run_id = None
    _fail_run(first)
    assert client.get(f"/campaign/runs/{first}").json()["retry_problem"] is None

    response = client.post(f"/campaign/runs/{first}/retry")
    assert response.status_code == 201, response.text
    _, (args, kwargs) = started
    assert args[1] == link.link_id(URL)
    assert kwargs["url"] == URL and kwargs["local"] is False
    new = ClipLog(settings.data_dir / "klipp.db").run(response.json()["id"])
    assert new["source_url"] == URL


def test_run_again_on_a_link_with_the_file_left_runs_the_file(
    client, settings, started, ydl
) -> None:
    _links_on(settings)
    first = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL}).json()[
        "id"
    ]
    client.app.state.active_run_id = None
    _fail_run(first)
    vod_id = link.link_id(URL)
    mp4 = settings.work_dir / vod_id / f"{vod_id}.mp4"
    mp4.parent.mkdir(parents=True)
    mp4.write_bytes(b"video")
    ydl.calls.clear()

    response = client.post(f"/campaign/runs/{first}/retry")
    assert response.status_code == 201, response.text
    _, (args, kwargs) = started
    assert kwargs["local"] is True
    assert ydl.calls == []  # filen finns: yt-dlp frågas inte
    assert mp4.read_bytes() == b"video"
    assert ClipLog(settings.data_dir / "klipp.db").run(response.json()["id"])["source_url"] == URL
