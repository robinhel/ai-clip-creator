"""Koppling till Robins Instagram-konton: inloggning med Facebook Login, token, uppladdning av godkända klipp
som Reels (Instagram Graph API, Content Publishing med resumable upload) och status för uppladdningen.

Bara httpx, som TikTok- och YouTube-koden. Flera konton kan vara kopplade. Token sparas per Instagram-konto
(ig_user_id) i klippdata/instagram_accounts.json med rättigheter 600. Token loggas aldrig och skickas aldrig
till webben. Uppladdningarna sparas i tabellen instagram_uploads i klippdata/klipp.db.

Så går en postning till
-----------------------
1. Robin klickar. upload() kontrollerar klippet, skapar en container och skickar filen direkt från datorn
   till rupload.facebook.com. Ingen publik adress till videon behövs. Svaret kommer direkt (status processing).
2. Webben frågar efter status (latest), och schemats tråd gör samma sak var 30:e sekund (follow), så att
   klippet blir postat också när Robin har stängt sidan. Instagram frågas högst en gång per minut, som Meta
   råder. När containern är FINISHED publiceras den, och inläggets länk (permalink) sparas som inlägg i
   klipploggen. Därifrån räknar appen ner 30 minuter för inskicket i Whop Content Rewards.
3. Blir videon inte klar inom PUBLISH_WINDOW_S efter klicket blir försöket misslyckat, och inget postas.
   Annars kunde en post gå ut långt efter att Robin klickade.
4. Lämnar klippet godkänt efter klicket (nekat eller ändrat) avbryts uppladdningen direkt av klipploggen
   (cliplog._cancel_uploads), också om Robin godkänner klippet igen. Precis före publiceringen läses
   klippet dessutom om. Är det inte godkänt, eller har det problem, postas inget. En publicering som redan
   är ute hos Meta går inte att ta tillbaka. Raden märks då (cancelled), så att appen inte försöker igen.
5. Tappas svaret på publiceringen publicerar appen aldrig en gång till. Den väntar på att Instagram säger
   PUBLISHED. Efter en timme utan besked (status unknown) får Robin titta på profilen, och appen laddar
   inte upp klippet till det kontot igen. Bara när anslutningen till Meta aldrig gick upp försöker appen på nytt.

Kontrollerat mot Metas dokument (Content Publishing, IG User Media, Content Publishing Limit, Facebook Login
manual flow och Long-lived access tokens), läst 2026-11-29 och 2026-11-30: värdarna, dialog/oauth med state,
oauth/access_token och fb_exchange_token (cirka 60 dagar), me/accounts och instagram_business_account,
upload_type=resumable med caption för REELS, headern "Authorization: OAuth <token>" med offset och file_size,
svaret "success": true, värdena för status_code, en fråga per minut, content_publishing_limit (quota_usage och
config.quota_total), fältet permalink, DELETE me/permissions, och gränserna 2200 tecken, 30 hashtags och
20 @-taggar.

Inte kontrollerat mot ett riktigt konto, bara mot dokumenten och en låtsad Meta i testerna:
- att Meta tar emot token i headern "Authorization: Bearer" och hemligheten i POST-kroppen (dokumenten visar
  dem i adressen; här hålls de borta från adressen så att de aldrig hamnar i en logg)
- att http://localhost godtas som redirect-adress
- att scope fungerar i en app med Facebook Login for Business (annars sätts INSTAGRAM_LOGIN_CONFIG_ID)
- att användarens token räcker för publicering (ett av dokumenten säger sidans token)
- om Meta nekar en andra publicering av samma container. Appen litar inte på det, se punkt 5 ovan.

Kvar att bygga: schemaläggning till Instagram, olika text per konto när kampanjen har flera konton,
förnyelse av token före 60 dagar, och inskick till Whop (fråga Robin först).
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from .cliplog import INSTAGRAM_CANCELLED, POST_STATUSES, ClipLog, add_instagram_mark
from .config import Settings
from .preferences import add_post

VERSION = "v27.0"
AUTH_URL = f"https://www.facebook.com/{VERSION}/dialog/oauth"
BASE_URL = f"https://graph.facebook.com/{VERSION}"
TOKEN_URL = f"{BASE_URL}/oauth/access_token"
UPLOAD_URL = f"https://rupload.facebook.com/ig-api-upload/{VERSION}"
PUBLISH_SCOPE = "instagram_content_publish"
# pages_show_list behövs för me/accounts, där appen hittar Instagram-kontot via Facebook-sidan.
SCOPES = f"instagram_basic,{PUBLISH_SCOPE},pages_read_engagement,pages_show_list"
PLATFORM = "instagram_reels"
PERMALINK = re.compile(r"https://([\w-]+\.)*instagram\.com/\S+")  # till exempel https://www.instagram.com/reel/Cabc123/

CAPTION_MAX = 2200  # tecken
HASHTAG_MAX = 30
MENTION_MAX = 20
FILE_MAX = 300_000_000  # Reels: högst 300 MB
STATUS_CACHE_S = 60  # Meta: fråga efter containerns status en gång per minut
PUBLISH_WINDOW_S = 600  # Meta råder fem minuters väntan; efter tio publiceras inget längre
RECENT_S = 600  # samma klipp till samma konto inom 10 minuter är troligen ett dubbelklick
STUCK_S = 3600  # en publicering utan svar från Instagram på en timme räknas som misslyckad
SECRET_PART = 8  # så många tecken i rad ur en token eller hemlighet räcker för att en feltext ska döljas
TOKEN_INVALID = 190  # Graph API:s felkod för en token som gått ut eller dragits in
FOLLOWED = ("processing", "publishing")  # väntar på Instagram: latest och follow tar ett steg i taget

MESSAGE = "Instagram is processing the video. The clip is posted when it is ready, usually within a few minutes."
UNREACHABLE = "Instagram did not answer. Try again in a while."
RELOGIN = "Sign in to Instagram again under Settings."
NOT_CONFIGURED = "INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET are missing. Add them under Settings."
BUSY = "Another upload to Instagram is running. Wait until it is done."
JUST_SENT = "The clip was just sent to Instagram. Wait until it is done."
ALREADY = "The clip is already on that Instagram account."
PUBLISHING = "Instagram is publishing the clip. Look at the profile in Instagram."
ABORTED = "The upload was aborted. Nothing was posted. Try again."
TOO_SLOW = "Instagram did not finish the video in time. Nothing was posted. Try again."
STUCK = "Instagram has not answered about the post for an hour. Look at the profile in Instagram."
CHANGED = INSTAGRAM_CANCELLED  # klippet lämnade godkänt efter klicket; cliplog avbryter också raden direkt
UNKNOWN = ("The app does not know if the clip was posted on that Instagram account. Look at the profile in "
           "Instagram. If the clip is not there, post it yourself.")
NO_ACCOUNT = ("The Facebook login has no Page with a professional Instagram account. Make the Instagram account "
              "a Creator or Business account, connect it to a Facebook Page and sign in again.")
NO_PERMISSION = ("The app did not get permission to publish on Instagram. Sign in again and allow everything "
                 "the app asks for.")
# Senaste försöket på kontot som stoppar ett nytt klick för alltid, och de som bara stoppar i RECENT_S.
# unknown: publiceringen gick iväg men fick aldrig något besked. Okänt om klippet ligger uppe, så det räknas
# som ett inlägg på kontot och laddas aldrig upp dit igen. Webben ser det som failed med texten STUCK.
REFUSED = {"published": ALREADY, "publishing": PUBLISHING, "unknown": UNKNOWN}
GAVE_UP = {"uploading": ABORTED, "processing": TOO_SLOW}
# När appen slutar vänta på ett svar från Instagram: (sekunder efter klicket, ny status, felet).
GIVE_UP = {"processing": (PUBLISH_WINDOW_S, "failed", TOO_SLOW), "publishing": (STUCK_S, "unknown", STUCK)}
SHOWN = {"publishing": "processing", "unknown": "failed"}  # statusarna som webben får i stället

log = logging.getLogger(__name__)

# Läsa och spara konton sker ett anrop i taget. RLock: accounts() tar låset själv och anropas inifrån låset.
_token_lock = threading.RLock()
# En uppladdning i taget, så att ett dubbelklick inte hinner skicka samma klipp två gånger.
_upload_lock = threading.Lock()
# En publicering i taget, så att två statusfrågor samtidigt inte publicerar samma container två gånger.
_publish_lock = threading.Lock()


class InstagramError(Exception):
    """Fel med text till Robin och HTTP-status för API:t."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class NotSent(InstagramError):
    """Anslutningen till Meta gick aldrig upp. Då är det säkert att anropet inte gjorde något."""


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _age_s(upload: dict) -> float:
    return (_now() - datetime.fromisoformat(upload["created"])).total_seconds()


