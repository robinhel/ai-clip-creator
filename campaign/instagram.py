"""Postning av ett godkänt klipp som Instagram Reel via Instagram Graph API (Content Publishing).

Del 1 (klar): klienten. Den skapar en container, väntar på status, publicerar och ger permalink tillbaka.
Inget i appen anropar den ännu. Token loggas aldrig och skickas aldrig till webben.

Plan för nästa pass
-------------------
1. API-väg och knapp
   - Ny `campaign/instagram_api.py` som tiktok_api.py: GET /campaign/instagram/status och
     POST /campaign/clips/{clip_id}/instagram. Vägen använder schedule.clip_file (godkänt klipp, inga problem,
     kampanjen postar på instagram_reels, inget inlägg finns redan) och sedan Instagram.publish.
   - Knappen "Post to Instagram Reels" i webben bredvid TikTok och YouTube (PublishDialog.tsx).
   - Lägg instagram_reels i schedule.NAMES och i schemat, och spara försöken i en tabell som tiktok_uploads,
     så att ett dubbelklick inte postar två gånger.
2. Var videon måste ligga
   - Graph API hämtar filen själv från video_url. Adressen måste vara publik och https. Appen kör på
     127.0.0.1, så Meta når den inte.
   - Förslag: ladda upp filen till en lagring med en tillfällig hemlig länk (till exempel Cloudflare R2 eller
     S3 med presigned URL) och ta bort filen när status är FINISHED. Alternativ: en tunnel till appen.
   - Meta har också resumable upload (rupload.facebook.com) för lokala filer. Den kräver Facebook Login for
     Business. Utred om den gör lagringen onödig.
3. Inloggning med Meta
   - Nu läses en färdig token från .env (INSTAGRAM_ACCESS_TOKEN och INSTAGRAM_USER_ID).
   - Nästa steg är Instagram Login som i tiktok_api.py: connect, callback och token per konto i
     klippdata/instagram_accounts.json (rättigheter 600). Scopes: instagram_business_basic och
     instagram_business_content_publish. En långlivad token gäller 60 dagar och förnyas via
     graph.instagram.com/refresh_access_token.
4. Whop-inskick inom 30 minuter
   - publish sparar inlägget i klipploggen med add_post. Då startar den påminnelse och nedräkning som redan
     finns (schedule.py och ClipPosts.tsx).
   - Utred om Whop Content Rewards har ett API för inskick. Finns det: skicka in permalink automatiskt.
     Finns det inte: visa permalink med en kopiera-knapp och en länk till Content Rewards direkt efter posten.
5. Det här måste Robin göra själv
   - Göra Instagram-kontot till ett professionellt konto (Business eller Creator).
   - Skapa en app på developers.facebook.com med produkten Instagram, och lägga till kontot som testare.
   - Lägga nycklarna i .env eller under Settings. Standard Access räcker för egna konton.
   - Välja var videon ska ligga (punkt 2), eftersom lagring kan kosta pengar.

Inte kontrollerat mot Metas dokument i det här passet: värdena för status_code och hur ofta Meta vill att
appen frågar (POLL_S och POLL_TRIES). De kommer från minnet. Kontrollera dem först i nästa pass.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx

from .config import Settings
from .preferences import add_post

# Instagram Login: graph.instagram.com, ingen Facebook-sida behövs. Metas exempel använder v27.0.
BASE_URL = "https://graph.instagram.com/v27.0"
PLATFORM = "instagram_reels"
CAPTION_MAX = 2200
POLL_S = 60  # en fråga per minut
POLL_TRIES = 5  # i högst fem minuter
TOKEN_INVALID = 190  # Graph API:s felkod för en token som gått ut eller dragits in
UNREACHABLE = "Instagram did not answer. Try again in a while."
RECONNECT = "Connect Instagram again under Settings."
NOT_SET_UP = "INSTAGRAM_ACCESS_TOKEN and INSTAGRAM_USER_ID are missing in .env."


class InstagramError(Exception):
    """Fel med text till Robin och HTTP-status för API:t."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def http_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30.0))


def check_ready(clip: dict) -> None:
    """Bara ett godkänt klipp med grön regelkontroll får postas: Robin har sagt ja och inga problem finns."""
    if clip.get("status") != "godkand":
        raise InstagramError("Only approved clips can be posted to Instagram.", 400)
    if clip.get("problems"):
        raise InstagramError("The clip has problems. Fix them before you post.", 400)


