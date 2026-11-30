"""Postning till Instagram Reels: nycklar, inloggning, konton, kvot, uppladdning och publicering.
Låtsas-Meta via httpx.MockTransport (instagram_fake.py), inga riktiga anrop."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from .instagram_fake import (
    ACCOUNTS,
    CAPTION,
    GRANTED,
    IG,
    KEYS,
    LINK,
    SHORT,
    TOKEN,
    FakeMeta,
    _clip,
    _connect,
    _later,
    _latest,
    _login,
    _page,
    _posts,
    _saved,
    _send,
    install,
    make_client,
)


@pytest.fixture
def fake(monkeypatch) -> Iterator[FakeMeta]:
    fake = install(monkeypatch)
    yield fake
    assert fake.leaks() == []  # ingen token eller hemlighet i någon adress


@pytest.fixture
def client(settings, fake) -> TestClient:
    return make_client(settings)


# ---------- inställningar och nycklar ----------


def test_settings_read_the_instagram_keys(monkeypatch, tmp_path) -> None:
    from campaign.config import load_settings

    monkeypatch.setenv("INSTAGRAM_APP_ID", "id1")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", "s1")
    settings = load_settings(tmp_path)
    assert (settings.instagram_app_id, settings.instagram_app_secret) == ("id1", "s1")
    assert settings.instagram_redirect_uri == "http://localhost:8000/campaign/instagram/callback/"


def test_the_router_is_registered_in_the_app() -> None:
    from clipsmith.api.app import app

    paths = set(app.openapi()["paths"])
    assert {"/campaign/instagram/status", "/campaign/clips/{clip_id}/instagram"} <= paths


# ---------- inloggning ----------


def test_connect_without_keys_gives_400(client, settings, fake) -> None:
    settings.instagram_app_secret = ""
    response = client.get("/campaign/instagram/connect")
    assert response.status_code == 400
    assert "App ID" in response.json()["detail"]
    assert fake.requests == []


def test_connect_sends_robin_to_facebook_with_state_and_scopes(client, settings) -> None:
    response = client.get("/campaign/instagram/connect")
    assert response.status_code == 302
    url = urlparse(response.headers["location"])
    query = parse_qs(url.query)
    assert (url.netloc, url.path) == ("www.facebook.com", "/v27.0/dialog/oauth")
    assert query["client_id"] == [KEYS[0]]
    assert query["redirect_uri"] == [settings.instagram_redirect_uri]
    assert query["response_type"] == ["code"]
    assert set(query["scope"][0].split(",")) == set(GRANTED)
    assert len(query["state"][0]) >= 24
    assert KEYS[1] not in response.headers["location"]


def test_connect_uses_the_login_configuration_instead_of_scopes(client, settings) -> None:
    settings.instagram_login_config_id = "cfg42"
    query = parse_qs(urlparse(client.get("/campaign/instagram/connect").headers["location"]).query)
    assert query["config_id"] == ["cfg42"]
    assert "scope" not in query


def test_callback_saves_the_account_with_a_long_token(client, settings, fake) -> None:
    assert _login(client) == f"{settings.web_url}/settings?instagram=ok"

    account = _saved(settings)[IG]
    assert (account["username"], account["page_name"], account["access_token"]) == (
        "clipvault", "Clip Vault Page", TOKEN)
    days = (datetime.fromisoformat(account["expires_at"]) - datetime.now(UTC)).days
    assert 58 <= days <= 60
    assert stat.S_IMODE(os.stat(settings.data_dir / ACCOUNTS).st_mode) == 0o600
    assert fake.steps() == ["token", "token", "permissions", "pages"]
    code, exchange = (parse_qs(r.content.decode()) for r in fake.calls("token"))
    assert code["code"] == ["c"] and code["redirect_uri"] == [settings.instagram_redirect_uri]
    assert exchange["fb_exchange_token"] == [SHORT]  # den korta token byts mot en som gäller cirka 60 dagar


def test_secret_and_token_never_go_in_an_address(client, fake) -> None:
    _login(client)
    for request in fake.requests:
        assert KEYS[1] not in str(request.url) and "EAA" not in str(request.url)
    assert all(parse_qs(r.content.decode())["client_secret"] == [KEYS[1]] for r in fake.calls("token"))
    assert all(r.headers["Authorization"] == f"Bearer {TOKEN}" for r in fake.calls("permissions") + fake.calls("pages"))


def test_status_never_shows_a_token(client, settings) -> None:
    _login(client)
    response = client.get("/campaign/instagram/status")
    assert "EAA" not in response.text and KEYS[1] not in response.text
    assert response.json() == {
        "configured": True, "redirect_uri": settings.instagram_redirect_uri,
        "accounts": [{"ig_user_id": IG, "username": "clipvault", "name": "Clip Vault",
                      "avatar_url": "https://ig/a.jpg", "page_name": "Clip Vault Page", "connected": True,
                      "needs_login": False, "expires_at": _saved(settings)[IG]["expires_at"]}]}


def test_callback_with_a_state_the_app_did_not_make_saves_nothing(client, settings, fake) -> None:
    location = client.get("/campaign/instagram/callback/", params={"code": "c", "state": "annan"}).headers["location"]
    assert "instagram=fel" in location and "expired" in parse_qs(urlparse(location).query)["orsak"][0]
    assert fake.requests == []
    assert not (settings.data_dir / ACCOUNTS).exists()


def test_state_works_only_once(client, fake) -> None:
    state = parse_qs(urlparse(client.get("/campaign/instagram/connect").headers["location"]).query)["state"][0]
    first = client.get("/campaign/instagram/callback/", params={"code": "c", "state": state})
    second = client.get("/campaign/instagram/callback/", params={"code": "c", "state": state})
    assert "instagram=ok" in first.headers["location"]
    assert "instagram=fel" in second.headers["location"]
    assert len(fake.calls("token")) == 2  # bara den första inloggningen bytte koden


def test_callback_shows_facebooks_reason_when_robin_says_no(client, fake) -> None:
    state = parse_qs(urlparse(client.get("/campaign/instagram/connect").headers["location"]).query)["state"][0]
    location = client.get("/campaign/instagram/callback/", params={
        "state": state, "error": "access_denied", "error_description": "Permissions error"}).headers["location"]
    assert parse_qs(urlparse(location).query)["orsak"] == ["Facebook: Permissions error"]
    assert fake.requests == []


def test_login_without_a_professional_instagram_account_explains_what_to_do(client, settings, fake) -> None:
    fake.pages = [{"id": "p1", "name": "A Page without Instagram"}]
    reason = parse_qs(urlparse(_login(client)).query)["orsak"][0]
    assert "no Page with a professional Instagram account" in reason
    assert not (settings.data_dir / ACCOUNTS).exists()


def test_login_without_the_publish_permission_saves_nothing(client, settings, fake) -> None:
    fake.granted = ["instagram_basic", "pages_show_list"]
    reason = parse_qs(urlparse(_login(client)).query)["orsak"][0]
    assert "permission to publish" in reason
    assert not (settings.data_dir / ACCOUNTS).exists()


def test_a_token_that_has_run_out_needs_a_new_login(client, settings, fake) -> None:
    _connect(settings, days=-1)
    (account,) = client.get("/campaign/instagram/status").json()["accounts"]
    assert (account["connected"], account["needs_login"]) == (False, True)

    response = _send(client, _clip(settings))
    assert response.status_code == 400
    assert "No Instagram account is connected" in response.json()["detail"]
    assert fake.requests == []


# ---------- koppla från och kvot ----------


def test_disconnect_removes_the_account_and_revokes_the_login(client, settings, fake) -> None:
    _connect(settings)
    response = client.post(f"/campaign/instagram/accounts/{IG}/disconnect")
    assert response.status_code == 200 and response.json()["accounts"] == []
    assert not (settings.data_dir / ACCOUNTS).exists()
    (revoke,) = fake.calls("revoke")
    assert revoke.method == "DELETE" and revoke.headers["Authorization"] == f"Bearer {TOKEN}"


def test_disconnect_works_when_meta_does_not_answer(client, settings, fake) -> None:
    _connect(settings)
    fake.down = {"revoke"}
    assert client.post(f"/campaign/instagram/accounts/{IG}/disconnect").json()["accounts"] == []


def test_disconnect_keeps_the_login_while_another_account_uses_it(client, settings, fake) -> None:
    fake.pages = [_page(), _page("17841400000000002", "clipvault2", "p2")]
    _login(client)
    assert list(_saved(settings)) == [IG, "17841400000000002"]

    client.post(f"/campaign/instagram/accounts/{IG}/disconnect")
    assert fake.calls("revoke") == []  # det andra kontot delar samma inloggning
    client.post("/campaign/instagram/accounts/17841400000000002/disconnect")
    assert len(fake.calls("revoke")) == 1


def test_disconnect_an_unknown_account_gives_404(client, settings, fake) -> None:
    _connect(settings)
    response = client.post("/campaign/instagram/accounts/okand/disconnect")
    assert (response.status_code, response.json()["detail"]) == (404, "The account is not connected.")
    assert fake.requests == [] and list(_saved(settings)) == [IG]


def test_limit_shows_instagrams_own_quota(client, settings, fake) -> None:
    _connect(settings)
    fake.quota = (7, 100)
    response = client.get(f"/campaign/instagram/accounts/{IG}/limit")
    assert response.json() == {"ig_user_id": IG, "quota_usage": 7, "quota_total": 100}
    assert client.get("/campaign/instagram/accounts/okand/limit").status_code == 404


# ---------- uppladdning ----------


def test_upload_creates_a_container_and_sends_the_file_from_the_computer(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)

    response = _send(client, clip_id)

    assert response.status_code == 202
    answer = response.json()
    assert (answer["status"], answer["ig_user_id"], answer["username"], answer["permalink"]) == (
        "processing", IG, "clipvault", None)
    assert "posted when it is ready" in answer["message"]
    assert fake.steps() == ["limit", "container", "upload"]  # inget publiceras i klicket
    container, upload = fake.calls("container")[0], fake.calls("upload")[0]
    assert container.url.path == f"/v27.0/{IG}/media"
    assert json.loads(container.content) == {"media_type": "REELS", "upload_type": "resumable", "caption": CAPTION}
    assert str(upload.url) == "https://rupload.facebook.com/ig-api-upload/v27.0/c1"
    assert upload.content == bytes(range(25))
    assert (upload.headers["offset"], upload.headers["file_size"]) == ("0", "25")
    assert upload.headers["Authorization"] == f"OAuth {TOKEN}"
    assert all("EAA" not in str(r.url) for r in fake.requests)
    assert _posts(settings, clip_id) == []


def test_the_clip_is_published_when_instagram_is_done_and_the_link_is_saved(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)

    answer = _latest(client, clip_id)

    assert (answer["status"], answer["permalink"], answer["media_id"], answer["error"]) == (
        "published", LINK, "m1", None)
    assert fake.steps()[3:] == ["status", "publish", "permalink"]
    assert json.loads(fake.calls("publish")[0].content) == {"creation_id": "c1"}
    (post,) = _posts(settings, clip_id)  # därifrån räknar appen ner 30 minuter för Whop
    assert (post["platform"], post["url"], post["account"], post["status"]) == ("instagram_reels", LINK, IG, "postad")

    before = len(fake.requests)
    assert _latest(client, clip_id)["status"] == "published"
    assert len(fake.requests) == before  # ett publicerat klipp frågas inte om igen


def test_instagram_is_asked_at_most_once_a_minute_while_it_processes(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.statuses = ["IN_PROGRESS", "IN_PROGRESS", "FINISHED"]
    _send(client, clip_id)

    assert _latest(client, clip_id)["status"] == "processing"
    assert _latest(client, clip_id)["status"] == "processing"
    assert len(fake.calls("status")) == 1
    _later(monkeypatch, 1.1)
    assert _latest(client, clip_id)["status"] == "processing"
    _later(monkeypatch, 2.2)
    assert _latest(client, clip_id)["status"] == "published"
    assert len(fake.calls("status")) == 3 and len(fake.calls("publish")) == 1


@pytest.mark.parametrize("code", ["ERROR", "EXPIRED"])
def test_a_container_that_fails_is_never_published(client, settings, fake, code) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.statuses = [code]
    _send(client, clip_id)

    answer = _latest(client, clip_id)

    assert answer["status"] == "failed" and code in answer["error"]
    assert fake.calls("publish") == []
    assert _posts(settings, clip_id) == []


def test_a_video_that_is_done_too_late_is_not_posted(client, settings, fake, monkeypatch) -> None:
    """Annars kunde en post gå ut långt efter klicket, till exempel när Robin öppnar sidan nästa dag."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    _later(monkeypatch, 11)

    answer = _latest(client, clip_id)

    assert answer["status"] == "failed" and "Nothing was posted" in answer["error"]
    assert fake.calls("publish") == []
    assert _posts(settings, clip_id) == []


