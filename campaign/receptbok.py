"""Receptboken: hur ett populärt kortklipp är byggt, så att samma form kan klippas ur kreatörens eget material.

1 till 5 referensklipp (länkar eller filer) läses med rea-video offline, talet tas från appens transkribering
och visningarna från den virala samlingen. Claude gör ett recept per klipp och, med minst 2 klipp, ett gemensamt
koncept. Raden sparas i tabellen recipes i klippdata/klipp.db.

Referensvideorna används bara för analys: allt stort ligger i en tillfällig mapp under work/ som raderas när
analysen är klar, även vid fel. Bara receptet och 3 små miniatyrer per klipp sparas.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import shutil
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
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .config import Settings
from .profile import Profile

log = logging.getLogger(__name__)

INSTAGRAM_LOGIN = (
    "Instagram wants a login for this video. Download it yourself and upload the file."
)
REA_TIMEOUT_S = 900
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
            ("The app stopped during the analysis. Start it again.",),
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


def rea_env(settings: Settings) -> dict[str, str]:
    """Miljön till rea-video: utan Claudes nycklar, med 4 trådar och modellerna på work-mappen (SSD:n)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE"))}
    env["REA_VIDEO_THREADS"] = "4"
    env["REA_VIDEO_HOME"] = os.environ.get("REA_VIDEO_HOME") or str(
        settings.work_dir / "_rea_video" / "home"
    )
    env["REA_VIDEO_MODELS"] = os.environ.get("REA_VIDEO_MODELS") or str(
        settings.work_dir / "_rea_video" / "models"
    )
    return env


