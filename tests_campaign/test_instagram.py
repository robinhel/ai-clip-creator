"""Postning till Instagram Reels. Låtsas-Instagram via httpx.MockTransport, inga riktiga anrop."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from campaign import instagram
from campaign.cliplog import ClipLog
from campaign.config import Settings

TOKEN = "ig_test_token"
USER = "17841400000000000"
HOSTS = {"graph.facebook.com", "rupload.facebook.com"}
UPLOAD = "ig-api-upload/v27.0/c1"
FILE = b"mp4-bytes-of-the-clip"
LINK = "https://www.instagram.com/reel/Cabc123/"
CAPTION = "He did not see that coming\n#LaurenHamden @LaurenHamden"


class FakeInstagram:
    """Svarar som Graph API på container, uppladdning, status, publicering och permalink. Sparar alla anrop.

    statuses: status_code per fråga, i ordning; den sista gäller sedan för alltid.
    """

    def __init__(self, statuses: tuple[str, ...] = ("FINISHED",)):
        self.requests: list[httpx.Request] = []
        self.statuses = list(statuses)
        self.error: dict | None = None  # Graph API:s felobjekt, svaras på alla anrop
        self.down = False
        self.upload_status = 200
        self.upload_failure: str | None = None  # Metas debug_info.type vid en uppladdning som inte gick

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("no network", request=request)
        if self.error:
            return httpx.Response(400, json={"error": self.error})
        path = request.url.path.removeprefix("/").removeprefix("v27.0/")
        if request.method == "POST" and (request.url.host, path) == ("rupload.facebook.com", UPLOAD):
            if self.upload_failure:
                return httpx.Response(200, json={"debug_info": {"retriable": False, "type": self.upload_failure}})
            return httpx.Response(self.upload_status, json={"success": self.upload_status == 200})
        if request.method == "POST" and path == f"{USER}/media":
            return httpx.Response(200, json={"id": "c1"})
        if request.method == "GET" and path == "c1":
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return httpx.Response(200, json={"status_code": status, "id": "c1"})
        if request.method == "POST" and path == f"{USER}/media_publish":
            return httpx.Response(200, json={"id": "m1"})
        if request.method == "GET" and path == "m1":
            return httpx.Response(200, json={"permalink": LINK, "id": "m1"})
        return httpx.Response(404, json={"error": {"message": "Unsupported request", "code": 100}})

    def calls(self) -> list[tuple[str, str]]:
        return [(request.method, request.url.path.removeprefix("/").removeprefix("v27.0/"))
                for request in self.requests]


@pytest.fixture
def clip() -> dict:
    return {"id": 7, "status": "godkand", "problems": [], "caption": CAPTION}


@pytest.fixture
def video(tmp_path) -> Path:
    path = tmp_path / "7.mp4"
    path.write_bytes(FILE)
    return path


@pytest.fixture
def posts(monkeypatch) -> list[tuple]:
    """Inläggen som publish sparar i klipploggen."""
    saved: list[tuple] = []
    monkeypatch.setattr(instagram, "add_post",
                        lambda settings, clip_id, platform, url, account=None: saved.append(
                            (clip_id, platform, url, account)))
    return saved


def client(settings: Settings, fake: FakeInstagram, sleeps: list[float] | None = None) -> instagram.Instagram:
    settings.instagram_access_token, settings.instagram_user_id = TOKEN, USER
    waits = sleeps if sleeps is not None else []
    return instagram.Instagram(settings, http=httpx.Client(transport=httpx.MockTransport(fake)), sleep=waits.append)


def test_publish_posts_the_reel_and_returns_the_permalink(settings, clip, video, posts):
    fake = FakeInstagram()

    result = client(settings, fake).publish(clip, video)

    assert result == {"clip_id": 7, "media_id": "m1", "permalink": LINK, "status": "published"}
    assert fake.calls() == [("POST", f"{USER}/media"), ("POST", UPLOAD), ("GET", "c1"),
                            ("POST", f"{USER}/media_publish"), ("GET", "m1")]
    container, upload, _, publish, _ = fake.requests
    assert json.loads(container.content) == {"media_type": "REELS", "upload_type": "resumable", "caption": CAPTION}
    assert upload.content == FILE
    assert (upload.headers["offset"], upload.headers["file_size"]) == ("0", str(len(FILE)))
    assert json.loads(publish.content) == {"creation_id": "c1"}
    assert posts == [(7, "instagram_reels", LINK, USER)]


def test_token_goes_in_the_header_and_never_in_the_address(settings, clip, video, posts):
    fake = FakeInstagram()

    client(settings, fake).publish(clip, video)

    assert [request.headers["Authorization"] for request in fake.requests] == [
        f"Bearer {TOKEN}", f"OAuth {TOKEN}", f"Bearer {TOKEN}", f"Bearer {TOKEN}", f"Bearer {TOKEN}"]
    assert all(TOKEN not in str(request.url) for request in fake.requests)
    assert {request.url.host for request in fake.requests} <= HOSTS


def test_publish_waits_a_minute_between_status_checks(settings, clip, video, posts):
    fake, sleeps = FakeInstagram(("IN_PROGRESS", "IN_PROGRESS", "FINISHED")), []

    result = client(settings, fake, sleeps).publish(clip, video)

    assert result["permalink"] == LINK
    assert sleeps == [60, 60]
    assert fake.calls().count(("GET", "c1")) == 3


@pytest.mark.parametrize("status", ["ERROR", "EXPIRED"])
def test_container_error_stops_before_publish(settings, clip, video, posts, status):
    fake = FakeInstagram(("IN_PROGRESS", status))

    with pytest.raises(instagram.InstagramError, match=status) as error:
        client(settings, fake).publish(clip, video)

    assert error.value.status == 502
    assert ("POST", f"{USER}/media_publish") not in fake.calls()
    assert posts == []


def test_timeout_stops_before_publish(settings, clip, video, posts):
    fake, sleeps = FakeInstagram(("IN_PROGRESS",)), []

    with pytest.raises(instagram.InstagramError, match="still processing") as error:
        client(settings, fake, sleeps).publish(clip, video)

    assert error.value.status == 504
    assert fake.calls().count(("GET", "c1")) == 5
    assert sleeps == [60, 60, 60, 60]  # fem frågor på fyra minuter, sedan stopp
    assert ("POST", f"{USER}/media_publish") not in fake.calls()
    assert posts == []


@pytest.mark.parametrize(("change", "message"), [
    ({"problems": ["Caption is missing '#LaurenHamden'."]}, "The clip has problems"),
    ({"status": "underkand"}, "Only approved clips"),
    ({"status": "klar"}, "Only approved clips"),
])
def test_nothing_is_posted_when_the_rule_check_is_not_green(settings, clip, video, posts, change, message):
    fake = FakeInstagram()

    with pytest.raises(instagram.InstagramError, match=message) as error:
        client(settings, fake).publish({**clip, **change}, video)

    assert error.value.status == 400
    assert fake.requests == []  # inte ens containern skapas
    assert posts == []


def test_refused_file_stops_before_publish(settings, clip, video, posts):
    fake = FakeInstagram()
    fake.upload_status = 400

    with pytest.raises(instagram.InstagramError, match="did not accept the file"):
        client(settings, fake).publish(clip, video)

    assert fake.calls() == [("POST", f"{USER}/media"), ("POST", UPLOAD)]
    assert posts == []


def test_upload_without_success_stops_before_publish(settings, clip, video, posts):
    fake = FakeInstagram()
    fake.upload_failure = "ProcessingFailedError"

    with pytest.raises(instagram.InstagramError, match="ProcessingFailedError"):
        client(settings, fake).publish(clip, video)

    assert ("POST", f"{USER}/media_publish") not in fake.calls()
    assert posts == []


def test_empty_file_is_not_sent(settings, clip, video, posts):
    fake = FakeInstagram()
    video.write_bytes(b"")

    with pytest.raises(instagram.InstagramError, match="empty") as error:
        client(settings, fake).publish(clip, video)

    assert error.value.status == 400
    assert fake.requests == []


def test_missing_token_gives_a_clear_error_without_calls(settings, clip, video, posts):
    fake = FakeInstagram()
    ig = client(settings, fake)
    settings.instagram_access_token = ""

    with pytest.raises(instagram.InstagramError, match="INSTAGRAM_ACCESS_TOKEN") as error:
        ig.publish(clip, video)

    assert error.value.status == 400
    assert fake.requests == []


def test_expired_token_asks_robin_to_connect_again(settings, clip, video, posts):
    fake = FakeInstagram()
    fake.error = {"message": "Error validating access token", "type": "OAuthException", "code": 190}

    with pytest.raises(instagram.InstagramError, match="Connect Instagram again") as error:
        client(settings, fake).publish(clip, video)

    assert error.value.status == 400
    assert TOKEN not in str(error.value)
    assert posts == []


def test_network_error_gives_the_unreachable_message(settings, clip, video, posts):
    fake = FakeInstagram()
    fake.down = True

    with pytest.raises(instagram.InstagramError, match="did not answer"):
        client(settings, fake).publish(clip, video)

    assert posts == []


def test_permalink_is_saved_as_a_post_in_the_clip_log(settings, video):
    """Utan låtsad add_post: inlägget hamnar i klipploggen, och därifrån räknar appen ner 30 minuter för Whop."""
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id="123", profile="skiimasktimmy", file=str(video), title="No way", caption=CAPTION,
                      status="godkand", clip_format="funny", problems=[], start_s=1.0, end_s=21.0)

    client(settings, FakeInstagram()).publish(log.get(clip_id), video)

    (post,) = log.posts(clip_id)
    assert (post["platform"], post["url"], post["account"], post["status"]) == ("instagram_reels", LINK, USER,
                                                                                "postad")
