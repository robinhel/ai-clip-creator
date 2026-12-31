"""Smak ur virala klipp: mät hur klippen är gjorda och spara det som Claude ska använda när den väljer.

measure kör reverse-videos measure.py (campaign/vendor/reverse_video) på en lokal video och behåller bara några
siffror. analyse mäter de största avvikarna i klippdata/viral/<profil>.json (Content Rewards-videor laddas ner
från deras CDN och raderas efter mätningen), jämför med stället i strömmen och ber Haiku om regler. Twitch-klipp
är oredigerade och mäts inte; deras titlar och ord i strömmen visar Haiku vilka ögonblick som blir virala. Resultatet sparas i klippdata/smak/<profil>.json. write_skills gör två Amp-skills av det.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml
from clipsmith.models.transcript import Transcript, Word

from . import locate
from .brain import Brain
from .budget import BudgetExceeded
from .config import load_settings
from .media import need, run

log = logging.getLogger(__name__)

MEASURE = Path(__file__).resolve().parent / "vendor" / "reverse_video" / "measure.py"
SKILLS_DIR = Path(__file__).resolve().parents[1] / ".agents" / "skills"
CDN_HOST = "cdn.contentrewards.com"  # den enda värden som analyse laddar ner från
MOMENT_WORDS = 60  # så många ord ur strömmen per Twitch-klipp till Haiku
HOOK_S = 3.0  # text på bilden före så här många sekunder räknas som hook-text
HOOK_KINDS = ("title", "caption", "text")
# delar av värdnamnet och plattformen de betyder, för källan som Haiku får (youtu täcker youtu.be)
PLATFORMS = {"tiktok": "tiktok", "youtu": "youtube", "instagram": "instagram", "twitch": "twitch"}
TEXT_MAX = 600
EXAMPLES_N = 5  # exempel på virala ögonblick i Claudes val (beslut 9)
EXAMPLE_WORDS = 40  # ord ur strömmen per exempel: exemplen ligger i varje val, så de hålls korta
EXAMPLE_SOURCES = ("content_rewards", "twitch", "link")
MAX_AGE_DAYS = 7  # äldre smak samlas och analyseras om före nästa körning (beslut 7)
RETRY_AFTER = timedelta(hours=24)  # så länge väntar ett nytt försök efter en misslyckad analys
WHY_MAX = 160  # tecken per varför: exemplen ligger i varje val
HOOK_FRAME_S = 1.0  # bilden som Haiku läser rubrikens typsnitt på
MEASURE_MAX = 20  # högst så många klipp mäts per analys: en mätning tar minuter
RETRY_DAYS = 7  # ett klipp vars mätning felade mäts inte igen förrän efter så många dygn
HOOK_SYSTEM = (
    "You see one frame from the start of a short vertical gaming clip. Say which typeface the big "
    "headline text on it uses: sans (sans-serif) or serif. Say none when there is no headline."
)
HOOK_SCHEMA = {
    "type": "object",
    "properties": {"style": {"type": "string", "enum": ["sans", "serif", "none"]}},
    "required": ["style"],
}
# Kampanjer som analyseras just nu. Knappen Analyse och bakgrunden före en körning går båda genom låset.
_busy: set[str] = set()
_busy_lock = threading.Lock()

SYSTEM = (
    "You study measurements of viral gaming clips (short vertical videos cut from Twitch streams). "
    "Write short, concrete rules a clipper can follow: which moments to pick and how to cut them "
    "(length, first cut, hook, captions). Base every rule on the numbers. "
    "The moments are raw, unedited Twitch clips that went viral, with the words said in the stream: "
    "use them for rules about which moments to pick. "
    "Each clip and moment has a source: twitch (a raw clip from the streamer's own Twitch channel), "
    "content_rewards (an edited clip another clipper posted for the campaign) or link (a clip added by hand), "
    "and the platform it was posted on. Name the source and platform correctly: a content_rewards clip on "
    "TikTok is a TikTok clip, not a Twitch clip. "
    "For each item in examples, write in why one short general principle (at most 20 words) for why that "
    "moment worked, which a clipper can use on another stream. Do not quote the words and do not name a title. "
    "Answer in English."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "rules": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
        "summary_en": {"type": "string"},
        "examples": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "why": {"type": "string"}},
                "required": ["n", "why"],
            },
        },
    },
    "required": ["rules", "summary_en", "examples"],
}


def _name(profile) -> str:
    return str(getattr(profile, "name", profile))


def _path(profile, data_dir: Path | None = None) -> Path:
    return (data_dir or load_settings().data_dir) / "smak" / f"{_name(profile)}.json"


def _position(y_pct: float | None) -> str | None:
    if y_pct is None:
        return None
    return "top" if y_pct < 40 else "middle" if y_pct < 60 else "bottom"


def _hook_text(events: list[dict]) -> bool:
    return any(e.get("kind") in HOOK_KINDS and e.get("start", HOOK_S) < HOOK_S for e in events)


def _has_face(faces: dict | None) -> bool | None:
    return None if faces is None else faces.get("on_screen_pct", 0) >= 10


def pick(m: dict) -> dict:
    """Det lilla urvalet ur measures.json som sparas per klipp."""
    shots = m.get("shots") or {}
    captions = (m.get("text") or {}).get("captions") or {}
    return {
        "length_s": (m.get("format") or {}).get("duration"),
        "first_cut_s": shots.get("first_cut_at"),
        "cuts_per_min": shots.get("cuts_per_min"),
        "caption_words": captions.get("words_per_caption_median"),
        "caption_position": _position(captions.get("y_centre_pct")),
        "hook_text": _hook_text(m.get("text_events") or []),
        "has_face": _has_face(m.get("faces")),
        "words_per_min": (m.get("speech") or {}).get("wpm_overall"),
    }


def measure(video_path: Path | str, picker: Callable[[dict], dict] | None = None) -> dict:
    """Kör measure.py på en lokal video. Arbetsmappen (som fetch.py gör den) raderas efteråt.
    picker väljer fälten ur measures.json. Utan picker används pick."""
    video = Path(video_path).resolve()
    with tempfile.TemporaryDirectory(prefix="smak-") as tmp:
        wd = Path(tmp)
        try:
            os.link(video, wd / "video.mp4")
        except OSError:
            shutil.copy2(video, wd / "video.mp4")
        meta = {"source": str(video), "platform": "file", "title": video.stem}
        (wd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        cmd = [
            sys.executable,
            "-I",
            str(MEASURE),
            str(wd),
            "--stems",
            "off",
            "--model",
            load_settings().local_whisper_model,
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("measure.py took more than an hour and was stopped.") from error
        raw = wd / "measures.json"
        if result.returncode or not raw.exists():
            raise RuntimeError(
                f"Measuring the clip failed: {(result.stderr or result.stdout)[-600:]}"
            )
        return (picker or pick)(json.loads(raw.read_text(encoding="utf-8")))


def candidate_payoff(path: Path, start: float | None, end: float | None) -> float | None:
    """Payoffen i ett råklipp som är start–end i VOD:en, i sekunder från råklippets start: mitten (t_center; för
    ett Twitch-klipp är det klippets mitt) av den kandidat i candidates.json som har högst poäng och ligger i
    klippet. None: filen saknas, eller ingen kandidat ligger i klippet."""
    if None in (start, end) or not path.exists():
        return None
    inside = [c for c in json.loads(path.read_text(encoding="utf-8")) if start <= c["t_center"] <= end]
    return max(inside, key=lambda c: c["score"])["t_center"] - start if inside else None


def _payoff(location: dict | None, work_dir: Path) -> float | None:
    """Sekunder in i klippet till det starkaste ögonblicket (clipsmiths kandidater) inom klippet."""
    if not location:
        return None
    path = work_dir / str(location.get("vod_id")) / "candidates.json"
    return candidate_payoff(path, float(location["start_s"]), float(location["end_s"]))


def _mean(values: list) -> float | None:
    values = [float(v) for v in values if v is not None]
    return round(statistics.mean(values), 2) if values else None


def _numbers(clips: list[dict], work_dir: Path) -> dict:
    tastes = [c["taste"] for c in clips]
    hooks = [t["hook_text"] for t in tastes if t.get("hook_text") is not None]
    return {
        "length_s": _mean([t.get("length_s") for t in tastes]),
        "first_cut_s": _mean([t.get("first_cut_s") for t in tastes]),
        "cuts_per_min": _mean([t.get("cuts_per_min") for t in tastes]),
        "caption_words": _mean([t.get("caption_words") for t in tastes]),
        "hook_text_share": round(sum(hooks) / len(hooks), 2) if hooks else None,
        "payoff_s": _mean([_payoff(c.get("location"), work_dir) for c in clips]),
    }


def _measure_missing(clips: list[dict], brain: Brain | None) -> list[dict]:
    """Mät högst MEASURE_MAX klipp som har en CDN-video och inte är mätta, i listans ordning. Returnerar de som
    mättes eller felade nu. Ett klipp som inte går att hämta eller mäta, eller som mättes utan alla fält, får
    measure_failed_at och hoppas över i RETRY_DAYS dygn."""
    now = datetime.now(UTC)
    vods: dict[str, list | None] = {}  # VOD:ens ord, lästa en gång per analys
    done = []
    for clip in [c for c in clips if _needs_measure(c) and not _failed_recently(c, now)][:MEASURE_MAX]:
        try:
            _measure_one(clip, brain, vods)
        except (httpx.HTTPError, RuntimeError, ValueError, OSError) as error:
            log.warning("Could not measure %s (%s): skipped", clip["id"], type(error).__name__)
        if _needs_measure(clip):
            clip["measure_failed_at"] = now.isoformat(timespec="seconds")
        done.append(clip)
    return done


def _failed_recently(clip: dict, now: datetime) -> bool:
    try:
        failed = datetime.fromisoformat(clip["measure_failed_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return failed > now - timedelta(days=RETRY_DAYS)


def _needs_measure(clip: dict) -> bool:
    """CDN-video som inte är mätt, eller mätt före hook-stil och cold open (fälten saknas helt)."""
    fields = (clip.get("taste") or {}).keys()
    complete = clip.get("measured") and {"hook_style", "cold_open"} <= fields
    return not complete and _cdn_url(clip) is not None


def _cdn_url(clip: dict) -> str | None:
    """video_url när den ligger på Content Rewards CDN över https, annars None."""
    url = clip.get("video_url") or ""
    parts = urlparse(url)
    return url if parts.scheme == "https" and parts.hostname == CDN_HOST else None


def _measure_one(clip: dict, brain: Brain | None, vods: dict[str, list | None]) -> None:
    """Ladda ner CDN-videon, mät den och rubrikens typsnitt, leta stället i strömmen och radera videon."""
    with tempfile.TemporaryDirectory(prefix="smak-cdn-") as tmp:  # videon raderas med mappen
        video = Path(tmp) / "video.mp4"
        _download(str(_cdn_url(clip)), video)
        taste = {**measure(video), **_hook_style(video, brain)}
        place = None
        try:
            words = locate.try_words({**clip, "path": str(video)})
            place = locate.try_locate({**clip, "path": str(video)}, words=words)
            taste["cold_open"] = _cold_open(place, words, vods)
        except BudgetExceeded as error:  # utan cold_open mäts klippet om en annan gång (_needs_measure)
            log.warning("Did not listen to %s: %s", clip["id"], error)
    clip["taste"] = taste
    clip["measured"] = True
    if place:
        clip["location"] = place


def _cold_open(place: dict | None, words: list[dict], vods: dict[str, list | None]) -> bool | None:
    """Visar klippet ett senare ställe i strömmen före ett tidigare? None när stället eller VOD:ens transkript
    saknas eller är trasigt, eller klippets ord inte går att hitta i det. vods sparar VOD:ens ord mellan klippen."""
    from . import viral

    if not place:
        return None
    vod_id = str(place.get("vod_id"))
    if vod_id not in vods:
        vods[vod_id] = _vod_words(load_settings().work_dir / vod_id / "transcript.json")
    vod = vods[vod_id]
    if vod is None:
        return None
    heard = [Word(start=w["start"], end=w["end"], word=w["word"], probability=1.0) for w in words]
    pieces = viral.find(heard, vod)
    return viral.cold_open(pieces) if pieces else None


def _vod_words(path: Path) -> list | None:
    """Orden i VOD:ens transkript. None när filen saknas eller är trasig."""
    try:
        return [w for seg in Transcript.from_json(path.read_text(encoding="utf-8")).segments for w in seg.words]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        if path.exists():
            log.warning("Broken VOD transcript %s: %s", path, type(error).__name__)
        return None


def _hook_frame(video: Path, frame: Path) -> None:
    run([need("ffmpeg"), "-y", "-v", "error", "-ss", f"{HOOK_FRAME_S}", "-i", str(video), "-frames:v", "1",
         "-vf", "scale=540:-2", "-q:v", "4", str(frame)])


def _hook_style(video: Path, brain: Brain | None) -> dict:
    """{"hook_style": "sans", "serif" eller None utan rubrik} enligt Haiku på en bild ur videon. {} utan Brain
    eller vid fel, så att klippet mäts om nästa gång. Ett fel stoppar aldrig mätningen."""
    from .viral_analys import MODEL, _image

    if brain is None or not brain.available:
        return {}
    frame = video.with_name("hook.jpg")
    try:
        _hook_frame(video, frame)
        answer = brain.ask(
            purpose="hook-stil",
            model=MODEL,
            system=HOOK_SYSTEM,
            content=[_image(frame), {"type": "text", "text": "Which typeface does the headline use?"}],
            schema=HOOK_SCHEMA,
            max_tokens=50,
        )
    except (Exception, SystemExit) as error:  # SystemExit från need() när ffmpeg saknas
        log.warning("Hook style unknown for %s: %s: %s", video.name, type(error).__name__, error)
        return {}
    style = answer.get("style")
    return {"hook_style": style if style in ("sans", "serif") else None}


def _download(url: str, path: Path) -> None:
    with httpx.stream(
        "GET", url, timeout=120
    ) as response:  # följer inte omdirigeringar till andra värdar
        response.raise_for_status()
        with path.open("wb") as file:
            for chunk in response.iter_bytes():
                file.write(chunk)


def _top(clips: list[dict], top_n: int) -> list[dict]:
    """De top_n största avvikarna, och Content Rewards-klipp utan datum efter dem rangordnade på
    visningar. Mätta egna länkar tas alltid med."""
    top = (_dated(clips) + _undated(clips))[:top_n]
    ids = {c["id"] for c in top}
    return top + [c for c in _measured_links(clips) if c["id"] not in ids]


def _dated(clips: list[dict]) -> list[dict]:
    return sorted((c for c in clips if c.get("outlier") is not None), key=lambda c: -c["outlier"])


def _undated(clips: list[dict]) -> list[dict]:
    """Content Rewards-klipp utan datum med minst viral.MIN_VIEWS visningar, flest visningar först.
    Daterade klipp utan avvikartal ligger under viral.MIN_VIEWS och väljs inte."""
    from . import viral

    undated = [
        c for c in clips
        if c.get("source") == "content_rewards" and _no_date(c) and (c.get("views") or 0) >= viral.MIN_VIEWS
    ]
    return sorted(undated, key=lambda c: -(c.get("views") or 0))


def _no_date(clip: dict) -> bool:
    return not clip.get("posted_at")


def _measured_links(clips: list[dict]) -> list[dict]:
    return [c for c in clips if c.get("source") == "link" and c.get("measured")]


def _moments(clips: list[dict], top_n: int, work_dir: Path) -> list[dict]:
    """De största Twitch-avvikarna: titel, visningar per dag och orden i strömmen när transkriptet finns."""
    twitch = _top([c for c in clips if c.get("source") == "twitch"], top_n)
    return [_moment(c, work_dir) for c in twitch]


def _moment(clip: dict, work_dir: Path) -> dict:
    moment = {"title": clip.get("title"), **_origin(clip), "views_per_day": clip.get("views_per_day")}
    words = _span_words_or_empty(clip.get("location"), work_dir)
    if words:
        moment["words"] = words
    return moment


def _span_words(location: dict | None, work_dir: Path, limit: int = MOMENT_WORDS) -> str:
    """Högst limit ord ur work/<vod>/transcript.json inom klippets tidsspann."""
    if not location:
        return ""
    path = work_dir / str(location.get("vod_id")) / "transcript.json"
    if not path.exists():
        return ""
    transcript = Transcript.from_json(path.read_text(encoding="utf-8"))
    start, end = float(location["start_s"]), float(location["end_s"])
    words = [
        w.word.strip() for seg in transcript.segments for w in seg.words if start <= w.start <= end
    ]
    return " ".join(words[:limit])


def _span_words_or_empty(location: dict | None, work_dir: Path, limit: int = MOMENT_WORDS) -> str:
    """_span_words, men ett trasigt transkript ger "" så att analysen fortsätter. prompts vill ha felet."""
    try:
        return _span_words(location, work_dir, limit)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        log.warning("Broken VOD transcript for %s: %s", (location or {}).get("vod_id"), type(error).__name__)
        return ""


def _origin(clip: dict) -> dict:
    """Källan (twitch, content_rewards eller link) och plattformen ur länkens värdnamn, så att Haiku vet
    var klippet kommer ifrån."""
    host = (urlparse(clip.get("url") or clip.get("id") or "").hostname or "").lower()
    platform = next((name for part, name in PLATFORMS.items() if part in host), "other")
    return {"source": clip.get("source"), "platform": platform}


def _examples(clips: list[dict], work_dir: Path) -> list[dict]:
    """De EXAMPLES_N mest visade klippen som går att lära av: orden i strömmen eller en mätning finns.
    Content Rewards-klipp räknas, inte bara Twitch-klipp, och minst ett Twitch-klipp när ett går att lära av.
    Titeln tas inte med (mot kopiering)."""
    pool = sorted(
        (c for c in clips if c.get("source") in EXAMPLE_SOURCES), key=lambda c: -(c.get("views") or 0)
    )
    rest = iter(pool)
    examples = list(islice(_usable(rest, work_dir), EXAMPLES_N))
    if examples and all(e["source"] != "twitch" for e in examples):
        twitch = next(_usable((c for c in rest if c.get("source") == "twitch"), work_dir), None)
        if twitch:
            examples[-1] = twitch  # i stället för det minst visade
    return examples


def _usable(clips: Iterator[dict], work_dir: Path) -> Iterator[dict]:
    """Exemplen för klippen som går att lära av: orden i strömmen eller en mätning finns."""
    for clip in clips:
        example = _example(clip, work_dir)
        if example["transcript"] or clip.get("taste"):
            yield example


def _example(clip: dict, work_dir: Path) -> dict:
    measured = clip.get("taste") or {}
    location = clip.get("location")
    span = float(location["end_s"]) - float(location["start_s"]) if location else None
    return {
        "id": clip["id"],
        **_origin(clip),
        "views": clip.get("views"),
        "transcript": _span_words_or_empty(location, work_dir, EXAMPLE_WORDS),
        "length_s": measured.get("length_s") or clip.get("duration") or span,
        "hook_text": measured.get("hook_text"),
        "first_cut_s": measured.get("first_cut_s"),
        "payoff_s": _payoff(location, work_dir),
        "why": "",
    }


def _with_whys(examples: list[dict], answer: dict) -> list[dict]:
    """Haikus varför per exempel, efter numret (1 är det första)."""
    whys = {
        item.get("n"): " ".join(str(item.get("why") or "").split())[:WHY_MAX].rstrip()
        for item in answer.get("examples") or []
        if isinstance(item, dict)
    }
    return [{**e, "why": whys.get(n, "")} for n, e in enumerate(examples, 1)]


def _ask(
    brain: Brain, numbers: dict, measured: list[dict], moments: list[dict], examples: list[dict]
) -> dict:
    """Haikus regler och sammanfattning ur siffrorna och Twitch-ögonblicken, och ett varför per exempel."""
    clips = [{"title": c.get("title"), **_origin(c), "outlier": c["outlier"], **c["taste"]} for c in measured]
    shown = [
        {"n": n, **{k: v for k, v in e.items() if k not in ("id", "why")}}
        for n, e in enumerate(examples, 1)
    ]
    content = json.dumps(
        {"average": numbers, "clips": clips, "moments": moments, "examples": shown},
        ensure_ascii=False,
    )
    return brain.ask(
        purpose="smak",
        model=brain.settings.review_model,
        system=SYSTEM,
        content=content,
        schema=SCHEMA,
    )


def analyse(profile, top_n: int = 5, *, brain: Brain) -> dict:
    """_analyse med kampanjens lås. Busy när kampanjen redan analyseras."""
    with _only_one(profile):
        return _analyse(profile, top_n, brain=brain)


def _analyse(profile, top_n: int = 5, *, brain: Brain) -> dict:
    """Bygg smakfilen av de top_n största avvikarna som inte är Twitch-klipp, med de top_n största
    Twitch-avvikarna som ögonblick. Utan mätta klipp blir mätvärdena None och reglerna kommer från
    ögonblicken. Kastar ValueError när varken mätta klipp eller ögonblick finns."""
    from . import viral

    settings = load_settings()
    clips = viral.load(profile)
    measured = _measured_top(profile, clips, top_n, brain)
    moments = _moments(clips, top_n, settings.work_dir)
    if not measured and not moments:
        raise ValueError(
            "None of the top viral clips is measured yet, and there are no Twitch clips."
        )
    numbers = _numbers(measured, settings.work_dir)
    examples = _examples(viral.load(profile), settings.work_dir)  # med mätningarna som gjordes nyss
    answer = _ask(brain, numbers, measured, moments, examples)
    result = {
        "updated": datetime.now(UTC).isoformat(timespec="seconds"),
        "profile": _name(profile),
        "clip_ids": [c["id"] for c in measured],
        "numbers": numbers,
        **_answer(answer),
        "examples": _with_whys(examples, answer),
    }
    _save_taste(profile, result)
    _failed_path(profile, settings.data_dir).unlink(missing_ok=True)
    return result


def _measured_top(profile, clips: list[dict], top_n: int, brain: Brain | None) -> list[dict]:
    """De top_n största avvikarna som inte är Twitch-klipp, mätta om det går. Bara de mätta returneras.
    Övriga Content Rewards-klipp mäts också (flest visningar först), så att lärandet får klipp att jämföra."""
    top = _top([c for c in clips if c.get("source") != "twitch"], top_n)
    ids = {c["id"] for c in top}
    rest = sorted(
        (c for c in clips if c.get("source") == "content_rewards" and c["id"] not in ids),
        key=lambda c: -(c.get("views") or 0),
    )
    done = _measure_missing(top + rest, brain)
    if done:
        _save_measured(profile, done)
    return [c for c in top if c.get("taste")]


def _save_measured(profile, done: list[dict]) -> None:
    """Skriv in mätningen i listan som den ser ut nu: mätningen tar lång tid, och under tiden kan
    collect eller add_link ha sparat en nyare lista."""
    from . import viral

    fields = {
        c["id"]: ({"taste": c["taste"], "measured": True} if c.get("measured") else {})
        | ({"location": c["location"]} if c.get("location") else {})
        | ({"measure_failed_at": c["measure_failed_at"]} if c.get("measure_failed_at") else {})
        for c in done
    }
    with viral.LOCK:
        clips = viral.load(profile)
        for clip in clips:
            clip.update(fields.get(clip["id"], {}))
        viral.save(profile, clips)


def _answer(answer: dict) -> dict:
    return {
        "rules": [str(r) for r in answer.get("rules") or []],
        "summary_en": str(answer.get("summary_en") or ""),
    }


def _save_taste(profile, result: dict) -> None:
    path = _path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    # eget tmp-namn per skrivning: ingen läser en halvskriven smakfil, och två skrivare krockar inte
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Busy(RuntimeError):
    """Kampanjens smak analyseras redan."""


def claim(profile) -> bool:
    """Ta kampanjens lås. False när kampanjen redan analyseras."""
    with _busy_lock:
        if _name(profile) in _busy:
            return False
        _busy.add(_name(profile))
        return True


def release(profile) -> None:
    with _busy_lock:
        _busy.discard(_name(profile))


@contextmanager
def _only_one(profile) -> Iterator[None]:
    if not claim(profile):
        raise Busy("The taste for this campaign is already being analysed. Try again when it is done.")
    try:
        yield
    finally:
        release(profile)


def is_stale(profile, data_dir: Path, days: int = MAX_AGE_DAYS) -> bool:
    """Saknas smakfilen, är den trasig, utan exempel eller äldre än days dagar?"""
    try:
        data = json.loads(_path(profile, data_dir).read_text(encoding="utf-8"))
        return "examples" not in data or datetime.now(UTC) - datetime.fromisoformat(
            data["updated"]
        ) > timedelta(days=days)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # TypeError: tid utan tidszon
        return True


def _failed_path(profile, data_dir: Path) -> Path:
    return _path(profile, data_dir).with_suffix(".failed")


def mark_failed(profile, data_dir: Path, when: datetime | None = None) -> None:
    """Spara tiden för en misslyckad analys, så att nästa försök väntar RETRY_AFTER."""
    path = _failed_path(profile, data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((when or datetime.now(UTC)).isoformat(timespec="seconds"), encoding="utf-8")


def due(profile, data_dir: Path) -> bool:
    """Ska smaken analyseras om? Den är gammal och inget försök har misslyckats de senaste 24 timmarna."""
    if not is_stale(profile, data_dir):
        return False
    try:
        failed = datetime.fromisoformat(_failed_path(profile, data_dir).read_text(encoding="utf-8").strip())
        return datetime.now(UTC) - failed >= RETRY_AFTER
    except (OSError, ValueError, TypeError):  # ingen eller trasig tid: försök
        return True


def refresh(profile, brain: Brain) -> dict:
    """Samla kampanjens virala klipp och analysera dem: ny smakfil med regler och exempel.
    Anroparen håller kampanjens lås (claim), så att knappen Analyse inte analyserar samtidigt."""
    from . import viral

    viral.collect(profile)
    return _analyse(profile, brain=brain)


def load_taste(profile) -> dict | None:
    path = _path(profile)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _number_lines(numbers: dict) -> list[str]:
    labels = {
        "length_s": "length {:g} s",
        "first_cut_s": "first cut at {:g} s",
        "cuts_per_min": "{:g} cuts per minute",
        "caption_words": "{:g} words per caption",
        "hook_text_share": "text hook in first 3 s in {:.0%} of clips",
        "payoff_s": "payoff {:g} s in",
    }
    return [
        label.format(numbers[key]) for key, label in labels.items() if numbers.get(key) is not None
    ]


def taste_text(profile, data_dir: Path) -> str:
    """Smaken som kort engelsk text för Claudes val. Tom sträng utan smakfil eller när den är trasig."""
    try:
        data = json.loads(_path(profile, data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    text = f"Viral clips taste: {data.get('summary_en', '')}".strip()
    typical = ", ".join(_number_lines(data.get("numbers") or {}))
    if typical:
        text += f"\nTypical: {typical}."
    for rule in data.get("rules") or []:
        line = f"\n- {rule}"
        if len(text) + len(line) > TEXT_MAX:
            break
        text += line
    return text[:TEXT_MAX]


def _skill(name: str, description: str, title: str, body: list[str]) -> str:
    front = yaml.safe_dump(
        {"name": name, "description": description}, allow_unicode=True, sort_keys=False
    )
    return f"---\n{front}---\n\n# {title}\n\n" + "\n".join(body) + "\n"


def write_skills(profile, root: Path | None = None) -> list[Path]:
    """Skriv <profil>-moment-scout och <profil>-clip-editor från smakfilen, som standard i repots
    .agents/skills. Kastar ValueError utan smakfil."""
    data = load_taste(profile)
    if not data:
        raise ValueError("The taste file is missing. Run Analyse first.")
    name = _name(profile)
    numbers = data.get("numbers") or {}
    rules = [f"- {r}" for r in data.get("rules") or []]
    summary = data.get("summary_en", "")
    payoff = numbers.get("payoff_s")
    skills = {
        f"{name}-moment-scout": _skill(
            f"{name}-moment-scout",
            f"Picks which moments in {name} streams tend to go viral, learned from measured viral clips. "
            f"Use when choosing moments or candidates for {name} clips.",
            f"Moment scout for {name}",
            [
                summary,
                "",
                f"In viral clips the strongest moment comes about {payoff:g} s after the clip starts."
                if payoff is not None
                else "",
                "",
                "## Rules",
                "",
                *rules,
            ],
        ),
        f"{name}-clip-editor": _skill(
            f"{name}-clip-editor",
            f"Describes how viral {name} clips are cut: length, hook and captions, from measured viral clips. "
            f"Use when cutting, trimming or captioning {name} clips.",
            f"Clip editor for {name}",
            [
                summary,
                "",
                "## Numbers",
                "",
                *(_number_lines_or_missing(numbers)),
                "",
                "## Rules",
                "",
                *rules,
            ],
        ),
    }
    return _write(skills, Path(root or SKILLS_DIR))


def _number_lines_or_missing(numbers: dict) -> list[str]:
    lines = [f"- {line}" for line in _number_lines(numbers)]
    return lines or ["No editing data yet: no edited viral clip has been measured."]


def _write(skills: dict[str, str], root: Path) -> list[Path]:
    paths = []
    for folder, text in skills.items():
        path = root / folder / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        paths.append(path)
    return paths
