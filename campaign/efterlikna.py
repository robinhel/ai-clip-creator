"""Efterlikna virala klipp: gör en egen version av samma moment ur streamerns egen VOD.

Underlaget är work/<VOD>/viral/facit.yaml från `python -m campaign viral vod`. Andras färdiga videor används aldrig:
klippet skärs ur VOD:en, med andra start och slut och en egen rubrik, så att det inte blir en dubblett.
Klippen går sedan igenom vanlig finish och hamnar i Att granska, med länk till förebilden i anteckningen.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import yaml

from clipsmith.llm.base import ClipPick
from clipsmith.llm.prompts import HEADLINE_RULES
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.pipeline import save_picks
from clipsmith.selection.selector import PickResult

from .budget import BudgetExceeded
from .cliplog import ClipLog
from .config import Settings
from .media import probe
from .profile import Profile
from .repliker import MODEL
from .rubrik import headline_problems
from .smak import load_taste
from .viral import clock
from .workflow import finish_vod, spoken_title

log = logging.getLogger(__name__)

BEFORE_S = 2.0  # egen start så här mycket före förebildens
AFTER_S = 1.5  # eget slut så här mycket efter förebildens
MAX_CLIPS = 5  # förval för --max
SUBDIR = "efterlikna"  # råklippen hamnar i out/<VOD>/efterlikna/<tid>/

SYSTEM = """You write the on-screen headline and the title for a short vertical clip cut from a livestream. \
Another clipper already posted a clip of the same moment; write your own words, never their title. \
Base it only on what is said in the transcript. No invented facts. Write in the language given.
Rules for the headline:
""" + HEADLINE_RULES

SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "short line shown at the top of the clip"},
        "title": {"type": "string", "description": "the clip's title, a few words"},
    },
    "required": ["headline", "title"],
}

Cut = Callable[[list[PickResult], Path], None]
Finish = Callable[[str], list[dict]]


def load_moments(vod_dir: Path) -> list[dict]:
    """Momenten i facit.yaml med förebildens titel, visningar och länk utlästa ur note."""
    path = vod_dir / "viral" / "facit.yaml"
    if not path.exists():
        raise SystemExit(f"{path} saknas. Kör först: python -m campaign viral vod {vod_dir.name} <källor>")
    moments = []
    for m in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("moments") or []:
        note = str(m.get("note") or "")
        views = re.search(r"\((\d+) visningar\)", note)
        urls = re.findall(r"https?://\S+", note)
        title = re.split(r" \(\d+ visningar\)| https?://", note)[0].strip()
        moments.append({"time": str(m.get("time") or ""), "start": float(m["start"]), "end": float(m["end"]),
                        "views": int(views.group(1)) if views else 0, "url": urls[-1] if urls else "",
                        "title": "" if title.startswith("http") else title})
    return moments


def choose(moments: list[dict], max_n: int, min_s: float, max_s: float, vod_s: float,
           taken: Callable[[float, float], bool] | None = None) -> list[dict]:
    """Flest visningar först, med de egna tiderna i "own". Ett moment vars egna tider överlappar ett redan valt
    blir samma moment, så att --max inte räknar ett klipp som finish_vod sedan hoppar över. taken(start, end)
    säger om de egna tiderna redan är klippta: då kommer momentet med "taken": True och räknas inte i max_n."""
    chosen: list[dict] = []
    for m in sorted(moments, key=lambda m: -m["views"]):
        if sum(not c["taken"] for c in chosen) >= max_n:  # före nästa moment, så att --max 0 ger inget
            break
        s, e = own_span(m["start"], m["end"], min_s, max_s, vod_s)
        if not any(s < c["own"][1] and c["own"][0] < e for c in chosen):
            chosen.append({**m, "own": (s, e), "taken": taken is not None and taken(s, e)})
    return chosen


def own_span(start: float, end: float, min_s: float, max_s: float, vod_s: float) -> tuple[float, float]:
    """Egen start och eget slut: BEFORE_S före och AFTER_S efter, inom 0 och VOD:ens längd och inom min/max."""
    s, e = max(0.0, start - BEFORE_S), min(vod_s, end + AFTER_S)
    if e - s < min_s:  # för kort: förläng slutet, och vid VOD:ens slut starten
        e = min(vod_s, s + min_s)
        s = max(0.0, e - min_s)
    if e - s > max_s:  # för långt: korta slutet
        e = s + max_s
    return round(s, 1), round(e, 1)


def _vod_seconds(vod_dir: Path, transcript: Path) -> float:
    mp4 = vod_dir / f"{vod_dir.name}.mp4"
    if mp4.exists():
        return probe(mp4)["duration"]
    segments = Transcript.from_json(transcript.read_text(encoding="utf-8")).segments
    return max((w.end for s in segments for w in s.words), default=max((s.end for s in segments), default=0.0))


def _said(transcript: Path, start: float, end: float) -> str:
    segments = json.loads(transcript.read_text(encoding="utf-8")).get("segments", [])
    return " ".join(w["word"].strip() for s in segments for w in s.get("words") or []
                    if start <= w["start"] < end and w["word"].strip())


def _same(text: str, title: str) -> bool:
    """Förebildens titel, utan skiljetecken och versaler, är texten eller finns i den."""
    norm = re.sub(r"[^\w]", "", title.lower())
    return bool(norm) and norm in re.sub(r"[^\w]", "", text.lower())


def headline(brain, profile: Profile, settings: Settings, transcript: Path, moment: dict,
             start: float, end: float) -> tuple[str, str]:
    """(headline, title) från Haiku. Utan Claude, vid slut budget, fel eller förebildens titel: en replik ur
    transkriptet som titel och ingen headline (då blir titeln texten i bilden). En headline med fel enligt
    headline_problems (t.ex. ett citat som inte sägs i klippet) blir ingen headline, och Haikus titel behålls om
    den klarar samma kontroll. Annars blir repliken ur transkriptet titeln."""
    reason = "ingen Claude-nyckel"
    if brain is not None and brain.available:
        taste = load_taste(profile.style, settings.root)
        system = SYSTEM + (f"\n\nWhat makes clips in this style spread:\n{taste}" if taste else "")
        said = _said(transcript, start, end)
        content = f"Language: {profile.language}\nTranscript of the clip:\n{said}"
        try:
            answer = brain.ask(purpose="efterlikna", model=MODEL, system=system, content=content,
                               schema=SCHEMA, max_tokens=300)
            head, title = str(answer.get("headline") or "").strip(), str(answer.get("title") or "").strip()
            reason = "Haiku gav förebildens titel eller ingen rubrik"
            if head and not _same(head, moment["title"]) and not _same(title, moment["title"]):
                problems = headline_problems(head, said, ())
                if not problems:
                    return head, title or head
                if title and not headline_problems(title, said, ()):  # titeln blir texten i bilden
                    print(f"  {moment['time']}: ingen rubrik, {'; '.join(problems)}.")
                    return "", title
                reason = f"rubriken har fel ({'; '.join(problems)}) och Haikus titel saknas eller har fel"
        except BudgetExceeded as error:
            reason = f"budgeten är slut ({error})"
        except Exception as error:  # nätverk, nyckel: klippet görs ändå
            reason = f"Haiku svarade inte ({type(error).__name__})"
    line = spoken_title(transcript, start, end)
    if not line or _same(line, moment["title"]):
        line = f"Moment {clock(start)}"
    log.warning("efterlikna: replik ur transkriptet som rubrik för %s: %s", moment["time"], reason)
    print(f"  {moment['time']}: repliken ur transkriptet blir rubrik, {reason}.")
    return "", line


def _default_cut(vod_id: str, profile: Profile, settings: Settings) -> Cut:
    def cut(picks: list[PickResult], clip_dir: Path) -> None:
        from .pipeline import clipsmith_config, cut_picks

        mp4 = settings.work_dir / vod_id / f"{vod_id}.mp4"
        if not mp4.exists():
            raise SystemExit(f"VOD:en saknas: {mp4}. Hämta den först.")
        transcript = Transcript.from_json((mp4.parent / "transcript.json").read_text(encoding="utf-8"))
        cut_picks(mp4, transcript, picks, clip_dir, clipsmith_config(profile, settings))
    return cut


def _default_finish(vod_id: str, profile: Profile, settings: Settings, log_: ClipLog, brain,
                    game: str | None) -> Finish:
    def finish(subdir: str) -> list[dict]:
        from .pipeline import signals_mode

        review = brain is not None and not signals_mode(profile, settings)  # snabbläget: ingen bildgranskning
        return finish_vod(vod_id, profile, settings, log_, brain=brain if review else None, game=game,
                          review=review, subdir=subdir)
    return finish


def _model(m: dict) -> str:
    return f"Förebild: {m['url']} ({m['views']} visningar)"


def run(vod_id: str, profile: Profile, settings: Settings, *, log: ClipLog | None = None, brain=None,
        game: str | None = None, max_n: int = MAX_CLIPS, dry_run: bool = False,
        cut: Cut | None = None, finish: Finish | None = None) -> int:
    """Gör egna versioner av de max_n mest visade momenten i facit.yaml. dry_run: bara listan, utan Claude,
    utan klippning och utan att skriva i klipploggen."""
    for problem in profile.problems(settings.root):
        print(f"VARNING: {problem}")
    vod_dir = settings.work_dir / vod_id
    found = load_moments(vod_dir)
    transcript = vod_dir / "transcript.json"
    if not transcript.exists():
        raise SystemExit(f"{transcript} saknas. Transkribera VOD:en först.")
    taken = (lambda s, e: log.overlaps(vod_id, s, e)) if log is not None else None
    moments = choose(found, max_n, profile.min_seconds, profile.max_seconds, _vod_seconds(vod_dir, transcript),
                     taken)
    todo = []
    for n, m in enumerate(moments, 1):
        start, end = m["own"]
        print(f"{n}. {m['time']}  förebild {m['start']:.1f}–{m['end']:.1f} s, egen {start:.1f}–{end:.1f} s  "
              f"{m['title'] or 'Utan titel'}  {_model(m)}")
        if m["taken"]:
            print("   HOPPAR ÖVER: samma del av VOD:en är redan klippt")
            continue
        todo.append((m, start, end))
    if dry_run or not todo:
        if dry_run:
            print(f"Provkörning: {len(todo)} klipp skulle göras. Inget klipptes och Claude anropades inte.")
        return 0
    if log is None:
        log = ClipLog(settings.data_dir / "klipp.db")

    picks = []
    for m, start, end in todo:
        head, title = headline(brain, profile, settings, transcript, m, start, end)
        print(f"   {m['time']}: {head or title}")
        picks.append(PickResult(
            candidate=CandidateMoment(t_center=(start + end) / 2, score=float(m["views"]), sources=["viral"],
                                      reasons=[_model(m)]),
            pick=ClipPick(include=True, start_offset_s=start, end_offset_s=end, title=title, headline=head,
                          reason=f"Egen version av ett viralt klipp. {_model(m)}"),
        ))
    subdir = f"{SUBDIR}/{datetime.now():%Y%m%d-%H%M%S}"  # en mapp per körning, så att gamla råklipp inte blandas in
    clip_dir = settings.out_dir / vod_id / subdir
    clip_dir.mkdir(parents=True, exist_ok=True)
    save_picks(picks, clip_dir / "picks.json")  # före klippningen: ett klipp som hann klippas före ett fel har sina val
    (cut or _default_cut(vod_id, profile, settings))(picks, clip_dir)
    results = (finish or _default_finish(vod_id, profile, settings, log, brain, game))(subdir)
    for result in results:
        if "skipped" in result:
            print(f"HOPPAR ÖVER {result['file']}: {result['skipped']}")
            continue
        index = int(re.match(r"clip_(\d+)", result["file"]).group(1))
        log.update(result["id"], note=_model(todo[index - 1][0]))
        print(f"{'UNDERKÄND' if result['problems'] else 'KLAR'} #{result['id']} {result['file']}")
        for problem in result["problems"]:
            print(f"    problem: {problem}")
        for warning in result.get("warnings", []):
            print(f"    obs: {warning}")
    print(f"Råklippen ligger i {clip_dir}. Klara klipp väntar i Att granska.")
    return 0
