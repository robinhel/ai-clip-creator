"""Läget "Sök efter något": hitta ögonblick i en körning som passar Robins fråga. Tre steg, högst två AI-anrop:

1. Tolka: Haiku gör frågan till sökord på svenska och engelska, och föreslår andra frågor.
2. Textsök: gratis, i transkriptet, chatten, replikerna och kandidaternas skäl. Träffar inom 20 s blir ett fönster.
3. Ranka: Haiku väljer de bästa fönstren och ger poäng, rubrik, skäl, start och slut.

Utan AI fungerar sökningen ändå: frågans egna ord och textsökets ordning. BudgetExceeded försöks aldrig om.
Träffarna sparas som ögonblick med källan sok och en riktig pick, så att Klipp dessa klipper dem som de är.
Förslagen på sökningar (ideas) är gratis, utan AI.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from pathlib import Path

from clipsmith.candidates.builder import load_candidates
from clipsmith.llm.base import ClipPick
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.selection.selector import PickResult

from . import chat, explain, pipeline
from .brain import Brain
from .budget import BudgetExceeded, run_scope
from .cliplog import POST_STATUSES, ClipLog
from .config import Settings
from .moments import Moments
from .profile import load_profile

log = logging.getLogger(__name__)

GAP_S = 20.0  # träffar närmare än så blir ett fönster
MAX_TERMS, MAX_ALTERNATIVES = 12, 4
MAX_WINDOWS, MAX_HITS = 40, 20
PRE_S, POST_S = 5.0, 10.0  # klippet runt fönstret när Haiku inte ger tider
WINDOW_CHARS = 600
CHAT_LINES = 8

INTERPRET = """Robin searches a livestream for moments to make short vertical clips of. Turn his search into \
search words: up to 12 single words or short phrases, in both Swedish and English, that would be said in the \
stream or written in its chat (for example emotes like KEKW, or !clip). Lowercase. Also give up to 4 other searches \
he could try if this one finds nothing. Answer only by calling the tool svar."""
INTERPRET_SCHEMA = {
    "type": "object",
    "properties": {
        "terms": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_TERMS},
        "alternatives": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": MAX_ALTERNATIVES,
        },
    },
    "required": ["terms", "alternatives"],
}
RANK = """You rank moments of a livestream for short vertical clips (TikTok, Shorts) that match Robin's search. \
Each window has an id, its seconds in the video, the search words it matched, what is said and what chat wrote. \
Pick up to 20 windows that best match the search and would make good clips, best first. For each: id, score \
(0-100), title (short and catchy, English), reason (one sentence in English: why it matches), start_s and end_s \
(seconds in the video; the clip is {min_s}-{max_s} seconds, starts just before the moment and ends after the \
payoff). Leave out windows that do not match. Answer only by calling the tool svar."""
RANK_SCHEMA = {
    "type": "object",
    "properties": {
        "moments": {
            "type": "array",
            "maxItems": MAX_HITS,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "title": {"type": "string"},
                    "reason": {"type": "string"},
                    "start_s": {"type": "number"},
                    "end_s": {"type": "number"},
                },
                "required": ["id", "score", "title", "reason", "start_s", "end_s"],
            },
        }
    },
    "required": ["moments"],
}

# Förslag på sökningar: genrens fasta och sist de allmänna.
GENRE_IDEAS = {
    "fps": ["clutch", "ace", "headshot"],
    "gta": ["chase", "crash", "police"],
    "prat": ["rage", "laughing", "story"],
}
GENERAL_IDEAS = ["rage", "clutch", "laughing", "!clip"]
MAX_IDEAS, MAX_PER_SOURCE = 8, 3
APPROVED = ("godkand", "postad_utan_lank", *POST_STATUSES)
STOPWORDS = frozenset(
    "this that with when what they from just have your about into over then them were will like after".split()
)


# ---------- textsöket ----------


def _pattern(term: str) -> re.Pattern:
    """Hela ord: "rage" träffar inte "average"."""
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def _clean_terms(terms: object) -> list[str]:
    words = (str(t).strip().lower() for t in (terms if isinstance(terms, list) else []))
    return list(dict.fromkeys(w for w in words if w))[:MAX_TERMS]


