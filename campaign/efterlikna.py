"""Efterlikna virala klipp: gör en egen version av samma moment ur streamerns egen VOD.

Underlaget är work/<VOD>/viral/facit.yaml från `python -m campaign viral vod`. Andras färdiga videor används aldrig:
klippet skärs ur VOD:en, med andra start och slut och en egen rubrik, så att det inte blir en dubblett.
Klippen går sedan igenom vanlig finish och hamnar i Att granska, med länk till förebilden i anteckningen.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import yaml

from clipsmith.llm.base import ClipPick
from clipsmith.llm.prompts import headline_rules
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript
from clipsmith.pipeline import save_picks
from clipsmith.selection.selector import PickResult

from . import bakgrunder, fraga, viralpoang
from .budget import BudgetExceeded
from .cliplog import ClipLog
from .config import Settings
from .finish import hook_fits
from .media import probe
from .profile import Profile
from .repliker import MODEL
from .rubrik import headline_problems
from .smak import load_taste
from .viral import clock
from .workflow import finish_vod, spoken_title

logger = logging.getLogger(__name__)

BEFORE_S = 0.5  # egen start så här mycket före förebildens: hooken är det viktigaste
AFTER_S = 1.5  # eget slut så här mycket efter förebildens
MARGIN_S = 0.5  # när mitten kapas: så här mycket under max_s, för avrundningen av bitarna
MAX_CLIPS = 5  # förval för --max
SUBDIR = "efterlikna"  # råklippen hamnar i out/<VOD>/efterlikna/<tid>/

SYSTEM = """You write the on-screen headline and the title for a short vertical clip cut from a livestream. \
Another clipper already posted a clip of the same moment; write your own words, never their title. \
Base it only on what is said in the transcript. No invented facts. Write in the language given.
Give three different headlines, the best first. Rules for the headlines:
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "headlines": fraga.OPTIONS,
        "title": {"type": "string", "description": "the clip's title, a few words"},
    },
    "required": ["headlines", "title"],
}

Cut = Callable[[list[PickResult], Path], None]
Finish = Callable[[str], list[dict]]


def load_moments(vod_dir: Path) -> list[dict]:
    """Momenten i facit.yaml med förebildens titel, visningar och länk utlästa ur note, och förebildens bitar i
    tidsordning (pieces). En äldre facit.yaml utan pieces har en bit: start till end."""
    path = vod_dir / "viral" / "facit.yaml"
    if not path.exists():
        raise SystemExit(f"{path} saknas. Kör först: python -m campaign viral vod {vod_dir.name} <källor>")
    moments = []
    for m in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("moments") or []:
        note = str(m.get("note") or "")
        views = re.search(r"\((\d+) visningar\)", note)
        urls = re.findall(r"https?://\S+", note)
        title = re.split(r" \(\d+ visningar\)| https?://", note)[0].strip()
        pieces = sorted((float(a), float(b)) for a, b in m.get("pieces") or [(m["start"], m["end"])])
        moments.append({"time": str(m.get("time") or ""), "start": float(m["start"]), "end": float(m["end"]),
                        "pieces": pieces,
                        "views": int(views.group(1)) if views else 0, "url": urls[-1] if urls else "",
                        "title": "" if title.startswith("http") else title})
    return moments


def choose(moments: list[dict], max_n: int, min_s: float, max_s: float, vod_s: float,
           taken: Callable[[float, float], bool] | None = None) -> list[dict]:
    """Flest visningar först, med de egna tiderna i "own". Ett moment vars egna tider överlappar ett redan valt
    blir samma moment, så att --max inte räknar ett klipp som finish_vod sedan hoppar över. taken(start, end)
    säger om de egna tiderna redan är klippta: då kommer momentet med "taken": True och räknas inte i max_n.
    "own" är hela spannet (första bitens start, sista bitens slut) och "keep" de egna bitarna (own_span)."""
    chosen: list[dict] = []
    for m in sorted(moments, key=lambda m: -m["views"]):
        if sum(not c["taken"] for c in chosen) >= max_n:  # före nästa moment, så att --max 0 ger inget
            break
        keep = own_span(m.get("pieces") or [(m["start"], m["end"])], min_s, max_s, vod_s)
        s, e = keep[0][0], keep[-1][1]
        if not any(s < c["own"][1] and c["own"][0] < e for c in chosen):
            chosen.append({**m, "own": (s, e), "keep": keep, "taken": taken is not None and taken(s, e)})
    return chosen


