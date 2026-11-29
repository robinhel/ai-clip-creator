"""Formatmallar: namngivna recept för hur virala klipp är gjorda, sparade i format/<namn>.yaml.

En mall säger längd, cold open, bildläge, hook, undertext och zoom. from_measures bygger en mall ur
mätningar av de klipp som formatet kommer från. title och why skrivs av en människa efteråt.

measure kör reverse-videos measure.py (campaign/vendor/reverse_video) på en lokal video och behåller
bara siffror (pick). measure_url laddar ner en video från Content Rewards CDN, mäter den och raderar
den. Ingen annan värd laddas ner.

Tal som betyder att delen saknas: hook.seconds 0 är ingen hook-text, och captions.words_per_chunk 0
är ingen undertext.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

REPO = Path(__file__).resolve().parents[1]
FOLDER = "format"
MEASURE = Path(__file__).resolve().parent / "vendor" / "reverse_video" / "measure.py"
CDN_HOST = "cdn.contentrewards.com"  # den enda värden som measure_url laddar ner från
NAME = re.compile(r"[a-z0-9_-]+")

HOOK_S = 3.0  # text som börjar före så här många sekunder hör till hooken
COLD_OPEN_S = 3.0  # ett typiskt första klipp före detta är en cold open
OWN_HOOK_KINDS = ("title", "text")  # en egen hook, till skillnad från undertext som råkar börja tidigt
HOOK_KINDS = (*OWN_HOOK_KINDS, "caption")
CAP_HEIGHT = 0.72  # measure.py räknar versalhöjden som 72 % av textens höjd
APP_HOOK = {"seconds": 3.0, "position": "top", "max_words": 8, "style": "sans"}  # som campaign/finish.py
APP_CAPTION_PX = 64
NO_HOOK = {"seconds": 0, "position": "top", "max_words": 0, "style": "sans"}
NO_CAPTIONS = {"words_per_chunk": 0, "position": "bottom", "caps": False, "size_px": 0}
NO_ZOOM = {"on_payoff": False, "scale": 1.0}
SOURCE_KEYS = ("url", "views", "views_per_day", "outlier")

PARTS = {
    "hook": ("seconds", "position", "max_words", "style"),
    "captions": ("words_per_chunk", "position", "caps", "size_px"),
    "zoom": ("on_payoff", "scale"),
}
CHOICES = {
    "layout": ("stacked", "zoom", "center"),
    "hook.position": ("top", "middle"),
    "hook.style": ("sans", "serif"),
    "captions.position": ("top", "middle", "bottom"),
}


@dataclass(frozen=True)
class Mall:
    name: str
    title: str
    why: str  # en mening om varför formatet fungerar
    source_clips: list[dict]  # url, views, views_per_day och outlier per klipp som mallen kommer från
    length_s: list[float]  # [kortast, längst]
    cold_open: bool  # klippet börjar med en kort bit ur det starkaste ögonblicket
    layout: str  # stacked, zoom eller center
    hook: dict  # seconds, position (top|middle), max_words, style (sans|serif)
    captions: dict  # words_per_chunk, position (top|middle|bottom), caps, size_px
    zoom: dict  # on_payoff, scale


FIELDS = tuple(f.name for f in fields(Mall))


# ---------------------------------------------------------------- läsa och spara
def _path(name: str, root: Path) -> Path:
    if not NAME.fullmatch(str(name)):
        raise ValueError(f"Formatets namn måste vara ett enkelt namn (a-z, 0-9, _ och -), inte {name!r}")
    return Path(root) / FOLDER / f"{name}.yaml"


def _get(data: dict, key: str):
    """Värdet för layout eller hook.position. KeyError när det saknas."""
    for part in key.split("."):
        if not isinstance(data, dict):
            raise KeyError(key)
        data = data[part]
    return data


def _problem(data: object, name: str) -> str | None:
    """Det första felet i mallens data, eller None."""
    if not isinstance(data, dict):
        return "filen är inte en mall"
    wanted = [*FIELDS, *(f"{part}.{key}" for part, keys in PARTS.items() for key in keys)]
    for key in wanted:
        try:
            _get(data, key)
        except KeyError:
            return f"fältet {key} saknas"
    for key, allowed in CHOICES.items():
        if _get(data, key) not in allowed:
            return f"{key} ska vara {', '.join(allowed)}, inte {_get(data, key)!r}"
    if data["name"] != name:
        return f"name ska vara {name}, som filen heter, inte {data['name']!r}"
    return _length_problem(data["length_s"])


def _length_problem(length: object) -> str | None:
    numbers = isinstance(length, list) and len(length) == 2 and all(isinstance(v, (int, float)) for v in length)
    if not numbers or length[0] > length[1]:
        return f"length_s ska vara [kortast, längst] i sekunder, inte {length!r}"
    return None


def _mall(data: object, name: str) -> Mall:
    problem = _problem(data, name)
    if problem:
        raise ValueError(f"{FOLDER}/{name}.yaml: {problem}")
    return Mall(**{key: data[key] for key in FIELDS})


def load(name: str, root: Path = REPO) -> Mall:
    """Mallen i format/<name>.yaml. ValueError som nämner filen när den saknas eller är fel."""
    path = _path(name, root)
    if not path.is_file():
        raise ValueError(f"Formatmallen saknas: {FOLDER}/{name}.yaml")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"{FOLDER}/{name}.yaml går inte att läsa som YAML") from error
    return _mall(data, name)


def all_malls(root: Path = REPO) -> list[Mall]:
    """Alla mallar i format/, i namnordning. Tom lista när mappen saknas."""
    return [load(path.stem, root) for path in sorted((Path(root) / FOLDER).glob("*.yaml"))]


def save(mall: Mall, root: Path = REPO) -> Path:
    """Skriv mallen till format/<namn>.yaml. En mall som load inte skulle godta sparas inte."""
    path = _path(mall.name, root)
    data = asdict(_mall(asdict(mall), mall.name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- bygga en mall ur mätningar
def _values(measures: list[dict], key: str) -> list:
    return [m[key] for m in measures if m.get(key) is not None]


def _most(part: list, whole: list) -> bool:
    """Fler än hälften."""
    return len(part) * 2 > len(whole)


def _common(values: list, default):
    """Det vanligaste värdet, det första vid lika."""
    return Counter(values).most_common(1)[0][0] if values else default


def _cold_open(measures: list[dict]) -> bool:
    """Det typiska klippet har sitt första klipp tidigt. Ett klipp utan klipp räknas som sent."""
    first = [m.get("first_cut_s") for m in measures]
    return statistics.median(math.inf if cut is None else cut for cut in first) <= COLD_OPEN_S


def _layout(measures: list[dict]) -> str:
    """Den uppmätta layouten om den finns. Annars stacked när de flesta klippen visar ett ansikte."""
    hints = _values(measures, "layout")
    if hints:
        return _common(hints, "center")
    return "stacked" if _most([m for m in measures if m.get("has_face")], measures) else "center"


def _hook_seconds(measure: dict) -> float | None:
    """Så länge klippets egen hook syns. Utan mätt hook: appens tid när klippet har text i början."""
    if "hook_seconds" in measure:
        return measure["hook_seconds"]
    return APP_HOOK["seconds"] if measure.get("hook_text") else None


def _hook(measures: list[dict]) -> dict:
    own = [m for m in measures if _hook_seconds(m) is not None]
    if not _most(own, measures):
        return dict(NO_HOOK)
    position = _common(_values(own, "hook_position"), APP_HOOK["position"])
    return {
        "seconds": round(statistics.median(_hook_seconds(m) for m in own), 1),
        "position": "top" if position == "top" else "middle",  # kontraktet har bara top och middle
        "max_words": max(_values(own, "hook_words"), default=APP_HOOK["max_words"]),
        "style": APP_HOOK["style"],  # sans eller serif går inte att mäta: rätta för hand efter bildrutorna
    }


def _captions(measures: list[dict]) -> dict:
    own = [m for m in measures if m.get("caption_words") is not None]
    if not _most(own, measures):
        return dict(NO_CAPTIONS)
    sizes = _values(own, "caption_size_px")
    return {
        "words_per_chunk": max(1, round(statistics.median(_values(own, "caption_words")))),
        "position": _common(_values(own, "caption_position"), "bottom"),
        "caps": _most([m for m in own if m.get("caption_caps")], own),
        "size_px": round(statistics.median(sizes)) if sizes else APP_CAPTION_PX,
    }


def _zoom(measures: list[dict]) -> dict:
    scales = _values(measures, "punch_zoom")
    if not _most(scales, measures):
        return dict(NO_ZOOM)
    return {"on_payoff": True, "scale": round(statistics.median(scales), 2)}


def from_measures(name: str, measures: list[dict], sources: list[dict]) -> Mall:
    """En mall ur mätningarna av klippen i ett format. measures har fälten från pick; de extra fälten
    (hook_seconds, hook_words, hook_position, caption_caps, caption_size_px, punch_zoom, layout) får saknas.
    En del finns i mallen när fler än hälften av klippen har den. sources är klippen mallen kommer från."""
    _path(name, REPO)  # samma krav på namnet som när mallen sparas
    if not measures:
        raise ValueError("En mall behöver minst ett mätt klipp.")
    lengths = _values(measures, "length_s")
    return Mall(
        name=name,
        title=name.replace("-", " ").replace("_", " ").capitalize(),
        why="",
        source_clips=[{key: source.get(key) for key in SOURCE_KEYS} for source in sources],
        length_s=[math.floor(min(lengths)), math.ceil(max(lengths))],
        cold_open=_cold_open(measures),
        layout=_layout(measures),
        hook=_hook(measures),
        captions=_captions(measures),
        zoom=_zoom(measures),
    )


# ---------------------------------------------------------------- mäta
def _position(y_pct: float | None) -> str | None:
    if y_pct is None:
        return None
    return "top" if y_pct < 40 else "middle" if y_pct < 60 else "bottom"


def _early(events: list[dict], kinds: tuple[str, ...]) -> list[dict]:
    return [e for e in events if e.get("kind") in kinds and e.get("start", HOOK_S) < HOOK_S]


def _hook_numbers(events: list[dict]) -> dict:
    """Klippets egen hook: den största rubriken eller texten som börjar i de första sekunderna."""
    own = _early(events, OWN_HOOK_KINDS)
    if not own:
        return {"hook_seconds": None, "hook_words": None, "hook_position": None}
    hook = max(own, key=lambda e: e["box"]["h"])
    return {
        "hook_seconds": round(hook["end"] - hook["start"], 1),
        "hook_words": len(hook["text"].split()),
        "hook_position": _position((hook["box"]["y0"] + hook["box"]["y1"]) / 2 * 100),
    }


def _caption_numbers(captions: dict) -> dict:
    caps, cap_px = captions.get("all_caps_pct"), captions.get("approx_cap_height_px_at_1080w")
    return {
        "caption_words": captions.get("words_per_caption_median"),
        "caption_position": _position(captions.get("y_centre_pct")),
        "caption_caps": None if caps is None else caps >= 50,
        "caption_size_px": None if cap_px is None else round(cap_px / CAP_HEIGHT),  # textens höjd vid 1080 px bredd
    }


def pick(m: dict) -> dict:
    """Siffrorna som sparas per klipp ur measures.json: kontraktets åtta fält och de extra som mallen behöver."""
    shots = m.get("shots") or {}
    faces = m.get("faces")
    events = m.get("text_events") or []
    punches = shots.get("punch_zooms") or []
    captions = _caption_numbers((m.get("text") or {}).get("captions") or {})
    return {
        "length_s": (m.get("format") or {}).get("duration"),
        "first_cut_s": shots.get("first_cut_at"),
        "cuts_per_min": shots.get("cuts_per_min"),
        "caption_words": captions["caption_words"],
        "caption_position": captions["caption_position"],
        "hook_text": bool(_early(events, HOOK_KINDS)),
        "has_face": None if faces is None else faces.get("on_screen_pct", 0) >= 10,
        "words_per_min": (m.get("speech") or {}).get("wpm_overall"),
        **_hook_numbers(events),
        "caption_caps": captions["caption_caps"],
        "caption_size_px": captions["caption_size_px"],
        "punch_zoom": round(statistics.median(punches), 2) if punches else None,
    }


def measure(video_path: Path | str, model: str = "base") -> dict:
    """Kör measure.py på en lokal video och ge siffrorna från pick. Arbetsmappen raderas efteråt."""
    video = Path(video_path).resolve()
    with tempfile.TemporaryDirectory(prefix="formatmall-") as tmp:
        wd = Path(tmp)
        try:
            os.link(video, wd / "video.mp4")
        except OSError:
            shutil.copy2(video, wd / "video.mp4")
        meta = {"source": str(video), "platform": "file", "title": video.stem}
        (wd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        cmd = [sys.executable, "-I", str(MEASURE), str(wd), "--stems", "off", "--model", model]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("measure.py tog mer än en timme och stoppades.") from error
        raw = wd / "measures.json"
        if result.returncode or not raw.exists():
            raise RuntimeError(f"measure.py misslyckades: {(result.stderr or result.stdout)[-600:]}")
        return pick(json.loads(raw.read_text(encoding="utf-8")))


def _cdn_url(url: str) -> str:
    parts = urlparse(url or "")
    if parts.scheme != "https" or parts.hostname != CDN_HOST:
        raise ValueError(f"Bara videor på https://{CDN_HOST} laddas ner, inte {url!r}")
    return url


def measure_url(url: str, model: str = "base") -> dict:
    """Ladda ner en video från Content Rewards CDN, mät den och radera den. Bara siffrorna blir kvar."""
    url = _cdn_url(url)
    with tempfile.TemporaryDirectory(prefix="formatmall-cdn-") as tmp:  # videon raderas med mappen
        video = Path(tmp) / "video.mp4"
        with httpx.stream("GET", url, timeout=120) as response:  # följer inte omdirigeringar till andra värdar
            response.raise_for_status()
            with video.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        return measure(video, model)
