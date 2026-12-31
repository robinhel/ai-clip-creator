"""Samlingen: virala klipp från Content Rewards, Robins egna länkar och Apify, mätta två gånger.

Det allmänna lärandet (refresh_general, general_posts) hämtar populära TikTok- och Shorts-klipp med Apify. Varje
Apify-körning räknas i appens budget (budget.db) och får aldrig kosta mer än det som är kvar där.

Andras klipp mäts bara (visningar och datum). Inget laddas ner, postas eller renderas härifrån. Inlägg som växer mycket
snabbare än jämförbara inlägg skrivs till utvalda.txt, som går direkt in i python -m campaign viral vod.

Fart = nya visningar per timme mellan senaste mätningen och den senaste mätningen minst MIN_GAP_H timmar före.
Kvot = farten delad med medianfarten för kontots andra inlägg i ungefär samma ålder (hälften till dubbla åldern),
eller hela samlingens när kontot har färre än MIN_PEERS sådana.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx
import yaml

from . import apify, examples
from .budget import Budget, BudgetExceeded, budget_from_settings
from .profile import load_profile
from .viral import _clean, _Silent, load_general

MIN_GAP_H = 2.0
MIN_PEERS = 3
WAIT_DAYS = 2  # Apify-inlägg som inte gått att mäta igen på så här länge väntar inte längre
PER_QUERY = 10  # resultat per sökning, hashtag eller konto
BASE_TERMS = ("twitchclips", "twitch", "streamer")
TOP_CLIPS = 30  # toppklippen vars hashtags räknas
TOP_HASHTAGS = 5
GENERAL = (
    "apify_general"  # källan för lärandets Apify-klipp, skild från Robins samling (source 'apify')
)
GENERAL_EVERY_DAYS = (
    6  # lärandet hämtar högst en gång per vecka, hur många kampanjer som än kör en runda
)
# taggar som finns på nästan allt och inte säger något om streamer-klipp
COMMON_TAGS = {
    "fyp",
    "foryou",
    "foryoupage",
    "fy",
    "viral",
    "trending",
    "xyzbca",
    "shorts",
    "short",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (url TEXT PRIMARY KEY, platform TEXT, account TEXT, created TEXT, title TEXT,
                                  source TEXT);
CREATE TABLE IF NOT EXISTS measurements (url TEXT NOT NULL, at TEXT NOT NULL, views INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS apify_runs (at TEXT NOT NULL, cost_usd REAL NOT NULL, done INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS general_tries (at TEXT NOT NULL);
"""
# etapp 3: hashtags är en JSON-lista. Fas 2: genre och viral-grundens mätning (taste är JSON, measured_at sätts
# också när mätningen felade)
NEW_COLUMNS = {
    "length_s": "REAL",
    "hashtags": "TEXT",
    "genre": "TEXT",
    "taste": "TEXT",
    "measured_at": "TEXT",
}
GENRE_SOURCE = "apify_genre"  # viral-grundens Apify-klipp (campaign/grund.py), skilda från Robins samling


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, isolation_level=None)  # varje rad sparas direkt
    con.executescript(SCHEMA)
    have = {row[1] for row in con.execute("PRAGMA table_info(posts)")}
    for name, kind in NEW_COLUMNS.items():
        if name not in have:  # en äldre fil
            con.execute(f"ALTER TABLE posts ADD COLUMN {name} {kind}")
    return con


def normalize(url: str) -> str:
    """https, utan www., query och fragment och utan / på slutet, så att samma inlägg inte sparas två gånger.
    YouTube behåller v=, som är klippets id."""
    parts = urlparse(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    query = ""
    if host.endswith("youtube.com") and path == "/watch":
        video = parse_qs(parts.query).get("v")
        query = urlencode({"v": video[0]}) if video else ""
    return urlunparse(("https", host, path, "", query, ""))


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).isoformat()


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def tiktok_created(url: str) -> datetime | None:
    """TikTok-id:ets första 32 bitar är sekunder sedan 1970."""
    match = re.search(r"/video/(\d{15,})", url)
    return datetime.fromtimestamp(int(match.group(1)) >> 32, UTC) if match else None