def own_span(pieces: list[tuple[float, float]], min_s: float, max_s: float,
             vod_s: float) -> list[tuple[float, float]]:
    """De egna bitarna, i tidsordning, som förebildens: samma början, samma slut och samma mittdelar bortklippta.
    Mellanrummen mellan förebildens bitar tas bort (bitar som överlappar blir en). Första biten börjar BEFORE_S
    före förebildens start och sista biten slutar AFTER_S efter förebildens slut, inom 0 och VOD:ens längd.
    För kort (under min_s): slutet förlängs, och vid VOD:ens slut starten, som förut.
    För långt (över max_s): mitten tas bort. De första max_s/2 och de sista max_s/2 sekunderna av bitarna blir
    kvar, så att frågan i början (hooken) och svaret i slutet alltid är med; det som ligger mellan dem i det
    färdiga klippet går bort, oavsett vilken bit det ligger i."""
    merged: list[list[float]] = []
    for a, b in sorted(pieces):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    merged[0][0] = max(0.0, merged[0][0] - BEFORE_S)
    merged[-1][1] = min(vod_s, merged[-1][1] + AFTER_S)
    total = sum(b - a for a, b in merged)
    if total < min_s:  # för kort: förläng slutet, och vid VOD:ens slut starten
        merged[-1][1] = min(vod_s, merged[-1][1] + min_s - total)
        merged[0][0] = max(0.0, merged[0][0] - (min_s - sum(b - a for a, b in merged)))
    elif total > max_s:  # för långt: ta bort mitten, behåll början och slutet
        # halva max_s minus MARGIN_S, nedrundat till tiondelar: avrundningen av varje bit till tiondelar och
        # sedan till hela bildrutor kan lägga till några tiondelar, och klippet får aldrig gå över max_s
        head = int((max_s - MARGIN_S) * 5 + 1e-6) / 10
        kept, at = [], 0.0
        for a, b in merged:  # at: var biten börjar i klippet, med mellanrummen borta
            for lo, hi in ((0.0, head), (total - head, total)):
                s, e = max(a, a + lo - at), min(b, a + hi - at)
                if e > s:
                    kept.append([s, e])
            at += b - a
        merged = kept
    return [(round(a, 1), round(b, 1)) for a, b in merged]


def _save_keep(clip_dir: Path, keeps: list[list[tuple[float, float]]]) -> None:
    """De egna bitarna i råklippets ordfil (clip_NN_*.words.json) som "keep", i sekunder från råklippets start
    som orden. Råklippet är hela spannet; finish tar bara med bitarna (timemap.plan). Ett klipp i en bit får
    inget keep och blir som förut."""
    for path in sorted(clip_dir.glob("clip_*.words.json")):
        number = re.match(r"clip_(\d+)", path.name)
        keep = keeps[int(number.group(1)) - 1] if number and 0 < int(number.group(1)) <= len(keeps) else []
        if len(keep) < 2:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        data["keep"] = [[round(a - keep[0][0], 3), round(b - keep[0][0], 3)] for a, b in keep]
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _vod_seconds(vod_dir: Path, transcript: Path) -> float:
    mp4 = vod_dir / f"{vod_dir.name}.mp4"
    if mp4.exists():
        return probe(mp4)["duration"]
    segments = Transcript.from_json(transcript.read_text(encoding="utf-8")).segments
    return max((w.end for s in segments for w in s.words), default=max((s.end for s in segments), default=0.0))


def _words(transcript: Path) -> list[dict]:
    segments = json.loads(transcript.read_text(encoding="utf-8")).get("segments", [])
    return [w for s in segments for w in s.get("words") or [] if w["word"].strip()]


def _said(transcript: Path, start: float, end: float) -> str:
    return " ".join(w["word"].strip() for w in _words(transcript) if start <= w["start"] < end)


def _same(text: str, title: str) -> bool:
    """Förebildens titel, utan skiljetecken och versaler, är texten eller finns i den."""
    norm = re.sub(r"[^\w]", "", title.lower())
    return bool(norm) and norm in re.sub(r"[^\w]", "", text.lower())