def check_video_url(video_url: str) -> None:
    """Meta hämtar filen själv, så adressen måste vara publik och https."""
    if not video_url.startswith("https://"):
        raise InstagramError("Instagram needs a public https address to the video.", 400)


class Instagram:
    def __init__(self, settings: Settings, http: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self.http = http
        self.sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self.settings.instagram_access_token and self.settings.instagram_user_id)

    def _call(self, http: httpx.Client, method: str, path: str, refused: str, **kwargs) -> dict:
        """Ett anrop till Graph API. Token går i headern, aldrig i adressen. Svaret är JSON-objektet."""
        try:
            response = http.request(method, f"{BASE_URL}/{path}", headers={
                "Authorization": f"Bearer {self.settings.instagram_access_token}"}, **kwargs)
        except httpx.HTTPError as error:
            raise InstagramError(UNREACHABLE) from error
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or response.status_code >= 500:
            raise InstagramError(UNREACHABLE)
        error = body.get("error")
        if isinstance(error, dict):
            if error.get("code") == TOKEN_INVALID:
                raise InstagramError(f"Instagram did not accept the login. {RECONNECT}", 400)
            raise InstagramError(f"Instagram {refused} ({error.get('message') or error.get('code')}).")
        if response.status_code != 200:
            raise InstagramError(f"Instagram {refused} (response {response.status_code}).")
        return body

    def _id(self, body: dict) -> str:
        if not body.get("id"):
            raise InstagramError(UNREACHABLE)
        return str(body["id"])

    def create_container(self, http: httpx.Client, video_url: str, caption: str) -> str:
        """Steg 1: en container för en Reel. Meta börjar hämta videon från video_url."""
        body = self._call(http, "POST", f"{self.settings.instagram_user_id}/media", "did not accept the video",
                          json={"media_type": "REELS", "video_url": video_url, "caption": caption})
        return self._id(body)

    def wait_finished(self, http: httpx.Client, container_id: str) -> None:
        """Steg 2: fråga efter status_code tills den är FINISHED. ERROR, EXPIRED och för lång väntan ger fel."""
        for attempt in range(POLL_TRIES):
            if attempt:
                self.sleep(POLL_S)
            body = self._call(http, "GET", container_id, "gave no status", params={"fields": "status_code"})
            status = str(body.get("status_code") or "").upper()
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise InstagramError(f"Instagram could not process the video ({status}).")
        raise InstagramError("Instagram is still processing the video. Nothing was posted. Try again.", 504)

    def publish_container(self, http: httpx.Client, container_id: str) -> str:
        """Steg 3: publicera containern. Svaret är inläggets id."""
        body = self._call(http, "POST", f"{self.settings.instagram_user_id}/media_publish", "did not publish",
                          json={"creation_id": container_id})
        return self._id(body)

    def permalink(self, http: httpx.Client, media_id: str) -> str:
        """Steg 4: inläggets adress, den som skickas in i Whop Content Rewards."""
        body = self._call(http, "GET", media_id, "gave no link", params={"fields": "permalink"})
        if not body.get("permalink"):
            raise InstagramError("Instagram posted the clip but gave no link. Look at the profile in Instagram.")
        return str(body["permalink"])

    def publish(self, clip: dict, video_url: str) -> dict:
        """Posta klippet som Reel med klippets caption. Sparar inlägget i klipploggen och ger permalink."""
        check_ready(clip)  # före allt annat: inget anrop görs för ett klipp som inte är klart
        if not self.configured:
            raise InstagramError(NOT_SET_UP, 400)
        check_video_url(video_url)
        caption = clip.get("caption") or ""
        if len(caption) > CAPTION_MAX:
            raise InstagramError(f"The caption is too long. Instagram takes at most {CAPTION_MAX} characters.", 400)
        http = self.http or http_client()
        try:
            container_id = self.create_container(http, video_url, caption)
            self.wait_finished(http, container_id)
            media_id = self.publish_container(http, container_id)
            link = self.permalink(http, media_id)
        finally:
            if self.http is None:
                http.close()
        add_post(self.settings, clip["id"], PLATFORM, link, account=self.settings.instagram_user_id)
        return {"clip_id": clip["id"], "media_id": media_id, "permalink": link, "status": "published"}