def http_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30.0, write=120.0))


def check_ready(clip: dict) -> None:
    """Bara ett klipp som Robin har godkänt och som har grön regelkontroll får postas. Ett klipp som redan är
    postat på en annan plattform är fortfarande godkänt."""
    if clip.get("status") not in ("godkand", *POST_STATUSES):
        raise InstagramError("Only approved clips can be uploaded to Instagram.", 400)
    if clip.get("problems"):
        raise InstagramError("The clip has problems. Fix them before you upload.", 400)


def check_limits(caption: str | None) -> str:
    """Instagrams gränser för caption: tecken, hashtags och @-taggar."""
    caption = caption or ""
    if len(caption) > CAPTION_MAX:
        raise InstagramError(f"The caption is too long. Instagram takes at most {CAPTION_MAX} characters.", 400)
    hashtags = len(re.findall(r"#\w+", caption))
    if hashtags > HASHTAG_MAX:
        raise InstagramError(f"The caption has {hashtags} hashtags. Instagram takes at most {HASHTAG_MAX}.", 400)
    mentions = len(re.findall(r"(?<![\w.])@[\w.]+", caption))
    if mentions > MENTION_MAX:
        raise InstagramError(f"The caption has {mentions} @ tags. Instagram takes at most {MENTION_MAX}.", 400)
    return caption