def _mode(profile: Profile, settings: Settings) -> str:
    """Bildläget som klippet skärs i. Tomt när kampanjens config saknas."""
    from .pipeline import clipsmith_config

    try:
        return clipsmith_config(profile, settings).reframe.mode
    except ValueError:
        return ""


def _written(brain, profile: Profile, settings: Settings, clip: fraga.Clip, moment: dict) -> tuple[str, str, str] | str:
    """(headline, title, varning) från Haiku, eller skälet när inget av svaret går att använda."""
    taste = load_taste(profile.style, settings.root)
    system = SYSTEM + headline_rules(clip.mode) + fraga.own_rules(clip.rules) + (f"\n\nWhat makes clips in this style spread:\n{taste}" if taste else "")
    content = f"Language: {profile.language}\nTranscript of the clip:\n{clip.said}"
    answer = brain.ask(purpose="efterlikna", model=MODEL, system=system, content=content, schema=SCHEMA, max_tokens=600)
    title = str(answer.get("title") or "").strip()
    if _same(title, moment["title"]):
        return "Haiku gav förebildens titel"
    # en kampanj som inte visar rubriken får varken ett nytt försök eller en varning
    found, warning = fraga.headlines(answer.get("headlines"), clip, brain if profile.hook_text else None, MODEL)
    if found:
        return found[0], title or found[0], warning if profile.hook_text else ""
    if title and not headline_problems(title, clip.said, (), clip.mode):  # titeln blir texten i bilden
        print(f"  {moment['time']}: ingen rubrik, inget förslag klarade rubrikkontrollen.")
        return "", title, warning if profile.hook_text else ""
    return "inget förslag och ingen titel klarade rubrikkontrollen"


def headline(brain, profile: Profile, settings: Settings, transcript: Path, moment: dict,
             start: float, end: float, mode: str) -> tuple[str, str, str]:
    """(headline, title, varning) från Haiku. Rubriken öppnar en fråga som klippet svarar på (fraga.headlines).
    Klarar inget förslag kontrollen blir det ingen headline, och Haikus titel behålls om den klarar den. Utan
    Claude, vid slut budget, fel eller förebildens titel: en replik ur transkriptet som titel och ingen headline
    (då blir titeln texten i bilden)."""
    spans = moment.get("keep") or [(start, end)]  # bara bitarna, inte den kapade mitten
    reason = "ingen Claude-nyckel"
    if brain is not None and brain.available:
        clip = fraga.Clip(words=fraga.clip_words(_words(transcript), spans), length=sum(b - a for a, b in spans),
                          mode=mode, language=profile.language, rules=fraga.campaign_rules(profile, settings),
                          fits=lambda text: not _same(text, moment["title"])
                          and hook_fits(profile, settings.root, text, frame=mode))
        try:
            written = _written(brain, profile, settings, clip, moment)
            if not isinstance(written, str):
                return written
            reason = written
        except BudgetExceeded as error:
            reason = f"budgeten är slut ({error})"
        except Exception as error:  # nätverk, nyckel: klippet görs ändå
            reason = f"Haiku svarade inte ({type(error).__name__})"
    # första biten med tal, inte den kapade mitten
    line = next((x for a, b in spans if (x := spoken_title(transcript, a, b))), "")
    if not line or _same(line, moment["title"]):
        line = f"Moment {clock(start)}"
    logger.warning("efterlikna: replik ur transkriptet som rubrik för %s: %s", moment["time"], reason)
    print(f"  {moment['time']}: repliken ur transkriptet blir rubrik, {reason}.")
    return "", line, fraga.WARNING if profile.hook_text else ""


def _default_cut(vod_id: str, profile: Profile, settings: Settings) -> Cut:
    bakgrunder.require(profile, settings.root)

    def cut(picks: list[PickResult], clip_dir: Path) -> None:
        from .pipeline import clipsmith_config, cut_picks

        mp4 = settings.work_dir / vod_id / f"{vod_id}.mp4"
        if not mp4.exists():
            raise SystemExit(f"VOD:en saknas: {mp4}. Hämta den först.")
        transcript = Transcript.from_json((mp4.parent / "transcript.json").read_text(encoding="utf-8"))
        cut_picks(mp4, transcript, picks, clip_dir, clipsmith_config(profile, settings), settings.encoder)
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
    from . import metrics  # metrics -> schedule -> aterskapa: cirkelimport på modulnivå

    return metrics.model_note(m["url"], m["views"])


