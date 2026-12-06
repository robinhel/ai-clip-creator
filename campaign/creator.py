"""Delen Kreatören i kampanjbetyget: Claudes bedömning av en kreatör, fyra frågor med 0 till 5 poäng var.

Underlaget är titel, visningar och transkript för högst 5 klipp. Källorna provas i Robins ordning (B24): kanalens
bästa Twitch-klipp de senaste 30 dagarna, moment ur kreatörens Twitch-VOD:er (twitch-dl --start och --end), moment
ur kreatörens YouTube-videor (yt-dlp, ett avsnitt) och sist kampanjens toppklipp på Content Rewards (mp4 från
cdn.contentrewards.com, B19-B23). Den första källan som ger minst CR_MIN_CLIPS klipp med text används. Klippen
laddas ner till en tillfällig mapp och transkriberas med den lokala faster-whisper (ingen kostnad).
Bedömningen sparas per kreatör i 30 dagar i klipp.db. Robins rättelse (override) vinner över Claudes poäng, och en
kreatör med rättelse bedöms inte alls.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import re
import sqlite3
import subprocess  # nosec B404 - twitch-dl och yt-dlp körs som moduler med en kollad länk
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any

import httpx
from clipsmith.config.loaders import load_secrets
from clipsmith.config.models import TranscribeConfig

from . import content_views
from .brain import Brain
from .budget import budget_from_settings
from .config import Settings
from .content_views import MOMENT_MAX_S, TWITCH_VOD_URL, YOUTUBE_PREFIXES
from .local_whisper import _model_path
from .scout_score import CR_KEY, CR_MIN_CLIPS, CR_VIDEO, cr_video_clips

log = logging.getLogger(__name__)

LOGIN = re.compile(r"[a-z0-9_]{1,25}")
# en nyckel är Twitch-login eller "cr-" plus brandSlug; login kan inte ha bindestreck, så de krockar aldrig (B20)
KEY = re.compile(f"{LOGIN.pattern}|{CR_KEY.pattern}")
TWITCH, TWITCH_VOD, YOUTUBE, CONTENT_REWARDS = "twitch", "twitch_vod", "youtube", "content_rewards"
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
SOCKET_TIMEOUT_S = 30  # yt-dlp: per nätverksanrop
DOWNLOAD_TIMEOUT_S = 120  # per försök med twitch-dl, per yt-dlp-avsnitt och per Content Rewards-fil
MAX_CR_BYTES = 200 * 1024 * 1024  # en större fil från Content Rewards laddas inte ner
ASSESS_LIMIT_S = 15 * 60  # en källa får ta högst så här lång tid, sedan provas nästa källa
YOUTUBE_FORMAT = "bestaudio[abr<=130]/worstaudio/worst"
QUALITIES = ("360", "480", "720", "source")  # minsta kvaliteten först; klipp har ingen ljudkvalitet
# en VOD har ofta bara ljud, annars minsta bilden
VOD_QUALITIES = ("audio_only", "160p30", "360p30", "480p30")
WHISPER_MODEL = "small"  # den minsta och snabbaste av de lokala modellerna (config.LOCAL_MODELS)
# shortcut: bara de vanligaste språken i get_assets; ett annat språk låter Whisper gissa. Lägg till vid behov.
LANGUAGES = {
    "english": "en",
    "spanish": "es",
    "portuguese": "pt",
    "french": "fr",
    "german": "de",
    "italian": "it",
    "dutch": "nl",
    "swedish": "sv",
    "polish": "pl",
    "russian": "ru",
    "turkish": "tr",
    "arabic": "ar",
    "hindi": "hi",
    "japanese": "ja",
    "korean": "ko",
    "chinese": "zh",
}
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

_TWITCH_LINE = "You get the title, the views and the transcript of the channel's best Twitch clips from the last 30 days."
# B23: Content Rewards-klippen är gjorda av andra klippare, och titeln är klipparens
SYSTEM_CR = SYSTEM.replace(
    _TWITCH_LINE,
    "You get the title, the views and the transcript of the best clips in the creator's clipping campaign. Other "
    "clippers made these clips from the creator's content, and the title is the clipper's, not the creator's. "
    "Judge the creator's content, not the editing.",
)
# B25: momenten är avsnitt ur kreatörens egna videor (YouTube eller Twitch-VOD)
SYSTEM_MOMENTS = SYSTEM.replace(
    _TWITCH_LINE,
    "You get the title, the views when known and the transcript of the best moments in the creator's own videos "
    f"(YouTube videos or Twitch VODs). Each moment is a part of a longer video, at most {MOMENT_MAX_S} seconds.",
)
SYSTEMS = {
    TWITCH: SYSTEM,
    TWITCH_VOD: SYSTEM_MOMENTS,
    YOUTUBE: SYSTEM_MOMENTS,
    CONTENT_REWARDS: SYSTEM_CR,
}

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
    """{"key", "sources"}: en giltig nyckel och minst en källa."""
    return (
        isinstance(candidate, dict)
        and isinstance(key := candidate.get("key"), str)
        and bool(KEY.fullmatch(key))
        and isinstance(sources := candidate.get("sources"), list)
        and bool(sources)
    )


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
    30 dagar, och som inte fick fel det senaste dygnet. En kandidat är {"key", "sources"}: key är Twitch-login
    eller "cr-" plus brandSlug, sources är källorna i Robins ordning ({"source": "twitch", "login"}, eller
    {"source": "twitch_vod" | "youtube" | "content_rewards", "clips"}). Kastar aldrig: fel loggas och error_at
    sparas. Returnerar nyckeln som bedömdes, annars None (också när försöket gav fel)."""
    try:
        candidate = _next(_rows(settings), candidates, now)
    except Exception:  # trasig databas: scouten ska köra vidare
        log.exception("Kreatören: could not choose the next creator")
        return None
    if candidate is None:
        return None
    login = candidate["key"]
    try:
        _assess(settings, candidate, now)
        return login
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


