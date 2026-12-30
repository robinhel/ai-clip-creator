"""Kampanjbetyget 0–100 och orsaken om en kampanj sorteras bort, för kampanjbevakningen (campaign/scout.py).

Betyget följer rapporten "Vad är en bra kampanj" (Jarvis, Klippverktyget, 13 nov 2026) och planens fem frågor
(nya fas 1, december 2026): presterar innehållet redan (Visningar, campaign/content_views.py), är kreatören
intressant (Kreatören, campaign/creator.py), räcker budgeten och är den lagom stor, är betalningen rimlig, och går
arrangören att lita på (Pålitlighet, med Robins egen erfarenhet ur campaign/organizer.py).

Priset per land (Robins beslut 18 nov 2026): många kampanjer betalar olika per land (geo på Content Rewards
kampanjsida, campaign/examples.py). Betalning räknar då med bästa priset i Robins land (Inställningar, Sverige som
standard), och en kampanj som inte betalar något där sorteras bort.
"""

from __future__ import annotations

import math
import re
import statistics
from datetime import UTC, datetime

from .content_views import TOP_CLIPS
from .preferences import COUNTRIES, DEFAULT_COUNTRY

MAX_MIN_VIEWS = 10_000

# Delen Visningar (Robins beslut 18 nov 2026): medianen av de 10 bästa klippens visningar, på log-skala.
VIEWS_MAX = 30
# Okänt ger en fjärdedel, inte halva: en kampanj utan klipp att räkna på ska få färre poäng än en med bevisat bra
# klipp (Robins ja, 18 nov 2026). Det motsvarar en median på cirka 6 300 för de bästa klippen med skalan 2 000–200 000.
VIEWS_UNKNOWN = VIEWS_MAX / 4
MIN_CLIPS = 5  # färre klipp, på Twitch eller Content Rewards, visar inget mönster (Robins beslut 18 nov 2026)
CAMPAIGN_VIEWS = (2_000, 200_000)  # kampanjens klipp: 0 poäng vid 2 000 eller lägre, full vid 200 000 eller högre
TWITCH_VIEWS = (500, 200_000)  # kanalens Twitch-klipp, 30 dagar: 0 vid 500 eller lägre, full vid 200 000 eller högre
MAX_PAYOUT, PAYOUT_MAX = (100, 1_000), 10  # dollar per klipp: 0 poäng vid 100 eller lägre, full vid 1 000 eller högre
# Robins vikter (nya fas 1, godkända). Summan är 100. Delarna räknar med sina egna maxvärden och _part skalar till
# de här.
PART_MAX = {"views": VIEWS_MAX, "creator": 20, "budget": 8, "budget_size": 4, "proof": 8, "source": 8,
            "minimum": 6, "fresh": 6, "pay": 5, "max_payout": 3, "hassle": 2}

CR_KEY = re.compile(r"cr-[a-z0-9][a-z0-9-]{0,99}")  # kreatörens nyckel utan Twitch: "cr-" plus brandSlug (B20)
CR_VIDEO = "https://cdn.contentrewards.com/"  # bara toppklipp med en mp4 här kan bedömas (B22)
CR_MIN_CLIPS = 3  # så många klipp behövs för en bedömning av kreatören, på Twitch eller Content Rewards (B19)
CREATOR_UNKNOWN = 10  # Robins val 2026-12-06: halva, tills Content Rewards-bedömningen finns överallt
BUDGET_FULL_DAYS = 21  # full poäng för budgetens längd vid 21 dagar kvar (B2)
MIN_BUDGET_DAYS = 3  # färre dagar kvar: bortsorterad, om Robin inte redan har en profil för arrangören (B3)
DEFAULT_SPEND = 34.0  # dollar per dag: medianen av spentPerDayUsd i klipp.db 2026-12-06 (B4)
RECURRING_BONUS = 2  # för en återkommande arrangör, aldrig över delens max (B5)
BUDGET_SWEET = (10_000, 20_000)  # total budget i dollar som ger full poäng för storleken (B6)
BUDGET_SMALL = 1_000  # under det ger storleken 0 poäng
PAY_RANGE = (0.5, 1.0)  # dollar per 1 000 efter avgift: 0 poäng under, full från det högre (B7)
GRADES = {"A": 3, "B": 2, "C": 1}  # briefGrade; NG eller okänd ger 0 (B14)
VAGUE = re.compile(r"\bhigh[- ]quality\b|\bquality content only\b", re.IGNORECASE)
RULES_CHANGED = "rules changed later"  # ClippingAlphas flagga, i rules.flags
RULE_CHANGES_S, MANY_RULE_CHANGES = 14 * 86400, 2  # minst 2 ändringar på 14 dagar ger 0 för regeländringar
LESS_THAN_3_DAYS = "Less than 3 days of budget left."