def _grade(log: ClipLog, clip_id: int, brain, settings: Settings) -> None:
    """Viralpoängen (campaign.viralpoang) på det färdiga klippet. Utan betyg blir score None, inte valets 0,
    så att klippet inte ser ut att ha fått 0 poäng."""
    try:
        if brain is None or not brain.available:
            raise ValueError("ingen Claude-nyckel")
        r = viralpoang.grade(log.get(clip_id), brain, settings)
        log.set_grade(clip_id, r["score"], r["subscores"])
    except (ValueError, BudgetExceeded, RuntimeError) as error:
        log.update(clip_id, score=None, subscores=None)
        print(f"    ingen viralpoäng: {error}")
    except Exception as error:  # noqa: BLE001  nätverk, API: klippet finns ändå, som för rubriken ovan
        log.update(clip_id, score=None, subscores=None)
        print(f"    ingen viralpoäng: Claude svarade inte ({type(error).__name__})")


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
    # dubblettspärren gäller alltid, också i en provkörning
    log = log if log is not None else ClipLog(settings.data_dir / "klipp.db")
    moments = choose(found, max_n, profile.min_seconds, profile.max_seconds, _vod_seconds(vod_dir, transcript),
                     lambda s, e: log.overlaps(vod_id, s, e))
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
    _make(vod_id, profile, settings, log, brain, game, todo, transcript, cut, finish)
    return 0


def _make(vod_id: str, profile: Profile, settings: Settings, log: ClipLog, brain, game: str | None,
          todo: list[tuple[dict, float, float]], transcript: Path, cut: Cut | None,
          finish: Finish | None) -> list[dict]:
    """Klipp momenten i todo, kör finish och skriv förebilden i anteckningen. Svarar med finish resultat för
    klippen som gjordes, med momentet under "moment"."""
    mode = "" if cut else _mode(profile, settings)  # ett format (cut) har sitt eget bildläge och en kort rubrik
    cut = cut or _default_cut(vod_id, profile, settings)  # före Claude: utan bakgrunder i split stoppar det här
    picks = []
    for m, start, end in todo:
        head, title, warning = headline(brain, profile, settings, transcript, m, start, end, mode)
        print(f"   {m['time']}: {head or title}")
        picks.append(PickResult(
            candidate=CandidateMoment(t_center=(start + end) / 2, score=float(m["views"]), sources=["viral"],
                                      reasons=[_model(m)]),
            pick=ClipPick(include=True, start_offset_s=start, end_offset_s=end, title=title, headline=head,
                          headline_warning=warning, reason=f"Egen version av ett viralt klipp. {_model(m)}"),
        ))
    subdir = f"{SUBDIR}/{datetime.now():%Y%m%d-%H%M%S}"  # en mapp per körning, så att gamla råklipp inte blandas in
    clip_dir = settings.out_dir / vod_id / subdir
    clip_dir.mkdir(parents=True, exist_ok=True)
    save_picks(picks, clip_dir / "picks.json")  # före klippningen: ett klipp som hann klippas före ett fel har sina val
    cut(picks, clip_dir)
    _save_keep(clip_dir, [m["keep"] for m, _, _ in todo])
    results = (finish or _default_finish(vod_id, profile, settings, log, brain, game))(subdir)
    made = []
    for result in results:
        if "skipped" in result:
            print(f"HOPPAR ÖVER {result['file']}: {result['skipped']}")
            continue
        index = int(re.match(r"clip_(\d+)", result["file"]).group(1))
        log.update(result["id"], note=_model(todo[index - 1][0]))
        _grade(log, result["id"], brain, settings)
        print(f"{'UNDERKÄND' if result['problems'] else 'KLAR'} #{result['id']} {result['file']}")
        for problem in result["problems"]:
            print(f"    problem: {problem}")
        for warning in result.get("warnings", []):
            print(f"    obs: {warning}")
        made.append({**result, "moment": todo[index - 1][0]})
    print(f"Råklippen ligger i {clip_dir}. Klara klipp väntar i Att granska.")
    return made


