"""Delen Kreatören i kampanjbetyget: Claudes bedömning av en kreatör, fyra frågor med 0 till 5 poäng var.

Underlaget är titel, visningar och transkript för kanalens 5 bästa Twitch-klipp de senaste 30 dagarna. Klippen
laddas ner med twitch-dl till en tillfällig mapp och transkriberas med den lokala faster-whisper (ingen kostnad).
Saknar kampanjen Twitch-kanal används i stället kampanjens toppklipp på Content Rewards (B19-B23): mp4-filerna
hämtas direkt från cdn.contentrewards.com, och nyckeln är "cr-" plus arrangörens brandSlug.
Bedömningen sparas per kreatör i 30 dagar i klipp.db. Robins rättelse (override) vinner över Claudes poäng, och en
kreatör med rättelse bedöms inte alls.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
import subprocess  # nosec B404 - twitch-dl körs som modul med en klipplänk från Helix
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any

import httpx
from clipsmith.config.models import TranscribeConfig

from . import content_views
from .brain import Brain
from .budget import budget_from_settings
from .config import Settings
from .local_whisper import _model_path
from .scout_score import CR_KEY, CR_MIN_CLIPS, CR_VIDEO, cr_video_clips

log = logging.getLogger(__name__)

LOGIN = re.compile(r"[a-z0-9_]{1,25}")
# en nyckel är Twitch-login eller "cr-" plus brandSlug; login kan inte ha bindestreck, så de krockar aldrig (B20)
KEY = re.compile(f"{LOGIN.pattern}|{CR_KEY.pattern}")
TWITCH, CONTENT_REWARDS = "twitch", "content_rewards"
TABLE = (
    "CREATE TABLE IF NOT EXISTS scout_creators (login TEXT PRIMARY KEY, points REAL, questions TEXT, "
    "clips INTEGER, assessed_at TEXT, error_at TEXT, override INTEGER, source TEXT)"
)
KEEP_DAYS = 30  # en bedömning gäller så här länge
RETRY_DAYS = 1  # ett fel provas igen tidigast efter ett dygn
CLIPS = 5
MAX_POINTS = 20
WHY_CHARS = 200
# bara klipplänkar från Twitch laddas ner
URLS = ("https://www.twitch.tv/", "https://clips.twitch.tv/")
DOWNLOAD_TIMEOUT_S = 120  # per försök med twitch-dl, och per Content Rewards-fil
MAX_CR_BYTES = 200 * 1024 * 1024  # en större fil från Content Rewards laddas inte ner
ASSESS_LIMIT_S = 15 * 60  # en bedömning får ta högst så här lång tid, sedan sparas ett fel
QUALITIES = ("360", "480", "720", "source")  # minsta kvaliteten först; klipp har ingen ljudkvalitet
WHISPER_MODEL = "small"  # den minsta och snabbaste av de lokala modellerna (config.LOCAL_MODELS)
QUESTIONS = {
    "stories": "Tells stories",
    "experiences": "Has experiences",
    "emotions": "Creates emotions",
    "attention": "Holds attention",
}

SYSTEM = """You judge whether a Twitch streamer makes good material for short vertical clips (TikTok, Shorts, \
Reels). You get the title, the views and the transcript of the channel's best Twitch clips from the last 30 days. \
Answer four questions with 0 to 5 points each and a short reason in English (at most 200 characters):
- stories: Does the streamer tell stories? Talk with a beginning, a middle and an end, not only reactions.
- experiences: Does the streamer have experiences? Varied content, events, IRL, things that happen around them.
- emotions: Does the streamer create emotions? Strong reactions, laughter, anger, shock, and clear arcs of change.
- attention: Does the streamer hold attention? Dense talk, few empty pauses, high energy through the whole clip.
0 means not at all, 5 means very strongly. A transcript can be short or empty when the clip has little talk."""

# B23: Content Rewards-klippen är gjorda av andra klippare, och titeln är klipparens
SYSTEM_CR = SYSTEM.replace(
    "You get the title, the views and the transcript of the channel's best Twitch clips from the last 30 days.",
    "You get the title, the views and the transcript of the best clips in the creator's clipping campaign. Other "
    "clippers made these clips from the creator's content, and the title is the clipper's, not the creator's. "
    "Judge the creator's content, not the editing.",
)

SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "minItems": 4,
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "enum": list(QUESTIONS)},
                    "points": {"type": "integer", "minimum": 0, "maximum": 5},
                    "why": {"type": "string", "maxLength": WHY_CHARS},
                },
                "required": ["key", "points", "why"],
            },
        }
    },
    "required": ["questions"],
}


def _db(settings: Settings) -> contextlib.closing[sqlite3.Connection]:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.data_dir / "klipp.db")
    db.row_factory = sqlite3.Row
    db.execute(TABLE)
    try:  # tabell från före B21; två trådar kan försöka samtidigt
        db.execute("ALTER TABLE scout_creators ADD COLUMN source TEXT")
    except sqlite3.OperationalError as error:
        if "duplicate column" not in str(error):
            raise
    return contextlib.closing(db)


def _rows(settings: Settings) -> dict[str, sqlite3.Row]:
    with _db(settings) as db:
        return {row["login"]: row for row in db.execute("SELECT * FROM scout_creators")}


def load(settings: Settings) -> dict[str, dict]:
    """Alla kreatörer. points är Claudes summa 0-20, None om ingen bedömning finns."""
    return {
        login: {
            "points": row["points"] if row["assessed_at"] else None,
            "questions": json.loads(row["questions"] or "[]"),
            "clips": row["clips"] or 0,
            "assessed_at": row["assessed_at"],
            "override": row["override"],
            "source": row["source"],
        }
        for login, row in _rows(settings).items()
    }


def _check_key(key: object) -> str:
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError(f"Not a Twitch login or a Content Rewards creator: {key!r}")
    return key


def set_override(settings: Settings, login: str, points: int | None) -> None:
    """Robins poäng 0-20 för kreatören (Twitch-login eller cr-nyckel), eller None som tar bort rättelsen."""
    _check_key(login)
    if points is not None and (type(points) is not int or not 0 <= points <= MAX_POINTS):
        raise ValueError(f"The points must be a whole number from 0 to {MAX_POINTS}.")
    with _db(settings) as db, db:
        db.execute(
            "INSERT INTO scout_creators (login, override) VALUES (?, ?) ON CONFLICT(login) "
            "DO UPDATE SET override = excluded.override",
            (login, points),
        )


def _aware(moment: datetime) -> datetime:
    """En tid utan tidszon räknas som UTC, som _time i scout_score."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _older(value: str | None, now: datetime, days: int) -> bool:
    """Saknas tiden, eller är den minst så många dygn gammal?"""
    if value is None:
        return True
    return (_aware(now) - _aware(datetime.fromisoformat(value))).total_seconds() >= days * 86400


