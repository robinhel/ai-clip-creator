"""Formatmallar: namngivna recept för hur virala klipp är gjorda, sparade i format/<namn>.yaml.

En mall säger längd, cold open, bildläge, hook, undertext och zoom. from_measures bygger en mall ur
mätningar av de klipp som formatet kommer från. Mätningarna är dicts från campaign.formatprov.measure.
title och why skrivs av en människa efteråt.

Tal som betyder att delen saknas: hook.seconds 0 är ingen hook-text, och captions.words_per_chunk 0
är ingen undertext. hook.seconds lika med length_s[1] betyder att hooken står kvar hela klippet.
captions.size_px är versalhöjden vid 1080 px bredd, som measure.py mäter den (approx_cap_height_px_at_1080w).
Det är inte typsnittets storlek: ett typsnitt på 64 px mäts till cirka 45.
hook.box är en vit ruta bakom rubriken och captions.highlight ett färgat nyckelord i undertexten. Båda är
false när de saknas i filen.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import yaml

from . import finish

REPO = Path(__file__).resolve().parents[1]
FOLDER = "format"
NAME = re.compile(r"[a-z0-9_-]+")
MISSING = object()

COLD_OPEN_S = 3.0  # ett typiskt första klipp före detta är en cold open
NARROW_S = 10  # ett längdspann smalare än så breddas kring medianen
WIDEN = (0.75, 1.25)  # till så stor del av medianen, nedåt och uppåt
WHOLE_CLIP = 0.9  # en hook som syns minst så stor del av klippet står kvar hela klippet
TITLE_HOLD_S = 5.0  # text som hålls så här länge är en rubrik som står still, inte undertext som följer talet
APP_HOOK = {"seconds": float(finish.HOOK_SECONDS), "position": "top", "max_words": 8, "style": "sans"}  # som finish
APP_CAPTION_PX = 45  # versalhöjden för appens typsnitt på 64 px
NO_HOOK = {"seconds": 0, "position": "top", "max_words": 0, "style": "sans", "box": False}
NO_CAPTIONS = {"words_per_chunk": 0, "position": "bottom", "caps": False, "size_px": 0, "highlight": False}
FLAGS = ("hook.box", "captions.highlight")  # true eller false; false när fältet saknas i filen
NUMBERS = ("hook.seconds", "zoom.scale")  # antalen (COUNTS) kontrolleras för sig
NO_ZOOM = {"on_payoff": False, "scale": 1.0}
SOURCE_KEYS = ("url", "views", "views_per_day", "outlier", "campaign")
MIN_VIEWS = 1_000_000  # bara klipp med minst så många visningar bygger en mall: de virala

PARTS = {
    "hook": ("seconds", "position", "max_words", "style", "box"),
    "captions": ("words_per_chunk", "position", "caps", "size_px", "highlight"),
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
    source_clips: list[dict]  # per klipp som mallen kommer från: url, views, views_per_day, outlier, campaign
    length_s: list[float]  # [kortast, längst]
    cold_open: bool  # klippet börjar med en kort bit ur det starkaste ögonblicket
    layout: str  # stacked, zoom eller center
    hook: dict  # seconds, position (top|middle), max_words, style (sans|serif), box (vit ruta bakom rubriken)
    # words_per_chunk, position (top|middle|bottom), caps, size_px (versalhöjd vid 1080 px bredd),
    # highlight (ett färgat nyckelord i varje bit)
    captions: dict
    zoom: dict  # on_payoff, scale


FIELDS = tuple(f.name for f in fields(Mall))
PART_KEYS = tuple(f"{part}.{key}" for part, keys in PARTS.items() for key in keys)
REQUIRED = (*FIELDS, *(key for key in PART_KEYS if key not in FLAGS))  # FLAGS är false när de saknas


# ---------------------------------------------------------------- läsa och spara
def _path(name: str, root: Path) -> Path:
    if not NAME.fullmatch(str(name)):
        raise ValueError(f"Formatets namn måste vara ett enkelt namn (a-z, 0-9, _ och -), inte {name!r}")
    return Path(root) / FOLDER / f"{name}.yaml"


def _get(data: object, key: str):
    """Värdet för layout eller hook.position, eller MISSING."""
    for part in key.split("."):
        if not isinstance(data, dict) or part not in data:
            return MISSING
        data = data[part]
    return data


def _number(value: object) -> bool:
    """Ett tal i YAML. true och false är inga tal, fast Python räknar bool som int."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _span(value: object) -> bool:
    """[kortast, längst]: två tal, det första inte större än det andra."""
    return isinstance(value, list) and len(value) == 2 and all(map(_number, value)) and value[0] <= value[1]


def _one_of(allowed: tuple) -> Callable[[object], bool]:
    return lambda value: value in allowed


def _flag(value: object) -> bool:
    return isinstance(value, bool)


def _maybe_flag(value: object) -> bool:
    """true, false eller saknas (då blir den false)."""
    return value is MISSING or _flag(value)


