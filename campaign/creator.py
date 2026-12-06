"""Delen Kreatören i kampanjbetyget: Claudes bedömning av en Twitch-kreatör, fyra frågor med 0 till 5 poäng var.

Underlaget är titel, visningar och transkript för kanalens 5 bästa Twitch-klipp de senaste 30 dagarna. Klippen
laddas ner med twitch-dl till en tillfällig mapp och transkriberas med den lokala faster-whisper (ingen kostnad).
Bedömningen sparas per kreatör i 30 dagar i klipp.db. Robins rättelse (override) vinner över Claudes poäng.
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
from datetime import datetime
from pathlib import Path

from clipsmith.config.models import TranscribeConfig

from . import content_views
from .brain import Brain
from .budget import budget_from_settings
from .config import Settings
from .local_whisper import transcribe_local

log = logging.getLogger(__name__)

LOGIN = re.compile(r"[a-z0-9_]{1,25}")
TABLE = (
    "CREATE TABLE IF NOT EXISTS scout_creators (login TEXT PRIMARY KEY, points REAL, questions TEXT, "
    "clips INTEGER, assessed_at TEXT, error_at TEXT, override INTEGER, override_at TEXT)"
)
KEEP_DAYS = 30  # en bedömning gäller så här länge
RETRY_DAYS = 1  # ett fel provas igen tidigast efter ett dygn
CLIPS = 5
MIN_CLIPS = 3
MAX_POINTS = 20
WHY_CHARS = 200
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
        }
        for login, row in _rows(settings).items()
    }


def _check_login(login: object) -> str:
    if not isinstance(login, str) or not LOGIN.fullmatch(login):
        raise ValueError(f"Not a Twitch login: {login!r}")
    return login


def set_override(settings: Settings, login: str, points: int | None) -> None:
    """Robins poäng 0-20 för kreatören, eller None som tar bort rättelsen."""
    _check_login(login)
    if points is not None and (type(points) is not int or not 0 <= points <= MAX_POINTS):
        raise ValueError(f"The points must be a whole number from 0 to {MAX_POINTS}.")
    at = datetime.now().astimezone().isoformat(timespec="seconds") if points is not None else None
    with _db(settings) as db, db:
        db.execute(
            "INSERT INTO scout_creators (login, override, override_at) VALUES (?, ?, ?) ON CONFLICT(login) "
            "DO UPDATE SET override = excluded.override, override_at = excluded.override_at",
            (login, points, at),
        )


def _older(value: str | None, now: datetime, days: int) -> bool:
    """Saknas tiden, eller är den minst så många dygn gammal?"""
    return value is None or (now - datetime.fromisoformat(value)).total_seconds() >= days * 86400


def assess_next(settings: Settings, logins: list[str], now: datetime) -> str | None:
    """Bedömer högst en kreatör: den första i listan som saknar bedömning eller har en äldre än 30 dagar, och som
    inte fick fel det senaste dygnet. Kastar aldrig: fel loggas och error_at sparas. Returnerar login som bedömdes,
    annars None (också när försöket gav fel)."""
    try:
        rows = _rows(settings)
        login = next(
            (
                login
                for login in logins
                if isinstance(login, str)
                and LOGIN.fullmatch(login)
                and _older(rows[login]["assessed_at"] if login in rows else None, now, KEEP_DAYS)
                and _older(rows[login]["error_at"] if login in rows else None, now, RETRY_DAYS)
            ),
            None,
        )
    except Exception:  # trasig databas eller tid: scouten ska köra vidare
        log.exception("Kreatören: could not choose the next creator")
        return None
    if login is None:
        return None
    try:
        return login if _assess(settings, login, now) else None
    except (
        Exception
    ) as error:  # Twitch, twitch-dl, whisper, Claude, budget: provas igen om ett dygn
        log.warning(
            "Kreatören: the assessment of %s failed (%s): %s", login, type(error).__name__, error
        )
        _save_error(settings, login, now)
        return None


def _save_error(settings: Settings, login: str, now: datetime) -> None:
    with _db(settings) as db, db:
        db.execute(
            "INSERT INTO scout_creators (login, error_at) VALUES (?, ?) "
            "ON CONFLICT(login) DO UPDATE SET error_at = excluded.error_at",
            (login, now.isoformat()),
        )


def _assess(settings: Settings, login: str, now: datetime) -> bool:
    clips = content_views.twitch_top_clips(login, now)
    if clips is None:
        raise RuntimeError("the Twitch clips could not be read")
    top = sorted(clips, key=lambda clip: int(clip["view_count"] or 0), reverse=True)[:CLIPS]
    if len(top) < MIN_CLIPS:
        log.info("Kreatören: %s has only %d Twitch clips from the last 30 days", login, len(top))
        _save_error(settings, login, now)
        return False
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        texts = [
            _transcribe(_download_clip(clip["url"], Path(tmp) / f"{n}.mp4"))
            for n, clip in enumerate(top)
        ]
    content = "\n\n".join(
        f"Clip {n + 1}: {clip['title']}\nViews: {clip['view_count']}\nTranscript: {text}"
        for n, (clip, text) in enumerate(zip(top, texts))
    )
    answer = Brain(settings, budget_from_settings(settings)).ask(
        purpose="kreatoren",
        model=settings.review_model,
        system=SYSTEM,
        content=content,
        schema=SCHEMA,
    )
    questions = _questions(answer)
    with _db(settings) as db, db:
        db.execute(
            "INSERT INTO scout_creators (login, points, questions, clips, assessed_at, error_at) "
            "VALUES (?, ?, ?, ?, ?, NULL) ON CONFLICT(login) DO UPDATE SET points = excluded.points, "
            "questions = excluded.questions, clips = excluded.clips, assessed_at = excluded.assessed_at, "
            "error_at = NULL",
            (
                login,
                float(sum(q["points"] for q in questions)),
                json.dumps(questions),
                len(top),
                now.isoformat(),
            ),
        )
    return True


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
    """Ladda ner ett Twitch-klipp med twitch-dl i den minsta kvaliteten som finns."""
    output = ""
    for quality in QUALITIES:
        result = subprocess.run(  # nosec B603 - fast kommando, url kommer från Helix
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
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode == 0 and out.exists():
            return out
        output = (result.stdout + result.stderr)[-500:]
    raise RuntimeError(f"twitch-dl could not download {url}: {output}")


def _transcribe(video: Path) -> str:
    """Klippets text med den lokala faster-whisper. Språket gissas."""
    transcript = transcribe_local(
        video,
        video.stem,
        video.with_suffix(".json"),
        TranscribeConfig(),
        model=WHISPER_MODEL,
        language=None,
    )
    return " ".join(segment.text.strip() for segment in transcript.segments)
