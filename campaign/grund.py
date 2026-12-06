"""Viral-grunden: vad som gör korta klipp virala, ett gemensamt lager för alla och regler per genre.

Samlingen per genre: Apify hämtar högst FETCH_MAX TikTok-klipp per genre och vecka med genrens hashtags (samling.db,
kolumnen genre). Högst MEASURE_MAX nya klipp mäts per gång med samma mätning som smaken (yt-dlp, taste.measure, videon
raderas). Content Rewards-klipp och egna länkar i klippdata/viral/<kampanj>.json räknas också, märkta med kampanjens
genre. Vid NEEDED mätta klipp gör Haiku högst MAX_RULES regler, var och en med based_on. Grunden sparas i
klippdata/smak/_grund/<genre>.json och .md. KLIPP_GRUND=0 stänger av grunden i urvalet.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from . import samling
from .brain import Brain
from .config import Settings, load_settings
from .profile import GENRES, load_profile

log = logging.getLogger(__name__)

NEEDED = 50  # en genre får regler först vid så många mätta klipp (beslut 17)
MAX_RULES = 8
FETCH_MAX = 30  # Apify-klipp per genre och vecka (beslut 15)
MEASURE_MAX = 10  # nya mätningar per genre och gång (beslut 16)
EVERY_DAYS = 6  # som samlingen: en gång i veckan, även när rundan går lite tidigare
CLIPS_TO_HAIKU = (
    120  # shortcut: de mest visade per dygn går till Haiku; räcker tills samlingen är mycket större
)
COMMON = (
    "Hook the viewer within the first second.",
    "No empty pauses: cut dead air and slow build-up.",
    "Clear subtitles in English that are easy to read.",
    "Show a change from one state to another (underdog to comeback, cocky to fail, calm to chaos, frustration "
    "to breakthrough, expectation to shock): start so the before state shows, and end right after the after state.",
)
LABELS = {"fps": "FPS", "gta": "GTA", "prat": "Talk and reactions", "irl": "IRL and lifestyle"}
HASHTAGS = {
    "fps": ["valorant", "cs2", "fortnite", "apexlegends", "warzone"],
    "gta": ["gta", "gtarp", "gta5", "gtaonline", "nopixel"],
    "prat": ["streamerclips", "twitchclips", "justchatting", "reaction"],
    "irl": ["irl", "irlstream", "vlog", "dayinmylife"],
}
SYSTEM = (
    "You study measurements of viral short vertical clips cut from Twitch streams in one genre. Write at most 8 "
    "short, concrete rules a clipper can follow for this genre: which moments to pick and how to cut them. "
    "Base every rule on the numbers, and list in based_on the measures each rule builds on (for example "
    "length_s, first_cut_s, cuts_per_min, caption_words, hook_text, has_face, words_per_min, views_per_day). "
    "Answer in English."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "rules": {
            "type": "array",
            "maxItems": MAX_RULES,
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "based_on": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "based_on"],
            },
        }
    },
    "required": ["rules"],
}
_lock = threading.Lock()  # två kampanjers rundor med samma genre ska inte båda hämta och betala


def _dir(data_dir: Path) -> Path:
    return data_dir / "smak" / "_grund"


def load(genre: str, data_dir: Path | None = None) -> dict:
    """Den sparade grunden, eller {} när den saknas eller är trasig."""
    path = _dir(data_dir or load_settings().data_dir) / f"{genre}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def rules(genre: str | None, data_dir: Path | None = None) -> list[dict]:
    return list(load(genre, data_dir).get("rules") or []) if genre in GENRES else []


def prompt_text(profile: object, data_dir: Path | None = None) -> str:
    """Grunden för urvalets prompt: det gemensamma lagret och genrens regler när de finns. Tom med KLIPP_GRUND=0."""
    if os.environ.get("KLIPP_GRUND") == "0":
        return ""
    lines = ["Viral base for every short clip:", *(f"- {rule}" for rule in COMMON)]
    genre = getattr(profile, "genre", None)
    found = rules(genre, data_dir)
    if found and genre:
        lines += ["", f"Viral base for {LABELS[genre]} clips:", *(f"- {r['text']}" for r in found)]
    return "\n".join(lines)


def base(genre: str | None, data_dir: Path) -> dict | None:
    """{genre, label, rules} för lärorundan, eller None när genren saknas eller inte har regler."""
    found = rules(genre, data_dir)
    return {"genre": genre, "label": LABELS[genre], "rules": found} if genre and found else None


# ---------- de mätta klippen ----------


def _read_list(path: Path) -> list:
    """En kampanjs virala lista. Tom när filen är trasig."""
    try:
        clips = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return clips if isinstance(clips, list) else []


def _campaign_genre(settings: Settings, name: str) -> str | None:
    try:
        return load_profile(name, settings.profiles_dir).genre
    except (SystemExit, Exception):  # en trasig eller borttagen kampanj har ingen genre
        return None


def _in_genre(clip: object, genre: str, campaign_genre: str | None) -> bool:
    """Ett klipp utan fältet genre (tillagt före fas 2) räknas med kampanjens genre."""
    if not isinstance(clip, dict) or not clip.get("taste"):
        return False
    return (clip["genre"] if "genre" in clip else campaign_genre) == genre


def _viral_clips(settings: Settings, genre: str) -> list[dict]:
    """Mätta Content Rewards-klipp och länkar i kampanjernas listor, märkta med genren."""
    folder = settings.data_dir / "viral"
    paths = [p for p in sorted(folder.glob("*.json")) if not p.stem.startswith("_")]
    return [
        {"source": c.get("source"), "views_per_day": c.get("views_per_day"), **c["taste"]}
        for path, own in ((p, _campaign_genre(settings, p.stem)) for p in paths)
        for c in _read_list(path)
        if _in_genre(c, genre, own)
    ]


def measured(settings: Settings, genre: str) -> list[dict]:
    """Genrens mätta klipp: Apify-klippen i samlingen och kampanjernas egna listor."""
    path = settings.data_dir / "samling.db"
    posts = samling.genre_measured(samling.connect(path), genre) if path.exists() else []
    return posts + _viral_clips(settings, genre)


def status(settings: Settings, genre: str) -> dict:
    """Grundens läge för GET /campaign/genres/{genre}."""
    saved = load(genre, settings.data_dir)
    return {
        "genre": genre,
        "label": LABELS[genre],
        "measured": len(measured(settings, genre)),
        "needed": NEEDED,
        "rules": list(saved.get("rules") or []),
        "updated": saved.get("updated"),
    }


# ---------- veckans uppdatering ----------


def fetch(
    settings: Settings, genre: str, now: datetime, http: httpx.Client | None = None
) -> tuple[str, bool]:
    """Hämta högst FETCH_MAX TikTok-klipp med genrens hashtags, inom Apify-spärren och budgeten. Ger texten och
    False om hämtningen felade."""
    from . import apify
    from .budget import BudgetExceeded, budget_from_settings

    if not settings.apify_token:
        return "Apify skipped: APIFY_TOKEN is not set.", True
    con = samling.connect(settings.data_dir / "samling.db")
    tags = HASHTAGS[genre]
    run_input = {"hashtags": tags, "resultsPerPage": math.ceil(FETCH_MAX / len(tags))}
    with nullcontext(http) if http is not None else httpx.Client() as client:
        try:
            posts, _, _ = samling._run(
                con,
                client,
                settings.apify_token,
                run_input,
                now,
                budget=budget_from_settings(settings),
                purpose=f"apify genre {genre}",
            )
        except (apify.Stopped, BudgetExceeded, httpx.HTTPError) as error:
            return f"Apify not fetched: {error}", False
    for post in posts[:FETCH_MAX]:
        samling.record(con, {**post, "source": samling.GENRE_SOURCE, "genre": genre}, now)
    return f"Apify: {min(len(posts), FETCH_MAX)} clips", True


def measure_new(settings: Settings, genre: str, now: datetime) -> str:
    """Mät högst MEASURE_MAX omätta klipp i genren: ladda ner, taste.measure, radera videon. Ett klipp som inte
    går att mäta prövas inte igen."""
    from . import taste, viral

    con = samling.connect(settings.data_dir / "samling.db")
    done = 0
    for url in samling.genre_unmeasured(con, genre, MEASURE_MAX):
        result = None
        try:
            with tempfile.TemporaryDirectory(prefix="grund-") as tmp:  # videon raderas med mappen
                _, video = viral._download(url, tmp)
                result = taste.measure(video)
            done += 1
        except Exception as error:  # ett klipp som inte går att mäta stoppar inte de andra
            log.warning(
                "Could not measure %s for the %s base (%s)", url, genre, type(error).__name__
            )
        samling.set_taste(con, url, result, now)
    return f"{done} clips measured"


def _rule(rule: object) -> dict | None:
    if not isinstance(rule, dict):
        return None
    text = " ".join(str(rule.get("text") or "").split())
    based = [b for b in rule.get("based_on") or [] if isinstance(b, str)]
    return {"text": text, "based_on": based} if text else None


def _clean_rules(answer: dict) -> list[dict]:
    return [r for r in map(_rule, answer.get("rules") or []) if r][:MAX_RULES]


def _ask(brain: Brain, genre: str, clips: list[dict]) -> list[dict]:
    top = sorted(clips, key=lambda c: -(c.get("views_per_day") or 0))[:CLIPS_TO_HAIKU]
    answer = brain.ask(
        purpose=f"grund {genre}",
        model=brain.settings.review_model,
        system=SYSTEM,
        content=json.dumps({"genre": LABELS[genre], "clips": top}, ensure_ascii=False),
        schema=SCHEMA,
    )
    return _clean_rules(answer)


def _markdown(data: dict) -> str:
    lines = [f"# Viral base: {data['label']}", "", f"Updated {data['updated']}.", ""]
    lines.append(f"{data['measured']} measured clips. Rules come at {data['needed']}.")
    lines += ["", "## Every short clip", "", *(f"- {rule}" for rule in COMMON)]
    if data["rules"]:
        lines += ["", f"## {data['label']}", ""]
        lines += [
            f"- {r['text']} (based on: {', '.join(r['based_on']) or '-'})" for r in data["rules"]
        ]
    return "\n".join(lines) + "\n"


def _save(data_dir: Path, data: dict) -> None:
    folder = _dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for suffix, text in (
        (".json", json.dumps(data, ensure_ascii=False, indent=2)),
        (".md", _markdown(data)),
    ):
        path = folder / f"{data['genre']}{suffix}"
        tmp = path.with_suffix(suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)


def _recent(saved: dict, now: datetime) -> bool:
    try:
        return datetime.fromisoformat(saved["updated"]) > now - timedelta(days=EVERY_DAYS)
    except (KeyError, TypeError, ValueError):
        return False


def _new_rules(
    brain: Brain, genre: str, clips: list[dict], old: list[dict]
) -> tuple[list[dict], str | None]:
    """Haikus regler vid NEEDED mätta klipp, annars de gamla (tomma före NEEDED). Med ett besked när anropet felade."""
    if len(clips) < NEEDED:
        return old, None
    try:
        return _ask(brain, genre, clips), None
    except Exception as error:  # reglerna är en bonus; de gamla gäller tills nästa vecka
        return old, f"rules not updated: {type(error).__name__}"


def refresh(
    settings: Settings,
    genre: str,
    *,
    brain: Brain,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> str:
    """Veckans uppdatering av genrens grund: hämta, mät och vid NEEDED mätta klipp nya regler. Högst en gång per
    EVERY_DAYS dagar. Ett fel i Haiku-anropet behåller de gamla reglerna. Ett fel, även BudgetExceeded, försöks inte
    om i samma runda; updated sparas inte, så nästa runda försöker igen."""
    if genre not in GENRES:
        raise ValueError(f"Unknown genre: {genre}")
    now = now or datetime.now(UTC)
    with _lock:
        saved = load(genre, settings.data_dir)
        if _recent(saved, now):
            return f"The {genre} base was updated {saved['updated']}. Skipped."
        fetched, fetch_ok = fetch(settings, genre, now, http)
        lines = [fetched, measure_new(settings, genre, now)]
        clips = measured(settings, genre)
        found, note = _new_rules(brain, genre, clips, list(saved.get("rules") or []))
        lines += [note] if note else []
        failed = note is not None or not fetch_ok
        data = {
            "genre": genre,
            "label": LABELS[genre],
            "measured": len(clips),
            "needed": NEEDED,
            "rules": found,
            # ett fel ger inget nytt updated, så att nästa runda försöker igen
            "updated": saved.get("updated") if failed else now.isoformat(timespec="seconds"),
        }
        _save(settings.data_dir, data)
    return f"{LABELS[genre]} base: " + "; ".join(lines)


# ---------- länkens genre ----------

SUGGEST_SYSTEM = (
    "You get the title, channel and description of a short gaming or streamer clip. Pick its genre: fps "
    "(shooters like Valorant, CS2, Fortnite, Apex, Warzone), gta (GTA and GTA RP), prat (talk, just chatting "
    "and reactions) or irl (IRL streams, vlogs and lifestyle). Give a short reason in English."
)
SUGGEST_SCHEMA = {
    "type": "object",
    "properties": {"genre": {"type": "string", "enum": list(GENRES)}, "reason": {"type": "string"}},
    "required": ["genre", "reason"],
}


def _fallback(genre: str | None) -> dict:
    return {"genre": genre, "reason": "The campaign's genre." if genre else "No guess."}


def suggest(url: str, fallback: str | None, brain: Brain) -> dict:
    """Haikus genreförslag för en länk, utifrån titel, kanal och beskrivning. Fel ger kampanjens genre."""
    from . import link

    try:
        facts = link.link_facts(url)
        answer = brain.ask(
            purpose="grund genre",
            model=brain.settings.review_model,
            system=SUGGEST_SYSTEM,
            content=json.dumps(
                {k: facts.get(k) for k in ("title", "channel_name", "site")},
                ensure_ascii=False,
            ),
            schema=SUGGEST_SCHEMA,
        )
    except Exception as error:  # förslaget är en hjälp; kampanjens genre är förval
        log.info("No genre suggestion for the link (%s)", type(error).__name__)
        return _fallback(fallback)
    genre = answer.get("genre")
    if genre not in GENRES:
        return _fallback(fallback)
    return {"genre": genre, "reason": str(answer.get("reason") or "")[:200]}