def _title(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _why(value: object) -> bool:
    """En text, som får vara tom: from_measures sparar den tom, och en människa skriver den efteråt."""
    return isinstance(value, str)


def _present(value: object) -> bool:
    return value is not MISSING


def _count(value: object) -> bool:
    """Ett heltal som är 0 eller större. 0.5 är inget antal: renderingen gör det till 0."""
    return _number(value) and math.isfinite(value) and value == int(value) and value >= 0


BOOLS = ("cold_open", "zoom.on_payoff", "captions.caps")  # måste finnas och vara true eller false
COUNTS = ("hook.max_words", "captions.words_per_chunk", "captions.size_px")

# (fält, godkänt värde, fel) i den ordning de kontrolleras. Felet får fältet (key) och värdet (value).
RULES = (
    *((key, _present, "fältet {key} saknas") for key in REQUIRED),
    *((key, _one_of(allowed), f"{{key}} ska vara {', '.join(allowed)}, inte {{value!r}}")
      for key, allowed in CHOICES.items()),
    *((key, _maybe_flag, "{key} ska vara true eller false, inte {value!r}") for key in FLAGS),
    *((key, _number, "{key} ska vara ett tal, inte {value!r}") for key in NUMBERS),
    *((key, _flag, "{key} ska vara true eller false, inte {value!r}") for key in BOOLS),
    *((key, _count, "{key} ska vara ett heltal, 0 eller större, inte {value!r}") for key in COUNTS),
    ("title", _title, "title ska vara en text som inte är tom, inte {value!r}"),
    ("why", _why, "why ska vara en text, inte {value!r}"),
    ("length_s", _span, "length_s ska vara [kortast, längst] i sekunder, inte {value!r}"),
)


def _with_flags(data: dict) -> dict:
    """Mallens data med delarnas fält i kontraktets ordning. hook.box och captions.highlight är false när de
    saknas."""
    return {**data, **{part: {key: data[part].get(key, False) for key in keys} for part, keys in PARTS.items()}}


def _problem(data: object, name: str) -> str | None:
    """Det första felet i mallens data, eller None."""
    if not isinstance(data, dict):
        return "filen är inte en mall"
    for key, ok, problem in RULES:
        value = _get(data, key)
        if not ok(value):
            return problem.format(key=key, value=value)
    if data["name"] != name:
        return f"name ska vara {name}, som filen heter, inte {data['name']!r}"
    return None


def _mall(data: object, name: str) -> Mall:
    problem = _problem(data, name)
    if problem:
        raise ValueError(f"{FOLDER}/{name}.yaml: {problem}")
    filled = _with_flags(data)
    return Mall(**{key: filled[key] for key in FIELDS})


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


def names(root: Path = REPO) -> list[str]:
    """Namnen på mallarna i format/ (filnamnen utan .yaml), sorterade, utan att läsa dem. Tom när mappen saknas."""
    return sorted(path.stem for path in (Path(root) / FOLDER).glob("*.yaml"))


def all_malls(root: Path = REPO) -> list[Mall]:
    """Alla mallar i format/, i namnordning. Tom lista när mappen saknas."""
    return [load(name, root) for name in names(root)]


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


def _starts_cold(measure: dict) -> bool:
    """cold_open i mätningen (sett i bildrutorna) om det finns. Annars: första klippet kommer tidigt."""
    if measure.get("cold_open") is not None:
        return bool(measure["cold_open"])
    cut = measure.get("first_cut_s")
    return cut is not None and cut <= COLD_OPEN_S


def _cold_open(measures: list[dict]) -> bool:
    return _most([m for m in measures if _starts_cold(m)], measures)


def _layout(measures: list[dict]) -> str:
    """Den uppmätta layouten om den finns. Annars stacked när de flesta klippen visar ett ansikte."""
    hints = _values(measures, "layout")
    if hints:
        return _common(hints, "center")
    return "stacked" if _most([m for m in measures if m.get("has_face")], measures) else "center"


def title_as_hook(measure: dict) -> dict:
    """measure.py läser en rubrik som står still i bild som undertext som hålls länge (caption_hold_s). Här blir
    den klippets hook. Undertexten blir ordtexten i ett eget band (word_captions från campaign.formatprov.pick),
    och utan den har klippet ingen undertext. Utan caption_hold_s ändras inget."""
    hold = measure.get("caption_hold_s")
    if hold is None or hold < TITLE_HOLD_S:
        return measure
    title = {"hook_text": True, "hook_seconds": hold, "hook_words": round(measure.get("caption_words") or 0),
             "hook_position": measure.get("caption_position")}
    return measure | title | (measure.get("word_captions") or {"caption_words": None, "caption_position": None})


def _hook_seconds(measure: dict) -> float | None:
    """Så länge klippets egen hook syns. Utan mätt hook: appens tid när klippet har text i början."""
    if "hook_seconds" in measure:
        return measure["hook_seconds"]
    return APP_HOOK["seconds"] if measure.get("hook_text") else None


def _whole_clip(measure: dict) -> bool:
    """Hooken står kvar (nästan) hela klippet."""
    length = measure.get("length_s")
    return bool(length) and _hook_seconds(measure) >= WHOLE_CLIP * length


def _length(measures: list[dict]) -> list[int]:
    """[kortast, längst] i hela sekunder: nedåt för det kortaste klippet och uppåt för det längsta. Ett spann
    smalare än NARROW_S (ett eller ett par klipp) breddas till WIDEN gånger medianen, så att våra klipp inte
    förlängs in i tystnad för att nå mallens kortaste längd. Ett mätt klipp hamnar aldrig utanför spannet."""
    lengths = _values(measures, "length_s")
    low, high = math.floor(min(lengths)), math.ceil(max(lengths))
    if high - low >= NARROW_S:
        return [low, high]
    median = statistics.median(lengths)
    return [min(low, math.floor(WIDEN[0] * median)), max(high, math.ceil(WIDEN[1] * median))]


def _hook_time(own: list[dict], measures: list[dict]) -> float:
    """Så länge hooken syns: den längsta längden när den står kvar hela klippet i de flesta klippen."""
    if _most([m for m in own if _whole_clip(m)], own):
        return _length(measures)[1]  # samma tal som length_s[1]: hela klippet
    return round(statistics.median(_hook_seconds(m) for m in own), 1)


def _hook_look(own: list[dict]) -> dict:
    """Typsnitt och vit ruta går inte att mäta: de följer det som setts i bildrutorna i de flesta klippen."""
    serif = _most([m for m in own if m.get("hook_style") == "serif"], own)
    return {"style": "serif" if serif else APP_HOOK["style"], "box": _most([m for m in own if m.get("hook_box")], own)}


def _hook(measures: list[dict]) -> dict:
    own = [m for m in measures if _hook_seconds(m) is not None]
    if not _most(own, measures):
        return dict(NO_HOOK)
    position = _common(_values(own, "hook_position"), APP_HOOK["position"])
    return {
        "seconds": _hook_time(own, measures),
        "position": "top" if position == "top" else "middle",  # kontraktet har bara top och middle
        "max_words": max(_values(own, "hook_words"), default=APP_HOOK["max_words"]),
        **_hook_look(own),
    }


def _captions(measures: list[dict]) -> dict:
    own = [m for m in measures if m.get("caption_words") is not None]
    if not _most(own, measures):
        return dict(NO_CAPTIONS)
    sizes = _values(own, "caption_size_px")
    return {
        "words_per_chunk": max(1, round(statistics.median(_values(own, "caption_words")))),
        "position": _common(_values(own, "caption_position"), "bottom"),
        "caps": bool(_common(_values(own, "caption_caps"), False)),
        "size_px": round(statistics.median(sizes)) if sizes else APP_CAPTION_PX,
        "highlight": _most([m for m in own if m.get("caption_highlight")], own),
    }


def _zoom(measures: list[dict]) -> dict:
    scales = [scale for scale in _values(measures, "punch_zoom") if scale > 1]  # under 1 är en utzoomning
    if not _most(scales, measures):
        return dict(NO_ZOOM)
    return {"on_payoff": True, "scale": round(statistics.median(scales), 2)}


def from_measures(name: str, measures: list[dict], sources: list[dict]) -> Mall:
    """En mall ur mätningarna av klippen i ett format. measures har fälten från campaign.formatprov.pick.
    Fälten efter de åtta första (hook_seconds, hook_words, hook_position, caption_caps, caption_size_px) får
    saknas. Det får också fyra fält som pick inte ger än: caption_hold_s (hold_median_s i measures.json),
    punch_zoom (zoomens skala i klipp som zoomar in), och det som bara syns i bildrutorna: layout, cold_open,
    hook_box, hook_style (sans eller serif) och caption_highlight.
    Längden är klippens spann, breddat kring medianen när det är smalare än NARROW_S sekunder.
    En del finns i mallen när fler än hälften av klippen har den. Undertext som hålls minst TITLE_HOLD_S
    sekunder räknas som en rubrik som står still, alltså som hook. sources är klippen mallen kommer från, i
    samma ordning som measures. Bara klipp med minst MIN_VIEWS visningar räknas; de andra hoppas över. Utan
    sources finns inga visningar att gå efter, och alla mätningar räknas."""
    _path(name, REPO)  # samma krav på namnet som när mallen sparas
    if sources:
        viral = [i for i, source in enumerate(sources) if (source.get("views") or 0) >= MIN_VIEWS]
        measures, sources = [measures[i] for i in viral], [sources[i] for i in viral]
        if not measures:
            raise ValueError(f"En mall behöver minst ett klipp med {MIN_VIEWS:,} visningar.".replace(",", " "))
    if not measures:
        raise ValueError("En mall behöver minst ett mätt klipp.")
    measures = [title_as_hook(m) for m in measures]
    return Mall(
        name=name,
        title=name.replace("-", " ").replace("_", " ").capitalize(),
        why="",
        source_clips=[{key: source.get(key) for key in SOURCE_KEYS} for source in sources],
        length_s=_length(measures),
        cold_open=_cold_open(measures),
        layout=_layout(measures),
        hook=_hook(measures),
        captions=_captions(measures),
        zoom=_zoom(measures),
    )
