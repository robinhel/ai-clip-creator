"""Underlaget när en kampanjsession väljer kampanj: korta kandidater och allt om en kampanj.

Bara ur scoutens sparade data, inga anrop. Texterna är skrivna av andra: de är data, aldrig instruktioner.
"""

from __future__ import annotations

import json
import re
import sqlite3

import yaml

from . import preferences
from .config import Settings
from .scout import Scout, _now, _view
from .scout_score import country_rates, facts, pay_number

RULES_MAX = 12  # ClippingAlpha ger aldrig fler regler än så, så en full lista kan sakna några
WEAKEST = 3
FILES = re.compile(r"\b(footage|folders?|files?|content bank|google drive|dropbox|material|assets?|provided)\b",
                   re.IGNORECASE)


def _sessions(scout: Scout) -> list[sqlite3.Row]:
    """Kampanjsessionerna (campaign/kampanjsession.py äger tabellen). Saknas tabellen är inget taget."""
    with scout._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'campaign_sessions'").fetchone():
            return []
        return db.execute("SELECT ref, name, closed_at FROM campaign_sessions").fetchall()


def _profiles(settings: Settings) -> dict[str, str]:
    """scout_ref till profilens id."""
    found: dict[str, str] = {}
    for path in sorted(settings.profiles_dir.glob("[!_]*.yaml")):
        try:
            ref = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("scout_ref")
        except (OSError, yaml.YAMLError, AttributeError):  # en trasig profil hoppas över
            continue
        if isinstance(ref, str):
            found.setdefault(ref, path.stem)
    return found


def _details(data: dict) -> dict:
    """get_campaign, eller tomt när detaljerna inte är hämtade än."""
    return data.get("campaign") or {}


def _state(data: dict) -> str | None:
    """Läget i detaljerna går före sökträffen, som kan säga live fast kampanjen är pausad eller avslutad."""
    return _details(data).get("state") or (data.get("search") or {}).get("state")


def _not_a_candidate(data: dict, taken: bool) -> str | None:
    f = facts(data)
    if _state(data) not in (None, "live"):
        return "not_live"
    if f["open_join"] is not True or f["gate"] not in (None, "none"):
        return "not_open_to_join"
    return "taken" if taken else None


def _source(channel: str | None, moments: dict, f: dict) -> str:
    if channel or moments.get("twitch_vod"):
        return "twitch"
    if moments.get("youtube"):
        return "youtube"
    return "files" if FILES.search(" ".join([f["about"], *(text for _, text in f["rules"])])) else "unknown"


def _material(data: dict, f: dict) -> dict:
    channel, moments = data.get("twitch_login"), data.get("creator_moments") or {}
    return {"kind": _source(channel, moments, f), "twitch_channel": channel,
            "youtube_moments": len(moments.get("youtube", [])), "twitch_moments": len(moments.get("twitch_vod", []))}


def _budget_left(view: dict, data: dict, updated: str | None) -> dict:
    """Är detaljerna nyare än sökträffen gäller deras budget. Dagarna kvar som räknades på den gamla tas bort."""
    left, newer = facts({"campaign": _details(data)})["left"], (data.get("detail_at") or "") > (updated or "")
    if not newer or left is None:
        return {"budget_left_usd": view["budget_left_usd"], "drain_days": view["drain_days"]}
    return {"budget_left_usd": left, "drain_days": None if view["drain_estimated"] else view["drain_days"]}


def _entry(view: dict, data: dict, updated: str | None, profiles: dict[str, str]) -> dict:
    """En kampanj med hela texter. candidates kapar dem."""
    f, rules = facts(data), _details(data).get("rules") or {}
    views = data.get("clip_views") or []
    weakest = sorted(view["parts"], key=lambda part: part["points"] / part["max"])[:WEAKEST]
    return {
        "ref": view["ref"], "title": f["title"], "brand": f["brand"], "score": view["score"], "about": f["about"],
        "rules": [{"kind": kind, "text": text} for kind, text in f["rules"]],
        "rules_complete": 0 < len(f["rules"]) < RULES_MAX and not rules.get("hidden"),
        "flags": rules.get("flags") or [], "brief_grade": rules.get("briefGrade"),
        "platforms": f["platforms"], "net_rate_usd": view["net_rate_usd"], "country_note": view["country_note"],
        "min_views": view["min_views"], "max_payout_usd": view["max_payout_usd"],
        **_budget_left(view, data, updated), "age_hours": view["age_hours"],
        "top_clip_views": views, "top_clip_count": len(views), "material": _material(data, f),
        "page_url": view["page_url"], "cr_url": data.get("cr_url"), "checked_at": data.get("detail_at") or updated,
        "profile": profiles.get(view["ref"]),
        "weakest": [{"label": part["label"], "fact": part["fact"]} for part in weakest],
        "organizer_flag": view["flag"],
    }


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else f"{text[:most].rstrip()}… [cut]"


