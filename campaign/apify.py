"""Apify: hämta TikTok-inlägg (clockworks~tiktok-scraper) och YouTube Shorts (streamers~youtube-shorts-scraper),
med en hård spärr.

Spärren har tre lager. Före varje körning läses förbrukningen och kontots gräns i Apifys period; går de inte att läsa
körs inget. Månadens tak är MONTH_SHARE av kontots gräns, så gratisnivån och Starter fungerar utan kodändring.
Samma periods kostnader i samling.db räknas också, och det största av de två gäller. En körning får kosta högst
RUN_CAP_USD, aldrig mer än det som är kvar under månadens tak och aldrig mer än det som är kvar i appens budget
(maxTotalChargeUsd). Aktören godtar inget tak under
MIN_CHARGE_USD, så finns mindre än så kvar körs inget. Taket reserveras i samling.db innan anropet, så att två
körningar samtidigt eller ett avbrott inte kan gå förbi spärren. Efter körningen läses den verkliga kostnaden
(usageTotalUsd) från Apifys körningsinfo och ersätter reservationen. Går den inte att läsa sparas uppskattningen, men
aldrig mer än taket, eftersom Apify inte låter en körning kosta mer. Token skickas bara i headern. Inga videor laddas ner.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

BASE = "https://api.apify.com/v2"
TIKTOK = "clockworks~tiktok-scraper"
SHORTS = "streamers~youtube-shorts-scraper"
MONTH_SHARE = 0.9  # 10 % marginal: Apifys siffra släpar efter. Gratisnivån (5 US$) ger 4,50 US$
RUN_CAP_USD = 1.00  # per hämtning
MIN_CHARGE_USD = (
    0.50  # TikTok-aktörens pricingInfo.minimalMaxTotalChargeUsd; används för båda aktörerna
)
MIN_RUN_USD = 0.01  # lägsta kostnad som sparas för en körning, också utan resultat
USD_PER_RESULT = 0.005  # säker uppskattning när den verkliga kostnaden inte går att läsa
CLOCK_SLACK = timedelta(seconds=30)  # Apifys klocka och vår kan gå lite olika
NO_DOWNLOADS = {
    "shouldDownloadVideos": False,
    "shouldDownloadCovers": False,
    "shouldDownloadSubtitles": False,
    "shouldDownloadSlideshowImages": False,
    "shouldDownloadAvatars": False,
    "shouldDownloadMusicCovers": False,
}


class Stopped(Exception):
    """Apify körs inte, eller körningen gick fel. Texten är ett kort besked på engelska."""


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def limits(http: httpx.Client, token: str) -> tuple[float, datetime | None, float]:
    """Förbrukningen i Apifys period enligt Apify, i US$, när perioden började (None om svaret inte säger det) och
    månadens tak: MONTH_SHARE av kontots gräns (limits.maxMonthlyUsageUsd, Apifys API-dokumentation 2026-12-02)."""
    try:
        response = http.get(f"{BASE}/users/me/limits", headers=_headers(token), timeout=30)
    except httpx.HTTPError as error:
        raise Stopped(
            f"could not read this month's usage at Apify ({type(error).__name__})."
        ) from error
    if response.status_code != 200:
        raise Stopped(
            f"could not read this month's usage at Apify (answer {response.status_code})."
        )
    try:
        data = response.json()["data"]
        usage = data["current"]["monthlyUsageUsd"]
    except (ValueError, KeyError, TypeError):
        data, usage = {}, None
    if not isinstance(usage, (int, float)):
        raise Stopped(
            "could not read this month's usage at Apify (the answer lacks monthlyUsageUsd)."
        )
    return float(usage), _cycle_start(data), _month_cap(data)


def _month_cap(data: dict) -> float:
    account = data.get("limits")
    most = account.get("maxMonthlyUsageUsd") if isinstance(account, dict) else None
    if not isinstance(most, (int, float)):
        raise Stopped(
            "could not read the account's limit at Apify (the answer lacks maxMonthlyUsageUsd)."
        )
    return float(most) * MONTH_SHARE


def _cycle_start(data: dict) -> datetime | None:
    cycle = data.get("monthlyUsageCycle")
    start = cycle.get("startAt") if isinstance(cycle, dict) else None
    try:
        return datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(UTC)
    except (AttributeError, ValueError):
        return None


def charge_for(
    spent_usd: float, month_cap: float, run_cap: float = RUN_CAP_USD, left: float = math.inf
) -> float:
    """Det mesta en körning får kosta när spent_usd av month_cap är förbrukat och left är kvar i appens budget:
    hela cent, nedåt. Stopped när taket skulle bli mindre än MIN_CHARGE_USD, som är det lägsta aktören godtar."""
    charge = math.floor(round(min(run_cap, month_cap - spent_usd, left) * 100, 6)) / 100
    if charge >= MIN_CHARGE_USD:
        return charge
    if left < min(run_cap, month_cap - spent_usd):
        raise Stopped(
            f"less than {MIN_CHARGE_USD:.2f} US$ is left in the app's budget ({max(left, 0):.2f} US$), "
            f"and a run needs at least {MIN_CHARGE_USD:.2f} US$."
        )
    raise Stopped(
        f"less than {MIN_CHARGE_USD:.2f} US$ is left under the month's cap {month_cap:.2f} US$ "
        f"({spent_usd:.2f} US$ used or reserved), and a run needs at least {MIN_CHARGE_USD:.2f} US$."
    )


def _created(item: dict) -> datetime | None:
    for key in ("createTimeISO", "date"):  # TikTok, Shorts
        if isinstance(item.get(key), str):
            try:
                return datetime.fromisoformat(item[key].replace("Z", "+00:00")).astimezone(UTC)
            except ValueError:
                pass
    if isinstance(item.get("createTime"), (int, float)):
        return datetime.fromtimestamp(item["createTime"], UTC)
    return None


def _nested(item: dict, outer: str, inner: str) -> object:
    """item[outer][inner], eller den platta nyckeln "outer.inner" som aktören också kan ge."""
    value = item.get(outer)
    return value.get(inner) if isinstance(value, dict) else item.get(f"{outer}.{inner}")


def _seconds(value: object) -> float | None:
    """Längden i sekunder ur ett tal eller "HH:MM:SS" / "MM:SS"."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and re.fullmatch(r"\d+(:\d{1,2}){0,2}", value.strip()):
        return float(
            sum(int(part) * 60**i for i, part in enumerate(reversed(value.strip().split(":"))))
        )
    return None