def read_video(video: Path, out: Path, settings: Settings) -> tuple[dict, dict]:
    """Kör rea-video decompose offline och läs breakdown.json och packaging/timeline.json."""
    cmd = [
        sys.executable,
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
    try:
        done = subprocess.run(
            cmd,
            env=rea_env(settings),
            capture_output=True,
            text=True,
            timeout=REA_TIMEOUT_S,
            preexec_fn=lambda: os.nice(10),
            check=False,
        )  # noqa: PLW1509
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Reading the video took more than 15 minutes.") from error
    if done.returncode != 0:
        last = (done.stderr or "").strip().splitlines()[-1:] or ["no message"]
        raise RuntimeError(f"rea-video could not read the video: {last[0][:300]}")
    timeline = out / "packaging" / "timeline.json"
    return (
        json.loads((out / "breakdown.json").read_text(encoding="utf-8")),
        json.loads(timeline.read_text(encoding="utf-8")) if timeline.exists() else {},
    )


# ---------- virala samlingen ----------


def _key(url: str) -> str:
    found = viral.TIKTOK_ID.search(url)
    return f"tiktok:{found.group(1)}" if found else samling.normalize(url)


def collection_facts(url: str | None, profile: Profile | None, settings: Settings) -> dict:
    """Visningar, visningar per dag och avvikartal ur kampanjens och den generella samlingen, annars null."""
    empty = {"views": None, "views_per_day": None, "outlier": None}
    if not url:
        return empty
    clips = (viral.load(profile) if profile else []) + viral.load_general(settings.data_dir)
    wanted = _key(url)
    for clip in clips:
        links = {clip.get(k) for k in ("url", "post_url", "video_url", "id")} - {None, ""}
        if any(_key(str(link)) == wanted for link in links):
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


def _clip_text(source: dict, facts: dict, breakdown: dict, words: list[dict]) -> str:
    shots = sorted(breakdown.get("shots") or [], key=lambda s: s["start"])
    texts = "\n".join(
        f"[{_clock(t['start'])}-{_clock(t['end'])}] {t['text']}" for t in facts["text_on_screen"]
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
        f"Speech with times:\n{_speech(words)}\n"
        f"Text on screen with times:\n{texts or 'none'}\n"
        "The images are frames in time order; the first ones are from the first 2 seconds."
    )


def _parts(parts: list[dict], length: float) -> list[dict]:
    """I tidsordning, inom 0 till length och täcker hela klippet."""
    clean = sorted(
        (
            {
                "part": p["part"],
                "start": max(0.0, min(float(p["start"]), length)),
                "end": max(0.0, min(float(p["end"]), length)),
                "what": str(p.get("what") or ""),
            }
            for p in parts
            if p.get("part") in PARTS
        ),
        key=lambda p: (p["start"], PARTS.index(p["part"])),
    )
    if clean:
        clean[0]["start"] = 0.0
        clean[-1]["end"] = length
    return clean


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
    """Det som är läst ur ett klipp: videon, rea-videos mapp och fakta, mätningen och talet."""

    video: Path
    out: Path
    breakdown: dict
    facts: dict
    words: list[dict]


def _text(answer: dict, key: str) -> str:
    return str(answer.get(key) or "")


def _clip_recipe(answer: dict, source: dict, length: float) -> dict:
    """Claudes svar i ClipRecipe-form, med titeln för receptet."""
    hook = answer.get("hook") or {}
    return {
        "title": _text(answer, "title") or source["title"],
        "hook": {k: _text(hook, k) for k in ("visual", "audio", "text")},
        "moment_type": _text(answer, "moment_type"),
        "arc": answer["arc"] if answer.get("arc") in ARCS else "other",
        "parts": _parts(answer.get("parts") or [], length),
        "caption_style": _text(answer, "caption_style"),
        "music_mood": _text(answer, "music_mood"),
        "cold_open": bool(answer.get("cold_open")),
    }


def _ask_clip(job: Job, source: dict, read: Reading) -> dict:
    text = _clip_text(source, read.facts, read.breakdown, read.words)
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


def _ask_concept(job: Job, clips: list[dict]) -> dict:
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
        | {"views": c["source"]["views"]}
        for c in clips
    ]
    return job.brain.ask(
        purpose="receptbok-koncept",
        model=job.settings.review_model,
        system=SYSTEM
        + " Compare these recipes: what all of them share (common), what changes between them "
        "(varies) and what most likely makes them popular (why_popular), as one concept the creator can reuse.",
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
        if platform(url) == "instagram":
            raise RuntimeError(INSTAGRAM_LOGIN) from error
        raise
    return info, Path(video)


def _fetch(item: dict, folder: Path) -> tuple[dict, Path]:
    """Källans fakta och videon. En uppladdad fil finns redan; en länk hämtas med yt-dlp."""
    if item.get("path"):
        name = item.get("filename") or Path(item["path"]).name
        return {"url": None, "filename": name, "title": name, "platform": "file"}, Path(
            item["path"]
        )
    url = item["url"]
    info, video = _download(url, folder)
    facts = {
        "url": url,
        "filename": None,
        "title": _text(info, "title"),
        "platform": platform(url),
        "duration_s": float(info.get("duration") or 0.0),
    }
    return facts, video


def _read(job: Job, n: int, source: dict, item: dict) -> Reading:
    """Hämta, läs med rea-video och lyssna. source får hämtningens fakta och samlingens visningar."""
    job.step(n, "downloading")
    fetched, video = _fetch(item, job.tmp / f"clip_{n}")
    source.update(fetched)
    source.update(collection_facts(source["url"], job.profile, job.settings))
    job.step(n, "reading the video")
    out = job.tmp / f"rea_{n}"
    breakdown, timeline = read_video(video, out, job.settings)
    facts = measure(breakdown, timeline)
    source["duration_s"] = facts["length_s"] or source["duration_s"]
    job.step(n, "listening to the speech")
    clip = {
        "id": source["url"] or source["filename"],
        "path": str(video),
        "duration": facts["length_s"],
    }
    return Reading(video, out, breakdown, facts, locate.try_words(clip))


def _one(job: Job, n: int, item: dict) -> dict:
    """Ett klipp: läs det, fråga Claude och spara miniatyrer. Ger ClipRecipe, med title när det gick."""
    source: dict[str, Any] = {
        "url": item.get("url"),
        "filename": item.get("filename"),
        "title": item.get("filename") or "",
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
        folder = job.settings.data_dir / "receptbok" / str(job.rid)
        source["thumbs"] = save_thumbs(read.breakdown, read.out, folder, n)
    except BudgetExceeded:
        raise
    except Exception as error:  # ett klipp som inte går att läsa stoppar inte de andra
        log.warning("Receptboken: klipp %s gick inte (%s)", n, type(error).__name__)
        return {"source": source, "error": str(error) or type(error).__name__}
    return {"source": source, "error": None, **recipe, **read.facts}


def _concept(job: Job, good: list[dict]) -> tuple[dict | None, str | None, str | None]:
    """Det gemensamma konceptet: (koncept, titel, fel). Ett fel här behåller klippens recept."""
    job.update(step="Comparing the clips")
    try:
        answer = _ask_concept(job, good)
    except BudgetExceeded:
        raise
    except Exception as exc:  # klippens recept står kvar utan koncept
        return None, None, f"The common concept could not be made: {exc}"
    concept = {k: answer.get(k) for k in ("common", "varies", "why_popular")}
    return concept, _text(answer, "title") or None, None


def _analyse(job: Job, sources: list[dict], clips: list[dict], cost: list[float]) -> None:
    titles: list[str] = []  # Claudes namn per lyckat klipp; med ett klipp blir det receptets titel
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
        concept, title, error = _concept(job, good)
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