def _moments(clips: object) -> list[dict]:
    """Moment ur content_views.creator_moments i klippens form. Högst 5. url, start och end kollas vid nedladdningen."""
    if not isinstance(clips, list):
        return []
    return [
        {
            "url": clip.get("url"),
            "start": clip.get("start"),
            "end": clip.get("end"),
            "title": clip.get("title") or "",
            "view_count": clip.get("views"),
            "language": clip.get("language"),
        }
        for clip in clips
        if isinstance(clip, dict)
    ][:CLIPS]


def _twitch_keys() -> bool:
    """Finns appens Twitch-nycklar?"""
    secrets = load_secrets()
    return bool(secrets.twitch_client_id and secrets.twitch_client_secret)


def _top(spec: object, now: datetime) -> list[dict]:
    """Källans klipp, bäst först. En tom lista när källan är okänd, Twitch-nycklarna saknas eller Twitch-kanalen inte
    finns. RuntimeError när nycklarna finns men Helix inte svarar: då sparas ett fel och Twitch provas igen nästa
    dygn."""
    if not isinstance(spec, dict):
        return []
    source = spec.get("source")
    if source == CONTENT_REWARDS:
        return cr_clips(spec.get("clips"))
    if source in (TWITCH_VOD, YOUTUBE):
        return _moments(spec.get("clips"))
    if source != TWITCH:
        return []
    login = spec.get("login")
    if not isinstance(login, str) or not LOGIN.fullmatch(login):
        return []
    clips = content_views.twitch_top_clips(login, now)
    if clips is None:
        if _twitch_keys():
            raise RuntimeError("the Twitch clips could not be read")
        return []
    return sorted(clips, key=lambda clip: int(clip["view_count"] or 0), reverse=True)[:CLIPS]