def _hashtags(tags: object, text: str) -> list[str]:
    """Små bokstäver utan #, utan dubbletter: aktörens lista (strängar eller {name}) och sedan #taggar i texten.
    Bara a-z, siffror och _: "fypシ" och liknande är varianter av allmänna taggar och skulle slinka förbi."""
    found = (
        [t.get("name") if isinstance(t, dict) else t for t in tags]
        if isinstance(tags, list)
        else []
    )
    found += re.findall(r"#(\w+)", text)
    tags = (t.strip().lstrip("#").lower() for t in found if isinstance(t, str))
    return list(dict.fromkeys(t for t in tags if re.fullmatch(r"[a-z0-9_]+", t)))


def parse(items: list) -> list[dict]:
    """Inläggen ur TikTok- eller Shorts-aktörens svar. Rader utan länk eller visningar (till exempel fel) hoppas över.
    Kontrollera i det riktiga provet: TikTok videoMeta.duration och hashtags[].name, Shorts url, viewCount, duration
    ("00:00:26"), hashtags, date och channelName. Fältnamnen är lästa i aktörernas sidor i Apify Store 2026-12-02."""
    posts = []
    for item in items:
        fields = _fields(item) if isinstance(item, dict) else None
        if fields is None or not isinstance(fields[1], int):
            continue
        url, views, platform, name, text, length = fields
        posts.append(
            {
                "url": url,
                "views": views,
                "created": _created(item),
                "account": str(name or ""),
                "title": text,
                "platform": platform,
                "source": "apify",
                "length_s": _seconds(length),
                "hashtags": _hashtags(item.get("hashtags"), text),
            }
        )
    return posts