def _due(row: sqlite3.Row | None, now: datetime) -> bool:
    """Ska kreatören bedömas: ingen rättelse, ingen färsk bedömning och inget fel det senaste dygnet?"""
    if row is None:
        return True
    return (
        row["override"] is None
        and _older(row["assessed_at"], now, KEEP_DAYS)
        and _older(row["error_at"], now, RETRY_DAYS)
    )


def _valid(candidate: object) -> bool:
    """{"key", "source", "clips"}: Twitch med login som nyckel, eller Content Rewards med cr-nyckel."""
    if not isinstance(candidate, dict) or not isinstance(key := candidate.get("key"), str):
        return False
    if candidate.get("source") == TWITCH:
        return bool(LOGIN.fullmatch(key))
    return candidate.get("source") == CONTENT_REWARDS and bool(CR_KEY.fullmatch(key))


def _next(rows: dict[str, sqlite3.Row], candidates: list[dict], now: datetime) -> dict | None:
    """Den första kreatören som ska bedömas. En trasig rad hoppas över och stoppar inte de andra."""
    for candidate in candidates:
        if not _valid(candidate):
            continue
        try:
            if _due(rows.get(candidate["key"]), now):
                return candidate
        except Exception:
            log.exception("Kreatören: could not read the saved times for %s", candidate["key"])
    return None