FACE = re.compile(r"\bface\b|facecam of you|your voice|film yourself|on camera|\bugc\b", re.IGNORECASE)
US = re.compile(r"\bUSA?\b")  # versaler, så att "us" och "status" inte räknas
RICH = re.compile(r"united states|tier ?1", re.IGNORECASE)
LANGUAGES = ("spanish", "german", "french", "portuguese", "italian", "arabic", "hindi", "turkish", "polish",
             "dutch", "russian", "japanese", "korean", "chinese", "mandarin", "indonesian", "vietnamese", "thai",
             "swedish", "norwegian", "danish", "finnish", "romanian", "czech", "hungarian", "greek", "hebrew",
             "tagalog", "filipino", "urdu", "bengali", "malay")
PLATFORM_NAMES = {"tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram"}
NOT_PAID = "Does not pay for views from"  # början på orsaken, landet följer
OTHER_LANGUAGE = re.compile(rf"\b(?:in|language:?)\s+(?:{'|'.join(LANGUAGES)})\b", re.IGNORECASE)


def _time(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _first(*values):
    return next((value for value in values if value is not None), None)


def facts(data: dict) -> dict:
    """Det betyget och webben behöver, ur sökträffen och (om de finns) get_campaign och analytics."""
    s, c, a = data.get("search") or {}, data.get("campaign") or {}, data.get("analytics")
    a_campaign = (a or {}).get("campaign") or {}
    joins = c.get("whereToJoin") or []
    join = next((w for w in joins if w.get("boardSlug") == "content-rewards"), joins[0] if joins else None) or {}
    pay, runway = (a or {}).get("pay"), (a or {}).get("runway") or {}
    drain = c.get("drain") or {}
    rules = ((c.get("rules") or {}).get("checklist")) or []
    # Sökträffen är högst 10 minuter gammal, detaljerna upp till 6 timmar: sökträffen går före.
    left = _first(s.get("budgetLeftUsd"), join.get("budgetLeftUsd"), runway.get("budgetLeftUsd"))
    total = _first(s.get("budgetTotalUsd"), join.get("budgetTotalUsd"), runway.get("budgetTotalUsd"))
    rate = _first(join.get("ratePer1kUsd"), (pay or {}).get("ratePer1kUsd"), s.get("ratePer1kUsd"))
    fee = _first(join.get("boardFee"), (pay or {}).get("boardFeePct"), 0.1)
    return {
        "title": _first(c.get("title"), s.get("title"), a_campaign.get("title")) or "",
        "brand": _first(c.get("brand"), s.get("brand"), a_campaign.get("brand")) or "",
        "state": _first(s.get("state"), c.get("state"), a_campaign.get("state")),
        "type": _first(a_campaign.get("type"), s.get("campaignType"), s.get("type")),
        "platforms": _first(c.get("platforms"), s.get("platforms")) or [],
        "niche": _first(c.get("niche"), s.get("niche")),
        "about": c.get("about") or s.get("about") or "",
        "rules": [(str(r.get("kind") or ""), str(r.get("text") or "")) for r in rules if isinstance(r, dict)],
        "launched": _time(_first(c.get("launchedAt"), s.get("launchedAt"), s.get("newAt"))),
        "rate": rate, "fee": fee,
        "net": _first((c.get("alpha") or {}).get("netPer1kUsd"), s.get("netPer1kUsd")),
        "left": left, "total": total,
        "drain": _time(_first(drain.get("p50"), (runway.get("forecast") or {}).get("p50"), s.get("drainP50"))),
        "stalled": _first(s.get("stalled"), drain.get("stalled"), c.get("stalled"), runway.get("stalled")) is True,
        "open_join": _first(join.get("openJoin"), s.get("openJoin")), "gate": join.get("gateType"),
        "verified": c.get("organizerVerified"),
        "adjustments": None if a is None else ((a.get("alpha") or {}).get("adjustments") or []),
        "fill": next((v.get("verdict") for v in ((a or {}).get("alpha") or {}).get("verdicts") or []
                      if v.get("key") == "fill"), None),
        "pay": pay,
        "pay_model": _first(join.get("payModel"), s.get("payModel")),
        "members_only": _first(c.get("membersOnly"), a_campaign.get("membersOnly"), s.get("membersOnly")),
        "election": _first(c.get("election"), a_campaign.get("election"), s.get("election")),
        "audience": " ".join(str(v) for v in (
            *(c.get(k) for k in ("audience", "audienceLabel", "audienceNote", "region")),
            *(a_campaign.get(k) for k in ("audienceLabel", "audienceNote", "region")),
            *(s.get(k) for k in ("audience", "audienceLabel", "region"))) if v),
        "page_url": _first(c.get("pageUrl"), a_campaign.get("pageUrl"), s.get("pageUrl")),
        "join_url": _first(join.get("joinUrl"), a_campaign.get("joinUrl"), s.get("joinUrl")),
    }


def pay_number(pay: dict | None, key: str) -> float | None:
    """Ett tal ur pay, dollar eller visningar. Bara int och float räknas, inte bool; annat är som om fältet saknas."""
    value = (pay or {}).get(key)
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def min_views(f: dict) -> int | None:
    pay = f["pay"] or {}
    views = pay_number(pay, "minViews")
    if views:
        return int(views)
    minimum = pay_number(pay, "minPayoutUsd")
    if minimum and f["rate"]:
        return math.ceil(1000 * minimum / f["rate"])
    return None


def _days(moment: datetime | None, now: datetime) -> float | None:
    return None if moment is None else (moment - now).total_seconds() / 86400


def _part(key: str, label: str, points: float, most: int, fact: str) -> dict:
    """En del av betyget. points är räknat mot most och skalas här till delens max i PART_MAX, om den finns där."""
    new = PART_MAX.get(key, most)
    return {"key": key, "label": label, "points": round(points * new / most, 1), "max": new, "fact": fact}


def _unknown(key: str, label: str, most: int, why: str = "") -> dict:
    return _part(key, label, most / 2, most, f"Unknown: {why}" if why else "Unknown")


def _number(value: float) -> str:
    return f"{value:,.0f}"


def _money(value: float) -> str:
    """Två decimaler: 1.80."""
    return f"{value:.2f}"


def _cents(value: object) -> float:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else 0


def _platform_rate(geo: dict, country: str, platform: str) -> float:
    """Dollar per 1 000 för landet på plattformen: först en tier med landet, sedan restOfWorld, och när plattformen
    inte finns i geoRates alls payoutModel. Annars 0."""
    def rows(where: list[dict]) -> list[dict]:
        return [row for row in where if row.get("platform") == platform]

    tiers, rest = rows(geo["rates"].get("tiers", [])), rows(geo["rates"].get("restOfWorld", []))
    mine = [tier for tier in tiers if country in (tier.get("countries") or [])]
    found = mine or rest or ([] if tiers else rows(geo.get("payout_model", [])))
    return max((_cents(row.get("rate")) for row in found), default=0) / 100  # landet i flera tiers: det högsta


def _geo_priced(geo: object) -> bool:
    """Kampanjen har pris per land. geo kommer från examples.parse: rates är None eller har tiers och restOfWorld
    som listor med dicts."""
    return isinstance(geo, dict) and geo.get("priced") is True and geo.get("rates") is not None


def _readable(rates: dict) -> bool:
    """geoRates har rader i restOfWorld eller tiers, och varje rate där är ett tal."""
    found = rates.get("restOfWorld", []) + rates.get("tiers", [])
    return bool(found) and all(pay_number(row, "rate") is not None for row in found)


def _country_unknown(geo: dict | None) -> bool:
    """Ingen kampanjsida, sidan gick inte att läsa, eller priserna per land på den gick inte att läsa."""
    return geo is None or (_geo_priced(geo) and not _readable(geo["rates"]))


def _platforms(geo: dict) -> list[str]:
    """Kampanjens plattformar: de i payoutModel, i ordning och en gång var."""
    names = (str(row.get("platform") or "") for row in geo.get("payout_model", []))
    return list(dict.fromkeys(name for name in names if name))


def country_rates(geo: dict | None, country: str) -> dict[str, float] | None:
    """Priset i dollar per 1 000 för landet på varje plattform i payoutModel. None när kampanjen inte har pris per
    land, när sidan inte är läst, eller när priserna per land inte går att läsa (då räknas det vanliga priset)."""
    if not _geo_priced(geo) or not _readable(geo["rates"]):
        return None
    return {platform: _platform_rate(geo, country, platform) for platform in _platforms(geo)} or None


def _country_name(country: str) -> str:
    return COUNTRIES.get(country, country)


def _unpaid(rates: dict[str, float] | None) -> str | None:
    """Plattformarna som inte betalar, som text, när några men inte alla betalar. Annars None."""
    rates = rates or {}
    unpaid = [PLATFORM_NAMES.get(p, p.capitalize()) for p, rate in rates.items() if rate <= 0]
    if not 0 < len(unpaid) < len(rates):
        return None
    return " and ".join([", ".join(unpaid[:-1]), unpaid[-1]] if len(unpaid) > 1 else unpaid)


def _pays_nothing(rates: dict[str, float] | None) -> bool:
    return rates is not None and not any(rate > 0 for rate in rates.values())


def excluded_for_country(excluded: str | None) -> bool:
    """Orsaken är att kampanjen inte betalar för landet. Priserna kan ändras, så sidan läses om ändå."""
    return (excluded or "").startswith(NOT_PAID)


def country_note(data: dict, country: str) -> str | None:
    """För webben: vilka plattformar som inte betalar för landet, när några andra gör det. Annars None."""
    unpaid = _unpaid(country_rates(data.get("geo"), country))
    return unpaid and f"{unpaid} does not pay for views from {_country_name(country)}."


def _pay_part(f: dict, data: dict, cpm_median: float, country: str) -> dict:
    """Betalning efter avgift (B7): 0 under 0,50 dollar per 1 000, linjärt upp till 1 dollar, sedan full poäng. Med
    pris per land: bästa priset i landet. Marknadens median står bara i texten."""
    rates = country_rates(data.get("geo"), country)
    net = _first(f["net"], f["rate"] * (1 - f["fee"]) if f["rate"] is not None else None)
    where = ""
    if rates:
        net, where = max(rates.values()) * (1 - f["fee"]), f" in {_country_name(country)}"
    most = PART_MAX["pay"]
    if net is None:
        return _unknown("pay", "Pay", most)
    fact = f"{_money(net)} dollars per 1,000 after fees{where}, market {_money(cpm_median)}"
    if _country_unknown(data.get("geo")):
        fact += ", country unknown"
    elif unpaid := _unpaid(rates):
        fact += f". {unpaid} does not pay for {_country_name(country)}."
    low, high = PAY_RANGE
    return _part("pay", "Pay", most * min(1.0, max(0.0, (net - low) / (high - low))), most, fact)


def _top_median(views: list[int]) -> tuple[float, int]:
    """Medianen av de högst 10 bästa, och hur många de var."""
    top = sorted(views, reverse=True)[:TOP_CLIPS]
    return statistics.median(top), len(top)


def _log_points(median: float, low: int, high: int, most: int = VIEWS_MAX) -> float:
    if median <= low:
        return 0.0
    return min(most, most * math.log(median / low) / math.log(high / low))


def _views_part(data: dict) -> dict:
    """Hur många visningar kampanjens innehåll brukar få: kanalens Twitch-klipp om de är minst 5,
    annars kampanjens klipp på Content Rewards om de är minst 5."""
    twitch, clips = data.get("twitch_views") or [], data.get("clip_views") or []
    if len(twitch) >= MIN_CLIPS:
        median, _ = _top_median(twitch)
        return _part("views", "Views", _log_points(median, *TWITCH_VIEWS), VIEWS_MAX,
                     f"Twitch: median {_number(median)} views for the channel's best clips, 30 days")
    if len(clips) >= MIN_CLIPS:
        median, count = _top_median(clips)
        return _part("views", "Views", _log_points(median, *CAMPAIGN_VIEWS), VIEWS_MAX,
                     f"Median {_number(median)} views for the campaign's {count} best clips")
    have = f"{len(twitch)} Twitch clips and {len(clips)} campaign clips, at least {MIN_CLIPS} needed"
    why = have if twitch or clips else "no clips to count on yet"
    return _part("views", "Views", VIEWS_UNKNOWN, VIEWS_MAX, f"Unknown: {why}")


def _max_payout_part(pay: dict | None) -> dict:
    """Hur mycket ett klipp högst kan ge (maxPayoutUsd), på log-skala. Utan tak: full poäng."""
    if pay is None:  # analytics är inte hämtad
        return _unknown("max_payout", "Max payout per clip", PAYOUT_MAX)
    cap = pay_number(pay, "maxPayoutUsd")
    points = PAYOUT_MAX if cap is None else _log_points(cap, *MAX_PAYOUT, PAYOUT_MAX)
    fact = "No cap per clip" if cap is None else f"At most {_number(cap)} dollars per clip"
    return _part("max_payout", "Max payout per clip", points, PAYOUT_MAX, fact)


def _fresh_part(f: dict, drain_days: float | None, now: datetime) -> dict:
    """Färskhet och konkurrens. Antal klippare finns inte i ClippingAlpha."""
    if f["launched"] is None:
        return _unknown("fresh", "Freshness and competition", 25)
    age = (now - f["launched"]).total_seconds() / 3600
    if age < 48:
        points = 25.0
    elif age <= 21 * 24:
        points = 25 - 20 * (age - 48) / (21 * 24 - 48)
    elif age <= 30 * 24:
        points = 5 * (30 * 24 - age) / (9 * 24)
    else:
        points = 0.0
    minus = {"Fast": 10, "Fair": 5}.get(f["fill"], 0)
    if drain_days is not None:
        minus = max(minus, 10 if drain_days < 3 else 5 if drain_days < 7 else 0)
    fact = f"{age / 24:.0f} days since start" if age >= 48 else f"{age:.0f} hours since start"
    if minus:
        fact += ", the budget is running out fast"
    return _part("fresh", "Freshness and competition", max(0.0, points - minus), 25, fact)


def _minimum_unknown(f: dict, views: int | None) -> bool:
    """analytics saknas, eller det finns en minsta utbetalning i dollar men inget pris att räkna visningar med."""
    if f["pay"] is None:
        return True
    return views is None and bool(pay_number(f["pay"], "minPayoutUsd")) and not f["rate"]


def _minimum_part(f: dict, views: int | None, median: float, assumed: bool) -> dict:
    """Chans att nå minimum: Robins median mot visningarna som krävs för betalning. assumed: medianen är appens
    förval, eftersom Robin har för få inlägg med siffror."""
    label = "Chance to reach the minimum"
    if _minimum_unknown(f, views):
        return _unknown("minimum", label, 20)
    if views is None:
        return _part("minimum", label, 20, 20, "No minimum payout")
    ratio = views / max(median, 1)
    points = 20 if ratio <= 1 else 0 if ratio >= 5 else 20 * (1 - math.log(ratio) / math.log(5))
    yours = f"assumed to be {_number(median)}, too few posts to know" if assumed else _number(median)
    return _part("minimum", label, points, 20, f"{_number(views)} views for payment, your median is {yours}")


def _budget_days(f: dict, drain_days: float | None, spend: float) -> tuple[float | None, bool]:
    """Dagar kvar och om de kommer från prognosen. Utan prognos: dollar kvar delat med hur fort kampanjer brukar
    förbrukas (B4)."""
    if drain_days is not None:
        return max(drain_days, 0), True
    if f["left"] is not None and spend > 0:
        return max(f["left"], 0) / spend, False
    return None, False


def _budget_part(f: dict, days: float | None, forecast: bool, spend: float, recurring: bool) -> dict:
    """Budgeten räcker (B2, B5): log-kurva med full poäng vid 21 dagar, och bonus för en återkommande arrangör."""
    label, most = "Budget lasts", PART_MAX["budget"]
    if days is None:
        part = _unknown("budget", label, most)
    else:
        points = most * min(1.0, math.log1p(days) / math.log1p(BUDGET_FULL_DAYS))
        fact = (f"Lasts about {days:.0f} more days" if forecast else
                f"No forecast, {_number(f['left'])} dollars left, about {days:.0f} days at {_money(spend)} dollars a day")
        part = _part("budget", label, points, most, fact)
    if recurring:
        part.update(points=min(most, round(part["points"] + RECURRING_BONUS, 1)),
                    fact=f"{part['fact']}, recurring organizer")
    return part


def _budget_size_part(total: float | None) -> dict:
    """Budgetens storlek (B6): 0 under 1 000 dollar, log-skala upp till 10 000, full till 20 000, sedan en poäng
    mindre per tiodubbling, men aldrig under tre fjärdedelar."""
    label, most = "Budget size", PART_MAX["budget_size"]
    if total is None:
        return _unknown("budget_size", label, most)
    low, high = BUDGET_SWEET
    if total < BUDGET_SMALL:
        points = 0.0
    elif total < low:
        points = most * math.log(total / BUDGET_SMALL) / math.log(low / BUDGET_SMALL)
    elif total <= high:
        points = most
    else:
        points = max(0.75 * most, most - math.log10(total / high))
    return _part("budget_size", label, points, most, f"{_number(total)} dollars in total")


def _assessed(moment: datetime | None, now: datetime) -> str:
    if moment is None:
        return "assessed"
    days = max(0, int((now - moment).total_seconds() // 86400))
    return "assessed today" if days == 0 else f"assessed {days} day{'s' * (days != 1)} ago"


def cr_video_clips(top_clips: object) -> list[dict]:
    """Kampanjens toppklipp på Content Rewards som har en mp4 på cdn.contentrewards.com."""
    return [clip for clip in (top_clips if isinstance(top_clips, list) else [])
            if isinstance(clip, dict) and isinstance(clip.get("video_url"), str)
            and clip["video_url"].startswith(CR_VIDEO)]


def creator_sources(data: dict) -> list[dict]:
    """Källorna för delen Kreatören i Robins ordning (B24): kanalens Twitch-klipp, moment ur kreatörens Twitch-VOD:er
    och YouTube-videor, sedan kampanjens toppklipp på Content Rewards. Moment och toppklipp bara med minst
    CR_MIN_CLIPS klipp."""
    sources: list[dict] = [{"source": "twitch", "login": data["twitch_login"]}] if data.get("twitch_login") else []
    moments = data.get("creator_moments") if isinstance(data.get("creator_moments"), dict) else {}
    for name, clips in (("twitch_vod", moments.get("twitch_vod")), ("youtube", moments.get("youtube")),
                        ("content_rewards", cr_video_clips(data.get("top_clips")))):
        if isinstance(clips, list) and len(clips) >= CR_MIN_CLIPS:
            sources.append({"source": name, "clips": clips})
    return sources


SOURCE_NAMES = {"twitch_vod": "Twitch VOD moments", "youtube": "YouTube moments",
                "content_rewards": "Content Rewards clips"}  # annars Twitch, också för rader från före kolumnen source


def _creator_part(data: dict, creator: dict | None, now: datetime) -> dict:
    """Kreatören (B8, B13): Robins rättelse vinner, annars Claudes bedömning, annars okänt med halva."""
    most = PART_MAX["creator"]
    creator = creator or {}
    details: list[dict]
    if creator.get("override") is not None:
        points, fact, details = creator["override"], "Set by you", []
    elif creator.get("points") is not None:
        points, details = creator["points"], creator.get("questions") or []
        source = SOURCE_NAMES.get(creator.get("source") or "", "Twitch clips")
        fact = f"From {creator.get('clips') or 0} {source}, {_assessed(_time(creator.get('assessed_at')), now)}"
    else:
        known = bool(creator_sources(data))
        why = "not assessed yet" if known else "no Twitch clips, creator videos or Content Rewards clips"
        points, fact, details = CREATOR_UNKNOWN, f"Unknown: {why}", []
    return {**_part("creator", "Creator", min(max(points, 0), most), most, fact), "details": details}


def rule_changes(history: list | None, now: datetime) -> int:
    """Hur många gånger reglerna har ändrats de senaste 14 dagarna. Första raden är ingen ändring (B18)."""
    rows = [row for row in history or [] if isinstance(row, dict)][1:]
    return sum(1 for row in rows
               if (moment := _time(row.get("at"))) is not None and (now - moment).total_seconds() <= RULE_CHANGES_S)


def _experience_part(experience: dict) -> dict | None:
    """Robins egen erfarenhet av arrangören (B15). None när det inte finns någon."""
    label = "Reliability"
    if experience.get("banned"):
        return _part("proof", label, 0, 10, "You were banned by this organizer")
    paid, rejected, unpaid = (int(experience.get(key) or 0) for key in ("paid", "rejected", "unpaid"))
    if not paid + rejected + unpaid:
        return None
    return _part("proof", label, 10 * paid / (paid + rejected + unpaid), 10,
                 f"Your posts: {paid} paid, {rejected} rejected, {unpaid} unpaid")


def _proof_part(f: dict, data: dict, texts: str, experience: dict | None, now: datetime) -> dict:
    """Pålitlighet (B14): på skalan 10, skalad till 8. Utbetalning 5 (verifierad 2, betalat nyligen 2, inte
    stillastående 1), tydlighet 3 (briefGrade minus 1 för vaga krav) och regeländringar 2. Robins erfarenhet (B15)
    ersätter allt när han är avstängd eller har minst ett inlägg hos arrangören. Okänd när ClippingAlpha varken säger
    om arrangören är verifierad eller ger några justeringar."""
    if experience and (own := _experience_part(experience)):
        return own
    if f["verified"] is None and f["adjustments"] is None:
        return _unknown("proof", "Reliability", 10)
    paid = any(x.get("key") == "payout" and re.search(r"24 hours|7 days", str(x.get("label")))
               for x in f["adjustments"] or [])
    rules = (data.get("campaign") or {}).get("rules") or {}
    grade = str(rules.get("briefGrade") or "").upper()
    vague = bool(VAGUE.search(texts))
    clarity = max(0, GRADES.get(grade, 0) - vague)
    flags = rules.get("flags") or []
    changed = (any(RULES_CHANGED in str(flag).lower() for flag in flags if flag)
               or rule_changes(data.get("rules_history"), now) >= MANY_RULE_CHANGES)
    points = 2 * bool(f["verified"]) + 2 * paid + (not f["stalled"]) + clarity + 2 * (not changed)
    said = [text for text, yes in (
        ("verified organizer", f["verified"]), ("paid out recently", paid),
        (f"brief grade {grade}", grade in GRADES), ("vague requirements", vague), ("rules changed", changed)) if yes]
    return _part("proof", "Reliability", points, 10, ", ".join(said) or "No payout visible")


def organizer_flag(experience: dict | None) -> str | None:
    """Flaggan för en arrangör (B16): Robin är avstängd, eller har nekade eller obetalda inlägg. Annars None."""
    experience = experience or {}
    if experience.get("banned"):
        return "You were banned by this organizer."
    rejected, unpaid = int(experience.get("rejected") or 0), int(experience.get("unpaid") or 0)
    if rejected or unpaid:
        return f"{rejected} rejected and {unpaid} unpaid posts with this organizer."
    return None


def evaluate(data: dict, median: float, cpm_median: float, now: datetime, country: str = DEFAULT_COUNTRY,
             extra: dict | None = None) -> tuple[int, list[dict], str | None]:
    """Betyg 0–100, delarna med förklaring, och orsaken om kampanjen sorteras bort. country är Robins land.
    extra: creator (ur creator.load), organizer (ur organizer.experience), recurring, own_brand, spend_median och
    median_assumed.
    Saknas något räknas det som okänt eller standard."""
    extra = extra or {}
    f = facts(data)
    texts = " ".join([f["about"], *(text for _, text in f["rules"])])
    drain_days = _days(f["drain"], now)
    spend = extra.get("spend_median") or DEFAULT_SPEND
    days, forecast = _budget_days(f, drain_days, spend)
    views = min_views(f)
    # 1. Visningar och 2. Kreatören, 3. Färskhet
    parts = [_views_part(data), _creator_part(data, extra.get("creator"), now), _fresh_part(f, drain_days, now)]

    parts.append(_minimum_part(f, views, median, bool(extra.get("median_assumed"))))  # 4. Chans att nå minimum

    # 5. Källan.
    source = f"{f['title']} {texts}"
    twitch, stream = "twitch" in source.lower(), bool(re.search(r"\bstream", source, re.IGNORECASE))
    other = bool(OTHER_LANGUAGE.search(texts))
    points = 8 * twitch + 4 * stream + 3 * (not other)
    if f["niche"] in ("streams", "gaming"):
        points = max(points, 4)
    said = [word for word, yes in (("Twitch", twitch), ("stream", stream), ("English", not other)) if yes]
    parts.append(_part("source", "Source", points, 15, ", ".join(said) or "Neither Twitch nor stream"))

    # 6. Budgeten räcker och 7. budgetens storlek
    parts.append(_budget_part(f, days, forecast, spend, bool(extra.get("recurring"))))
    parts.append(_budget_size_part(f["total"]))

    # 8. Betalning efter avgift.
    parts.append(_pay_part(f, data, cpm_median, country))

    # 9. Max payout per klipp, direkt efter betalningen.
    parts.append(_max_payout_part(f["pay"]))

    # 10. Pålitlighet.
    parts.append(_proof_part(f, data, texts, extra.get("organizer"), now))

    # 11. Krångel.
    if f["open_join"] is None:
        parts.append(_unknown("hassle", "Hassle", 5))
    else:
        captions = sum(kind in ("caption", "disclosure") for kind, _ in f["rules"])
        is_open = bool(f["open_join"]) and f["gate"] in (None, "none")
        points = max(0, (5 if is_open else 0) - max(0, captions - 3))
        parts.append(_part("hassle", "Hassle", points, 5,
                           f"{'Open to join' if is_open else 'Application required'}, {captions} caption requirements"))

    total = round(sum(part["points"] for part in parts))
    where = " ".join([f["audience"], *(text for _, text in f["rules"])])  # inte about: "US Open" är inget krav
    used = 1 - f["left"] / f["total"] if f["left"] is not None and f["total"] else None
    platforms = {str(p).lower() for p in f["platforms"]}
    reasons = [
        (f["state"] not in (None, "live"), f"The campaign is not running ({f['state']})."),
        (f["pay_model"] == "pot_split", "A pot shared between clippers, not pay per view"),
        (_pays_nothing(country_rates(data.get("geo"), country)), f"{NOT_PAID} {_country_name(country)}"),
        (f["stalled"], "The campaign is stalled on the platform."),
        (used is not None and used >= 0.95, "At least 95 % of the budget is used."),
        (days is not None and days < MIN_BUDGET_DAYS and not extra.get("own_brand"), LESS_THAN_3_DAYS),
        (f["type"] not in (None, "clipping"), f"Not a clipping campaign ({f['type']})."),
        (bool(platforms) and not platforms & {"tiktok", "youtube"}, "Neither TikTok nor YouTube."),
        (bool(FACE.search(texts)), "Requires your face, voice or own filming."),
        (f["members_only"] is True, "Members only."),
        (f["election"] is True, "Valkampanj."),
        (bool(US.search(where) or RICH.search(where)),
         "Requires an audience from the US or other countries."),
        (other, "Requires a language other than English."),
        (views is not None and views > MAX_MIN_VIEWS,
         f"Requires {_number(views or 0)} views for payment (the limit is {_number(MAX_MIN_VIEWS)})."),
    ]
    return total, parts, next((reason for hit, reason in reasons if hit), None)
