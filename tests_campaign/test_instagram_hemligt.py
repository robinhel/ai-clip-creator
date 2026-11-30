"""Instagram Reels: ingen token eller hemlighet i loggar, svar eller feltexter, och inget från Meta litas på
utan kontroll. Låtsas-Meta via httpx.MockTransport (instagram_fake.py), inga riktiga anrop."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient

from .instagram_fake import (
    ACCOUNTS,
    IG,
    KEYS,
    LINK,
    SECRETS,
    TOKEN,
    FakeMeta,
    _clip,
    _connect,
    _later,
    _latest,
    _login,
    _page,
    _posts,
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


def test_no_secret_is_logged_or_shown_from_login_to_post(client, settings, fake, caplog) -> None:
    """Hela vägen: inloggning, läget, kvoten, klicket, publiceringen och koppla från."""
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="httpx")  # mcp_server sänker httpx till WARNING när den importeras
    location = _login(client)
    clip_id = _clip(settings)

    answers = [client.get("/campaign/instagram/status"), client.get(f"/campaign/instagram/accounts/{IG}/limit"),
               _send(client, clip_id), client.get(f"/campaign/clips/{clip_id}/instagram"),
               client.post(f"/campaign/instagram/accounts/{IG}/disconnect")]

    assert [answer.status_code for answer in answers] == [200, 200, 202, 200, 200]
    assert answers[3].json()["status"] == "published"
    assert "graph.facebook.com" in caplog.text  # anropen loggas, så loggen är inte tom
    for text in (unquote_plus(location), caplog.text, *(answer.text for answer in answers)):
        assert not any(secret in text for secret in SECRETS) and "EAA" not in text


def test_the_app_secret_in_an_error_from_meta_is_never_shown(client, settings, fake) -> None:
    fake.errors = {"token": {"message": f"Error validating client secret {KEYS[1]}.", "code": 1}}

    location = unquote_plus(_login(client))

    assert "instagram=fel" in location and "error 1" in location and KEYS[1] not in location
    assert not (settings.data_dir / ACCOUNTS).exists()


def test_a_part_of_the_token_in_an_error_text_is_never_shown(client, settings, fake) -> None:
    """Meta kan korta av en token i en feltext."""
    _connect(settings)
    fake.errors = {"container": {"message": f"Malformed access token {TOKEN[:10]}...", "code": 100}}

    response = _send(client, _clip(settings))

    assert response.status_code == 502 and "EAA" not in response.text
    assert "error 100" in response.json()["detail"]


def test_an_instagram_id_from_meta_that_is_not_a_number_is_not_connected(client, settings, fake) -> None:
    """Kontots id sätts in i adresser dit token skickas."""
    fake.pages = [_page(ig_user_id="../me/accounts", username="fel"), _page("17841400000000002", "andra", "p2")]

    assert "instagram=ok" in _login(client)

    assert client.get("/campaign/instagram/status").json()["accounts"][0]["username"] == "andra"
    assert len(client.get("/campaign/instagram/status").json()["accounts"]) == 1


@pytest.mark.parametrize("link", ["https://evil.example/reel/Cabc123/", "javascript:alert(1)",
                                  "https://www.instagram.com.evil.example/reel/Cabc123/",
                                  "http://www.instagram.com/reel/Cabc123/",
                                  "https://evilinstagram.com/reel/Cabc123/",
                                  "javascript:alert(1)//https://www.instagram.com/reel/Cabc123/"])
def test_a_link_that_is_not_instagrams_is_never_saved(client, settings, fake, link) -> None:
    """Länken visas i appen och skickas in i Whop."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.link = link

    upload = _latest(client, clip_id)

    assert upload["permalink"] is None and link not in str(upload) and _posts(settings, clip_id) == []
    assert upload["status"] == "published"  # klippet är postat; bara länken saknas, och Robin sparar den själv
    assert len(fake.calls("publish")) == 1 and len(fake.calls("permalink")) == 1


def test_a_link_that_is_not_ready_yet_is_asked_for_again(client, settings, fake, monkeypatch) -> None:
    """Meta svarar utan länk. Det är inte en länk som nekas: nästa fråga hämtar den."""
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.link = ""
    assert _latest(client, clip_id)["status"] == "processing"

    fake.link = LINK
    _later(monkeypatch, 1.1)
    upload = _latest(client, clip_id)

    assert (upload["status"], upload["permalink"]) == ("published", LINK)
    assert len(fake.calls("publish")) == 1 and len(_posts(settings, clip_id)) == 1


def test_a_refused_file_with_an_unusual_answer_fails_the_upload(client, settings, fake) -> None:
    """Metas dokument visar debug_info som ett objekt. Kommer det som text ska klicket ändå få ett rent fel."""
    _connect(settings)
    clip_id = _clip(settings)
    fake.upload_answer = {"debug_info": "ProcessingFailedError"}

    response = _send(client, clip_id)

    assert response.status_code == 502 and "ProcessingFailedError" in response.json()["detail"]
    assert _latest(client, clip_id)["status"] == "failed"