def text_search(
    terms: list[str],
    transcript: Transcript,
    chat_log: list[dict],
    lines: list[dict],
    candidates: list[CandidateMoment],
) -> list[dict]:
    """Fönster med träffar, bäst först: {start, end, hits: {sökord: antal}, score}. Söker i transkriptet,
    chatten (också !clip och emotes), replikerna och kandidaternas skäl."""
    patterns = {term: _pattern(term) for term in terms}
    texts = [
        *((s.start, s.text) for s in transcript.segments),
        *((m["time_in_seconds"], str(m.get("message", ""))) for m in chat_log),
        *((line["t"], str(line.get("quote", ""))) for line in lines),
        *((c.t_center, " ".join(c.reasons)) for c in candidates),
    ]
    found = sorted(
        (t, term, n)
        for t, text in texts
        for term, p in patterns.items()
        if (n := len(p.findall(text)))
    )
    windows: list[dict] = []
    for t, term, n in found:
        if not windows or t - windows[-1]["end"] > GAP_S:
            windows.append({"start": t, "end": t, "hits": {}})
        window = windows[-1]
        window["end"] = t
        window["hits"][term] = window["hits"].get(term, 0) + n
    for window in windows:
        window["score"] = sum(window["hits"].values())
    return sorted(windows, key=lambda w: (-w["score"], w["start"]))


# ---------- AI ----------


def _interpret(b: Brain, query: str, settings: Settings) -> tuple[list[str], list[str], bool]:
    """Sökord, andra frågor och om budgettaket nåddes. Fel: frågans egna ord."""
    own = _clean_terms(re.findall(r"!?\w+", query))
    if not b.available:
        return own, [], False
    try:
        answer = b.ask(
            purpose="sok-tolka",
            model=settings.review_model,
            system=INTERPRET,
            content=query,
            schema=INTERPRET_SCHEMA,
        )
    except BudgetExceeded:
        return own, [], True
    except Exception as error:  # nätverk, claude -p eller ett trasigt svar: sökningen går ändå
        log.warning("Tolkningen av sökningen gick inte: %s: %s", type(error).__name__, error)
        return own, [], False
    alternatives = [str(a).strip() for a in answer.get("alternatives") or [] if str(a).strip()]
    return _clean_terms(answer.get("terms")) or own, alternatives[:MAX_ALTERNATIVES], False


def _window_text(window: dict, transcript: Transcript, chat_log: list[dict]) -> str:
    lo, hi = window["start"] - PRE_S, window["end"] + POST_S
    said = " ".join(
        " ".join(s.text.split()) for s in transcript.segments if s.start < hi and s.end > lo
    )
    written = [str(m.get("message", "")) for m in chat_log if lo <= m["time_in_seconds"] <= hi][
        :CHAT_LINES
    ]
    text = f"Said: {said}" + (f"\nChat: {' | '.join(written)}" if written else "")
    return text[:WINDOW_CHARS]


def _rank(
    b: Brain,
    query: str,
    terms: list[str],
    windows: list[dict],
    transcript: Transcript,
    chat_log: list[dict],
    settings: Settings,
    min_s: int,
    max_s: int,
) -> list[dict] | None:
    """Haikus val av fönster, bäst först. None vid fel."""
    parts = [f"Search: {query}\nSearch words: {', '.join(terms)}"]
    for n, w in enumerate(windows, 1):
        matched = ", ".join(f"{term} ×{count}" for term, count in w["hits"].items())
        parts.append(
            f"## {n} ({w['start']:.0f}-{w['end']:.0f} s, matches: {matched})\n"
            f"{_window_text(w, transcript, chat_log)}"
        )
    try:
        answer = b.ask(
            purpose="sok-ranka",
            model=settings.review_model,
            system=RANK.format(min_s=min_s, max_s=max_s),
            content="\n\n".join(parts),
            schema=RANK_SCHEMA,
            max_tokens=4000,
        )
    except Exception as error:  # också BudgetExceeded: textsökets ordning gäller, inget nytt försök
        log.warning("Rankningen av sökningen gick inte: %s: %s", type(error).__name__, error)
        return None
    return [m for m in answer.get("moments") or [] if isinstance(m, dict)]