def _fields(item: dict) -> tuple | None:
    """Länk, visningar, plattform, konto, text och längd ur en TikTok- eller Shorts-rad. None utan länk."""
    if isinstance(item.get("webVideoUrl"), str):
        text = str(item.get("text") or "")
        name, length = _nested(item, "authorMeta", "name"), _nested(item, "videoMeta", "duration")
        return item["webVideoUrl"], item.get("playCount"), "tiktok", name, text, length
    if isinstance(item.get("url"), str):
        text = str(item.get("title") or "")
        return (
            item["url"],
            item.get("viewCount"),
            "youtube",
            item.get("channelName"),
            text,
            item.get("duration"),
        )
    return None


def run(
    http: httpx.Client,
    token: str,
    run_input: dict,
    reserve: Callable[[float, datetime | None, float], float],
    finish: Callable[[float], None],
    actor: str = TIKTOK,
) -> list[dict]:
    """Kör aktören en gång inom spärren och ge inläggen.

    reserve får Apifys förbrukning, periodens start och månadens tak, sparar hela körningens tak som kostnad och ger taket (eller
    Stopped). finish får körningens verkliga kostnad när svaret har kommit, eller min(uppskattning, taket) när den
    inte går att läsa. Utan svar, vid fel eller avbrott står taket kvar som kostnad."""
    charge = reserve(*limits(http, token))
    started = datetime.now(UTC)
    try:
        response = http.post(
            f"{BASE}/acts/{actor}/run-sync-get-dataset-items",
            params={"maxTotalChargeUsd": f"{charge:.2f}"},
            headers=_headers(token),
            json={**run_input, **NO_DOWNLOADS} if actor == TIKTOK else run_input,
            timeout=320,
        )
    except httpx.HTTPError as error:
        raise Stopped(
            f"Apify did not answer ({type(error).__name__}). Counting {charge:.2f} US$."
        ) from error
    try:
        data = response.json() if response.status_code in (200, 201) else None
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        items = data["items"]
    elif isinstance(data, list):
        items = data
    else:
        raise Stopped(f"Apify answered {response.status_code}. Counting {charge:.2f} US$.")
    cost = _real_cost(http, token, started, actor)
    if cost is None:
        cost = min(len(items) * USD_PER_RESULT, charge)
    finish(max(MIN_RUN_USD, cost))
    return parse(items)


def _real_cost(http: httpx.Client, token: str, started: datetime, actor: str) -> float | None:
    """usageTotalUsd för aktörens nyaste körning som startade efter started (minus CLOCK_SLACK). None om den inte
    går att läsa; ett fel här får inte göra att inläggen går förlorade."""
    try:
        response = http.get(
            f"{BASE}/acts/{actor}/runs",
            params={"desc": 1, "limit": 5},
            headers=_headers(token),
            timeout=30,
        )
        response.raise_for_status()
        ours = None
        for item in response.json()["data"]["items"]:
            at = datetime.fromisoformat(item["startedAt"].replace("Z", "+00:00")).astimezone(UTC)
            if at >= started - CLOCK_SLACK and (ours is None or at > ours[0]):
                ours = (at, item["id"])
        if ours is None:
            return None
        response = http.get(f"{BASE}/actor-runs/{ours[1]}", headers=_headers(token), timeout=30)
        response.raise_for_status()
        usage = response.json()["data"]["usageTotalUsd"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return float(usage) if isinstance(usage, (int, float)) else None