def read_file(path: Path) -> bytes:
    """Hela filen i minnet: en Reel från appen är högst några minuter."""
    try:
        content = path.read_bytes()
    except OSError as error:
        raise InstagramError("The clip's file could not be read.", 400) from error
    if not content:
        raise InstagramError("The file is empty.", 400)
    if len(content) > FILE_MAX:
        raise InstagramError("The file is too large. Instagram takes at most 300 MB.", 400)
    return content


def _body(response: httpx.Response) -> dict:
    """Svarets JSON-objekt. Ett svar som inte går att läsa, eller ett serverfel, räknas som inget svar."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or response.status_code >= 500:
        raise InstagramError(UNREACHABLE)
    return body


def _id(body: dict) -> str:
    """Ett id från Meta. Det sätts in i adresser, så bara bokstäver, siffror och _ godtas."""
    value = str(body.get("id") or "")
    if not re.fullmatch(r"\w+", value):
        raise InstagramError(UNREACHABLE)
    return value


def _names(text: str, secret: str) -> bool:
    """Om texten nämner hemligheten eller en bit av den. Meta kan korta av en token i en feltext."""
    return any(secret[start:start + SECRET_PART] in text for start in range(max(1, len(secret) - SECRET_PART + 1)))


def _only(connected: list[str]) -> str:
    """Det enda kopplade kontot."""
    if not connected:
        raise InstagramError("No Instagram account is connected. Connect one under Settings.", 400)
    if len(connected) > 1:
        raise InstagramError("Choose which Instagram account the clip goes to.", 400)
    return connected[0]


def _refusal(last: dict) -> str | None:
    """Varför det senaste försöket på kontot stoppar ett nytt klick, eller None när klicket får gå vidare."""
    if last["status"] in GAVE_UP and _age_s(last) < RECENT_S:
        return JUST_SENT
    return REFUSED.get(last["status"])


def _due(upload: dict) -> bool:
    """Meta: fråga efter containerns status högst en gång per minut."""
    checked = upload["checked"]
    return not checked or (_now() - datetime.fromisoformat(checked)).total_seconds() >= STATUS_CACHE_S


class Meta:
    """Anrop till Meta med en inloggnings token. Token går i headern och hemligheten i kroppen, aldrig i
    adressen, så att de aldrig hamnar i en logg."""

    def __init__(self, http: httpx.Client, token: str | None = None, hidden: tuple[str, ...] = ()):
        self.http = http
        self.token = token
        self.hidden = tuple(secret for secret in (token, *hidden) if secret)

    def auth(self, scheme: str) -> dict[str, str]:
        return {"Authorization": f"{scheme} {self.token}"} if self.token else {}

    def call(self, method: str, url: str, refused: str, **kwargs: Any) -> dict:
        """Svaret är JSON-objektet. refused är orden efter "Instagram" i feltexten till Robin."""
        headers = {**self.auth("Bearer"), **kwargs.pop("headers", {})}
        try:
            response = self.http.request(method, url, headers=headers, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise NotSent(UNREACHABLE) from error
        except httpx.HTTPError as error:  # anropet kan ha gått fram, men svaret kom aldrig
            raise InstagramError(UNREACHABLE) from error
        body = _body(response)
        self._refuse(body, response.status_code, refused)
        return body

    def _refuse(self, body: dict, status_code: int, refused: str) -> None:
        failure = body.get("error")
        if isinstance(failure, dict):
            if failure.get("code") == TOKEN_INVALID:
                raise InstagramError(RELOGIN, 400)
            raise InstagramError(f"Instagram {refused} ({self._reason(failure)}).")
        if status_code != 200:
            raise InstagramError(f"Instagram {refused} (response {status_code}).")

    def safe(self, text: str, fallback: str) -> str:
        """En text från Meta till Robin. En text som nämner en token eller hemlighet, eller en bit av den,
        visas aldrig."""
        return fallback if any(_names(text, secret) for secret in self.hidden) else text[:200]

    def _reason(self, failure: dict) -> str:
        return self.safe(str(failure.get("message") or failure.get("code")), f"error {failure.get('code')}")


# ---------- stegen hos Meta ----------


def _is_granted(entry: object) -> bool:
    return isinstance(entry, dict) and entry.get("status") == "granted"


def _granted(meta: Meta) -> set[str]:
    """Behörigheterna som appen fick vid inloggningen."""
    data = meta.call("GET", f"{BASE_URL}/me/permissions", "did not show the permissions").get("data") or []
    return {str(entry.get("permission")) for entry in data if _is_granted(entry)}


def _instagram_account(page: object) -> dict | None:
    """Sidans Instagram-konto, när sidan har ett professionellt konto kopplat. Kontots id sätts in i
    adresser dit token skickas, så bara siffror godtas."""
    account = page.get("instagram_business_account") if isinstance(page, dict) else None
    return account if isinstance(account, dict) and re.fullmatch(r"\d+", str(account.get("id") or "")) else None


def _pages(meta: Meta) -> list[tuple[dict, dict]]:
    """Facebook-sidorna som har ett Instagram-konto, med kontot."""
    pages = meta.call("GET", f"{BASE_URL}/me/accounts", "did not show the Pages", params={
        "fields": "name,instagram_business_account{id,username,name,profile_picture_url}",
        "limit": "100"}).get("data") or []
    return [(page, account) for page in pages if (account := _instagram_account(page))]


def _limit(meta: Meta, ig_user_id: str) -> dict:
    """Kontots kvot. Metas dokument säger både 50 och 100 per dygn, så appen frågar i stället för att räkna."""
    body = meta.call("GET", f"{BASE_URL}/{ig_user_id}/content_publishing_limit", "gave no quota",
                     params={"fields": "quota_usage,config"})
    try:
        first = body["data"][0]
        return {"quota_usage": int(first["quota_usage"]), "quota_total": int(first["config"]["quota_total"])}
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise InstagramError(UNREACHABLE) from error


def create_container(meta: Meta, ig_user_id: str, caption: str) -> str:
    """En container för en Reel som väntar på en uppladdad fil."""
    return _id(meta.call("POST", f"{BASE_URL}/{ig_user_id}/media", "did not accept the clip",
                         json={"media_type": "REELS", "upload_type": "resumable", "caption": caption}))


def upload_file(meta: Meta, container_id: str, content: bytes) -> None:
    """Skicka filen från datorn till containern. Adressen byggs här, inte ur Metas svar,
    så att token aldrig skickas till en annan värd."""
    body = meta.call("POST", f"{UPLOAD_URL}/{container_id}", "did not accept the file", content=content,
                     headers={**meta.auth("OAuth"), "offset": "0", "file_size": str(len(content))})
    if body.get("success") is not True:  # Metas svar vid lyckad uppladdning är {"success": true, ...}
        info = body.get("debug_info")
        reason = (info.get("type") if isinstance(info, dict) else info) or body.get("message") or "unknown error"
        raise InstagramError(f"Instagram did not accept the file ({meta.safe(str(reason), 'unknown error')}).")


def status_code(meta: Meta, container_id: str) -> str:
    """EXPIRED, ERROR, FINISHED, IN_PROGRESS eller PUBLISHED."""
    body = meta.call("GET", f"{BASE_URL}/{container_id}", "gave no status", params={"fields": "status_code"})
    return str(body.get("status_code") or "").upper()


def publish_container(meta: Meta, ig_user_id: str, container_id: str) -> str:
    """Publicera containern. Svaret är inläggets id."""
    return _id(meta.call("POST", f"{BASE_URL}/{ig_user_id}/media_publish", "did not publish",
                         json={"creation_id": container_id}))


def permalink(meta: Meta, media_id: str) -> str | None:
    """Inläggets adress, den som skickas in i Whop Content Rewards. Den visas som länk i appen, så bara en
    https-adress hos instagram.com godtas. En annan adress ger None: den sparas aldrig."""
    body = meta.call("GET", f"{BASE_URL}/{media_id}", "gave no link", params={"fields": "permalink"})
    link = str(body.get("permalink") or "")
    if not link:
        raise InstagramError(UNREACHABLE)
    return link if PERMALINK.fullmatch(link) else None


class Instagram:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.accounts_path = settings.data_dir / "instagram_accounts.json"
        self.db_path = settings.data_dir / "klipp.db"

    @property
    def configured(self) -> bool:
        return bool(self.settings.instagram_app_id and self.settings.instagram_app_secret)

    # ---------- konton och token ----------

    def accounts(self) -> dict[str, dict]:
        """Kopplade konton, ig_user_id -> token och kontoinfo, i den ordning de lades till."""
        with _token_lock:
            try:
                accounts = json.loads(self.accounts_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
            return accounts if isinstance(accounts, dict) else {}

    def _save(self, accounts: dict[str, dict]) -> None:
        """Skriv en ny tmp-fil (rättigheter 600 från början) och byt sedan ut den gamla. Anropas under låset."""
        if not accounts:
            self.accounts_path.unlink(missing_ok=True)
            return
        self.accounts_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.accounts_path.parent, prefix=".instagram_accounts.",
                                         suffix=".tmp", delete=False, encoding="utf-8") as file:
            json.dump(accounts, file)
        os.chmod(file.name, 0o600)
        os.replace(file.name, self.accounts_path)

    def save_account(self, account: dict) -> None:
        """Lägg till kontot, eller byt dess token om det redan finns. Platsen i listan består."""
        with _token_lock:
            accounts = self.accounts()
            accounts[account["ig_user_id"]] = account
            self._save(accounts)

    @staticmethod
    def connected(account: dict) -> bool:
        """En token från Facebook Login gäller cirka 60 dagar. Sedan loggar Robin in igen."""
        if not account.get("access_token") or account.get("needs_login"):
            return False
        try:
            return account.get("expires_at") is None or datetime.fromisoformat(account["expires_at"]) > _now()
        except (TypeError, ValueError):
            return False

    def choose(self, ig_user_id: str | None) -> str:
        """Kontot som klippet ska till. Utan val: det enda kopplade kontot."""
        connected = [key for key, account in self.accounts().items() if self.connected(account)]
        if ig_user_id is None:
            return _only(connected)
        if ig_user_id not in connected:
            raise InstagramError(f"That Instagram account is not connected. {RELOGIN}", 400)
        return ig_user_id

    def _token(self, ig_user_id: str | None) -> str:
        if not self.configured:
            raise InstagramError(NOT_CONFIGURED, 400)
        account = self.accounts().get(ig_user_id or "")
        if not account or not self.connected(account):
            raise InstagramError(RELOGIN, 400)
        return account["access_token"]

    @contextlib.contextmanager
    def _relogin(self, ig_user_id: str) -> Iterator[None]:
        """Godkänner Meta inte kontots token: märk kontot, så att webben visar "Sign in again"."""
        try:
            yield
        except InstagramError as error:
            if str(error) == RELOGIN:
                self._mark_login(ig_user_id)
            raise

    def _mark_login(self, ig_user_id: str) -> None:
        with _token_lock:
            accounts = self.accounts()
            if ig_user_id in accounts and not accounts[ig_user_id].get("needs_login"):
                accounts[ig_user_id]["needs_login"] = True
                self._save(accounts)

    def _token_request(self, meta: Meta, **form: str) -> dict:
        body = meta.call("POST", TOKEN_URL, "gave no login", data={
            "client_id": self.settings.instagram_app_id, "client_secret": self.settings.instagram_app_secret, **form})
        if not body.get("access_token"):
            raise InstagramError(UNREACHABLE)
        return body

    def connect(self, code: str) -> None:
        """Byt koden från inloggningen mot en token som gäller länge, hitta Instagram-kontona via
        Facebook-sidorna och spara dem."""
        with http_client() as http:
            login = Meta(http, hidden=(self.settings.instagram_app_secret,))
            short = self._token_request(login, code=code, redirect_uri=self.settings.instagram_redirect_uri)
            exchange = Meta(http, hidden=(*login.hidden, short["access_token"]))  # den korta token är också hemlig
            long = self._token_request(exchange, grant_type="fb_exchange_token",
                                       fb_exchange_token=short["access_token"])
            meta = Meta(http, long["access_token"])
            granted = _granted(meta)
            if PUBLISH_SCOPE not in granted:
                raise InstagramError(NO_PERMISSION, 400)
            found = _pages(meta)
        if not found:
            raise InstagramError(NO_ACCOUNT, 400)
        seconds = int(long.get("expires_in") or 0)
        login_info = {"access_token": long["access_token"], "scopes": sorted(granted),
                      "expires_at": _iso(_now() + timedelta(seconds=seconds)) if seconds else None}
        for page, account in found:
            self.save_account({
                "ig_user_id": str(account["id"]), "username": account.get("username"), "name": account.get("name"),
                "avatar_url": account.get("profile_picture_url"), "page_id": page.get("id"),
                "page_name": page.get("name"), **login_info})

    def disconnect(self, ig_user_id: str) -> None:
        """Ta bort kontot. Delar inget annat konto samma inloggning återkallas appens tillgång hos Meta.
        Svarar inte Meta tas kontot ändå bort."""
        with _token_lock:
            accounts = self.accounts()
            if ig_user_id not in accounts:  # bara en nyckel i filen, aldrig en sökväg
                raise InstagramError("The account is not connected.", 404)
            token = accounts.pop(ig_user_id).get("access_token")
            if token and all(other.get("access_token") != token for other in accounts.values()):
                with contextlib.suppress(InstagramError), http_client() as http:
                    Meta(http, token).call("DELETE", f"{BASE_URL}/me/permissions", "did not remove the login")
            self._save(accounts)

    def limit(self, ig_user_id: str) -> dict:
        """Instagrams kvot för kontot: publicerade inlägg via API:t de senaste 24 timmarna, och högsta antalet."""
        if ig_user_id not in self.accounts():
            raise InstagramError("The account is not connected.", 404)
        with self._relogin(ig_user_id), http_client() as http:
            return {"ig_user_id": ig_user_id, **_limit(Meta(http, self._token(ig_user_id)), ig_user_id)}

    # ---------- uppladdningar ----------

    def _db(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS instagram_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER, ig_user_id TEXT, container_id TEXT,
            media_id TEXT, permalink TEXT, status TEXT, error TEXT, caption TEXT, created TEXT, checked TEXT,
            cancelled INTEGER DEFAULT 0)""")
        add_instagram_mark(db)  # en tabell från en äldre version saknar kolumnen cancelled
        return db

    def _rows(self, where: str, *args: object) -> list[dict]:
        """Uppladdningarna som passar, äldst först."""
        with self._db() as db:
            return [dict(row) for row in db.execute(f"SELECT * FROM instagram_uploads WHERE {where} ORDER BY id", args)]

    def _set(self, upload: dict, **fields: object) -> None:
        """Spara fälten på raden och i upload, så att svaret visar det som just sparades."""
        sets = ", ".join(f"{key} = ?" for key in fields)
        with self._db() as db:
            db.execute(f"UPDATE instagram_uploads SET {sets} WHERE id = ?", (*fields.values(), upload["id"]))
        upload.update(fields)

    def _latest_row(self, clip_id: int, ig_user_id: str | None = None) -> dict | None:
        rows = (self._rows("clip_id = ? AND ig_user_id = ?", clip_id, ig_user_id) if ig_user_id
                else self._rows("clip_id = ?", clip_id))
        return rows[-1] if rows else None

    def _new_row(self, clip_id: int, ig_user_id: str, container_id: str, caption: str) -> dict:
        with self._db() as db:
            upload_id = db.execute(
                "INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, caption, created) "
                "VALUES (?,?,?,?,?,?)", (clip_id, ig_user_id, container_id, "uploading", caption, _iso(_now()))
            ).lastrowid
        return self._rows("id = ?", upload_id)[0]

    def upload(self, clip: dict, path: Path, ig_user_id: str | None = None, caption: str | None = None) -> dict:
        """Skicka klippets fil till kontot som en Reel. Den publiceras när Instagram är klar med videon
        (latest och follow). Klippets status i klipploggen ändras inte."""
        check_ready(clip)  # före allt annat: inget anrop görs för ett klipp som inte är klart
        caption = check_limits(clip.get("caption") if caption is None else caption)
        content = read_file(path)
        if not _upload_lock.acquire(blocking=False):
            raise InstagramError(BUSY, 409)
        try:
            return self._upload(clip["id"], content, ig_user_id, caption)
        finally:
            _upload_lock.release()

    def _upload(self, clip_id: int, content: bytes, ig_user_id: str | None, caption: str) -> dict:
        if not self.configured:
            raise InstagramError(NOT_CONFIGURED, 400)
        ig_user_id = self.choose(ig_user_id)
        with _publish_lock:  # en statusfråga kan just nu publicera det förra försöket
            self._check_last(clip_id, ig_user_id)
        with self._relogin(ig_user_id), http_client() as http:
            meta = Meta(http, self._token(ig_user_id))
            self._check_quota(meta, ig_user_id)
            upload = self._new_row(clip_id, ig_user_id, create_container(meta, ig_user_id, caption), caption)
            try:
                upload_file(meta, upload["container_id"], content)
            except InstagramError as error:
                self._set(upload, status="failed", error=str(error))
                raise
            if not self._move(upload, "uploading", "processing"):  # avbruten under uppladdningen: radens fel
                raise InstagramError(upload["error"] or CHANGED, 409)
        return {**self._view(upload), "message": MESSAGE}

    def _move(self, upload: dict, before: str, after: str) -> bool:
        """Byt radens status, men bara om den fortfarande är before. Klippet kan ha lämnat godkänt under
        tiden (cliplog._cancel_uploads). Då står raden kvar som misslyckad, och svaret är False."""
        with self._db() as db:
            moved = db.execute("UPDATE instagram_uploads SET status = ? WHERE id = ? AND status = ?",
                               (after, upload["id"], before)).rowcount == 1
        upload.update(self._rows("id = ?", upload["id"])[0])
        return moved

    def _check_last(self, clip_id: int, ig_user_id: str) -> None:
        """Stoppa ett dubbelklick och ett klipp som redan ligger på kontot. Samma klipp till ett annat konto
        är inget dubbelklick. Ett gammalt försök som aldrig blev klart stängs, så att det aldrig publiceras."""
        last = self._latest_row(clip_id, ig_user_id)
        if last is None:
            return
        refused = _refusal(last)
        if refused:
            raise InstagramError(refused, 409)
        if last["status"] in GAVE_UP:
            self._set(last, status="failed", error=GAVE_UP[last["status"]])

    @staticmethod
    def _check_quota(meta: Meta, ig_user_id: str) -> None:
        """Stoppa när kontots kvot är slut. Går kvoten inte att läsa avgör Instagram vid publiceringen."""
        try:
            quota = _limit(meta, ig_user_id)
        except InstagramError as error:
            if str(error) == RELOGIN:
                raise
            return
        if quota["quota_usage"] >= quota["quota_total"]:
            raise InstagramError(f"The Instagram account has used its {quota['quota_total']} posts for the last "
                                 "24 hours. Try again later.", 429)

    def latest(self, clip_id: int) -> dict | None:
        """Senaste uppladdningen för klippet. Klippets uppladdningar som väntar på Instagram tar först ett steg."""
        for row in self._rows(f"clip_id = ? AND status IN {FOLLOWED}", clip_id):
            self._follow(row)
        upload = self._latest_row(clip_id)
        if upload is None:
            return None
        if upload["status"] == "uploading" and _age_s(upload) >= RECENT_S:
            self._set(upload, status="failed", error=ABORTED)  # servern dog mitt i uppladdningen
        return self._view(upload)

    def follow(self) -> None:
        """Ett steg för alla uppladdningar som väntar på Instagram. Schemats tråd anropar den, så att ett klipp
        som Robin har klickat på blir postat också när han har stängt sidan."""
        for row in self._rows(f"status IN {FOLLOWED}"):
            try:
                self._follow(row)
            except Exception:  # en trasig rad får inte stoppa de andra
                log.exception("Instagram-uppladdning %s", row["id"])

    def _follow(self, row: dict) -> None:
        """Fråga Instagram högst en gång per minut, och en uppladdning i taget, så att två frågor samtidigt
        inte publicerar samma container två gånger."""
        if not _due(row) or not _publish_lock.acquire(blocking=False):
            return
        try:
            fresh = self._rows("id = ?", row["id"])[0]  # en annan fråga kan just ha publicerat
            if fresh["status"] in FOLLOWED and _due(fresh):
                self._advance(fresh)
        finally:
            _publish_lock.release()

    def _advance(self, upload: dict) -> None:
        """Fråga Instagram om containern och gå ett steg: publicera, hämta länken eller ge upp."""
        ig_user_id = upload["ig_user_id"]
        try:
            with self._relogin(ig_user_id), http_client() as http:
                meta = Meta(http, self._token(ig_user_id))
                code = status_code(meta, upload["container_id"])
                self._set(upload, checked=_iso(_now()))
                self._step(meta, upload, code)
        except InstagramError:  # Instagram svarar inte eller kontot är inte kopplat: visa det som är sparat
            self._set(upload, checked=_iso(_now()))  # och fråga inte igen förrän om en minut
            self._give_up(upload)

    def _step(self, meta: Meta, upload: dict, code: str) -> None:
        """Nästa steg efter containerns status_code. IN_PROGRESS inom fönstret: vänta till nästa fråga."""
        if code == "PUBLISHED" or upload["media_id"]:  # med media_id är klippet säkert publicerat
            self._finish(meta, upload)
        elif code in ("ERROR", "EXPIRED"):
            self._set(upload, status="failed", error=f"Instagram could not process the video ({code}).")
        elif upload["status"] == "publishing":
            # Ett publiceringsanrop har gått iväg och svaret kom aldrig. Appen publicerar aldrig en gång till:
            # den väntar på PUBLISHED, och efter en timme får Robin titta på profilen.
            self._give_up(upload)
        elif _age_s(upload) >= PUBLISH_WINDOW_S:  # för sent: en post nu vore en överraskning
            self._set(upload, status="failed", error=TOO_SLOW)
        elif code == "FINISHED" and self._still_ready(upload):
            self._publish(meta, upload)

    def _still_ready(self, upload: dict) -> bool:
        """Klippet läses om precis före publiceringen: Robin kan ha nekat eller ändrat det efter klicket."""
        try:
            check_ready(ClipLog(self.db_path).get(upload["clip_id"]))
        except (InstagramError, SystemExit):  # SystemExit: klippet finns inte längre
            self._set(upload, status="failed", error=CHANGED)
            return False
        return True

    def _give_up(self, upload: dict) -> None:
        """Instagram svarar inte. Efter fönstret publiceras inget, och efter en timme frågar appen inte mer."""
        after_s, status, message = GIVE_UP.get(upload["status"], (math.inf, "", ""))
        if _age_s(upload) < after_s:
            return
        if upload["media_id"]:  # publicerat, men länken gick inte att hämta: Robin sparar den själv
            self._set(upload, status="published")
        else:
            self._set(upload, status=status, error=message)

    def _publish(self, meta: Meta, upload: dict) -> None:
        # Sparas före anropet: tappas svaret postas klippet inte en gång till.
        if not self._move(upload, "processing", "publishing"):
            return  # klippet lämnade godkänt i samma ögonblick: inget postas
        try:
            media_id = publish_container(meta, upload["ig_user_id"], upload["container_id"])
        except NotSent:  # anropet gick aldrig iväg
            self._retry(upload)
            raise
        except InstagramError as error:
            if str(error) != UNREACHABLE:  # Instagram sa nej: inget är postat
                self._set(upload, status="failed", error=str(error))
            raise  # inget svar: okänt om det gick fram, så raden står kvar som publishing
        self._set(upload, media_id=media_id)
        self._finish(meta, upload)

    def _retry(self, upload: dict) -> None:
        """Publiceringen nådde aldrig Meta, så nästa fråga försöker igen. Men inte om klippet lämnade godkänt
        under försöket (cliplog märker raden med cancelled): då gäller Robins ja inte längre, också om han
        har godkänt klippet igen."""
        with self._db() as db:
            again = db.execute("UPDATE instagram_uploads SET status = 'processing' WHERE id = ? AND cancelled = 0",
                               (upload["id"],)).rowcount == 1
        if again:
            upload["status"] = "processing"
        else:
            self._set(upload, status="failed", error=CHANGED)

    def _finish(self, meta: Meta, upload: dict) -> None:
        """Klippet är publicerat. Spara länken som inlägg direkt: därifrån räknar appen ner 30 minuter för Whop."""
        # Utan media_id kom svaret på publiceringen aldrig fram. Svarar Instagram inte om länken frågar
        # nästa statusfråga igen.
        link = permalink(meta, upload["media_id"]) if upload["media_id"] else None
        if link is None:  # inläggets id är okänt, eller länken är inte Instagrams: Robin sparar länken själv
            self._set(upload, status="published")
            return
        self._set(upload, status="published", permalink=link, error=None)
        add_post(self.settings, upload["clip_id"], PLATFORM, link, account=upload["ig_user_id"])

    def _view(self, upload: dict) -> dict:
        """Uppladdningen för webben. publishing visas som processing: för Robin är det samma väntan."""
        account = self.accounts().get(upload["ig_user_id"] or "") or {}
        return {"clip_id": upload["clip_id"], "error": upload["error"], "created": upload["created"],
                "status": SHOWN.get(upload["status"], upload["status"]),
                "ig_user_id": upload["ig_user_id"], "username": account.get("username"),
                "media_id": upload["media_id"], "permalink": upload["permalink"]}

    def status(self) -> dict:
        """Läget för webben. Aldrig någon token eller nyckel."""
        accounts = [{"ig_user_id": key, "username": account.get("username"), "name": account.get("name"),
                     "avatar_url": account.get("avatar_url"), "page_name": account.get("page_name"),
                     "connected": self.connected(account), "needs_login": not self.connected(account),
                     "expires_at": account.get("expires_at")}
                    for key, account in self.accounts().items()]
        return {"configured": self.configured, "accounts": accounts}
