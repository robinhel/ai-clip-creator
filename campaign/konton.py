"""Kontokollen: läs ett TikTok-konto gratis med yt-dlp och se vilka inlägg som stack ut mot kontots egen median.

Metoden kommer från reverse-niche-skill (scripts/scan_channel.py, MIT, se THIRD_PARTY_NOTICES.md): inlägg yngre än
7 dagar räknas bort, 3 gånger medianen är en avvikare, och de 10 nyaste mot medianen visar om kontot tröttnar.
Koden är egen. Reklammärkta inlägg räknas med här: klippkonton i kampanjer märker ofta allt med #ad.

Bara den offentliga listan läses: aldrig Apify, aldrig cookies. Inläggen sparas i klippdata/konton/<profil>.json, och
analysen räknas vid läsning, så att en ny gräns inte kräver en ny hämtning.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import median
from textwrap import shorten

from . import statistik, viral
from .profile import Profile
from .samling import _slug
from .vinnare import LENGTHS, _bucket, hook_type

log = logging.getLogger(__name__)

MAX_POSTS = 80
TIMEOUT_S = 60
FRESH = timedelta(hours=1)  # ett konto läses högst så ofta, även när det gick fel
MIN_MATURE = 10  # färre mogna inlägg: inga avvikare och inga format
MIN_TREND = 20  # trenden jämför de NEWEST nyaste mogna med alla
NEWEST = 10
OUTLIER = 3.0
TIRING, GROWING = 0.5, 1.5
MAX_OUTLIERS = 5
MIN_FORMAT = 5  # så många mogna inlägg ska ett format ha
MAX_SUGGESTIONS = 6

_NAME = re.compile(r"@?([A-Za-z0-9_.]{1,23}[A-Za-z0-9_])")  # 2-24 tecken, inte punkt sist
_LINK = re.compile(r"(?:https?://)?(?:www\.|m\.)?tiktok\.com/(@[^/?#]+)(?:[/?#].*)?", re.IGNORECASE)
_link = lru_cache(maxsize=512)(statistik.spearman_p)  # varje visning av sidan räknar om alla konton
_FETCH = threading.Lock()  # en hämtning i taget: ett dubbelklick väntar och får det nyss sparade svaret
_WRITE = threading.Lock()  # läs-ändra-skriv av filen; hålls aldrig under en hämtning


def handle(text: str) -> str:
    """Kontots namn med små bokstäver, ur ett namn eller en länk till kontot eller ett inlägg. Annars ValueError."""
    text = text.strip()
    link = _LINK.fullmatch(text)
    name = _NAME.fullmatch(link[1] if link else text)
    if name is None:
        raise ValueError("Write a TikTok name, like @name, or paste a link to a TikTok account.")
    return name[1].lower()


def _url(name: str) -> str:
    return f"https://www.tiktok.com/@{name}"


def _post(entry: dict) -> dict:
    stamp = entry.get("timestamp")
    return {
        "url": entry.get("url"),
        # description är hela texten; title är avkortad av yt-dlp
        "title": " ".join((entry.get("description") or entry.get("title") or "").split()),
        "views": int(entry["view_count"]),
        "length_s": entry.get("duration"),
        "posted_at": datetime.fromtimestamp(stamp, UTC).isoformat() if stamp else None,
    }


def _why(stderr: str) -> str:
    """yt-dlp:s fel som en kort text för appen."""
    text = stderr.lower()
    if "blocked" in text:
        return "TikTok blocks this computer right now. Try again in an hour."
    if "private" in text or "secondary user id" in text:
        return "TikTok does not show this account's posts. The name may be wrong, or the account is private."
    return "The app could not read this account. Try again in an hour."


def _ytdlp(name: str) -> dict:
    """yt-dlp:s svar för kontots lista. RuntimeError med en text för appen."""
    cmd = ["--ignore-config", "--flat-playlist", "-J", "--playlist-end", str(MAX_POSTS), "--no-warnings"]
    try:
        done = subprocess.run(
            [sys.executable, "-m", "yt_dlp", *cmd, "--", _url(name)],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("TikTok did not answer in time. Try again in an hour.") from None
    if done.returncode != 0:
        log.warning("yt-dlp kunde inte läsa kontot %s: %s", name, done.stderr.strip()[-300:])
        raise RuntimeError(_why(done.stderr))
    try:
        return json.loads(done.stdout) or {}
    except ValueError:
        raise RuntimeError(_why("")) from None


def fetch(name: str) -> list[dict]:
    """Kontots senaste inlägg, nyast först (fästa inlägg ligger annars överst). RuntimeError med en text för appen."""
    entries = _ytdlp(name).get("entries") or []
    posts = [_post(e) for e in entries if e and e.get("view_count") is not None]
    if not posts:
        raise RuntimeError("This account has no posts that the app can read.")
    return sorted(posts, key=lambda p: p["posted_at"] or "", reverse=True)


# ---------- spara ----------


def _path(data_dir: Path, profile: str) -> Path:
    return data_dir / "konton" / f"{profile}.json"


def load(data_dir: Path, profile: str) -> list[dict]:
    """Kampanjens sparade konton, i den ordning de lades till."""
    path = _path(data_dir, profile)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _find(accounts: list[dict], name: str) -> dict | None:
    return next((a for a in accounts if a["handle"] == name), None)


def check(data_dir: Path, profile: str, text: str, now: datetime | None = None) -> None:
    """Hämta kontot och spara det. Kontrollerat för mindre än FRESH sedan: inget händer. Går hämtningen fel sparas
    felets text, och inläggen från förra gången är kvar. ValueError för ett ogiltigt namn."""
    name = handle(text)
    with _FETCH:
        now = now or datetime.now(UTC)
        old = _find(load(data_dir, profile), name)
        if old and now - datetime.fromisoformat(old["checked_at"]) < FRESH:
            return
        at = now.isoformat(timespec="seconds")
        account = {"handle": name, "fetched_at": None, "posts": [], **(old or {}), "checked_at": at}
        try:
            account.update(posts=fetch(name), fetched_at=at, error=None)
        except RuntimeError as error:
            account["error"] = str(error)
        with _WRITE:
            accounts = load(data_dir, profile)
            saved = _find(accounts, name)
            if saved:
                saved.update(account)
            elif old is None:  # annars togs kontot bort under hämtningen
                accounts.append(account)
            viral._write(_path(data_dir, profile), accounts)


def remove(data_dir: Path, profile: str, name: str) -> None:
    with _WRITE:
        accounts = load(data_dir, profile)
        kept = [a for a in accounts if a["handle"] != name.lower().lstrip("@")]
        if len(kept) < len(accounts):
            viral._write(_path(data_dir, profile), kept)


# ---------- analysen ----------


def _mature(account: dict) -> list[dict]:
    """Inläggen som var minst MATURE_DAYS gamla när de hämtades."""
    if not account["fetched_at"]:
        return []
    limit = datetime.fromisoformat(account["fetched_at"]) - timedelta(days=statistik.MATURE_DAYS)
    return [
        p
        for p in account["posts"]
        if p["posted_at"] and datetime.fromisoformat(p["posted_at"]) <= limit
    ]


def _title_type(title: str) -> str | None:
    """Titelns typ utan hashtags. Emojis sist tas bort, så att "Is he ok? 😭" är en fråga."""
    text = re.sub(r"[^\w?]+$", "", re.sub(r"#\w+", "", title))
    return hook_type(text, None) if text else None


def _median_of(value: str, rows: list[tuple[str, int]]) -> float:
    return median(views for v, views in rows if v == value)


def _compared(feature: str, values: list[str | None], posts: list[dict], middle: float) -> list[dict]:
    """Varje värde med minst MIN_FORMAT inlägg mot kontots andra inlägg. Inlägg utan värde räknas inte."""
    rows = [(v, p["views"]) for v, p in zip(values, posts, strict=True) if v is not None]
    found = []
    common = {v: n for v, n in Counter(v for v, _ in rows).items() if n >= MIN_FORMAT}
    for value, n in common.items():
        result = _link(tuple(v == value for v, _ in rows), tuple(views for _, views in rows))
        if result:  # None: alla inlägg har värdet, inget att jämföra med
            times = _median_of(value, rows) / middle
            found.append({"feature": feature, "value": value, "n": n, "times": times, "rho": result[0], "p": result[1]})
    return found


def _formats(posts: list[dict], middle: float) -> list[dict]:
    """Längderna och titeltyperna som går bättre än kontots median, och där det knappast är slump."""
    lengths = [_bucket(p["length_s"], LENGTHS, "50+") for p in posts]
    titles = [_title_type(p["title"]) for p in posts]
    found = _compared("length", lengths, posts, middle) + _compared("title", titles, posts, middle)
    adjusted = statistik.adjust([f["p"] for f in found])
    good = [
        {"feature": f["feature"], "value": f["value"], "n": f["n"], "times": round(f["times"], 2), "p": round(p, 3)}
        for f, p in zip(found, adjusted, strict=True)
        if f["times"] > 1 and f["rho"] > 0 and p < statistik.ALPHA
    ]
    return sorted(good, key=lambda f: -f["times"])


def _trend(views: list[int], middle: float) -> dict | None:
    """views är nyast först."""
    if len(views) < MIN_TREND:
        return None
    ratio = median(views[:NEWEST]) / middle
    state = "tiring" if ratio < TIRING else "growing" if ratio > GROWING else "steady"
    return {"state": state, "ratio": round(ratio, 2)}


def _outliers(posts: list[dict], middle: float) -> list[dict]:
    top = sorted((p for p in posts if p["views"] >= OUTLIER * middle), key=lambda p: -p["views"])
    return [
        {**p, "title": shorten(p["title"], 120, placeholder="…"), "times": round(p["views"] / middle, 1)}
        for p in top[:MAX_OUTLIERS]
    ]


def analyse(account: dict) -> dict:
    """Ett sparat konto som appen visar det."""
    posts = _mature(account)
    views = [p["views"] for p in posts]
    middle = median(views) if views else 0
    enough = len(posts) >= MIN_MATURE
    ready = enough and middle  # medianen 0 går inte att dela med
    return {
        "handle": account["handle"],
        "url": _url(account["handle"]),
        "checked_at": account["checked_at"],
        "error": account["error"],
        "posts": len(account["posts"]),
        "mature": len(posts),
        "median": round(middle) if views else None,
        "enough": enough,
        "trend": _trend(views, middle) if ready else None,
        "outliers": _outliers(posts, middle) if ready else [],
        "formats": _formats(posts, middle) if ready else [],
    }


# ---------- förslag ----------


def _read(load_clips: Callable[[], list[dict]]) -> list[dict]:
    """Klippen med flest visningar först. En trasig fil ger inga förslag, men stoppar inte kontona."""
    try:
        clips = [c for c in load_clips() if isinstance(c, dict)]
    except (OSError, ValueError):
        return []
    return sorted(clips, key=lambda c: -(c.get("views") or 0))


def _clip_handle(clip: dict) -> str | None:
    try:
        return handle(clip.get("url") or "")
    except ValueError:  # Twitch, YouTube, Instagram eller en länk utan namn
        return None


def _about(clip: dict, streamer: str) -> bool:
    """Kontots namn innehåller streamerns namn, eller så står det som hela ord i titeln: "SkiiMask Timmy" räknas,
    men "best jr" är inte "tjr"."""
    if any(streamer in _slug(name) for name in (_clip_handle(clip), clip.get("creator"))):
        return True
    words = r"\W*".join(map(re.escape, streamer))
    return bool(re.search(rf"(?<!\w){words}(?!\w)", clip.get("title") or "", re.IGNORECASE))


def suggestions(data_dir: Path, profile: Profile, added: set[str]) -> list[str]:
    """Konton att lägga till: de som gjort kampanjens virala klipp, sedan de i den allmänna listan där namnet eller
    titeln innehåller streamerns namn. Läser bara sparade listor."""
    streamer = _slug(profile.streamer)
    general = [c for c in _read(lambda: viral.load_general(data_dir)) if streamer and _about(c, streamer)]
    clips = _read(lambda: viral.load(profile)) + general
    names = dict.fromkeys(name for c in clips if (name := _clip_handle(c)) and name not in added)
    return list(names)[:MAX_SUGGESTIONS]