VOD_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")  # mappens namn i work/, som POST /efterlikna


def local_vod(settings: Settings, vod_id: object) -> bool:
    """VOD:en och dess transkript finns i work/<vod>/."""
    if not isinstance(vod_id, str) or not VOD_ID.fullmatch(vod_id):
        return False
    folder = settings.work_dir / vod_id
    return (folder / f"{vod_id}.mp4").is_file() and (folder / "transcript.json").is_file()


def models(log: ClipLog) -> set[str]:
    """Förebildernas länkar för alla klipp i loggen, i vilken status som helst. Loggen läses en gång."""
    from . import metrics

    return {url for clip in log.list() if (url := metrics.model_url(clip["note"]))}


def recreated(log: ClipLog, url: str) -> bool:
    """Ett klipp med förebilden url finns redan i loggen, i vilken status som helst."""
    return url in models(log)


recreate_lock = threading.Lock()  # daily och knappen Recreate gör aldrig samma förebild samtidigt


def run_one(settings: Settings, log: ClipLog, profile: Profile, clip: dict, *, brain=None,
            game: str | None = None, cut: Cut | None = None, finish: Finish | None = None) -> int | None:
    """Återskapa ett toppklipp ur listan (viral/<profil>.json) ur vår egen VOD, på platsen i clip["location"].
    Klippet följer förebildens bitar (own_span) och får 1 variant (versions.variant) när det inte har problem;
    ett fel i varianten stoppar inte klippet. Svarar med klippets id, eller None när ett klipp från samma
    förebild redan finns, VOD:en inte är lokal, samma del av VOD:en redan är klippt eller finish hoppade över.
    Ett anrop i taget (recreate_lock): det andra ser sedan att förebilden redan är gjord."""
    with recreate_lock:
        return _run_one(settings, log, profile, clip, brain=brain, game=game, cut=cut, finish=finish)


def _run_one(settings: Settings, log: ClipLog, profile: Profile, clip: dict, *, brain, game: str | None,
             cut: Cut | None, finish: Finish | None) -> int | None:
    url, place = str(clip.get("url") or ""), clip.get("location") or {}
    vod_id = str(place.get("vod_id") or "")
    if not _can_recreate(settings, log, url, vod_id):
        return None
    start, end = float(place["start_s"]), float(place["end_s"])
    transcript = settings.work_dir / vod_id / "transcript.json"
    vod_s = _vod_seconds(settings.work_dir / vod_id, transcript)
    keep = own_span([(start, end)], profile.min_seconds, profile.max_seconds, vod_s)
    own_start, own_end = keep[0][0], keep[-1][1]
    if log.overlaps(vod_id, own_start, own_end):
        return None
    moment = {"time": clock(start), "start": start, "end": end, "pieces": [(start, end)], "keep": keep,
              "views": int(clip.get("views") or 0), "url": url, "title": str(clip.get("title") or "")}
    made = _make(vod_id, profile, settings, log, brain, game, [(moment, own_start, own_end)], transcript, cut, finish)
    if not made:
        return None
    if not made[0]["problems"]:
        _variant(settings, log, made[0]["id"])
    return made[0]["id"]


def _can_recreate(settings: Settings, log: ClipLog, url: str, vod_id: str) -> bool:
    """Förebilden har en länk, VOD:en är lokal och inget klipp har förebilden än."""
    return bool(url) and local_vod(settings, vod_id) and not recreated(log, url)


def _variant(settings: Settings, log: ClipLog, clip_id: int) -> None:
    """1 variant av klippet (versions.variant) under editor.lock, med originalets not så att den räknas som
    återskapad. Ett fel loggas: klippet finns ändå."""
    from . import editor, versions  # cirkelimporten schedule -> editor -> drafts -> versions

    try:
        with editor.lock:
            editor.editing = clip_id
            try:
                new_id = versions.variant(settings, log, clip_id)
            finally:
                editor.editing = None
        log.update(new_id, note=log.get(clip_id)["note"])
    except (Exception, SystemExit) as error:  # noqa: BLE001  SystemExit: log.get eller update utan klippet
        logger.warning("Ingen variant av klipp %s: %s", clip_id, error)
