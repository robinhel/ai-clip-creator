"""Postning till Instagram Reels. Låtsas-Meta via httpx.MockTransport, inga riktiga anrop."""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, instagram, instagram_api
from campaign.cliplog import ClipLog

from .conftest import set_helper

KEYS = ("1234567890", "app_test_secret")
IG = "17841400000000000"
SHORT = "EAAshort.secret"
TOKEN = "EAAlong.secret"
LINK = "https://www.instagram.com/reel/Cabc123/"
ACCOUNTS = "instagram_accounts.json"
CAPTION = "No way twitch.tv/skiimasktimmy\n#skiimasktimmy #twitchclips #fps #gaming"
GRANTED = ["instagram_basic", "instagram_content_publish", "pages_read_engagement", "pages_show_list"]
PREFIX = "/v27.0/"


def _page(ig_user_id: str = IG, username: str = "clipvault", page_id: str = "p1") -> dict:
    return {"id": page_id, "name": "Clip Vault Page", "instagram_business_account": {
        "id": ig_user_id, "username": username, "name": "Clip Vault", "profile_picture_url": "https://ig/a.jpg"}}


class FakeMeta:
    """Svarar som Meta på token, behörigheter, sidor, kvot, container, uppladdning, status, publicering och
    permalink. Sparar alla anrop.

    down: steg som ger nätverksfel. errors: steg som svarar med Graph API:s felobjekt.
    statuses: status_code per fråga, i ordning; den sista gäller sedan för alltid.
    """

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.down: set[str] = set()
        self.errors: dict[str, dict] = {}
        self.granted = list(GRANTED)
        self.pages = [_page()]
        self.statuses = ["FINISHED"]
        self.quota = (2, 50)  # (quota_usage, quota_total)
        self.upload_answer: dict = {"success": True, "message": "Upload successful."}
        self.containers = 0

    @staticmethod
    def step(request: httpx.Request) -> str:
        if request.url.host == "rupload.facebook.com":
            return "upload"
        if request.url.host != "graph.facebook.com" or not request.url.path.startswith(PREFIX):
            return ""
        name = request.url.path.removeprefix(PREFIX)
        fixed = {"oauth/access_token": "token", "me/accounts": "pages",
                 "me/permissions": "revoke" if request.method == "DELETE" else "permissions"}
        if name in fixed:
            return fixed[name]
        for end, step in (("/media", "container"), ("/media_publish", "publish"),
                          ("/content_publishing_limit", "limit")):
            if name.endswith(end):
                return step
        return {"c": "status", "m": "permalink"}.get(name[:1], "")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.step(request)
        if step in self.down:
            raise httpx.ConnectError("nere", request=request)
        if step in self.errors:
            return httpx.Response(400, json={"error": self.errors[step]})
        answer = self.answer(step, request)
        if answer is None:
            return httpx.Response(404, json={"error": {"message": "Unsupported request", "code": 100}})
        return httpx.Response(200, json=answer)

    def _token(self, request: httpx.Request) -> dict:
        long = parse_qs(request.content.decode()).get("grant_type") == ["fb_exchange_token"]
        return {"access_token": TOKEN if long else SHORT, "token_type": "bearer",
                "expires_in": 5183944 if long else 3600}

    def _status(self, request: httpx.Request) -> dict:
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"status_code": status, "id": request.url.path.rsplit("/", 1)[-1]}

    def _container(self, request: httpx.Request) -> dict:
        self.containers += 1
        return {"id": f"c{self.containers}"}

    def answer(self, step: str, request: httpx.Request) -> dict | None:
        """Svaret på ett steg, eller None för ett anrop som Meta inte har."""
        changing = {"token": self._token, "status": self._status, "container": self._container}
        if step in changing:
            return changing[step](request)
        answers = {
            "permissions": {"data": [{"permission": p, "status": "granted"} for p in self.granted]},
            "revoke": {"success": True},
            "pages": {"data": self.pages},
            "limit": {"data": [{"quota_usage": self.quota[0],
                                "config": {"quota_total": self.quota[1], "quota_duration": 86400}}]},
            "upload": self.upload_answer,
            "publish": {"id": "m1"},
            "permalink": {"permalink": LINK, "id": "m1"},
        }
        return answers.get(step)

    def calls(self, step: str) -> list[httpx.Request]:
        return [r for r in self.requests if self.step(r) == step]

    def steps(self) -> list[str]:
        return [self.step(r) for r in self.requests]