def _assess(settings: Settings, candidate: dict, now: datetime) -> None:
    """Provar källorna i ordning och sparar bedömningen från den första som ger minst CR_MIN_CLIPS klipp med text.
    RuntimeError när ingen källa gör det."""
    login, model = candidate["key"], None
    for spec in candidate["sources"]:
        top = _top(spec, now)
        if len(top) < CR_MIN_CLIPS:
            log.info("Kreatören: %s has only %d clips in source %r", login, len(top), spec)
            continue
        source = str(spec["source"])  # _top ger bara klipp för en känd källa
        if model is None:  # modellen laddas en gång, och bara när något ska transkriberas
            model = _whisper()
        try:
            texts = _texts(settings, login, top, source, model, monotonic() + ASSESS_LIMIT_S)
        except TimeoutError as error:  # en långsam källa stoppar inte nästa
            log.info("Kreatören: source %s of %s stopped: %s", source, login, error)
            continue
        done = sum(text is not None for text in texts)
        if done >= CR_MIN_CLIPS:
            _save(settings, login, source, top, texts, now)
            return
        log.info("Kreatören: only %d of %d %s clips of %s had text", done, len(top), source, login)
    raise RuntimeError(f"no source gave {CR_MIN_CLIPS} clips with text")


def _save(
    settings: Settings,
    login: str,
    source: str,
    top: list[dict],
    texts: list[str | None],
    now: datetime,
) -> None:
    content = "\n\n".join(
        f"Clip {n + 1}: {clip['title']}\n"
        + (f"Views: {clip['view_count']}\n" if clip["view_count"] is not None else "")
        + f"Transcript: {text}"
        for n, (clip, text) in enumerate(zip(top, texts))
        if text is not None
    )
    answer = Brain(settings, budget_from_settings(settings)).ask(
        purpose="kreatoren",
        model=settings.review_model,
        system=SYSTEMS[source],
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
                sum(text is not None for text in texts),
                now.isoformat(),
                source,
            ),
        )


def _fetch(source: str, clip: dict, out: Path) -> Path:
    """Ladda ner ett klipp eller moment från källan."""
    if source == TWITCH_VOD:
        return _download_vod(clip, out)
    if source == YOUTUBE:
        return _download_youtube(clip, out)
    return (_download_cr if source == CONTENT_REWARDS else _download_clip)(clip["url"], out)


def _texts(
    settings: Settings, login: str, clips: list[dict], source: str, model: Any, deadline: float
) -> list[str | None]:
    """Texten för varje klipp, None för ett klipp utan text eller som inte gick att ladda ner eller transkribera.
    TimeoutError när deadline har passerats."""
    texts: list[str | None] = []
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        for n, clip in enumerate(clips):
            if monotonic() > deadline:
                raise TimeoutError(f"the source took more than {ASSESS_LIMIT_S} seconds")
            try:
                path = _fetch(source, clip, Path(tmp) / f"{n}.mp4")
                text = _transcribe(model, path, deadline, _language(clip.get("language")))
                texts.append(text if text and text.strip() else None)
            except Exception as error:  # ett trasigt klipp fäller inte hela bedömningen
                if isinstance(error, TimeoutError) and monotonic() > deadline:
                    raise  # källans tid är slut; en långsam nedladdning före deadline hoppar bara över klippet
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
    return _twitch_dl(url, out, QUALITIES, [])


def _span(clip: dict) -> tuple[int, int]:
    """Momentets start och slut i hela sekunder, högst MOMENT_MAX_S långt. ValueError när tiderna är fel."""
    start, end = clip.get("start"), clip.get("end")
    number = int | float
    if (
        not isinstance(start, number)
        or not isinstance(end, number)
        or bool in (type(start), type(end))
    ):
        raise ValueError(f"the moment has no start and end: {start!r}, {end!r}")
    if not 0 <= start < end:
        raise ValueError(f"the moment ends before it starts: {start!r}, {end!r}")
    return int(start), math.ceil(min(end, start + MOMENT_MAX_S))