def test_a_lost_answer_from_publish_never_posts_twice(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.lost = {"publish"}  # anropet gick iväg, svaret kom aldrig
    assert _latest(client, clip_id)["status"] == "processing"

    fake.lost, fake.statuses = set(), ["PUBLISHED"]  # Instagram säger att containern är publicerad
    assert _send(client, clip_id).status_code == 409  # ett nytt klick postar inte en gång till
    _later(monkeypatch, 1.1)
    answer = _latest(client, clip_id)

    assert (answer["status"], answer["permalink"]) == ("published", None)  # länken är okänd: Robin sparar den själv
    assert len(fake.calls("publish")) == 1 and fake.containers == 1


def test_a_lost_answer_is_never_followed_by_a_second_publish(client, settings, fake, monkeypatch) -> None:
    """Containern står kvar som FINISHED hos Instagram, men appen vet inte om publiceringen gick fram."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.lost = {"publish"}
    _latest(client, clip_id)
    fake.lost = set()

    for minutes in (1.1, 5, 11, 30):  # också efter fönstret på 10 minuter: aldrig "Nothing was posted"
        _later(monkeypatch, minutes)
        assert _latest(client, clip_id)["status"] == "processing"
        assert _send(client, clip_id).status_code == 409
    _later(monkeypatch, 61)
    answer = _latest(client, clip_id)
    again = _send(client, clip_id)

    assert answer["status"] == "failed" and "Look at the profile" in answer["error"]
    assert again.status_code == 409 and "does not know if the clip was posted" in again.json()["detail"]
    assert len(fake.calls("publish")) == 1 and fake.containers == 1


def test_publish_is_tried_again_when_the_call_never_reached_instagram(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.down = {"publish"}  # anslutningen gick aldrig upp: säkert att inget publicerades
    _latest(client, clip_id)

    fake.down = set()
    _later(monkeypatch, 1.1)

    assert _latest(client, clip_id)["permalink"] == LINK
    assert len(fake.calls("publish")) == 2 and len(_posts(settings, clip_id)) == 1


def test_instagram_saying_no_to_publish_fails_the_upload(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.errors = {"publish": {"message": "The user has reached the publishing limit", "code": 9}}

    answer = _latest(client, clip_id)

    assert answer["status"] == "failed" and "publishing limit" in answer["error"]
    assert _posts(settings, clip_id) == []