def assess_next(settings: Settings, candidates: list[dict], now: datetime) -> str | None:
    """Bedömer högst en kreatör: den första i listan som saknar rättelse, saknar bedömning eller har en äldre än
    30 dagar, och som inte fick fel det senaste dygnet. En kandidat är {"key", "source", "clips"}: source är
    "twitch" (key är login, clips används inte) eller "content_rewards" (key är "cr-" plus brandSlug, clips är
    kampanjens data["top_clips"]). Kastar aldrig: fel loggas och error_at sparas. Returnerar nyckeln som bedömdes,
    annars None (också när försöket gav fel)."""
    try:
        candidate = _next(_rows(settings), candidates, now)
    except Exception:  # trasig databas: scouten ska köra vidare
        log.exception("Kreatören: could not choose the next creator")
        return None
    if candidate is None:
        return None
    login = candidate["key"]
    try:
        return login if _assess(settings, candidate, now) else None
    except (
        Exception
    ) as error:  # Twitch, twitch-dl, whisper, Claude, budget, tiden: provas igen om ett dygn
        log.warning(
            "Kreatören: the assessment of %s failed (%s): %s", login, type(error).__name__, error
        )
        _save_error(settings, login, now)
        return None


def _save_error(settings: Settings, login: str, now: datetime) -> None:
    """Spara felet. Kastar aldrig: en låst databas får inte stoppa scouten."""
    try:
        with _db(settings) as db, db:
            db.execute(
                "INSERT INTO scout_creators (login, error_at) VALUES (?, ?) "
                "ON CONFLICT(login) DO UPDATE SET error_at = excluded.error_at",
                (login, now.isoformat()),
            )
    except Exception:
        log.exception("Kreatören: could not save the error for %s", login)


def _views(value: object) -> int:
    """Visningar som tal. Content Rewards kan ge en sträng, till exempel "12,345" eller "1200.0". Okänt ger 0."""
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (ValueError, OverflowError):
        return 0


def cr_clips(top_clips: object) -> list[dict]:
    """Kampanjens toppklipp med en mp4 på cdn.contentrewards.com, i samma form som Twitch-klippen (url, title,
    view_count). Flest visningar först, högst 5."""
    clips = [
        {
            "url": clip["video_url"],
            "title": clip.get("title") or "",
            "view_count": _views(clip.get("views")),
        }
        for clip in cr_video_clips(top_clips)
    ]
    return sorted(clips, key=lambda clip: clip["view_count"], reverse=True)[:CLIPS]


def _assess(settings: Settings, candidate: dict, now: datetime) -> bool:
    login, source = candidate["key"], candidate["source"]
    if source == CONTENT_REWARDS:
        top, download, system = cr_clips(candidate.get("clips")), _download_cr, SYSTEM_CR
    else:
        clips = content_views.twitch_top_clips(login, now)
        if clips is None:
            raise RuntimeError("the Twitch clips could not be read")
        top = sorted(clips, key=lambda clip: int(clip["view_count"] or 0), reverse=True)[:CLIPS]
        download, system = _download_clip, SYSTEM
    if len(top) < CR_MIN_CLIPS:
        log.info("Kreatören: %s has only %d %s clips", login, len(top), source)
        _save_error(settings, login, now)
        return False
    texts = _texts(settings, login, top, download)
    done = sum(text is not None for text in texts)
    if done < CR_MIN_CLIPS:
        raise RuntimeError(f"only {done} of {len(top)} clips could be downloaded and transcribed")
    content = "\n\n".join(
        f"Clip {n + 1}: {clip['title']}\nViews: {clip['view_count']}\nTranscript: {text}"
        for n, (clip, text) in enumerate(zip(top, texts))
        if text is not None
    )
    answer = Brain(settings, budget_from_settings(settings)).ask(
        purpose="kreatoren",
        model=settings.review_model,
        system=system,
        content=content,
        schema=SCHEMA,
    )
    questions = _questions(answer)
    with _db(settings) as db, db:
        db.execute(
            "INSERT INTO scout_creators (login, points, questions, clips, assessed_at, error_at, source) "
            "VALUES (?, ?, ?, ?, ?, NULL, ?) ON CONFLICT(login) DO UPDATE SET points = excluded.points, "
            "questions = excluded.questions, clips = excluded.clips, assessed_at = excluded.assessed_at, "
            "error_at = NULL, source = excluded.source",
            (
                login,
                float(sum(q["points"] for q in questions)),
                json.dumps(questions),
                done,
                now.isoformat(),
                source,
            ),
        )
    return True


