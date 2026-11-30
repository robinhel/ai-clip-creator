# ruff: noqa: F811  (fixturerna client och started importeras)
"""Lång video från en länk var som helst (YouTube, Kick, en mp4), inte bara ett Twitch-VOD-nummer.
yt-dlp och hämtningen är låtsade: inget nätverk."""

from __future__ import annotations

import ipaddress
import logging
import shutil
import socket
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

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
    "url": "https://rr1.googlevideo.com/videoplayback?id=abc",  # det valda formatet, efter läsningen
}


class FakeYdl:
    """Låtsas-yt-dlp. `info` är svaret från extract_info; en hämtning (extract_info med download eller
    process_ie_result) skriver filen i outtmpl:s mapp och läggs i `fetched`."""

    info: dict | Exception = INFO
    calls: list = []
    fetched: list = []
    write = b"video"
    progress = {"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100}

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
            return self.process_ie_result(FakeYdl.info, download=True)
        return FakeYdl.info

    def process_ie_result(self, info: dict, download: bool = True):
        FakeYdl.fetched.append(info)
        target = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
        target.parent.mkdir(parents=True, exist_ok=True)
        (target.parent / "x.part").write_bytes(b"half")
        for hook in self.options.get("progress_hooks", []):
            hook(dict(FakeYdl.progress))
        (target.parent / "x.part").unlink()
        target.write_bytes(FakeYdl.write)
        return info


PUBLIC_IP = "93.184.216.34"


def fake_dns(monkeypatch, answers: dict[str, str] | None = None) -> None:
    """Låtsas-DNS: ett IP-nummer svarar med sig självt, ett namn med answers eller en offentlig adress."""

    def getaddrinfo(host, port, *args, **kwargs):
        try:
            ip = str(ipaddress.ip_address(host))
        except ValueError:
            ip = (answers or {}).get(host, PUBLIC_IP)
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (ip, 0))]

    monkeypatch.setattr(link.socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def ydl(monkeypatch):
    fake_dns(monkeypatch)
    FakeYdl.info, FakeYdl.calls, FakeYdl.fetched = dict(INFO), [], []
    FakeYdl.progress = {"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100}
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
        ("https://www.twitch.tv/skiimasktimmy/video/2925991945", "2925991945"),
        ("https://go.twitch.tv/videos/2925991945", "2925991945"),
        ("https://player.twitch.tv/?video=v2925991945&parent=example.com", "2925991945"),
        ("https://player.twitch.tv/?parent=example.com&video=2925991945", "2925991945"),
        ("https://player.twitch.tv/?channel=skiimasktimmy", None),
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


def test_chat_json_is_written_also_when_the_mp4_is_already_there(ydl, tmp_path) -> None:
    vod_id = link.link_id(URL)
    mp4 = tmp_path / vod_id / f"{vod_id}.mp4"
    mp4.parent.mkdir()
    mp4.write_bytes(b"video")
    assert link.download_link(URL, tmp_path, vod_id) == mp4
    assert ydl.calls == []
    assert '"messages": []' in (mp4.parent / "chat.json").read_text(encoding="utf-8")


def test_download_link_never_fetches_more_than_the_free_disk_minus_1_gb(
    ydl, tmp_path, monkeypatch
) -> None:
    free = 30 * 1024**3
    monkeypatch.setattr(link.shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    link.download_link(URL, tmp_path, link.link_id(URL))
    assert ydl.calls[0]["max_filesize"] == free - 1024**3


# Adresser på datorn eller i det egna nätet: servern ska aldrig hämta från dem (SSRF).
PRIVATE_LINKS = [
    "http://127.0.0.1/a.mp4",
    "http://[::1]:8000/a.mp4",
    "http://localhost:8000/campaign/runs",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "https://intern.example.com/a.mp4",  # ett namn som pekar på 10.0.0.5
]


@pytest.mark.parametrize("url", PRIVATE_LINKS)
def test_a_link_to_a_local_or_private_address_is_refused(ydl, monkeypatch, url) -> None:
    fake_dns(monkeypatch, {"intern.example.com": "10.0.0.5", "localhost": "203.0.113.9"})
    with pytest.raises(link.LinkError, match="local or private"):
        link.link_facts(url)
    with pytest.raises(link.LinkError, match="local or private"):
        link.download_link(url, Path("/nonexistent"), "link_x")
    assert ydl.calls == []


# En offentlig sida som pekar ut videon på en privat adress: med <video src>, JSON-LD contentUrl eller 302.
PRIVATE_MEDIA = [
    {**INFO, "url": "http://10.0.0.5/a.mp4"},
    {
        **INFO,
        "requested_formats": [
            {"url": "https://cdn.example.com/v.mp4"},
            {"url": "http://127.0.0.1/a.m4a"},
        ],
    },
    {**INFO, "formats": [{"url": "https://cdn.example.com/v.mp4"}, {"url": "http://127.0.0.1/"}]},
]


@pytest.mark.parametrize("info", PRIVATE_MEDIA)
def test_a_public_page_that_points_at_a_private_video_is_refused(ydl, tmp_path, info) -> None:
    ydl.info = info
    with pytest.raises(link.LinkError, match="local or private"):
        link.link_facts(URL)
    if "formats" not in info:  # hämtningen kollar de valda adresserna, inte alla format
        with pytest.raises(link.LinkError, match="local or private"):
            link.download_link(URL, tmp_path, "link_x")
        assert ydl.fetched == []
        assert [p for p in (tmp_path / "link_x").rglob("*") if p.is_file()] == []


def test_the_download_fetches_what_was_checked(ydl, tmp_path) -> None:
    ydl.info = {**INFO, "url": "https://cdn.example.com/v.mp4"}
    link.download_link(URL, tmp_path, "link_x")
    assert ydl.fetched == [ydl.info]
    ydl.info, ydl.fetched = {**INFO, "url": None}, []  # inget att kolla: inget hämtas
    with pytest.raises(link.LinkError, match="No video"):
        link.download_link(URL, tmp_path, "link_y")
    assert ydl.fetched == []


def test_a_download_without_size_stops_at_the_free_disk(ydl, tmp_path, monkeypatch) -> None:
    free = link.DISK_MARGIN + 40  # högst 40 byte får hämtas
    monkeypatch.setattr(link.shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    ydl.progress = {"status": "downloading", "downloaded_bytes": 50}  # ingen Content-Length
    with pytest.raises(link.LinkError, match="disk"):
        link.download_link(URL, tmp_path, "link_x")
    assert [p for p in (tmp_path / "link_x").rglob("*") if p.is_file()] == []
    assert not (tmp_path / "link_x" / link.TMP).exists()


def _ffprobe(monkeypatch, out: str = "5400.4\n") -> list:
    calls: list = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(link, "need", lambda tool: tool)
    monkeypatch.setattr(link.subprocess, "run", fake_run)
    return calls


def test_a_direct_link_without_length_gets_the_length_from_ffprobe(ydl, monkeypatch) -> None:
    direct = "https://cdn.example.com/stream.mp4"
    ydl.info = {
        "title": "stream",
        "extractor_key": "Generic",
        "duration": None,
        "direct": True,
        "url": direct,
    }
    calls = _ffprobe(monkeypatch)
    facts = link.link_facts(direct)
    assert facts["duration_s"] == 5400
    (cmd,) = calls
    assert cmd[0] == "ffprobe" and cmd[-1] == direct


@pytest.mark.parametrize("media", ["http://10.0.0.5/a.mp4", "file:///etc/passwd"])
def test_ffprobe_never_reads_a_private_or_non_http_address(ydl, monkeypatch, media) -> None:
    ydl.info = {"title": "x", "duration": None, "direct": True, "url": media}
    calls = _ffprobe(monkeypatch)
    with pytest.raises(link.LinkError):
        link.link_facts("https://cdn.example.com/a.mp4")
    assert calls == []


def test_without_direct_there_is_no_ffprobe(ydl, monkeypatch) -> None:
    ydl.info = {**INFO, "duration": None}
    calls = _ffprobe(monkeypatch)
    with pytest.raises(link.LinkError, match="length"):
        link.link_facts(URL)
    assert calls == []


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


def test_a_link_run_is_its_own_project_not_in_own_files(tmp_path) -> None:
    log = ClipLog(tmp_path / "klipp.db")
    log.add_run(1, link.link_id(URL), "_ingen", None, channel_name="Some Creator", source_url=URL)
    log.add_run(2, link.link_id(URL + "2"), "skiimasktimmy", None, source_url=URL + "2")
    assert [log.run(n)["project_id"] for n in (1, 2)] == [None, None]
    assert log.projects() == []  # inget projekt "Own files" för _ingen eller kampanjen
    log.add_run(3, link.link_id(URL), "_ingen", None, origin="chat")  # chattens körning på videon
    assert log.run(3)["project_id"] is None and log.projects() == []
    log.add_run(4, "egen_fil", "skiimasktimmy", None)  # en egen fil går som förut
    assert log.run(4)["project_id"] is not None


# ---------- pipeline ----------


def _link_run(settings, monkeypatch, progress: list[tuple[int, int]]) -> tuple[dict, list, list]:
    """make_clips med en låtsad hämtning som anropar on_progress med `progress`. Ger anropen, händelserna och
    hur många gånger Avbryt kollades under hämtningen."""
    from campaign.profile import load_profile

    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    vod_id = link.link_id(URL)
    mp4 = settings.work_dir / vod_id / f"{vod_id}.mp4"
    calls: dict = {}
    stops: list = []

    def fake_download(url, work_dir, vid, on_progress=None):
        calls["download"] = (url, vid)
        mp4.parent.mkdir(parents=True, exist_ok=True)
        mp4.write_bytes(b"v")
        (mp4.parent / "transcript.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(pipeline, "_stop_if_cancelled", lambda run_id: stops.append(run_id))
        for done, total in progress:
            on_progress(done, total)
        monkeypatch.setattr(pipeline, "_stop_if_cancelled", lambda run_id: None)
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
    return calls, [e for e in events if e[0] == "download"], stops


MB = 1_000_000


def test_unknown_size_shows_megabytes_at_most_once_per_50_mb_and_checks_cancel_every_time(
    settings, monkeypatch
) -> None:
    progress = [
        (n * 10 * MB, 0) for n in range(1, 21)
    ]  # 10 MB åt gången upp till 200 MB, okänd storlek
    _, events, stops = _link_run(settings, monkeypatch, progress)
    shown = [message for _, _, message in events[1:]]
    assert shown == [
        "Downloading: 10 MB",
        "Downloading: 50 MB",
        "Downloading: 100 MB",
        "Downloading: 150 MB",
        "Downloading: 200 MB",
    ]
    assert all(pct <= 15.0 for _, pct, _ in events)
    assert len(stops) >= len(progress)


def test_cancel_is_checked_during_the_second_file_too(settings, monkeypatch) -> None:
    video = [(n, 100) for n in range(0, 101, 10)]
    audio = [(n, 100) for n in range(0, 101, 10)]  # bild och ljud: samma procent igen
    _, events, stops = _link_run(settings, monkeypatch, video + audio)
    assert len(stops) >= len(video + audio)
    assert len(events) == 1 + 11  # en händelse per procent, inte en till för ljudet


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


def test_a_twitch_link_with_a_too_short_vod_number_is_refused(client, started, ydl) -> None:
    response = client.post(
        "/campaign/runs", json={"profile": "skiimasktimmy", "url": "https://twitch.tv/videos/1"}
    )
    assert response.status_code in (400, 422), response.text
    assert started == [] and ydl.calls == []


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


def test_a_link_project_is_a_card_on_home_and_no_own_files_project(
    client, settings, started, ydl
) -> None:
    _ingen(settings)
    run = client.post("/campaign/runs", json={"profile": "_ingen", "url": URL}).json()
    (card,) = [r for r in client.get("/campaign/runs").json() if r["run_id"] == run["id"]]
    assert card["project_id"] is None and card["source_url"] == URL
    assert card["vod_id"] == link.link_id(URL) and card["title"] == "Long stream"
    assert client.get("/campaign/projects").json() == []


@pytest.mark.parametrize("url", PRIVATE_LINKS)
def test_the_api_refuses_links_to_local_or_private_addresses(
    client, settings, started, ydl, monkeypatch, url
) -> None:
    fake_dns(monkeypatch, {"intern.example.com": "10.0.0.5"})
    _links_on(settings)
    info = client.get("/campaign/link", params={"url": url})
    assert info.status_code == 400 and "local or private" in info.json()["detail"]
    run = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": url})
    assert run.status_code == 400 and "local or private" in run.json()["detail"]
    assert ydl.calls == [] and started == []


def test_another_site_may_not_ask_for_link_facts(client, ydl) -> None:
    other = client.get(
        "/campaign/link", params={"url": URL}, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert other.status_code == 403
    assert ydl.calls == []
    same = client.get(
        "/campaign/link", params={"url": URL}, headers={"Sec-Fetch-Site": "same-origin"}
    )
    assert same.status_code == 200


def test_a_twitch_link_without_a_campaign_asks_for_the_channels_campaign(
    client, settings, started, ydl
) -> None:
    _ingen(settings)
    response = client.post(
        "/campaign/runs", json={"profile": "_ingen", "url": f"https://www.twitch.tv/videos/{VOD}"}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == (
        "A Twitch VOD needs a campaign for its channel. Choose the channel's campaign."
    )
    assert started == []


def test_only_network_and_yt_dlp_errors_become_502(client, ydl, caplog) -> None:
    from yt_dlp.utils import DownloadError, ExtractorError

    caplog.set_level(logging.WARNING, logger="campaign.api")
    for n, error in enumerate([DownloadError("timed out"), ExtractorError("bad"), OSError("down")]):
        ydl.info = error
        answer = client.get("/campaign/link", params={"url": f"{URL}&secret=token{n}"})
        assert answer.status_code == 502
    text = caplog.text
    assert "DownloadError" in text and "ExtractorError" in text and "OSError" in text
    assert "secret" not in text and "token" not in text
    ydl.info = ValueError("a bug")
    with pytest.raises(ValueError):
        client.get("/campaign/link", params={"url": URL + "&bug=1"})


def test_too_little_disk_says_video_for_a_link_and_vod_for_twitch(
    client, settings, started, ydl, monkeypatch
) -> None:
    _links_on(settings)
    monkeypatch.setattr(api.estimate, "disk_gb", lambda path: (0.5, 228.0))
    linked = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "url": URL})
    assert linked.status_code == 400 and "The video needs about" in linked.json()["detail"]
    twitch = client.post("/campaign/runs", json={"profile": "skiimasktimmy", "vod_id": VOD})
    assert twitch.status_code == 400 and "The VOD needs about" in twitch.json()["detail"]
    assert started == []
