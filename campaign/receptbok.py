"""Receptboken: hur ett populärt kortklipp är byggt, så att samma form kan klippas ur kreatörens eget material.

1 till 5 referensklipp (länkar eller filer) läses med rea-video offline, talet tas från appens transkribering
och visningarna från den virala samlingen. Claude gör ett recept per klipp och, med minst 2 klipp, ett gemensamt
koncept. Raden sparas i tabellen recipes i klippdata/klipp.db.

Referensvideorna används bara för analys: allt stort ligger i en tillfällig mapp under work/ som raderas när
analysen är klar, även vid fel. Bara receptet och 3 små miniatyrer per klipp sparas.
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from clipsmith.llm.base import ARC_TYPES

from . import locate, samling, viral
from .ai_engine import KEEP_ENV
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .config import Settings
from .profile import Profile

log = logging.getLogger(__name__)

INSTAGRAM_LOGIN = (
    "Instagram wants a login for this video. Download it yourself and upload the file."
)
LOGIN = re.compile(r"log\s?-?in|cookies", re.IGNORECASE)
STOPPED = "The app stopped during the analysis."
REA_MISSING = 'rea-video is not installed. Run: pip install -e ".[receptbok]"'
REA_FLOOR_S = 1200
REA_S_PER_VIDEO_S = 30  # sett: 129 s för 7,5 s med modellerna på plats; marginal för låg prioritet
UNKNOWN_S = 180  # shortcut: en uppladdad fil har ingen längd före rea-video; antar 3 minuter
MODELS_TIMEOUT_S = 1800  # första gången laddas cirka 225 MB modeller ner (sett: cirka 13 minuter)
MAX_ERROR = 300
# Laddar ner rea-videos modeller till REA_VIDEO_MODELS. Redan nedladdade kontrolleras bara.
PRELOAD = (
    "from rea_video import effects, faces, overlay, stems; "
    "stems.ensure_model(); effects.ensure_model(); overlay.rec_model('en'); faces._ensure_model()"
)
TEXT_KINDS = {"huazi": "pop-up caption"}
HOOK_S = 2.0
MAX_TEXTS = 8
MAX_FRAMES = 6
THUMB_WIDTH = 320
ARCS = [*(arc for arc in ARC_TYPES if arc != "none"), "other"]
PARTS = ("hook", "setup", "tension", "payoff")

TABLE = """CREATE TABLE IF NOT EXISTS recipes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  profile TEXT,
  streamer TEXT,
  genre TEXT,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  step TEXT,
  error TEXT,
  clips TEXT NOT NULL,
  concept TEXT,
  cost_usd REAL NOT NULL DEFAULT 0
)"""


# ---------- tabellen ----------


def _db(settings: Settings) -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.data_dir / "klipp.db", timeout=30)
    db.row_factory = sqlite3.Row
    db.execute(TABLE)
    return db


def _row(row: sqlite3.Row) -> dict:
    recipe = dict(row)
    recipe["clips"] = json.loads(recipe["clips"])
    recipe["concept"] = json.loads(recipe["concept"]) if recipe["concept"] else None
    return recipe


def create(
    settings: Settings, profile: str | None, streamer: str | None, genre: str | None, count: int
) -> dict:
    """En ny rad med status running. Bara en analys körs i taget, så en gammal running-rad är kvar från en app
    som stängdes mitt i: den blir failed."""
    with closing(_db(settings)) as db, db:
        db.execute(
            "UPDATE recipes SET status = 'failed', step = NULL, error = ? WHERE status = 'running'",
            (STOPPED,),
        )
        cur = db.execute(
            "INSERT INTO recipes (created_at, profile, streamer, genre, title, status, step, clips) "
            "VALUES (?, ?, ?, ?, ?, 'running', 'Starting', '[]')",
            (
                datetime.now(UTC).isoformat(),
                profile,
                streamer,
                genre,
                f"Analysing {count} clip{'s' if count != 1 else ''}",
            ),
        )
        rid = cur.lastrowid
    recipe = get(settings, int(rid or 0))
    assert recipe is not None
    return recipe


def get(settings: Settings, rid: int) -> dict | None:
    with closing(_db(settings)) as db:
        row = db.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
    return _row(row) if row else None


def list_recipes(
    settings: Settings, profile: str | None = None, genre: str | None = None
) -> list[dict]:
    """Nyast först. Utan filter: alla."""
    query, args = "SELECT * FROM recipes WHERE 1 = 1", []
    for column, value in (("profile", profile), ("genre", genre)):
        if value:
            query += f" AND {column} = ?"
            args.append(value)
    with closing(_db(settings)) as db:
        return [_row(row) for row in db.execute(query + " ORDER BY id DESC", args)]


def _update(settings: Settings, rid: int, **fields: Any) -> None:
    for key in ("clips", "concept"):
        if key in fields and fields[key] is not None:
            fields[key] = json.dumps(fields[key], ensure_ascii=False)
    with closing(_db(settings)) as db, db:
        db.execute(
            f"UPDATE recipes SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
            [*fields.values(), rid],
        )


# ---------- mätningen ----------


def _texts(breakdown: dict, timeline: dict) -> list[dict[str, Any]]:
    """Text i bild med tider, högst 8: ur timeline.json, annars packaging.text_cues."""
    cues = (timeline or {}).get("text") or (breakdown.get("packaging") or {}).get("text_cues") or []
    found: list[dict[str, Any]] = [
        {"start": float(c["t0"]), "end": float(c["t1"]), "text": str(c["text"])}
        for c in cues
        if c.get("text") and not c.get("part_of_picture")
    ]
    return sorted(found, key=lambda t: t["start"])[:MAX_TEXTS]


def measure(breakdown: dict, timeline: dict) -> dict:
    """Det rea-video mäter, så att Claude inte gissar det: längd, klipprytm, text i bild och musik."""
    length = float((breakdown.get("source") or {}).get("duration") or 0.0)
    shots = sorted(breakdown.get("shots") or [], key=lambda s: s["start"])
    music = ((breakdown.get("audio") or {}).get("music") or {}).get("present")
    return {
        "length_s": length,
        "cuts_per_min": round((len(shots) - 1) / length * 60, 1) if length and shots else 0.0,
        "first_cut_s": float(shots[1]["start"]) if len(shots) > 1 else None,
        "text_on_screen": _texts(breakdown, timeline),
        "music": bool(music),
    }


# ---------- rea-video ----------


def rea_installed() -> bool:
    return importlib.util.find_spec("rea_video") is not None


def rea_env(settings: Settings) -> dict[str, str]:
    """Miljön till rea-video: bara en vitlista (som claude -p), med 4 trådar och modellerna på work-mappen."""
    env = {k: os.environ[k] for k in (*KEEP_ENV, "PATH") if k in os.environ}
    env["REA_VIDEO_THREADS"] = "4"
    env["REA_VIDEO_HOME"] = os.environ.get("REA_VIDEO_HOME") or str(
        settings.work_dir / "_rea_video" / "home"
    )
    env["REA_VIDEO_MODELS"] = os.environ.get("REA_VIDEO_MODELS") or str(
        settings.work_dir / "_rea_video" / "models"
    )
    return env


def rea_timeout(duration: float) -> int:
    """Sekunder för ett klipp: efter klippets längd, aldrig under golvet."""
    return round(max(REA_FLOOR_S, REA_S_PER_VIDEO_S * (duration or UNKNOWN_S)))


def _python(args: list[str]) -> list[str]:
    return ["nice", "-n", "10", sys.executable, *args]


def _run(cmd: list[str], *, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess:
    """Kör i en egen processgrupp, så att en timeout också stoppar ffmpeg och andra barn till rea-video."""
    with subprocess.Popen(  # nosec B603 — fast kommando, ingen skal
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            took = f"{timeout // 60} minutes" if timeout >= 60 else f"{timeout} seconds"
            raise RuntimeError(f"rea-video took more than {took}.") from error
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _last_line(stderr: str | None) -> str:
    return ((stderr or "").strip().splitlines()[-1:] or ["no message"])[0][:MAX_ERROR]


def load_models(settings: Settings) -> None:
    """Ladda ner rea-videos modeller i ett eget steg med egen timeout, så att första klippets tid inte går åt."""
    done = _run(_python(["-c", PRELOAD]), env=rea_env(settings), timeout=MODELS_TIMEOUT_S)
    if done.returncode != 0:
        raise RuntimeError(f"rea-video's models could not be loaded: {_last_line(done.stderr)}")


def read_video(
    video: Path, out: Path, settings: Settings, timeout: int = REA_FLOOR_S
) -> tuple[dict, dict]:
    """Kör rea-video decompose offline och läs breakdown.json och packaging/timeline.json."""
    cmd = _python(
        [
            "-m",
            "rea_video",
            "decompose",
            str(video),
            "-o",
            str(out),
            "--lang",
            "en",
            "--no-vlm",
            "--ocr-lang",
            "en",
            "--no-asr",
            "--no-survey",
            "--no-moments",
        ]
    )
    done = _run(cmd, env=rea_env(settings), timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError(f"rea-video could not read the video: {_last_line(done.stderr)}")
    timeline = out / "packaging" / "timeline.json"
    return (
        json.loads((out / "breakdown.json").read_text(encoding="utf-8")),
        json.loads(timeline.read_text(encoding="utf-8")) if timeline.exists() else {},
    )


# ---------- virala samlingen ----------


def link_key(url: str) -> str:
    found = viral.TIKTOK_ID.search(url)
    return f"tiktok:{found.group(1)}" if found else samling.normalize(url)


def collection_facts(url: str | None, profile: Profile | None, settings: Settings) -> dict:
    """Visningar, visningar per dag och avvikartal ur kampanjens och den generella samlingen, annars null."""
    empty = {"views": None, "views_per_day": None, "outlier": None}
    if not url:
        return empty
    clips = (viral.load(profile) if profile else []) + viral.load_general(settings.data_dir)
    wanted = link_key(url)
    for clip in clips:
        links = {clip.get(k) for k in ("url", "post_url", "video_url", "id")} - {None, ""}
        if any(link_key(str(link)) == wanted for link in links):
            return {k: clip.get(k) for k in empty}
    return empty


# ---------- bilder ----------


def _shot_frames(breakdown: dict, out: Path) -> list[tuple[float, Path]]:
    """Bildrutorna rea-video sparade: första och sista i varje shot, med tiden."""
    frames = []
    for shot in breakdown.get("shots") or []:
        assets = shot.get("assets") or {}
        for key, at in (("first_frame", shot["start"]), ("last_frame", shot["end"])):
            if assets.get(key) and (out / assets[key]).is_file():
                frames.append((float(at), out / assets[key]))
    return sorted(frames, key=lambda f: f[0])


def pick_frames(breakdown: dict, out: Path) -> list[Path]:
    """Högst 6 bildrutor: först de inom 2 sekunder, sedan jämnt spridda över resten."""
    frames = _shot_frames(breakdown, out)
    early = [p for t, p in frames if t <= HOOK_S][:3]
    rest = [p for t, p in frames if t > HOOK_S]
    room = MAX_FRAMES - len(early)
    if len(rest) > room:
        rest = [rest[round(i * (len(rest) - 1) / max(room - 1, 1))] for i in range(room)]
    return early + rest


def _image(path: Path) -> dict:
    data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def save_thumbs(breakdown: dict, out: Path, folder: Path, clip: int) -> int:
    """3 miniatyrer, 320 px breda: första, mittersta och sista shotens första bildruta. Antalet sparade."""
    from PIL import Image

    firsts = [
        out / s["assets"]["first_frame"]
        for s in breakdown.get("shots") or []
        if (s.get("assets") or {}).get("first_frame")
        and (out / s["assets"]["first_frame"]).is_file()
    ]
    frames = firsts if len(firsts) >= 3 else [p for _, p in _shot_frames(breakdown, out)]
    if not frames:
        return 0
    chosen = list(dict.fromkeys([frames[0], frames[len(frames) // 2], frames[-1]]))
    folder.mkdir(parents=True, exist_ok=True)
    for n, path in enumerate(chosen):
        with Image.open(path) as opened:
            image = opened.convert("RGB").resize(
                (THUMB_WIDTH, round(opened.height * THUMB_WIDTH / opened.width))
            )
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=80)
        (folder / f"{clip}_{n}.jpg").write_bytes(buffer.getvalue())
    return len(chosen)


# ---------- Claude ----------

SYSTEM = (
    "You study how a popular short-form video is built, so that the same shape can be cut from the creator's "
    "own material. Describe the structure, not the footage itself: nothing from this video will be reused. "
    "Use the measured facts as given; do not guess numbers. The hook is the first ~2 seconds: what is seen, "
    "heard and written. parts are in time order and start with the hook. Answer in English."
)

CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "A short name for the recipe, max 8 words."},
        "hook": {
            "type": "object",
            "properties": {
                "visual": {"type": "string"},
                "audio": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["visual", "audio", "text"],
        },
        "moment_type": {
            "type": "string",
            "description": "e.g. big win, reaction, story, fail, prank",
        },
        "arc": {"type": "string", "enum": ARCS},
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "part": {"type": "string", "enum": list(PARTS)},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "what": {"type": "string"},
                },
                "required": ["part", "start", "end", "what"],
            },
        },
        "caption_style": {"type": "string"},
        "music_mood": {"type": "string", "description": "The feel of the music, or none."},
        "cold_open": {
            "type": "boolean",
            "description": "Does it open on a later moment, then go back?",
        },
    },
    "required": [
        "title",
        "hook",
        "moment_type",
        "arc",
        "parts",
        "caption_style",
        "music_mood",
        "cold_open",
    ],
}

CONCEPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": "A short name for the common concept, max 8 words.",
        },
        "common": {"type": "array", "items": {"type": "string"}},
        "varies": {"type": "array", "items": {"type": "string"}},
        "why_popular": {"type": "string"},
    },
    "required": ["title", "common", "varies", "why_popular"],
}


def _clock(seconds: float) -> str:
    return f"{seconds:.1f}s"


def _speech(words: list[dict]) -> str:
    """Talet i rader om cirka 3 sekunder, med starttid."""
    lines: list[str] = []
    start, line = None, []
    for word in words:
        if start is None:
            start = float(word["start"])
        line.append(str(word["word"]).strip())
        if float(word["end"]) - start >= 3:
            lines.append(f"[{_clock(start)}] {' '.join(line)}")
            start, line = None, []
    if line and start is not None:
        lines.append(f"[{_clock(start)}] {' '.join(line)}")
    return "\n".join(lines) or "No speech."


def _energy(breakdown: dict) -> str:
    """Energikurvan (dB var 0,5 s) nedkortad till högst 20 värden."""
    curve = (breakdown.get("audio") or {}).get("energy_curve") or []
    step = max(1, -(-len(curve) // 20))
    return (
        ", ".join(f"{_clock(i * 0.5)}: {round(v)}" for i, v in enumerate(curve) if i % step == 0)
        or "unknown"
    )


def _styles(breakdown: dict) -> str:
    """rea-videos textstilar (sort och utseende), så att Claude inte gissar caption_style."""
    cues = (breakdown.get("packaging") or {}).get("text_cues") or []
    styles = dict.fromkeys(
        f"{TEXT_KINDS.get(c.get('kind'), c.get('kind') or 'text')}: {c['style_zh']}"
        for c in cues
        if c.get("style_zh") and not c.get("part_of_picture")
    )
    return "; ".join(list(styles)[:MAX_TEXTS]) or "unknown"


def _clip_text(source: dict, read: Reading) -> str:
    facts, breakdown = read.facts, read.breakdown
    shots = sorted(breakdown.get("shots") or [], key=lambda s: s["start"])
    texts = "\n".join(
        f"[{_clock(t['start'])}-{_clock(t['end'])}] {t['text']}" for t in facts["text_on_screen"]
    )
    speech = (
        "The speech could not be read, so it is unknown."
        if read.speech_missing
        else _speech(read.words)
    )
    times = ", ".join(f"{_clock(s['start'])}-{_clock(s['end'])}" for s in shots) or "unknown"
    views = source.get("views")
    return (
        f"Title: {source['title'] or 'none'}. Platform: {source['platform']}. "
        f"Views: {views if views is not None else 'unknown'}.\n"
        f"Measured: length {facts['length_s']} s, {len(shots)} shots, {facts['cuts_per_min']} cuts per minute, "
        f"first cut at {facts['first_cut_s'] if facts['first_cut_s'] is not None else 'none'} s, "
        f"music: {'yes' if facts['music'] else 'no'}.\n"
        f"Shot times: {times}.\n"
        f"Loudness (dB): {_energy(breakdown)}.\n"
        f"Speech with times:\n{speech}\n"
        f"Text on screen with times:\n{texts or 'none'}\n"
        f"Text styles: {_styles(breakdown)}.\n"
        "The images are frames in time order; the first ones are from the first 2 seconds."
    )


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _part(part: Any, length: float) -> dict | None:
    """En del inom 0 till length, utan slut före start. Fel form ger None."""
    if not isinstance(part, dict) or part.get("part") not in PARTS:
        return None
    start, end = _num(part.get("start")), _num(part.get("end"))
    if start is None or end is None:
        return None
    start = max(0.0, min(start, length))
    return {
        "part": part["part"],
        "start": start,
        "end": max(start, min(end, length)),
        "what": str(part.get("what") or ""),
    }


def _parts(parts: Any, length: float) -> list[dict]:
    """Hook först från 0, sedan resten i tidsordning, och sista delen till length. Delar med fel form hoppas över."""
    clean = [p for p in (_part(x, length) for x in (parts if isinstance(parts, list) else [])) if p]
    if not clean:
        return []
    hooks = [p for p in clean if p["part"] == "hook"]
    hook = (
        hooks[0]
        if hooks
        else {"part": "hook", "start": 0.0, "end": min(HOOK_S, length), "what": ""}
    )
    hook["start"] = 0.0
    result = [hook, *sorted((p for p in clean if p["part"] != "hook"), key=lambda p: p["start"])]
    result[-1]["end"] = length
    return result


@dataclass
class Job:
    """En analys medan den körs: raden, kampanjen, den tillfälliga mappen och Claude."""

    settings: Settings
    rid: int
    profile: Profile | None
    tmp: Path
    brain: Brain
    total: int

    def update(self, **fields: Any) -> None:
        _update(self.settings, self.rid, **fields)

    def step(self, n: int, text: str) -> None:
        self.update(step=f"Clip {n + 1} of {self.total}: {text}")


@dataclass
class Reading:
    """Det som är läst ur ett klipp: videon, rea-videos mapp och fakta, mätningen och talet (saknas vid fel)."""

    video: Path
    out: Path
    breakdown: dict
    facts: dict
    words: list[dict]
    speech_missing: bool


def _text(answer: dict, key: str) -> str:
    return str(answer.get(key) or "")


def _clip_recipe(answer: dict, source: dict, length: float) -> dict:
    """Claudes svar i ClipRecipe-form, med titeln för receptet."""
    hook = answer.get("hook")
    hook = hook if isinstance(hook, dict) else {}
    return {
        "title": _text(answer, "title") or source["title"],
        "hook": {k: _text(hook, k) for k in ("visual", "audio", "text")},
        "moment_type": _text(answer, "moment_type"),
        "arc": answer["arc"] if answer.get("arc") in ARCS else "other",
        "parts": _parts(answer.get("parts"), length),
        "caption_style": _text(answer, "caption_style"),
        "music_mood": _text(answer, "music_mood"),
        "cold_open": bool(answer.get("cold_open")),
    }


def _ask_clip(job: Job, source: dict, read: Reading) -> dict:
    text = _clip_text(source, read)
    frames = pick_frames(read.breakdown, read.out)
    answer = job.brain.ask(
        purpose="receptbok",
        model=job.settings.review_model,
        system=SYSTEM
        + " The result describes how the clip is built, so the same shape can be cut from the "
        "creator's own material.",
        content=[*(_image(f) for f in frames), {"type": "text", "text": text}],
        schema=CLIP_SCHEMA,
        max_tokens=1500,
    )
    return _clip_recipe(answer, source, read.facts["length_s"])


def _ask_concept(job: Job, clips: list[dict], names: list[str]) -> dict:
    """names är Claudes titel per klipp, i samma ordning som clips."""
    summary = [
        {
            k: c[k]
            for k in (
                "hook",
                "moment_type",
                "arc",
                "parts",
                "length_s",
                "cuts_per_min",
                "text_on_screen",
                "caption_style",
                "music",
                "music_mood",
                "cold_open",
            )
        }
        | {"title": name, "views": c["source"]["views"]}
        for c, name in zip(clips, names, strict=True)
    ]
    return job.brain.ask(
        purpose="receptbok-koncept",
        model=job.settings.review_model,
        system=SYSTEM
        + " Compare these recipes: what all of them share (common), what changes between them "
        "(varies) and what most likely makes them popular (why_popular), as one concept the creator can reuse. "
        "Give 3 to 5 points in common and in varies, each at most 20 words. Name the clips by their "
        "title, never as 'recipe 1' or 'clip 2'.",
        content=[{"type": "text", "text": json.dumps(summary, ensure_ascii=False)}],
        schema=CONCEPT_SCHEMA,
        max_tokens=1000,
    )


# ---------- analysen ----------


def platform(url: str | None) -> str:
    host = (urlparse(url).hostname or "").lower() if url else ""
    for name, part in (
        ("tiktok", "tiktok.com"),
        ("instagram", "instagram.com"),
        ("youtube", "youtu"),
    ):
        if part in host:
            return name
    return "file"


def clean_tmp(settings: Settings, keep: Path) -> None:
    """Radera tillfälliga mappar som en app som stängdes mitt i en analys lämnade kvar. Bara när ingen analys körs."""
    for old in settings.work_dir.glob("receptbok-*"):
        if old != keep:
            shutil.rmtree(old, ignore_errors=True)


def new_tmp(settings: Settings) -> Path:
    """Den tillfälliga mappen för en analys, under work/ (på SSD:n lokalt). analyse raderar den."""
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="receptbok-", dir=settings.work_dir))


def _download(url: str, folder: Path) -> tuple[dict, Path]:
    """Hämta med yt-dlp. Instagram som kräver inloggning ger en text som föreslår uppladdning."""
    folder.mkdir(parents=True, exist_ok=True)
    try:
        info, video = viral._download(url, str(folder))
    except (RuntimeError, ValueError) as error:
        if platform(url) == "instagram" and LOGIN.search(str(error)):
            raise RuntimeError(INSTAGRAM_LOGIN) from error
        raise
    return info, Path(video)


def _fetch(item: dict, folder: Path) -> tuple[dict, Path]:
    """Videon och det hämtningen vet utöver _one: titel och längd. En uppladdad fil finns redan."""
    if item.get("path"):
        return {}, Path(item["path"])
    info, video = _download(item["url"], folder)
    return {"title": _text(info, "title"), "duration_s": float(info.get("duration") or 0.0)}, video


def _words(clip: dict) -> tuple[list[dict], bool]:
    """Klippets ord, och True när transkriberingen gick fel (inte när ingen talar)."""
    try:
        return locate._transcribe_clip(clip), False
    except Exception as error:  # klippet går vidare utan tal; kortet säger det
        log.warning("Receptboken: talet gick inte att läsa (%s)", type(error).__name__)
        return [], True


def _read(job: Job, n: int, source: dict, item: dict) -> Reading:
    """Hämta, läs med rea-video och lyssna. source får hämtningens fakta och samlingens visningar."""
    job.step(n, "downloading")
    fetched, video = _fetch(item, job.tmp / f"clip_{n}")
    source.update(fetched)
    source.update(collection_facts(source["url"], job.profile, job.settings))
    job.step(n, "reading the video")
    out = job.tmp / f"rea_{n}"
    breakdown, timeline = read_video(video, out, job.settings, rea_timeout(source["duration_s"]))
    facts = measure(breakdown, timeline)
    source["duration_s"] = facts["length_s"] or source["duration_s"]
    job.step(n, "listening to the speech")
    clip = {
        "id": source["url"] or source["filename"],
        "path": str(video),
        "duration": facts["length_s"],
    }
    return Reading(video, out, breakdown, facts, *_words(clip))


def _one(job: Job, n: int, item: dict) -> dict:
    """Ett klipp: läs det, fråga Claude och spara miniatyrer. Ger ClipRecipe, med title när det gick."""
    source: dict[str, Any] = {
        "url": item.get("url"),
        "filename": item.get("filename"),
        "title": item.get("filename") or Path(item.get("path") or "").name,
        "platform": platform(item.get("url")),
        "duration_s": 0.0,
        "views": None,
        "views_per_day": None,
        "outlier": None,
        "thumbs": 0,
    }
    try:
        read = _read(job, n, source, item)
        job.step(n, "asking Claude")
        recipe = _ask_clip(job, source, read)
    except BudgetExceeded:
        raise
    except Exception as error:  # ett klipp som inte går att läsa stoppar inte de andra
        log.warning("Receptboken: klipp %s gick inte (%s)", n, type(error).__name__)
        return {"source": source, "error": str(error)[:MAX_ERROR] or type(error).__name__}
    try:
        folder = job.settings.data_dir / "receptbok" / str(job.rid)
        source["thumbs"] = save_thumbs(read.breakdown, read.out, folder, n)
    except Exception as error:  # miniatyrerna är en bonus; receptet är redan betalt
        log.warning("Receptboken: miniatyrer för klipp %s gick inte (%s)", n, type(error).__name__)
    return {
        "source": source,
        "error": None,
        **recipe,
        **read.facts,
        "speech_missing": read.speech_missing,
    }


def _strings(value: Any) -> list[str]:
    """Claudes svar som list[str]: en sträng blir en punkt, en JSON-lista i en sträng läses."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.lstrip().startswith("[") else [value]
        except ValueError:
            value = [value]
    items = value if isinstance(value, list) else []
    return [text for text in (str(v).strip() for v in items) if text]


def _concept(
    job: Job, good: list[dict], names: list[str]
) -> tuple[dict | None, str | None, str | None]:
    """Det gemensamma konceptet: (koncept, titel, fel). Ett fel här behåller klippens recept."""
    job.update(step="Comparing the clips")
    try:
        answer = _ask_concept(job, good, names)
    except BudgetExceeded:
        raise
    except Exception as exc:  # klippens recept står kvar utan koncept
        return None, None, f"The common concept could not be made: {exc}"
    concept = {
        "common": _strings(answer.get("common")),
        "varies": _strings(answer.get("varies")),
        "why_popular": " ".join(_strings(answer.get("why_popular"))),
    }
    return concept, _text(answer, "title") or None, None


def _analyse(job: Job, sources: list[dict], clips: list[dict], cost: list[float]) -> None:
    titles: list[str] = []  # Claudes namn per lyckat klipp; med ett klipp blir det receptets titel
    job.update(step="Getting rea-video ready")
    load_models(job.settings)
    for n, item in enumerate(sources):
        job.brain.last_usd = 0.0
        clip = _one(job, n, item)
        cost[0] += job.brain.last_usd
        titles += [clip.pop("title")] if "title" in clip else []
        clips.append(clip)
        job.update(clips=clips, cost_usd=round(cost[0], 4))
    good = [c for c in clips if c["error"] is None]
    if not good:
        job.update(status="failed", step=None, error="No clip could be analysed.")
        return
    concept, title, error = None, None, None
    if len(good) >= 2:
        job.brain.last_usd = 0.0
        concept, title, error = _concept(job, good, titles)
        cost[0] += job.brain.last_usd
    job.update(
        status="done",
        step=None,
        error=error,
        title=title or titles[0],
        concept=concept,
        cost_usd=round(cost[0], 4),
    )


def analyse(
    settings: Settings,
    rid: int,
    sources: list[dict],
    profile: Profile | None,
    tmp: Path,
    brain: Brain | None = None,
) -> None:
    """Analysen av en rad. sources är {"url": ...} eller {"path": ..., "filename": ...} (filer i tmp).
    tmp raderas alltid. Radens status blir done, eller failed när inget klipp gick eller budgeten tog slut."""
    job = Job(
        settings,
        rid,
        profile,
        tmp,
        brain or Brain(settings, budget_from_settings(settings)),
        len(sources),
    )
    clips: list[dict] = []
    cost = [0.0]
    try:
        _analyse(job, sources, clips, cost)
    except BudgetExceeded as exc:
        job.update(
            status="failed",
            step=None,
            error=f"{exc} Nothing more was analysed.",
            clips=clips,
            cost_usd=round(cost[0], 4),
        )
    except Exception as exc:  # raden får aldrig stå kvar som running
        log.warning("Receptboken %s misslyckades (%s)", rid, type(exc).__name__)
        job.update(status="failed", step=None, error=str(exc) or type(exc).__name__)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
