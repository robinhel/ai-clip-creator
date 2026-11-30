"""Koppling till Robins Instagram-konton: inloggning med Facebook Login, token, uppladdning av godkända klipp
som Reels (Instagram Graph API, Content Publishing med resumable upload) och status för uppladdningen.

Bara httpx, som TikTok- och YouTube-koden. Flera konton kan vara kopplade. Token sparas per Instagram-konto
(ig_user_id) i klippdata/instagram_accounts.json med rättigheter 600. Token loggas aldrig och skickas aldrig
till webben. Uppladdningarna sparas i tabellen instagram_uploads i klippdata/klipp.db.

Så går en postning till
-----------------------
1. Robin klickar. upload() kontrollerar klippet, skapar en container och skickar filen direkt från datorn
   till rupload.facebook.com. Ingen publik adress till videon behövs. Svaret kommer direkt (status processing).
2. Webben frågar efter status. latest() frågar Instagram högst en gång per minut, som Meta råder. När
   containern är FINISHED publiceras den, och inläggets länk (permalink) sparas som inlägg i klipploggen.
   Därifrån räknar appen ner 30 minuter för inskicket i Whop Content Rewards.
3. Blir videon inte klar inom PUBLISH_WINDOW_S efter klicket blir försöket misslyckat, och inget postas.
   Annars kunde en post gå ut långt efter att Robin klickade.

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
- att användarens token räcker för publicering (ett av dokumenten säger sidans token).

Kvar att bygga: schemaläggning till Instagram, olika text per konto när kampanjen har flera konton,
förnyelse av token före 60 dagar, och inskick till Whop (fråga Robin först).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from .cliplog import POST_STATUSES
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

CAPTION_MAX = 2200  # tecken
HASHTAG_MAX = 30
MENTION_MAX = 20
FILE_MAX = 300_000_000  # Reels: högst 300 MB
STATUS_CACHE_S = 60  # Meta: fråga efter containerns status en gång per minut
PUBLISH_WINDOW_S = 600  # Meta råder fem minuters väntan; efter tio publiceras inget längre
RECENT_S = 600  # samma klipp till samma konto inom 10 minuter är troligen ett dubbelklick
STUCK_S = 3600  # en publicering utan svar från Instagram på en timme räknas som misslyckad
TOKEN_INVALID = 190  # Graph API:s felkod för en token som gått ut eller dragits in
WAITING = ("uploading", "processing", "publishing")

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
NO_ACCOUNT = ("The Facebook login has no Page with a professional Instagram account. Make the Instagram account "
              "a Creator or Business account, connect it to a Facebook Page and sign in again.")
NO_PERMISSION = ("The app did not get permission to publish on Instagram. Sign in again and allow everything "
                 "the app asks for.")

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


def _call(http: httpx.Client, method: str, url: str, refused: str, token: str | None = None,
          scheme: str = "Bearer", **kwargs) -> dict:
    """Ett anrop till Meta. Token går i headern och hemligheten i kroppen, aldrig i adressen.
    Svaret är JSON-objektet. Metas feltext kan visas för Robin; den innehåller ingen token."""
    headers = {**({"Authorization": f"{scheme} {token}"} if token else {}), **kwargs.pop("headers", {})}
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
    failure = body.get("error")
    if isinstance(failure, dict):
        if failure.get("code") == TOKEN_INVALID:
            raise InstagramError(RELOGIN, 400)
        raise InstagramError(f"Instagram {refused} ({str(failure.get('message') or failure.get('code'))[:200]}).")
    if response.status_code != 200:
        raise InstagramError(f"Instagram {refused} (response {response.status_code}).")
    return body


def _id(body: dict) -> str:
    if not body.get("id"):
        raise InstagramError(UNREACHABLE)
    return str(body["id"])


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
            if not connected:
                raise InstagramError("No Instagram account is connected. Connect one under Settings.", 400)
            if len(connected) > 1:
                raise InstagramError("Choose which Instagram account the clip goes to.", 400)
            return connected[0]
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
                with _token_lock:
                    accounts = self.accounts()
                    if ig_user_id in accounts and not accounts[ig_user_id].get("needs_login"):
                        accounts[ig_user_id]["needs_login"] = True
                        self._save(accounts)
            raise

    def _token_request(self, http: httpx.Client, **form: str) -> dict:
        body = _call(http, "POST", TOKEN_URL, "gave no login", data={
            "client_id": self.settings.instagram_app_id, "client_secret": self.settings.instagram_app_secret, **form})
        if not body.get("access_token"):
            raise InstagramError(UNREACHABLE)
        return body

    def connect(self, code: str) -> None:
        """Byt koden från inloggningen mot en token som gäller länge, hitta Instagram-kontona via
        Facebook-sidorna och spara dem."""
        with http_client() as http:
            short = self._token_request(http, code=code, redirect_uri=self.settings.instagram_redirect_uri)
            long = self._token_request(http, grant_type="fb_exchange_token", fb_exchange_token=short["access_token"])
            token = long["access_token"]
            granted = {p.get("permission") for p in
                       _call(http, "GET", f"{BASE_URL}/me/permissions", "did not show the permissions",
                             token).get("data") or [] if isinstance(p, dict) and p.get("status") == "granted"}
            if PUBLISH_SCOPE not in granted:
                raise InstagramError(NO_PERMISSION, 400)
            pages = _call(http, "GET", f"{BASE_URL}/me/accounts", "did not show the Pages", token, params={
                "fields": "name,instagram_business_account{id,username,name,profile_picture_url}",
                "limit": "100"}).get("data") or []
        seconds = int(long.get("expires_in") or 0)
        expires_at = _iso(_now() + timedelta(seconds=seconds)) if seconds else None
        found = [(page, page["instagram_business_account"]) for page in pages
                 if isinstance(page, dict) and isinstance(page.get("instagram_business_account"), dict)
                 and page["instagram_business_account"].get("id")]
        if not found:
            raise InstagramError(NO_ACCOUNT, 400)
        for page, account in found:
            self.save_account({
                "ig_user_id": str(account["id"]), "username": account.get("username"), "name": account.get("name"),
                "avatar_url": account.get("profile_picture_url"), "page_id": page.get("id"),
                "page_name": page.get("name"), "access_token": token, "expires_at": expires_at,
                "scopes": sorted(granted)})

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
                    _call(http, "DELETE", f"{BASE_URL}/me/permissions", "did not remove the login", token)
            self._save(accounts)

    def limit(self, ig_user_id: str) -> dict:
        """Instagrams kvot för kontot: publicerade inlägg via API:t de senaste 24 timmarna, och högsta antalet."""
        if ig_user_id not in self.accounts():
            raise InstagramError("The account is not connected.", 404)
        with self._relogin(ig_user_id), http_client() as http:
            return {"ig_user_id": ig_user_id, **self._limit(http, self._token(ig_user_id), ig_user_id)}

    @staticmethod
    def _limit(http: httpx.Client, token: str, ig_user_id: str) -> dict:
        """Metas dokument säger både 50 och 100 per dygn, så appen frågar i stället för att räkna själv."""
        body = _call(http, "GET", f"{BASE_URL}/{ig_user_id}/content_publishing_limit", "gave no quota", token,
                     params={"fields": "quota_usage,config"})
        first = (body.get("data") or [{}])[0]
        total = (first.get("config") or {}).get("quota_total") if isinstance(first, dict) else None
        if not isinstance(first, dict) or not isinstance(first.get("quota_usage"), int) or not isinstance(total, int):
            raise InstagramError(UNREACHABLE)
        return {"quota_usage": first["quota_usage"], "quota_total": total}

    # ---------- stegen hos Meta ----------

    @staticmethod
    def create_container(http: httpx.Client, token: str, ig_user_id: str, caption: str) -> str:
        """En container för en Reel som väntar på en uppladdad fil."""
        return _id(_call(http, "POST", f"{BASE_URL}/{ig_user_id}/media", "did not accept the clip", token,
                         json={"media_type": "REELS", "upload_type": "resumable", "caption": caption}))

    @staticmethod
    def upload_file(http: httpx.Client, token: str, container_id: str, content: bytes) -> None:
        """Skicka filen från datorn till containern. Adressen byggs här, inte ur Metas svar,
        så att token aldrig skickas till en annan värd."""
        body = _call(http, "POST", f"{UPLOAD_URL}/{container_id}", "did not accept the file", token, scheme="OAuth",
                     headers={"offset": "0", "file_size": str(len(content))}, content=content)
        if body.get("success") is not True:  # Metas svar vid lyckad uppladdning är {"success": true, ...}
            reason = (body.get("debug_info") or {}).get("type") or body.get("message") or "unknown error"
            raise InstagramError(f"Instagram did not accept the file ({reason}).")

    @staticmethod
    def status_code(http: httpx.Client, token: str, container_id: str) -> str:
        """EXPIRED, ERROR, FINISHED, IN_PROGRESS eller PUBLISHED."""
        body = _call(http, "GET", f"{BASE_URL}/{container_id}", "gave no status", token,
                     params={"fields": "status_code"})
        return str(body.get("status_code") or "").upper()

    @staticmethod
    def publish_container(http: httpx.Client, token: str, ig_user_id: str, container_id: str) -> str:
        """Publicera containern. Svaret är inläggets id."""
        return _id(_call(http, "POST", f"{BASE_URL}/{ig_user_id}/media_publish", "did not publish", token,
                         json={"creation_id": container_id}))

    @staticmethod
    def permalink(http: httpx.Client, token: str, media_id: str) -> str:
        """Inläggets adress, den som skickas in i Whop Content Rewards."""
        body = _call(http, "GET", f"{BASE_URL}/{media_id}", "gave no link", token, params={"fields": "permalink"})
        if not body.get("permalink"):
            raise InstagramError(UNREACHABLE)
        return str(body["permalink"])

    # ---------- uppladdningar ----------

    def _db(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS instagram_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER, ig_user_id TEXT, container_id TEXT,
            media_id TEXT, permalink TEXT, status TEXT, error TEXT, caption TEXT, created TEXT, checked TEXT)""")
        return db

    def _set(self, upload: dict, **fields) -> None:
        """Spara fälten på raden och i upload, så att svaret visar det som just sparades."""
        sets = ", ".join(f"{key} = ?" for key in fields)
        with self._db() as db:
            db.execute(f"UPDATE instagram_uploads SET {sets} WHERE id = ?", (*fields.values(), upload["id"]))
        upload.update(fields)

    def _latest_row(self, clip_id: int, ig_user_id: str | None = None) -> dict | None:
        where, args = (("clip_id = ? AND ig_user_id = ?", (clip_id, ig_user_id)) if ig_user_id
                       else ("clip_id = ?", (clip_id,)))
        with self._db() as db:
            row = db.execute(f"SELECT * FROM instagram_uploads WHERE {where} ORDER BY id DESC LIMIT 1",
                             args).fetchone()
        return dict(row) if row else None

    def upload(self, clip: dict, path: Path, ig_user_id: str | None = None, caption: str | None = None) -> dict:
        """Skicka klippets fil till kontot som en Reel. Den publiceras av latest() när Instagram är klar med
        videon. Klippets status i klipploggen ändras inte."""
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
        last = self._latest_row(clip_id, ig_user_id)  # samma klipp till ett annat konto är inget dubbelklick
        if last and last["status"] == "published":
            raise InstagramError(ALREADY, 409)
        if last and last["status"] == "publishing":  # kan redan ligga uppe: aldrig en andra post
            raise InstagramError(PUBLISHING, 409)
        if last and last["status"] in WAITING:
            if _age_s(last) < RECENT_S:
                raise InstagramError(JUST_SENT, 409)
            self._set(last, status="failed", error=TOO_SLOW)  # det gamla försöket publiceras aldrig
        with self._relogin(ig_user_id), http_client() as http:
            token = self._token(ig_user_id)
            self._check_quota(http, token, ig_user_id)
            container_id = self.create_container(http, token, ig_user_id, caption)
            created = _iso(_now())
            with self._db() as db:
                upload_id = db.execute(
                    "INSERT INTO instagram_uploads (clip_id, ig_user_id, container_id, status, caption, created) "
                    "VALUES (?,?,?,?,?,?)", (clip_id, ig_user_id, container_id, "uploading", caption, created)
                ).lastrowid
            upload = {"id": upload_id, "clip_id": clip_id, "ig_user_id": ig_user_id, "created": created,
                      "error": None, "media_id": None, "permalink": None}
            try:
                self.upload_file(http, token, container_id, content)
            except InstagramError as error:
                self._set(upload, status="failed", error=str(error))
                raise
            self._set(upload, status="processing")
        return {**self._view(upload), "message": MESSAGE}

    def _check_quota(self, http: httpx.Client, token: str, ig_user_id: str) -> None:
        """Stoppa när kontots kvot är slut. Går kvoten inte att läsa avgör Instagram vid publiceringen."""
        try:
            quota = self._limit(http, token, ig_user_id)
        except InstagramError as error:
            if str(error) == RELOGIN:
                raise
            return
        if quota["quota_usage"] >= quota["quota_total"]:
            raise InstagramError(f"The Instagram account has used its {quota['quota_total']} posts for the last "
                                 "24 hours. Try again later.", 429)

    def latest(self, clip_id: int) -> dict | None:
        """Senaste uppladdningen för klippet. Väntar den på Instagram frågas status (högst en gång per minut),
        och en färdig video publiceras."""
        upload = self._latest_row(clip_id)
        if upload is None:
            return None
        checked = upload["checked"] and datetime.fromisoformat(upload["checked"])
        due = not checked or (_now() - checked).total_seconds() >= STATUS_CACHE_S
        if upload["status"] in ("processing", "publishing") and due and _publish_lock.acquire(blocking=False):
            try:
                upload = self._latest_row(clip_id) or upload  # en annan fråga kan just ha publicerat
                if upload["status"] in ("processing", "publishing"):
                    self._advance(upload)
            finally:
                _publish_lock.release()
        if upload["status"] == "uploading" and _age_s(upload) >= RECENT_S:
            self._set(upload, status="failed", error=ABORTED)  # servern dog mitt i uppladdningen
        return self._view(upload)

    def _advance(self, upload: dict) -> None:
        """Fråga Instagram om containern och gå ett steg: publicera, hämta länken eller ge upp."""
        ig_user_id = upload["ig_user_id"]
        try:
            with self._relogin(ig_user_id), http_client() as http:
                token = self._token(ig_user_id)
                code = self.status_code(http, token, upload["container_id"])
                self._set(upload, checked=_iso(_now()))
                if code in ("ERROR", "EXPIRED"):
                    self._set(upload, status="failed", error=f"Instagram could not process the video ({code}).")
                elif code == "PUBLISHED" or (code == "FINISHED" and upload["media_id"]):
                    self._finish(http, token, upload)
                elif _age_s(upload) >= PUBLISH_WINDOW_S:  # för sent: en post nu vore en överraskning
                    self._set(upload, status="failed", error=TOO_SLOW)
                elif code == "FINISHED":
                    self._publish(http, token, upload)
        except InstagramError:  # Instagram svarar inte eller kontot är inte kopplat: visa det som är sparat
            self._set(upload, checked=_iso(_now()))  # och fråga inte igen förrän om en minut
            if upload["status"] == "processing" and _age_s(upload) >= PUBLISH_WINDOW_S:
                self._set(upload, status="failed", error=TOO_SLOW)
            elif upload["status"] == "publishing" and _age_s(upload) >= STUCK_S:
                self._set(upload, status="failed", error=STUCK)  # annars frågar webben för alltid

    def _publish(self, http: httpx.Client, token: str, upload: dict) -> None:
        self._set(upload, status="publishing")  # sparas före anropet: tappas svaret postas klippet inte en gång till
        try:
            media_id = self.publish_container(http, token, upload["ig_user_id"], upload["container_id"])
        except InstagramError as error:
            if str(error) == UNREACHABLE:  # okänt om det gick fram: nästa fråga läser containerns status
                raise
            self._set(upload, status="failed", error=str(error))  # Instagram sa nej: inget är postat
            raise
        self._set(upload, media_id=media_id)
        self._finish(http, token, upload)

    def _finish(self, http: httpx.Client, token: str, upload: dict) -> None:
        """Klippet är publicerat. Spara länken som inlägg direkt: därifrån räknar appen ner 30 minuter för Whop."""
        if not upload["media_id"]:  # svaret på publiceringen kom aldrig fram, så inläggets id är okänt
            self._set(upload, status="published")
            return
        link = self.permalink(http, token, upload["media_id"])  # går det fel frågar nästa statusfråga igen
        self._set(upload, status="published", permalink=link, error=None)
        add_post(self.settings, upload["clip_id"], PLATFORM, link, account=upload["ig_user_id"])

    def _view(self, upload: dict) -> dict:
        """Uppladdningen för webben. publishing visas som processing: för Robin är det samma väntan."""
        account = self.accounts().get(upload["ig_user_id"] or "") or {}
        return {"clip_id": upload["clip_id"], "error": upload["error"], "created": upload["created"],
                "status": "processing" if upload["status"] == "publishing" else upload["status"],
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