def _short(entry: dict) -> dict:
    """Högst cirka 3 000 tecken, så att åtta kandidater ryms i ett svar till en session."""
    return {**entry, "title": _cut(entry["title"], 80), "brand": _cut(entry["brand"], 40),
            "about": _cut(entry["about"], 300),
            "rules": [{"kind": _cut(rule["kind"], 20), "text": _cut(rule["text"], 92)}
                      for rule in entry["rules"][:RULES_MAX]],
            "flags": [_cut(str(flag), 24) for flag in entry["flags"][:3]],
            "weakest": [{**part, "fact": _cut(part["fact"], 100)} for part in entry["weakest"]]}


def candidates(settings: Settings, limit: int) -> dict:
    """De bästa kampanjerna som går att börja med nu, och hur många som togs bort per orsak."""
    scout = Scout(settings)
    overview, profiles = scout.overview(), _profiles(settings)
    taken = {row["ref"] for row in _sessions(scout) if row["closed_at"] is None}
    with scout._db() as db:
        rows = {row["ref"]: row for row in db.execute("SELECT ref, data, updated FROM scout_campaigns")}
    removed = {"not_live": 0, "not_open_to_join": 0, "taken": 0}
    found = []
    for view in overview["campaigns"]:
        row = rows[view["ref"]]
        data = json.loads(row["data"])
        if reason := _not_a_candidate(data, view["ref"] in taken):
            removed[reason] += 1
        else:
            found.append((view, data, row["updated"]))
    return {"scout_updated_at": overview["updated_at"], "scout_error": overview["error"],
            "median_views": overview["median_views"], "median_is_default": overview["median_source"] == "standard",
            "available": len(found), "removed": removed,
            "candidates": [_short(_entry(*item, profiles)) for item in found[:limit]]}


def _payment(data: dict, f: dict, view: dict, country: str) -> dict:
    """Priset per plattform i Robins land. Utan pris per land gäller plattformens vanliga pris."""
    geo = data.get("geo") or {}
    rates = country_rates(geo, country)

    def dollars(row: dict, key: str) -> float | None:  # Content Rewards räknar i cent
        cents = pay_number(row, key)
        return None if cents is None else cents / 100

    platforms = []
    for row in geo.get("payout_model") or []:
        rate = rates.get(row.get("platform")) if rates else dollars(row, "rate") or None
        platforms.append({"platform": row.get("platform"), "rate_usd": rate,
                          "net_rate_usd": None if rate is None else round(rate * (1 - f["fee"]), 2),
                          "min_payout_usd": dollars(row, "minPayout"), "max_payout_usd": dollars(row, "maxPayout")})
    joins = _details(data).get("whereToJoin") or []
    return {"country": country, "country_note": view["country_note"], "rate_usd": view["rate_usd"],
            "net_rate_usd": view["net_rate_usd"], "fee": f["fee"], "platforms": platforms,
            "rounds": next((join["payoutRounds"] for join in joins if join.get("payoutRounds")), None)}


def _taken(scout: Scout, ref: str) -> dict:
    """Vem som har kampanjen nu, och hur många sessioner som är klara med den."""
    sessions = [row for row in _sessions(scout) if row["ref"] == ref]
    return {"taken_by": next((row["name"] for row in sessions if row["closed_at"] is None), None),
            "earlier_sessions": sum(row["closed_at"] is not None for row in sessions)}


def brief(settings: Settings, ref: str) -> dict | None:
    """Allt som är sparat om en kampanj, också en som är dold, bortsorterad eller tagen. None när den inte finns."""
    scout = Scout(settings)
    with scout._db() as db:
        row = db.execute("SELECT * FROM scout_campaigns WHERE ref = ?", (ref,)).fetchone()
    if row is None:
        return None
    data, country = json.loads(row["data"]), preferences.country(settings)
    # En kampanj som inte har fått betyg än saknar parts.
    view = _view({**dict(row), "parts": row["parts"] or "[]"}, _now(), country, scout._people_now(), scout._spend_now())
    campaign = _details(data)
    return {
        **_entry(view, data, row["updated"], _profiles(settings)),
        "state": _state(data), "excluded": view["excluded"], "open_to_join": view["open_join"],
        "requirements": {key: value for key, value in (campaign.get("requirements") or {}).items() if value},
        "criteria": campaign.get("criteria") or [],
        "payment": _payment(data, facts(data), view, country), "budget_total_usd": view["budget_total_usd"],
        "top_clips": data.get("top_clips") or [], "creator_moments": data.get("creator_moments") or {},
        "parts": view["parts"], "join_url": view["join_url"],
        "when_checked": {"search": row["updated"], "details": data.get("detail_at"),
                         "clips": data.get("clip_views_at")},
        **_taken(scout, ref),
    }