def _texts(settings: Settings, login: str, clips: list[dict], download: Any) -> list[str | None]:
    """Texten för varje klipp, None för ett klipp som inte gick att ladda ner eller transkribera. Whisper-modellen
    laddas en gång. TimeoutError när bedömningen har tagit längre än ASSESS_LIMIT_S."""
    start = monotonic()
    model = _whisper()
    texts: list[str | None] = []
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        for n, clip in enumerate(clips):
            if monotonic() - start > ASSESS_LIMIT_S:
                raise TimeoutError(f"the assessment took more than {ASSESS_LIMIT_S} seconds")
            try:
                texts.append(_transcribe(model, download(clip["url"], Path(tmp) / f"{n}.mp4")))
            except Exception as error:  # ett trasigt klipp fäller inte hela bedömningen
                log.warning(
                    "Kreatören: clip %d of %s was skipped (%s): %s",
                    n + 1,
                    login,
                    type(error).__name__,
                    error,
                )
                texts.append(None)
    return texts


def _questions(answer: dict) -> list[dict]:
    """De fyra frågorna i fast ordning. ValueError när en saknas eller poängen är fel."""
    given = {item["key"]: item for item in answer["questions"]}
    questions = []
    for key, label in QUESTIONS.items():
        points = given[key]["points"] if key in given else None
        if type(points) is not int or not 0 <= points <= 5:
            raise ValueError(f"Claude gave no valid points for {key}")
        questions.append(
            {
                "key": key,
                "label": label,
                "points": points,
                "max": 5,
                "why": str(given[key].get("why") or "")[:WHY_CHARS],
            }
        )
    return questions


def _download_clip(url: str, out: Path) -> Path:
    """Ladda ner ett Twitch-klipp med twitch-dl i den minsta kvaliteten som finns. ValueError för en länk som inte
    går till Twitch."""
    if not isinstance(url, str) or not url.startswith(URLS):
        raise ValueError(f"not a Twitch clip link: {url!r}")
    output = ""
    for quality in QUALITIES:
        result = subprocess.run(  # nosec B603 - fast kommando, url kommer från Helix och är kollad
            [
                sys.executable,
                "-m",
                "twitchdl",
                "download",
                url,
                "--quality",
                quality,
                "--output",
                str(out),
                "--overwrite",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=DOWNLOAD_TIMEOUT_S,
        )
        if result.returncode == 0 and out.exists():
            return out
        output = (result.stdout + result.stderr)[-500:]
    raise RuntimeError(f"twitch-dl could not download {url}: {output}")


def _download_cr(url: str, out: Path) -> Path:
    """Ladda ner en mp4 från Content Rewards, som taste._download. ValueError för en länk som inte går till
    cdn.contentrewards.com. Omdirigeringar följs inte, så filen kan inte hämtas från en annan värd. Högst
    MAX_CR_BYTES och DOWNLOAD_TIMEOUT_S sekunder totalt; en halvfärdig fil tas bort."""
    if not isinstance(url, str) or not url.startswith(CR_VIDEO):
        raise ValueError(f"not a Content Rewards video link: {url!r}")
    start, size = monotonic(), 0
    try:
        with httpx.stream(
            "GET", url, timeout=DOWNLOAD_TIMEOUT_S, follow_redirects=False
        ) as response:
            response.raise_for_status()
            with out.open("wb") as file:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_CR_BYTES:
                        raise RuntimeError(
                            f"the file is too big (over {MAX_CR_BYTES} bytes): {url}"
                        )
                    if monotonic() - start > DOWNLOAD_TIMEOUT_S:
                        raise TimeoutError(f"the download took over {DOWNLOAD_TIMEOUT_S} s: {url}")
                    file.write(chunk)
    except Exception:
        out.unlink(missing_ok=True)
        raise
    return out


def _whisper() -> Any:
    """Den lokala faster-whisper-modellen, laddad en gång per bedömning."""
    from clipsmith.transcription.transcriber import _detect_device
    from faster_whisper import WhisperModel

    return WhisperModel(
        _model_path(WHISPER_MODEL),
        device=_detect_device(),
        compute_type=TranscribeConfig().compute_type,
    )


def _transcribe(model: Any, video: Path) -> str:
    """Klippets text. Språket gissas. Inga tider per ord: bara texten behövs."""
    segments, _ = model.transcribe(str(video), language=None, beam_size=5, vad_filter=True)
    return " ".join(segment.text.strip() for segment in segments)