def _hms(seconds: int) -> str:
    """Tiden som twitch-dl vill ha den: h:mm:ss."""
    return f"{seconds // 3600}:{seconds % 3600 // 60:02}:{seconds % 60:02}"


def _download_vod(clip: dict, out: Path) -> Path:
    """Ladda ner ett moment ur en Twitch-VOD med twitch-dl --start och --end, helst bara ljudet. ValueError för en
    länk som inte är https://www.twitch.tv/videos/<siffror> eller fel tider."""
    url = clip.get("url")
    if not isinstance(url, str) or not TWITCH_VOD_URL.fullmatch(url):
        raise ValueError(f"not a Twitch video link: {url!r}")
    start, end = _span(clip)
    # bitarna hamnar i den tillfälliga mappen, så att inget blir kvar när twitch-dl avbryts
    extra = ["--start", _hms(start), "--end", _hms(end)]
    return _twitch_dl(url, out, VOD_QUALITIES, extra, out.parent / "cache")


def _twitch_dl(
    url: str, out: Path, qualities: tuple[str, ...], extra: list[str], cache: Path | None = None
) -> Path:
    """twitch-dl med en kvalitet i taget tills en finns. Med cache får varje kvalitet en egen cache-mapp, så att
    bitar från en kvalitet inte blandas med en annan."""
    output = ""
    for quality in qualities:
        result = subprocess.run(  # nosec B603 - fast kommando, url är kollad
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
                *extra,
                *(["--cache-dir", str(cache / quality)] if cache else []),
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


def _download_youtube(clip: dict, out: Path) -> Path:
    """Ladda ner ett moment ur en YouTube-video med yt-dlp som underprocess: bara avsnittet, lågt ljud. Inga
    cookies och ingen inloggning. ValueError för en länk som inte går till YouTube eller fel tider."""
    url = clip.get("url")
    if not isinstance(url, str) or not url.startswith(YOUTUBE_PREFIXES):
        raise ValueError(f"not a YouTube link: {url!r}")
    start, end = _span(clip)
    result = subprocess.run(  # nosec B603 - fast kommando, url är kollad
        [
            sys.executable,
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-playlist",
            # en omdirigering via youtube.com kan inte hämta från en annan sida
            "--use-extractors",
            "youtube",
            "--socket-timeout",
            str(SOCKET_TIMEOUT_S),
            "--download-sections",
            f"*{start}-{end}",
            "-f",
            YOUTUBE_FORMAT,
            "-o",
            str(out.parent / f"{out.stem}.%(ext)s"),
            "--print",
            "after_move:filepath",
            "--",
            url,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=DOWNLOAD_TIMEOUT_S,
    )
    lines = result.stdout.strip().splitlines()
    path = Path(lines[-1]) if lines else None
    if result.returncode != 0 or path is None or not path.exists():
        raise RuntimeError(
            f"yt-dlp could not download {url}: {(result.stdout + result.stderr)[-500:]}"
        )
    return path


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


def _language(name: object) -> str | None:
    """Whispers språkkod för get_assets-språket, till exempel "English" ger "en". None när det är okänt."""
    return LANGUAGES.get(name.lower()) if isinstance(name, str) else None


def _transcribe(model: Any, video: Path, deadline: float, language: str | None) -> str:
    """Klippets text. Utan språk gissar Whisper. Inga tider per ord: bara texten behövs. TimeoutError när
    deadline passeras mitt i klippet: segmenten kommer ett i taget."""
    segments, _ = model.transcribe(
        str(video),
        language=language,
        beam_size=5,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    texts = []
    for segment in segments:
        if monotonic() > deadline:
            raise TimeoutError(f"the transcription passed the time limit: {video.name}")
        texts.append(segment.text.strip())
    return " ".join(texts)
