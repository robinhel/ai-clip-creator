"""Postning av ett godkänt klipp som Instagram Reel via Instagram Graph API (Content Publishing).

Del 1 (klar): klienten. Den skapar en container, laddar upp filen direkt från datorn (resumable upload),
väntar på status, publicerar och ger permalink tillbaka. Inlägget sparas i klipploggen.
Inget i appen anropar den ännu. Token loggas aldrig och skickas aldrig till webben.

Plan för nästa pass
-------------------
1. API-väg och knapp
   - Ny `campaign/instagram_api.py` med youtube_api.py som mall: GET /campaign/instagram/status och
     POST /campaign/clips/{clip_id}/instagram som svarar 202, och GET på samma väg för status.
   - Vägen använder schedule.clip_file (godkänt klipp, inga problem, kampanjen postar på instagram_reels,
     inget inlägg finns redan) och sedan Instagram.publish. Lägg instagram_reels i schedule.NAMES.
   - En tabell instagram_uploads i klipp.db som youtube_uploads, så att ett dubbelklick inte postar två gånger
     och så att väntan på FINISHED kan ske i bakgrunden i stället för i anropet.
   - Knappen "Post to Instagram Reels" i webben bredvid TikTok och YouTube (PublishDialog.tsx).
2. Var videon måste ligga
   - Graph API med video_url kräver en publik adress, och appen kör på 127.0.0.1. Meta når inte en lokal fil.
   - Därför används upload_type=resumable: filen skickas direkt från datorn till rupload.facebook.com.
     Ingen lagring och ingen publik adress behövs. Det kräver Facebook Login (punkt 3).
3. Inloggning med Meta
   - Nu läses en färdig token från .env (INSTAGRAM_ACCESS_TOKEN och INSTAGRAM_USER_ID).
   - Nästa steg är Facebook Login med Facebook-sida, med youtube.py som mall: OAuth med PKCE och state,
     token per konto i klippdata/instagram_accounts.json (rättigheter 600).
   - Behörigheter: instagram_basic, instagram_content_publish och pages_read_engagement.
     Standard Access räcker för Robins eget konto.
4. Gränser
   - Kvoten för poster per dygn läses med GET /<IG_ID>/content_publishing_limit. Metas dokument säger både
     50 och 100, så appen ska fråga i stället för att räkna själv.
   - Caption: högst 2200 tecken (kontrolleras här), 30 hashtags och 20 @-taggar (kontrolleras inte ännu).
   - Laurens kampanj: #LaurenHamden och @LaurenHamden i captionen, inga loggor. Det hör hemma i
     kampanjprofilen och regelkontrollen (caption_must_include), inte här.
5. Whop-inskick inom 30 minuter
   - publish sparar permalink som inlägg direkt efter publiceringen (add_post). Då startar nedräkningen på
     30 minuter som redan finns i web/components/ClipPosts.tsx.
   - Utred om Whop Content Rewards har ett API för inskick. Finns det: skicka in permalink automatiskt.
     Finns det inte: behåll påminnelsen med länken.
6. Det här måste Robin göra själv
   - Göra Instagram-kontot till ett professionellt konto (Business eller Creator) och koppla det till en
     Facebook-sida.
   - Skapa en app på developers.facebook.com med Facebook Login och Instagram Graph API.
   - Lägga appens nycklar under Settings eller i .env, och logga in med Meta när knappen finns.

Kontrollerat mot Metas dokument Content Publishing 2026-11-29: värdarna, upload_type=resumable, headern
"Authorization: OAuth <token>" med offset och file_size mot rupload.facebook.com, svaret "success": true,
värdena för status_code och rådet att fråga en gång per minut i högst fem minuter.
Inte kontrollerat ännu: att caption tas emot på en REELS-container med resumable, och fältet permalink.
Prova det mot Robins eget konto i nästa pass, först som ett privat testinlägg.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .config import Settings
from .preferences import add_post

# Facebook Login: graph.facebook.com. Metas exempel använder v27.0.
VERSION = "v27.0"
BASE_URL = f"https://graph.facebook.com/{VERSION}"
UPLOAD_URL = f"https://rupload.facebook.com/ig-api-upload/{VERSION}"
PLATFORM = "instagram_reels"
CAPTION_MAX = 2200
FILE_MAX = 300_000_000  # Reels: högst 300 MB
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
    return httpx.Client(timeout=httpx.Timeout(30.0, write=120.0))


def check_ready(clip: dict) -> None:
    """Bara ett godkänt klipp med grön regelkontroll får postas: Robin har sagt ja och inga problem finns."""
    if clip.get("status") != "godkand":
        raise InstagramError("Only approved clips can be posted to Instagram.", 400)
    if clip.get("problems"):
        raise InstagramError("The clip has problems. Fix them before you post.", 400)


def read_file(path: Path) -> bytes:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise InstagramError("The clip's file could not be read.", 400) from error
    if not content:
        raise InstagramError("The file is empty.", 400)
    if len(content) > FILE_MAX:
        raise InstagramError("The file is too large. Instagram takes at most 300 MB.", 400)
    return content


class Instagram:
    def __init__(self, settings: Settings, http: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self.http = http
        self.sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self.settings.instagram_access_token and self.settings.instagram_user_id)

    def _call(self, http: httpx.Client, method: str, url: str, refused: str, scheme: str = "Bearer",
              **kwargs) -> dict:
        """Ett anrop till Meta. Token går i headern, aldrig i adressen. Svaret är JSON-objektet."""
        headers = {"Authorization": f"{scheme} {self.settings.instagram_access_token}",
                   **kwargs.pop("headers", {})}
        try:
            response = http.request(method, url, headers=headers, **kwargs)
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

    def create_container(self, http: httpx.Client, caption: str) -> str:
        """Steg 1: en container för en Reel som väntar på en uppladdad fil."""
        body = self._call(http, "POST", f"{BASE_URL}/{self.settings.instagram_user_id}/media",
                          "did not accept the clip",
                          json={"media_type": "REELS", "upload_type": "resumable", "caption": caption})
        return self._id(body)

    def upload_file(self, http: httpx.Client, container_id: str, content: bytes) -> None:
        """Steg 2: skicka filen från datorn till containern. Adressen byggs här, inte ur Metas svar,
        så att token aldrig skickas till en annan värd."""
        body = self._call(http, "POST", f"{UPLOAD_URL}/{container_id}", "did not accept the file", scheme="OAuth",
                          headers={"offset": "0", "file_size": str(len(content))}, content=content)
        if body.get("success") is not True:  # Metas svar vid lyckad uppladdning är {"success": true, ...}
            reason = (body.get("debug_info") or {}).get("type") or body.get("message") or "unknown error"
            raise InstagramError(f"Instagram did not accept the file ({reason}).")

    def wait_finished(self, http: httpx.Client, container_id: str) -> None:
        """Steg 3: fråga efter status_code tills den är FINISHED. ERROR, EXPIRED och för lång väntan ger fel."""
        for attempt in range(POLL_TRIES):
            if attempt:
                self.sleep(POLL_S)
            body = self._call(http, "GET", f"{BASE_URL}/{container_id}", "gave no status",
                              params={"fields": "status_code"})
            status = str(body.get("status_code") or "").upper()
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise InstagramError(f"Instagram could not process the video ({status}).")
        raise InstagramError("Instagram is still processing the video. Nothing was posted. Try again.", 504)

    def publish_container(self, http: httpx.Client, container_id: str) -> str:
        """Steg 4: publicera containern. Svaret är inläggets id."""
        body = self._call(http, "POST", f"{BASE_URL}/{self.settings.instagram_user_id}/media_publish",
                          "did not publish", json={"creation_id": container_id})
        return self._id(body)

    def permalink(self, http: httpx.Client, media_id: str) -> str:
        """Steg 5: inläggets adress, den som skickas in i Whop Content Rewards."""
        body = self._call(http, "GET", f"{BASE_URL}/{media_id}", "gave no link", params={"fields": "permalink"})
        if not body.get("permalink"):
            raise InstagramError("Instagram posted the clip but gave no link. Look at the profile in Instagram.")
        return str(body["permalink"])

    def publish(self, clip: dict, path: Path) -> dict:
        """Posta klippets fil som Reel med klippets caption. Sparar inlägget i klipploggen och ger permalink."""
        check_ready(clip)  # före allt annat: inget anrop görs för ett klipp som inte är klart
        if not self.configured:
            raise InstagramError(NOT_SET_UP, 400)
        caption = clip.get("caption") or ""
        if len(caption) > CAPTION_MAX:
            raise InstagramError(f"The caption is too long. Instagram takes at most {CAPTION_MAX} characters.", 400)
        content = read_file(path)
        http = self.http or http_client()
        try:
            container_id = self.create_container(http, caption)
            self.upload_file(http, container_id, content)
            self.wait_finished(http, container_id)
            media_id = self.publish_container(http, container_id)
            link = self.permalink(http, media_id)
        finally:
            if self.http is None:
                http.close()
        # Direkt efter publiceringen: appen räknar ner 30 minuter för Whop från när länken sparas.
        add_post(self.settings, clip["id"], PLATFORM, link, account=self.settings.instagram_user_id)
        return {"clip_id": clip["id"], "media_id": media_id, "permalink": link, "status": "published"}