def _text_order(windows: list[dict]) -> list[dict]:
    """Textsökets ordning när rankningen inte finns."""
    return [
        {
            "id": n,
            "score": min(100, 10 * w["score"]),
            "title": f"{', '.join(w['hits'])} at {chat._mmss(w['start'])}",
            "reason": "Text search: " + ", ".join(f"'{t}' ×{c}" for t, c in w["hits"].items()),
        }
        for n, w in enumerate(windows, 1)
    ]


# ---------- spara ----------


def _candidate(
    window: dict, start: float, end: float, candidates: list[CandidateMoment]
) -> CandidateMoment:
    """Sökträffen som kandidat, med signalerna från kandidaterna inne i klippet, så att förklaringen har dem."""
    inside = [c for c in candidates if start <= c.t_center <= end]
    scores = {"search": float(window["score"])}
    for c in inside:
        for name, value in c.signal_scores.items():
            scores[name] = scores.get(name, 0.0) + value
    return CandidateMoment(
        t_center=round((start + end) / 2, 3),
        score=float(window["score"]),
        sources=list(dict.fromkeys(["search", *(s for c in inside for s in c.sources)])),
        reasons=[r for c in inside for r in c.reasons],
        signal_scores=scores,
    )


def _lines(path: Path) -> list[dict]:
    """Replikerna ur repliker.json när de finns. Läget sok gör inga nya."""
    try:
        lines = json.loads(path.read_text(encoding="utf-8"))["lines"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [
        line for line in lines if isinstance(line, dict) and isinstance(line.get("t"), int | float)
    ]


def search_run(settings: Settings, run_id: int, query: str) -> dict:
    """Sök i en körning och spara nya träffar som ögonblick. Ett befintligt ögonblick som träffen till mer än
    hälften täcker läggs inte till igen; det visas som träff. Kastar LookupError när körningen saknas och
    FileNotFoundError när transkriptet saknas. rows: träffarna som moments-rader, i rankad ordning."""
    meta = ClipLog(settings.data_dir / "klipp.db").run(run_id)
    if meta is None:
        raise LookupError(run_id)
    vod_id = meta["vod_id"]
    folder = settings.work_dir / vod_id
    transcript = Transcript.from_json((folder / "transcript.json").read_text(encoding="utf-8"))
    cfg = pipeline.clipsmith_config(load_profile(meta["profile"], settings.profiles_dir), settings)
    min_s = meta.get("min_s") or cfg.clip.min_seconds
    max_s = meta.get("max_s") or cfg.clip.max_seconds
    chat_log = explain.load_chat(folder)
    run_file = (
        settings.out_dir / vod_id / f"run_{run_id}" / "candidates.json"
    )  # work/:s skrivs över
    candidates = load_candidates(run_file) if run_file.exists() else []
    first, last = meta.get("start_s") or 0.0, meta.get("end_s") or 0.0
    b = chat.brain(settings)
    with run_scope(run_id):  # kostnaden per körning
        terms, alternatives, stopped = _interpret(b, query, settings)
        windows = [
            w
            for w in text_search(
                terms, transcript, chat_log, _lines(folder / "repliker.json"), candidates
            )
            if w["end"] >= first and (not last or w["start"] <= last)
        ][:MAX_WINDOWS]
        ranked = (
            None
            if stopped or not windows
            else _rank(b, query, terms, windows, transcript, chat_log, settings, min_s, max_s)
        )
    total = max((s.end for s in transcript.segments), default=None)
    store = Moments(settings.data_dir / "klipp.db")
    existing = store.of_run(run_id)
    shown: list[int | PickResult] = []  # ett befintligt ögonblicks id, eller en ny pick
    whys: list[list[str]] = []
    for choice in ranked if ranked is not None else _text_order(windows):
        if len(shown) >= MAX_HITS or not 1 <= int(choice.get("id") or 0) <= len(windows):
            continue
        window = windows[int(choice["id"]) - 1]
        start = max(0.0, float(choice.get("start_s") or window["start"] - PRE_S))
        end = float(choice.get("end_s") or window["end"] + POST_S)
        start, end = chat._fit(start, end, min_s, max_s, total)
        hit = {"vod_id": vod_id, "start_s": start, "end_s": end}
        old = next((row for row in existing if chat._overlap(hit, row)), None)
        if old is not None:
            if old["id"] not in shown:
                shown.append(old["id"])
            continue
        picked = [p.pick for p in shown if isinstance(p, PickResult)]
        if any(
            chat._overlap(
                hit, {"vod_id": vod_id, "start_s": p.start_offset_s, "end_s": p.end_offset_s}
            )
            for p in picked
        ):
            continue
        candidate = _candidate(window, start, end, candidates)
        shown.append(
            PickResult(
                candidate=candidate,
                pick=ClipPick(
                    include=True,
                    start_offset_s=start,
                    end_offset_s=end,
                    title=str(choice.get("title") or "")[:100],
                    reason=str(choice.get("reason") or "")[:500],
                    score=max(0, min(100, int(choice.get("score") or 0))),
                ),
            )
        )
        whys.append(explain.why(candidate, start, end, chat_log, window["hits"]))
    new = [p for p in shown if isinstance(p, PickResult)]
    ids = iter(store.add(run_id, vod_id, new, transcript, source="sok", whys=whys) if new else [])
    rows = [store.get(item if isinstance(item, int) else next(ids)) for item in shown]
    return {
        "query": query,
        "terms": terms,
        "alternatives": alternatives,
        "ranked": ranked is not None,
        "added": len(new),
        "rows": [row for row in rows if row],
    }


# ---------- förslag på sökningar ----------


def _title_words(title: str) -> list[str]:
    words = re.findall(r"[a-zåäö']+", title.lower())
    return list(dict.fromkeys(w for w in words if len(w) >= 4 and w not in STOPWORDS))


def _hashtags(settings: Settings, profile: str) -> Counter:
    """Hashtags i kampanjens virala klipp (data/viral/<kampanj>.json, som viral.load läser)."""
    try:
        clips = json.loads(
            (settings.data_dir / "viral" / f"{profile}.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return Counter()
    tags: Counter = Counter()
    for clip in clips if isinstance(clips, list) else []:
        if isinstance(clip, dict):
            found = [
                *(clip.get("hashtags") or []),
                *re.findall(r"#(\w+)", str(clip.get("title") or "")),
            ]
            tags.update(
                list(dict.fromkeys(str(t).lstrip("#").lower() for t in found if str(t).strip("#")))
            )
    return tags


def ideas(settings: Settings, profile_name: str, game: str | None = None) -> list[str]:
    """Högst 8 förslag, utan dubbletter: vanliga ord i titlarna på kampanjens godkända klipp (spelets när det
    finns), hashtags från kampanjens virala klipp, genrens förslag och sist allmänna. Inget AI-anrop."""
    profile = load_profile(profile_name, settings.profiles_dir)
    clip_log = ClipLog(settings.data_dir / "klipp.db")
    games = {
        r["vod_id"]: (r["game"] or "").lower()
        for r in clip_log.runs()
        if r["profile"] == profile.name
    }
    approved = [
        c for c in clip_log.list() if c["profile"] == profile.name and c["status"] in APPROVED
    ]
    if game:
        approved = [
            c for c in approved if games.get(c["vod_id"]) == game.strip().lower()
        ] or approved
    words = Counter(w for c in approved for w in _title_words(c["title"] or ""))
    out = [
        *(w for w, _ in words.most_common(MAX_PER_SOURCE)),
        *(t for t, _ in _hashtags(settings, profile.name).most_common(MAX_PER_SOURCE)),
        *GENRE_IDEAS.get(getattr(profile, "genre", None) or "", []),
        *GENERAL_IDEAS,
    ]
    return list(dict.fromkeys(out))[:MAX_IDEAS]
