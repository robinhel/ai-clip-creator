"""Låtsas-Meta och hjälpen som testerna för Instagram delar (test_instagram.py och test_instagram_skydd.py).
Allt går via httpx.MockTransport, inga riktiga anrop."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, instagram, instagram_api
from campaign.cliplog import ClipLog

KEYS = ("1234567890", "app_test_secret")
IG = "17841400000000000"
SHORT = "EAAshort.secret"
TOKEN = "EAAlong.secret"
LINK = "https://www.instagram.com/reel/Cabc123/"
ACCOUNTS = "instagram_accounts.json"
CAPTION = "No way twitch.tv/skiimasktimmy\n#skiimasktimmy #twitchclips #fps #gaming"
GRANTED = ["instagram_basic", "instagram_content_publish", "pages_read_engagement", "pages_show_list"]
PREFIX = "/v27.0/"
SECRETS = (SHORT, TOKEN, KEYS[1])  # får aldrig stå i en adress, en logg eller ett svar till webben
SECRET_FIELDS = {"access_token", "client_secret", "fb_exchange_token", "code"}  # hör hemma i kroppen


def _page(ig_user_id: str = IG, username: str = "clipvault", page_id: str = "p1") -> dict:
    return {"id": page_id, "name": "Clip Vault Page", "instagram_business_account": {
        "id": ig_user_id, "username": username, "name": "Clip Vault", "profile_picture_url": "https://ig/a.jpg"}}


class FakeMeta:
    """Svarar som Meta på token, behörigheter, sidor, kvot, container, uppladdning, status, publicering och
    permalink. Sparar alla anrop.

    down: steg där anslutningen aldrig går upp. lost: steg där svaret tappas. errors: steg som svarar med Graph API:s felobjekt.
    broken: steg där Meta svarar HTTP 500. during: det som händer i appen medan ett steg är ute hos Meta.
    statuses: status_code per fråga, i ordning; den sista gäller sedan för alltid.
    """

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.down: set[str] = set()  # anslutningen går aldrig upp
        self.lost: set[str] = set()  # anropet går fram, men svaret kommer aldrig
        self.errors: dict[str, dict] = {}
        self.broken: set[str] = set()  # Meta svarar HTTP 500
        self.during: dict[str, Callable[[], object]] = {}  # körs när stegets anrop har nått Meta
        self.granted = list(GRANTED)
        self.pages = [_page()]
        self.statuses = ["FINISHED"]
        self.quota = (2, 50)  # (quota_usage, quota_total)
        self.upload_answer: dict = {"success": True, "message": "Upload successful."}
        self.link = LINK  # inläggets permalink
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
        self.during.get(step, lambda: None)()
        if step in self.down:
            raise httpx.ConnectError("nere", request=request)
        if step in self.lost:
            raise httpx.ReadTimeout("svaret kom aldrig", request=request)
        if step in self.errors:
            return httpx.Response(400, json={"error": self.errors[step]})
        if step in self.broken:
            return httpx.Response(500, json={"error": {"message": "An unknown error occurred", "code": 1}})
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
            "permalink": {"permalink": self.link, "id": "m1"},
        }
        return answers.get(step)

    def calls(self, step: str) -> list[httpx.Request]:
        return [r for r in self.requests if self.step(r) == step]

    def steps(self) -> list[str]:
        return [self.step(r) for r in self.requests]

    def leaks(self) -> list[str]:
        """Adresserna som nämner en token eller hemlighet. En adress hamnar i loggar, så listan ska vara tom."""
        return [str(r.url) for r in self.requests
                if any(secret in str(r.url) for secret in SECRETS) or SECRET_FIELDS & set(r.url.params.keys())]


def install(monkeypatch) -> FakeMeta:
    """Byt appens HTTP-klient mot en låtsad Meta. Testfilernas fixture fake anropar den."""
    fake = FakeMeta()
    monkeypatch.setattr(instagram, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(instagram_api, "_pending", {})
    return fake


def make_client(settings) -> TestClient:
    """Appen med Instagram-vägarna, anropad från datorn själv. Testfilernas fixture client anropar den."""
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