def _account(url: str, fallback: object) -> str:
    match = re.search(r"/@([^/?#]+)", url)
    return match.group(1) if match else str(fallback or "")


def record(con: sqlite3.Connection, post: dict, now: datetime) -> None:
    """Spara inlägget (nya uppgifter fyller i tomma) och en mätning om views finns."""
    url = normalize(post["url"])
    created = post.get("created") or tiktok_created(url)
    tags = post.get("hashtags")
    con.execute(
        """INSERT INTO posts (url, platform, account, created, title, source, length_s, hashtags, genre)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(url) DO UPDATE SET platform = COALESCE(NULLIF(excluded.platform, ''), platform),
             account = COALESCE(NULLIF(excluded.account, ''), account), created = COALESCE(excluded.created, created),
             title = COALESCE(NULLIF(excluded.title, ''), title), length_s = COALESCE(excluded.length_s, length_s),
             hashtags = COALESCE(excluded.hashtags, hashtags), genre = COALESCE(excluded.genre, genre)""",
        (
            url,
            post.get("platform") or "",
            post.get("account") or "",
            created and _iso(created),
            _clean(post.get("title"))[:300],
            post.get("source") or "",
            post.get("length_s"),
            None if tags is None else json.dumps(tags),
            post.get("genre"),
        ),
    )
    if post.get("views") is not None:
        con.execute(
            "INSERT INTO measurements (url, at, views) VALUES (?, ?, ?)",
            (url, _iso(now), int(post["views"])),
        )


def add_links(con: sqlite3.Connection, links: list[str], now: datetime) -> list[str]:
    lines, added = [], set()
    for link in links:
        if not link.startswith(("http://", "https://")):
            lines.append(f"Hoppar över {_clean(link)}: det är ingen länk.")
            continue
        record(con, {"url": link, "account": _account(link, ""), "source": "egen"}, now)
        added.add(normalize(link))
    lines.append(
        f"{len(added)} inlägg i samlingen. De mäts nästa gång du kör: python -m campaign samla mat"
    )
    return lines


def load_config(root: Path) -> dict:
    path = root / "samling.yaml"
    if not path.exists():
        raise SystemExit(
            f"{path} saknas. Kopiera samling.exempel.yaml till samling.yaml och fyll i källorna."
        )
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise SystemExit(
            "samling.yaml ska ha fälten content_rewards och apify, se samling.exempel.yaml."
        )
    cfg = {"content_rewards": data.get("content_rewards") or [], "apify": data.get("apify") or {}}
    if not isinstance(cfg["apify"], dict):
        raise SystemExit(
            "I samling.yaml ska apify ha fälten hashtags, search, profiles och per_query på egna rader, "
            "se samling.exempel.yaml."
        )
    lists = [
        cfg["content_rewards"],
        *(cfg["apify"].get(k) or [] for k in ("hashtags", "search", "profiles")),
    ]
    if not all(isinstance(x, list) for x in lists):
        raise SystemExit(
            "I samling.yaml ska content_rewards, hashtags, search och profiles vara listor."
        )
    return cfg


def _short(error: object) -> str:
    return _clean(error).replace("ERROR: ", "").split(" (caused by")[0][:150]