@pytest.fixture
def fake(monkeypatch) -> FakeMeta:
    fake = FakeMeta()
    monkeypatch.setattr(instagram, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(instagram_api, "_pending", {})
    return fake


@pytest.fixture
def client(settings, fake) -> TestClient:
    settings.instagram_app_id, settings.instagram_app_secret = KEYS
    app = FastAPI()
    app.state.active_run_id = None
    app.include_router(api.router)
    app.include_router(instagram_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50000))


def _connect(settings, ig_user_id: str = IG, username: str = "clipvault", days: float = 60) -> None:
    """Spara en token som om Robin redan har kopplat kontot."""
    instagram.Instagram(settings).save_account({
        "ig_user_id": ig_user_id, "username": username, "name": "Clip Vault", "avatar_url": "https://ig/a.jpg",
        "page_id": "p1", "page_name": "Clip Vault Page", "access_token": TOKEN, "scopes": GRANTED,
        "expires_at": (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")})


def _saved(settings) -> dict:
    return json.loads((settings.data_dir / ACCOUNTS).read_text())


def _clip(settings, status: str = "godkand", problems=None) -> int:
    path = settings.out_dir / "123" / "klara" / f"clip_{status}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(range(25)))
    return ClipLog(settings.data_dir / "klipp.db").add(
        vod_id="123", profile="skiimasktimmy", file=str(path), title="No way", caption=CAPTION,
        status=status, clip_format="funny", problems=problems or [], start_s=1.0, end_s=21.0)


def _send(client, clip_id: int, **fields):
    return client.post(f"/campaign/clips/{clip_id}/instagram", json=fields)


def _latest(client, clip_id: int) -> dict:
    return client.get(f"/campaign/clips/{clip_id}/instagram").json()


def _later(monkeypatch, minutes: float) -> None:
    moment = datetime.now(UTC) + timedelta(minutes=minutes)
    monkeypatch.setattr(instagram, "_now", lambda: moment)


def _login(client) -> str:
    state = parse_qs(urlparse(client.get("/campaign/instagram/connect").headers["location"]).query)["state"][0]
    return client.get("/campaign/instagram/callback/", params={"code": "c", "state": state}).headers["location"]


def _posts(settings, clip_id: int) -> list[dict]:
    return ClipLog(settings.data_dir / "klipp.db").posts(clip_id)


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


def test_disconnect_an_unknown_account_gives_404(client, settings) -> None:
    assert client.post("/campaign/instagram/accounts/..%2Fhemlig/disconnect").status_code == 404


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
    fake.down = {"publish"}  # anropet gick iväg, svaret kom aldrig
    assert _latest(client, clip_id)["status"] == "processing"

    fake.down, fake.statuses = set(), ["PUBLISHED"]  # Instagram säger att containern är publicerad
    assert _send(client, clip_id).status_code == 409  # ett nytt klick postar inte en gång till
    _later(monkeypatch, 1.1)
    answer = _latest(client, clip_id)

    assert (answer["status"], answer["permalink"]) == ("published", None)  # länken är okänd: Robin sparar den själv
    assert len(fake.calls("publish")) == 1 and fake.containers == 1


def test_publish_is_tried_again_when_the_container_is_still_unpublished(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    fake.down = {"publish"}
    _latest(client, clip_id)

    fake.down = set()  # containern är fortfarande FINISHED hos Instagram: den första publiceringen gick aldrig fram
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


# ---------- spärrar: inget postas som inte ska postas ----------


@pytest.mark.parametrize("case", [
    ("godkand", ["Caption is missing '#LaurenHamden'."], "The clip has problems"),
    ("underkand", ["The on-screen text is missing."], "Only approved clips"),
    ("renderad", [], "Only approved clips"),  # Robin har inte sagt ja
    ("nekad", [], "Only approved clips"),
])
def test_nothing_is_sent_when_the_rule_check_is_not_green(client, settings, fake, case) -> None:
    status, problems, message = case
    _connect(settings)
    response = _send(client, _clip(settings, status=status, problems=problems))
    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert fake.requests == []  # inte ens kvoten läses


@pytest.mark.parametrize("change", [{"status": "renderad"}, {"problems": ["The clip has no sound."]}])
def test_the_client_itself_refuses_a_clip_that_is_not_ready(settings, fake, tmp_path, change) -> None:
    """Spärren finns också i klienten, så att en ny väg in inte kan gå förbi den."""
    settings.instagram_app_id, settings.instagram_app_secret = KEYS
    _connect(settings)
    path = tmp_path / "7.mp4"
    path.write_bytes(b"mp4")
    clip = {"id": 7, "status": "godkand", "problems": [], "caption": CAPTION, **change}

    with pytest.raises(instagram.InstagramError) as error:
        instagram.Instagram(settings).upload(clip, path)

    assert error.value.status == 400
    assert fake.requests == []


def test_a_changed_caption_must_still_follow_the_campaigns_rules(client, settings, fake) -> None:
    _connect(settings)
    response = _send(client, _clip(settings), caption="No way #fps")
    assert response.status_code == 400
    assert "Caption is missing 'twitch.tv/skiimasktimmy'" in response.json()["detail"]
    assert fake.requests == []


def test_a_changed_caption_is_the_text_that_is_posted(client, settings, fake) -> None:
    _connect(settings)
    caption = CAPTION.replace("No way", "He did not see that coming")
    assert _send(client, _clip(settings), caption=caption).status_code == 202
    assert json.loads(fake.calls("container")[0].content)["caption"] == caption


@pytest.mark.parametrize("case", [
    (" " + "x" * 2200, "at most 2200 characters"),
    (" " + " ".join(f"#tag{n}" for n in range(27)), "31 hashtags"),  # 4 i captionen och 27 till
    (" " + " ".join(f"@user{n}" for n in range(21)), "21 @ tags"),
])
def test_instagrams_limits_for_the_caption(settings, fake, tmp_path, case) -> None:
    extra, message = case
    settings.instagram_app_id, settings.instagram_app_secret = KEYS
    _connect(settings)
    path = tmp_path / "7.mp4"
    path.write_bytes(b"mp4")
    clip = {"id": 7, "status": "godkand", "problems": [], "caption": CAPTION + extra}

    with pytest.raises(instagram.InstagramError, match=message):
        instagram.Instagram(settings).upload(clip, path)

    assert fake.requests == []


def test_thirty_hashtags_and_twenty_tags_are_allowed() -> None:
    caption = " ".join([f"#tag{n}" for n in range(30)] + [f"@user{n}" for n in range(20)] + ["mail@example.com"])
    assert instagram.check_limits(caption) == caption


def test_a_full_quota_stops_before_the_container(client, settings, fake) -> None:
    _connect(settings)
    fake.quota = (50, 50)
    response = _send(client, _clip(settings))
    assert response.status_code == 429
    assert "used its 50 posts" in response.json()["detail"]
    assert fake.steps() == ["limit"]


def test_a_quota_that_cannot_be_read_does_not_stop_the_upload(client, settings, fake) -> None:
    _connect(settings)
    fake.down = {"limit"}
    assert _send(client, _clip(settings)).status_code == 202


def test_a_double_click_sends_the_clip_once(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    assert _send(client, clip_id).status_code == 202

    second = _send(client, clip_id)

    assert second.status_code == 409 and "just sent" in second.json()["detail"]
    assert fake.containers == 1


def test_a_clip_that_is_on_the_account_is_not_uploaded_again(client, settings, fake, monkeypatch) -> None:
    set_helper(settings, False)  # utan hjälpen sparas inget inlägg, så bara uppladdningstabellen kan stoppa
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    assert _latest(client, clip_id)["status"] == "published"
    _later(monkeypatch, 60 * 24)

    again = _send(client, clip_id)

    assert again.status_code == 409 and "already on that Instagram account" in again.json()["detail"]
    assert fake.containers == 1


def test_the_campaigns_limit_per_account_and_day_counts_instagram(client, settings, fake) -> None:
    _connect(settings)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with instagram.Instagram(settings)._db() as db:
        for clip_id in (901, 902, 903):
            db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, status, created) VALUES (?,?,?,?)",
                       (clip_id, IG, "published", now))

    response = _send(client, _clip(settings))

    assert response.status_code == 400
    assert "already has 3 posts on Instagram" in response.json()["detail"]
    assert fake.requests == []


def test_two_connected_accounts_need_a_choice(client, settings, fake) -> None:
    _connect(settings)
    _connect(settings, "17841400000000002", "clipvault2")
    clip_id = _clip(settings)

    assert "Choose which Instagram account" in _send(client, clip_id).json()["detail"]
    assert _send(client, clip_id, ig_user_id="17841400000000002").status_code == 202
    assert fake.calls("container")[0].url.path == "/v27.0/17841400000000002/media"


def test_a_campaign_that_does_not_post_on_instagram_refuses(client, settings, fake) -> None:
    from .conftest import set_profile

    set_profile(settings, platforms=["tiktok"])
    _connect(settings)
    response = _send(client, _clip(settings))
    assert response.status_code == 400 and "does not post on Instagram" in response.json()["detail"]
    assert fake.requests == []


# ---------- fel från Meta ----------


def test_a_token_meta_does_not_accept_marks_the_account_for_a_new_login(client, settings, fake) -> None:
    _connect(settings)
    fake.errors = {"container": {"message": "Error validating access token", "type": "OAuthException", "code": 190}}

    response = _send(client, _clip(settings))

    assert response.status_code == 400
    assert response.json()["detail"] == "Sign in to Instagram again under Settings."
    assert "EAA" not in response.text
    assert client.get("/campaign/instagram/status").json()["accounts"][0]["needs_login"] is True


def test_a_refused_file_fails_the_upload_and_can_be_tried_again(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.upload_answer = {"debug_info": {"retriable": False, "type": "ProcessingFailedError"}}

    response = _send(client, clip_id)

    assert response.status_code == 502 and "ProcessingFailedError" in response.json()["detail"]
    assert _latest(client, clip_id)["status"] == "failed"
    assert fake.calls("status") == []  # en misslyckad uppladdning frågas inte om och publiceras aldrig
    fake.upload_answer = {"success": True}
    assert _send(client, clip_id).status_code == 202


def test_no_network_gives_the_unreachable_message_and_saves_nothing(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    fake.down = {"container"}

    response = _send(client, clip_id)

    assert response.status_code == 502 and "did not answer" in response.json()["detail"]
    assert client.get(f"/campaign/clips/{clip_id}/instagram").json() is None


def test_an_upload_the_server_died_in_is_failed_after_ten_minutes(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    with instagram.Instagram(settings)._db() as db:
        db.execute("INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, created) "
                   "VALUES (?,?,?,?,?)", (clip_id, IG, "c1", "uploading",
                                          datetime.now(UTC).isoformat(timespec="seconds")))
    assert _latest(client, clip_id)["status"] == "uploading"
    _later(monkeypatch, 11)
    answer = _latest(client, clip_id)
    assert answer["status"] == "failed" and "aborted" in answer["error"]
    assert fake.requests == []


# ---------- flera konton, stängd sida och hemligheter ----------


def test_the_schedule_thread_posts_the_clip_when_robin_has_closed_the_page(client, settings, fake) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)

    instagram.Instagram(settings).follow()  # ingen fråga från webben

    assert len(fake.calls("publish")) == 1
    assert [post["url"] for post in _posts(settings, clip_id)] == [LINK]
    instagram.Instagram(settings).follow()
    assert len(fake.calls("publish")) == 1 and len(fake.calls("status")) == 1  # ett publicerat klipp följs inte


def test_follow_never_posts_a_clip_whose_window_has_passed(client, settings, fake, monkeypatch) -> None:
    _connect(settings)
    clip_id = _clip(settings)
    _send(client, clip_id)
    _later(monkeypatch, 60 * 12)  # servern var av i natt

    instagram.Instagram(settings).follow()

    assert fake.calls("publish") == []
    assert _latest(client, clip_id)["status"] == "failed"


def test_the_same_clip_to_two_accounts_is_posted_on_both(client, settings, fake) -> None:
    from .conftest import set_profile

    other = "17841400000000002"
    set_profile(settings, accounts={"instagram_reels": [IG, other]})
    _connect(settings)
    _connect(settings, other, "clipvault2")
    clip_id = _clip(settings)
    assert _send(client, clip_id, ig_user_id=IG).status_code == 202
    second = _send(client, clip_id, ig_user_id=other, caption=CAPTION.replace("No way", "Not again"))
    assert second.status_code == 202, second.text

    assert _latest(client, clip_id)["ig_user_id"] == other  # webben visar det senaste

    assert sorted(json.loads(r.content)["creation_id"] for r in fake.calls("publish")) == ["c1", "c2"]
    assert sorted(post["account"] for post in _posts(settings, clip_id)) == [IG, other]


def test_an_error_text_that_names_the_token_is_never_shown(client, settings, fake) -> None:
    _connect(settings)
    fake.errors = {"container": {"message": f"Unsupported request with token {TOKEN}", "code": 100}}

    response = _send(client, _clip(settings))

    assert response.status_code == 502
    assert "EAA" not in response.text and "error 100" in response.json()["detail"]