def _info(url: str) -> dict:
    """Uppgifter om ett inlägg via yt-dlp, utan att ladda ner videon."""
    import yt_dlp

    options = {
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        "skip_download": True,
        "logger": _Silent(),
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        if ydl.extract_info(url, download=False, process=False).get("_type") == "playlist":
            raise ValueError(
                "länken är en spellista eller kanal. Ange länken till ett enda inlägg."
            )
        return ydl.extract_info(url, download=False)


def _content_rewards(con, campaigns: list, now: datetime, cr_fetch: Callable) -> list[str]:
    lines = []
    for campaign in campaigns:
        if problem := examples.link_problem(str(campaign)):
            lines.append(f"Content Rewards {_clean(campaign)}: {problem}")
            continue
        try:
            clips = [c for c in cr_fetch(campaign)["clips"] if c.get("post_url")]
        except Exception as error:  # en källa som faller stoppar inte de andra
            lines.append(f"Content Rewards {_clean(campaign)}: fel: {_short(error)}")
            continue
        for clip in clips:
            record(
                con,
                {
                    "url": clip["post_url"],
                    "views": clip.get("views"),
                    "platform": clip.get("platform"),
                    "account": _account(clip["post_url"], clip.get("name")),
                    "title": clip.get("title"),
                    "source": "contentrewards",
                },
                now,
            )
        lines.append(f"Content Rewards {_clean(campaign)}: {len(clips)} inlägg")
    return lines


def _own_links(con, now: datetime, info: Callable) -> list[str]:
    urls = [u for (u,) in con.execute("SELECT url FROM posts WHERE source = 'egen' ORDER BY url")]
    if not urls:
        return []
    lines, measured = [], 0
    for url in urls:
        try:
            data = info(url)
        except ImportError:
            return [
                'Egna länkar: fel: yt-dlp saknas. Installera det med: pip install -e ".[viral]"'
            ]
        except Exception as error:
            lines.append(f"  {_clean(url)}: fel: {_short(error)}")
            continue
        if not isinstance(data.get("view_count"), int):
            lines.append(f"  {_clean(url)}: fel: visningarna syns inte.")
            continue
        timestamp = data.get("timestamp")
        record(
            con,
            {
                "url": url,
                "views": data["view_count"],
                "platform": data.get("extractor_key") or "",
                "account": data.get("uploader") or data.get("channel") or "",
                "title": data.get("title"),
                "created": datetime.fromtimestamp(timestamp, UTC) if timestamp else None,
            },
            now,
        )
        measured += 1
    return [f"Egna länkar: {measured} inlägg", *lines]


def _apify_spent(con, now: datetime, start: datetime | None) -> tuple[float, float]:
    """Allt sparat i perioden (kostnader och reservationer) och det som fortfarande är reserverat. Utan start från
    Apify gäller kalendermånaden i UTC."""
    start = start or now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return con.execute(
        "SELECT COALESCE(SUM(cost_usd), 0), COALESCE(SUM(CASE WHEN done = 0 THEN cost_usd END), 0) "
        "FROM apify_runs WHERE at >= ?",
        (_iso(start),),
    ).fetchone()


def reserve(
    con,
    apify_usage: float,
    start: datetime | None,
    now: datetime,
    month_cap: float,
    run_cap: float = apify.RUN_CAP_USD,
    left: float = math.inf,
) -> tuple[int, float]:
    """Spara hela körningens tak som kostnad innan anropet, i en låst transaktion. Ger radens id och taket.
    apify.Stopped när för lite är kvar under month_cap eller i budgeten (left). Reservationer som inte är klara läggs
    på Apifys siffra, som inte vet om dem."""
    con.execute("BEGIN IMMEDIATE")
    try:
        total, pending = _apify_spent(con, now, start)
        charge = apify.charge_for(max(apify_usage + pending, total), month_cap, run_cap, left)
        row = con.execute(
            "INSERT INTO apify_runs (at, cost_usd, done) VALUES (?, ?, 0)", (_iso(now), charge)
        ).lastrowid
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
    return row, charge


def _run(
    con,
    http: httpx.Client,
    token: str,
    run_input: dict,
    now: datetime,
    *,
    actor: str = apify.TIKTOK,
    run_cap: float = apify.RUN_CAP_USD,
    budget: Budget | None = None,
    purpose: str = "apify",
) -> tuple[list[dict], datetime | None, float]:
    """Kör aktören inom spärren: inläggen, Apifys periodstart och månadens tak. Med budget: BudgetExceeded före
    anropet när ett tak är nått, taket för körningen högst det som är kvar, och kostnaden skrivs i budget.db (hela
    taket när körningen gick fel, som i samling.db)."""
    if budget is not None:
        budget.check()
    booked: list[tuple[int, datetime | None, float, float]] = []
    cost: list[float] = []

    def book(usage: float, start: datetime | None, month_cap: float) -> float:
        left = budget.left() if budget is not None else math.inf
        row, charge = reserve(con, usage, start, now, month_cap, run_cap, left)
        booked.append((row, start, month_cap, charge))
        return charge

    def finish(usd: float) -> None:
        con.execute(
            "UPDATE apify_runs SET cost_usd = ?, done = 1 WHERE rowid = ?", (usd, booked[0][0])
        )
        cost.append(usd)

    try:
        posts = apify.run(http, token, run_input, book, finish, actor)
    finally:
        if budget is not None and booked:
            budget.record_apify(cost[0] if cost else booked[0][3], purpose)
    return posts, booked[0][1], booked[0][2]


def _search_input(settings: dict, per_query: int) -> dict:
    return {
        "hashtags": [str(h).lstrip("#") for h in settings.get("hashtags") or []],
        "searchQueries": [str(s) for s in settings.get("search") or []],
        "profiles": [str(p).lstrip("@") for p in settings.get("profiles") or []],
        "resultsPerPage": per_query,
    }


def _apify(
    con, settings: dict, token: str, now: datetime, http: httpx.Client, budget: Budget | None = None
) -> list[str]:
    if not token:
        return ["Apify hoppas över: APIFY_TOKEN saknas i .env."]
    first = con.execute(
        """SELECT p.url, MIN(m.at) FROM posts p JOIN measurements m ON m.url = p.url WHERE p.source = 'apify'
           GROUP BY p.url HAVING COUNT(*) = 1 AND MIN(m.at) >= ?""",
        (_iso(now - timedelta(days=WAIT_DAYS)),),
    ).fetchall()
    ready = sorted(url for url, at in first if _time(at) <= now - timedelta(hours=MIN_GAP_H))
    per_query = int(settings.get("per_query") or PER_QUERY)
    if ready:
        run_input = {"postURLs": ready, "resultsPerPage": per_query}
    elif first:
        soonest = min(_time(at) for _, at in first) + timedelta(hours=MIN_GAP_H)
        return [
            f"Apify: {len(first)} inlägg väntar på andra mätningen; mät igen om tidigast {_stamp(soonest)}."
        ]
    else:
        run_input = _search_input(settings, per_query)
        if not any(run_input[k] for k in ("hashtags", "searchQueries", "profiles")):
            return ["Apify: inga hashtags, sökningar eller konton i samling.yaml."]
    try:
        posts, start, month_cap = _run(con, http, token, run_input, now, budget=budget)
    except (apify.Stopped, BudgetExceeded) as error:
        return [f"Apify körs inte: {error}"]
    if ready:  # bara de inlägg som skulle mätas igen
        wanted = set(ready)
        posts = [p for p in posts if normalize(p["url"]) in wanted]
    for post in posts:
        record(con, post, now)
    what = "mätta igen" if ready else "nya eller mätta"
    return [
        f"Apify: {len(posts)} inlägg {what} (månaden: {_apify_spent(con, now, start)[0]:.2f} av {month_cap:.2f} US$)"
    ]


def measure(
    con: sqlite3.Connection,
    cfg: dict,
    token: str,
    now: datetime,
    *,
    cr_fetch: Callable | None = None,
    info: Callable | None = None,
    http: httpx.Client | None = None,
    budget: Budget | None = None,
) -> list[str]:
    """En mätning av alla källor. En rad per källa; en källa som faller stoppar inte de andra. Med budget räknas
    Apify i appens budget."""
    lines = _content_rewards(con, cfg["content_rewards"], now, cr_fetch or examples.fetch)
    lines += _own_links(con, now, info or _info)
    with nullcontext(http) if http is not None else httpx.Client() as client:
        lines += _apify(con, cfg["apify"], token, now, client, budget)
    return lines


def _speeds(con, now: datetime) -> tuple[list[dict], list[datetime]]:
    """Inlägg med fart, och för inlägg utan: tidigaste tid då en ny mätning ger fart."""
    measured: dict[str, list[tuple[datetime, int]]] = {}
    rows = con.execute(
        "SELECT m.url, m.at, m.views FROM measurements m JOIN posts p ON p.url = m.url"
        " WHERE COALESCE(p.source, '') NOT IN (?, ?) ORDER BY m.at",
        (GENERAL, GENRE_SOURCE),
    )
    for url, at, views in rows:
        measured.setdefault(url, []).append((_time(at), views))
    posts = {row[0]: row for row in con.execute("SELECT url, account, created FROM posts")}
    found, waiting = [], []
    for url, series in measured.items():
        last_at, last_views = series[-1]
        earlier = [m for m in series[:-1] if (last_at - m[0]).total_seconds() >= MIN_GAP_H * 3600]
        if not earlier:
            waiting.append(series[0][0] + timedelta(hours=MIN_GAP_H))
            continue
        first_at, first_views = earlier[-1]
        _, account, created = posts[url]
        found.append(
            {
                "url": url,
                "account": account or "",
                "views": last_views,
                "speed": (last_views - first_views) / ((last_at - first_at).total_seconds() / 3600),
                "age": (last_at - _time(created)).total_seconds() / 3600 if created else None,
            }
        )
    return found, waiting


def _compare(post: dict, others: list[dict]) -> tuple[float | None, str]:
    if post["age"] is None:
        return None, "datum saknas"
    near = [
        o
        for o in others
        if o is not post and o["age"] is not None and post["age"] / 2 <= o["age"] <= post["age"] * 2
    ]
    same = [o["speed"] for o in near if post["account"] and o["account"] == post["account"]]
    if len(same) >= MIN_PEERS:
        return post["speed"] / max(median(same), 1.0), f"kontot ({len(same)})"
    if len(near) >= MIN_PEERS:
        return post["speed"] / max(
            median(o["speed"] for o in near), 1.0
        ), f"hela samlingen ({len(near)})"
    return None, "för få att jämföra med"


def _num(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ")


def lista(con: sqlite3.Connection, out: Path, now: datetime, min_ratio: float) -> list[str]:
    """Rangordnad lista och utvalda.txt med de inlägg vars kvot är minst min_ratio."""
    posts, waiting = _speeds(con, now)
    for post in posts:
        post["ratio"], post["against"] = _compare(post, posts)
    posts.sort(key=lambda p: (p["ratio"] is not None, p["ratio"] or 0, p["speed"]), reverse=True)
    lines = [
        f"{'Kvot':>6}  {'Fart/h':>9}  {'Visningar':>11}  {'Ålder':>6}  Konto  Jämfört med  Länk"
    ]
    for p in posts:
        ratio = f"{p['ratio']:.1f}×".replace(".", ",") if p["ratio"] is not None else "–"
        age = f"{p['age']:.0f} h" if p["age"] is not None else "?"
        lines.append(
            f"{ratio:>6}  {_num(p['speed']):>9}  {_num(p['views']):>11}  {age:>6}  "
            f"@{_clean(p['account']) or '?'}  {p['against']}  {p['url']}"
        )
    if not posts:
        lines = ["Inga inlägg har två mätningar minst 2 timmar isär än."]
    chosen = [p["url"] for p in posts if p["ratio"] is not None and p["ratio"] >= min_ratio]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(f"{url}\n" for url in chosen), encoding="utf-8")
    if waiting:
        soonest = min(waiting)
        when = "nu" if soonest <= now else f"om tidigast {_stamp(soonest)}"
        lines.append(
            f"{len(waiting)} inlägg väntar på en andra mätning: mät igen {when} (python -m campaign samla mat)."
        )
    lines.append(f"{len(chosen)} inlägg med kvot minst {min_ratio:g} sparade i {out}.")
    if chosen:
        lines.append(f"Hitta dem i en VOD: python -m campaign viral vod <VOD-id> {out}")
    return lines


# ---------- det allmänna lärandet: populära TikTok- och Shorts-klipp via Apify ----------


def _slug(term: object) -> str:
    """En sökterm som hashtag och kanalnamn: små bokstäver, bara a-z, siffror och _ ("World of Warcraft" ->
    "worldofwarcraft")."""
    return re.sub(r"[^\w]", "", str(term or "").lower())


def _has_channel(settings, profile) -> bool:
    """Kampanjen har en streamer: clipsmiths inställningsfil har minst en Twitch-kanal under channels."""
    if not profile.clipsmith_config:
        return False
    path = settings.root / profile.clipsmith_config
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return False
    return isinstance(data, dict) and bool(data.get("channels"))


def _streamer_profiles(settings) -> list:
    """Aktiva kampanjer med streamer. Filer som börjar med _ och trasiga filer hoppas över."""
    profiles = []
    for path in sorted(settings.profiles_dir.glob("*.yaml")):
        if path.stem.startswith("_"):
            continue
        try:
            profile = load_profile(path.stem, settings.profiles_dir)
        except (SystemExit, Exception):  # en trasig kampanj stoppar inte de andra
            continue
        if profile.active and _has_channel(settings, profile):
            profiles.append(profile)
    return profiles


def _profile_terms(settings) -> list[str]:
    """Streamer, spel och stil för varje aktiv kampanj med streamer."""
    return [
        term
        for profile in _streamer_profiles(settings)
        for term in (profile.streamer, *profile.preferred_games, profile.style)
    ]


def _shorts_channels(settings) -> list[str]:
    """Kanalerna Shorts-aktören söker på: twitch och streamerna. Spel och hashtags gav inga träffar (prov 2026-12-02)."""
    names = ["twitch", *(p.streamer for p in _streamer_profiles(settings))]
    return list(dict.fromkeys(slug for name in names if (slug := _slug(name))))


def _content_rewards_tags(settings) -> list[tuple[int, list[str]]]:
    """(visningar, #taggar i titeln) för klippen i den allmänna listan. Tom när filen saknas eller är trasig."""
    try:
        general = load_general(settings.data_dir)
    except (OSError, ValueError):
        return []
    return [
        (c.get("views") or 0, re.findall(r"#(\w+)", str(c.get("title") or "")))
        for c in general
        if isinstance(c, dict)
    ]


def _top_hashtags(settings) -> list[str]:
    """De vanligaste hashtags i de TOP_CLIPS mest visade Content Rewards-klippen i den allmänna listan. Inte
    Apify-klippen: de hittades med sökningen, som annars matar sig själv."""
    clips = _content_rewards_tags(settings)
    clips.sort(key=lambda clip: clip[0], reverse=True)
    counts = Counter(tag.lower() for _, tags in clips[:TOP_CLIPS] for tag in set(tags))
    return [tag for tag, _ in counts.most_common() if tag not in COMMON_TAGS][:TOP_HASHTAGS]


def general_terms(settings) -> list[str]:
    """Sökningen för det allmänna lärandet: grundlistan, streamer, spel och stil från aktiva kampanjer med streamer,
    och de vanligaste hashtags i toppklippen. Utan dubbletter, i den ordningen."""
    terms = [*BASE_TERMS, *_profile_terms(settings), *_top_hashtags(settings)]
    return list(dict.fromkeys(slug for term in terms if (slug := _slug(term))))


def refresh_general(
    settings, *, http: httpx.Client | None = None, now: datetime | None = None
) -> str:
    """Hämta och spara populära TikTok- och Shorts-klipp för det allmänna lärandet. Ett kort besked på engelska.
    Hämtningen får kosta högst apify.RUN_CAP_USD, hälften per aktör. Kastar inte för Stopped, BudgetExceeded eller
    nätfel: de blir ett besked."""
    if not settings.apify_token:
        return "Apify skipped: APIFY_TOKEN is not set."
    now = now or datetime.now(UTC)
    con = connect(settings.data_dir / "samling.db")
    # kolla och skriv försöket i en låst transaktion, så att två profilers trådar inte båda hämtar och betalar
    con.execute("BEGIN IMMEDIATE")
    last = _last_general(con)
    if last and last > now - timedelta(days=GENERAL_EVERY_DAYS):
        con.execute("ROLLBACK")
        soonest = last + timedelta(days=GENERAL_EVERY_DAYS)
        return f"Apify skipped: clips for learning were fetched {_stamp(last)}. Next fetch {_stamp(soonest)} at the earliest."
    try_row = con.execute("INSERT INTO general_tries (at) VALUES (?)", (_iso(now),)).lastrowid
    con.execute("COMMIT")
    try:
        lines, tried = _fetch_general(settings, con, http, now)
    except BaseException:  # inget räknat försök när hämtningen kraschar, som förut
        tried = False
        raise
    finally:
        if not tried:  # bara stoppat av vår egen budget: räknas inte. 0 klipp och fel räknas, annars kostar nästa runda igen
            con.execute("DELETE FROM general_tries WHERE rowid = ?", (try_row,))
    return "Apify: " + "; ".join(lines)


def _fetch_general(
    settings, con, http: httpx.Client | None, now: datetime
) -> tuple[list[str], bool]:
    """Kör TikTok- och Shorts-aktörerna och spara klippen. Ger beskeden och om något kunde kosta."""
    terms = general_terms(settings)
    budget = budget_from_settings(settings)
    # Shorts-aktören söker bara på kanaler (Apify Store 2026-12-02), så den får kanalnamn, inte termerna.
    runs = [
        ("TikTok", apify.TIKTOK, {"hashtags": terms, "resultsPerPage": PER_QUERY}),
        (
            "Shorts",
            apify.SHORTS,
            {"channels": _shorts_channels(settings), "maxResultsShorts": PER_QUERY},
        ),
    ]
    lines, tried = [], False  # tried: något kunde kosta, inte bara stoppat av vår egen budget
    with nullcontext(http) if http is not None else httpx.Client() as client:
        for name, actor, run_input in runs:
            try:
                posts, _, _ = _run(
                    con,
                    client,
                    settings.apify_token,
                    run_input,
                    now,
                    actor=actor,
                    run_cap=apify.RUN_CAP_USD / len(runs),
                    budget=budget,
                    purpose="apify general",
                )
            except (apify.Stopped, BudgetExceeded, httpx.HTTPError) as error:
                lines.append(f"{name} not fetched: {_clean(error)}")
                tried = tried or not isinstance(error, BudgetExceeded)
                continue
            tried = True
            for post in posts:
                record(con, {**post, "source": GENERAL}, now)
            lines.append(f"{name}: {len(posts)} clips")
    return lines, tried


def _last_general(con: sqlite3.Connection) -> datetime | None:
    """Senaste hämtningen för lärandet: det senaste försöket, eller för äldre databaser den senaste mätningen av
    ett av dess klipp."""
    (at,) = con.execute(
        """SELECT MAX(at) FROM (SELECT at FROM general_tries UNION ALL
           SELECT m.at FROM measurements m JOIN posts p ON p.url = m.url WHERE p.source = ?)""",
        (GENERAL,),
    ).fetchone()
    return _time(at) if at else None


def _per_day(views: int | None, created: str | None, seen: str | None) -> float | None:
    if views is None or not (created and seen):
        return None
    days = (_time(seen) - _time(created)).total_seconds() / 86400
    return views / max(
        days, 1.0
    )  # yngre än ett dygn räknas som ett dygn, annars blir farten orimlig


def _general_rows(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        """SELECT p.url, p.platform, p.account, p.created, p.length_s, p.hashtags,
                  (SELECT views FROM measurements m WHERE m.url = p.url ORDER BY m.at DESC LIMIT 1),
                  (SELECT MAX(at) FROM measurements m WHERE m.url = p.url)
           FROM posts p WHERE p.source = ? ORDER BY p.url""",
        (GENERAL,),
    ).fetchall()
    posts = []
    for url, platform, account, created, length_s, tags, views, seen in rows:
        posts.append(
            {
                "url": url,
                "platform": platform,
                "account": account,
                "views": views,
                "views_per_day": _per_day(views, created, seen),
                "length_s": length_s,
                "hashtags": json.loads(tags) if tags else None,  # NULL: okänt, inte inga taggar
                "created": created,
            }
        )
    return posts


def general_posts(settings) -> list[dict]:
    """Alla Apify-klipp som lärandet har hämtat: url, platform (tiktok eller youtube), account, views, views_per_day,
    length_s, hashtags (små bokstäver utan #, None när de inte är kända) och created (ISO). Tom lista när samlingen inte finns."""
    path = settings.data_dir / "samling.db"
    return _general_rows(connect(path)) if path.exists() else []


def apify_views(
    settings, url: str, *, http: httpx.Client | None = None, now: datetime | None = None
) -> int:
    """Visningarna för ett TikTok-inlägg via Apify (postURLs), inom spärren och budgeten. Reserven när yt-dlp blir
    blockerad. apify.Stopped eller BudgetExceeded när inget går att läsa."""
    if not settings.apify_token:
        raise apify.Stopped("APIFY_TOKEN is not set.")
    con = connect(settings.data_dir / "samling.db")
    with nullcontext(http) if http is not None else httpx.Client() as client:
        posts, _, _ = _run(
            con,
            client,
            settings.apify_token,
            {"postURLs": [url], "resultsPerPage": 1},
            now or datetime.now(UTC),
            run_cap=apify.MIN_CHARGE_USD,  # ett inlägg: det lägsta taket aktören godtar
            budget=budget_from_settings(settings),
            purpose="apify views",
        )
    wanted = normalize(url)
    views = [p["views"] for p in posts if normalize(p["url"]) == wanted]
    if not views:
        raise apify.Stopped("Apify gave no views for the post.")
    return views[0]


# ---------- viral-grunden: klipp per genre (campaign/grund.py) ----------


def genre_unmeasured(con: sqlite3.Connection, genre: str, limit: int) -> list[str]:
    """Genrens klipp som inte har mätts eller försökts mätas, i den ordning de hämtades."""
    rows = con.execute(
        "SELECT url FROM posts WHERE genre = ? AND measured_at IS NULL ORDER BY rowid LIMIT ?",
        (genre, limit),
    )
    return [url for (url,) in rows]


def set_taste(con: sqlite3.Connection, url: str, taste: dict | None, now: datetime) -> None:
    """Spara mätningen. None: mätningen felade, och klippet försöks inte igen."""
    con.execute(
        "UPDATE posts SET taste = ?, measured_at = ? WHERE url = ?",
        (None if taste is None else json.dumps(taste), _iso(now), url),
    )


def genre_measured(con: sqlite3.Connection, genre: str) -> list[dict]:
    """Genrens mätta klipp: källa, plattform, visningar per dygn (farten ur samlingens mätningar) och måtten."""
    rows = con.execute(
        """SELECT p.platform, p.created, p.taste,
                  (SELECT views FROM measurements m WHERE m.url = p.url ORDER BY m.at DESC LIMIT 1),
                  (SELECT MAX(at) FROM measurements m WHERE m.url = p.url)
           FROM posts p WHERE p.genre = ? AND p.taste IS NOT NULL ORDER BY p.rowid""",
        (genre,),
    ).fetchall()
    return [
        {
            "source": "apify",
            "platform": platform,
            "views_per_day": _per_day(views, created, seen),
            **json.loads(taste),
        }
        for platform, created, taste, views, seen in rows
    ]
