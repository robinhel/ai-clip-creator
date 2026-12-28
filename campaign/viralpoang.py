"""Viralpoäng på varje klipp: hur troligt det är att klippet sprids, 0-100, med en mening om varför.

Samma skala som clipsmiths urval (SCORED_SYSTEM_PROMPT): delar 0-25, poängen räknas med clipsmiths total(). Klipp som saknar
poäng (till exempel från efterlikna, eller äldre klipp) får den av Haiku via Brain, så att budgeten loggas.
Meningen (why) räknas utan anrop ur delpoängen, rubriken och längden. Rubrik och längd ändrar inte talet.

Poängen här är Haikus råa summa av de fyra delarna för ett klipp i taget. Pipelinens poäng är kalibrerad inom
VOD:en (RANK_PROMPT jämför klippen sida vid sida), så samma tal betyder inte exakt samma sak i de två.

    python -m campaign.viralpoang             sätter poäng på klipp som saknar den
    python -m campaign.viralpoang --provkor   visar vad som skulle göras, utan anrop
    python -m campaign.viralpoang --jamfor    poäng mot visningar för postade klipp, utan anrop
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

from clipsmith.llm.base import ARC_TYPES, STORY_PARTS, SUBSCORES as PARTS, subscores, total
from clipsmith.llm.prompts import STORY_GRADES

from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .caption import headline_text
from .cliplog import ClipLog
from .config import Settings, load_settings
from .profile import load_profile
from .smak import load_taste
from .statistik import ALPHA, MATURE_DAYS, percent, spearman_p

MODEL = "claude-haiku-5-5"  # samma Haiku som viral_analys.py och repliker.py
NAMES = {"hook": "hook", "engagement": "engagemang", "value": "värde", "shareability": "delbarhet",
         "narrative": "berättelse"}
NEUTER = {"engagement", "value"}  # ett engagemang, ett värde: starkt, svagt
STRONG, WEAK = 18, 12  # delpoäng från 18 är stark, till och med 12 svag
# samma mål som metrics.VIRAL_VIEWS, som ger cirkelimport när modulen startas först
GOAL_VIEWS = 2000
CHECK_MIN = 12  # så många mogna klipp behövs innan check säger något om sambandet
VIRAL_MIN_S, VIRAL_MAX_S = 16, 32  # de flesta virala klipp är 16-32 s (smak/gta.md)

SYSTEM = """\
You grade one short vertical clip (TikTok, Reels, Shorts) cut from a streamer's Twitch stream: how likely
it is to spread. You get what is said in the clip, its title, its headline on screen, its length and the
campaign's notes on what makes clips spread. Answer with the tool.

Grade each part from 0 to 25:
- hook: read only the first sentence of the clip, as a stranger scrolling past with no context.
  Give 20 or more ONLY when that sentence alone stops them: a bold claim, a number, something
  at stake, or a question they want answered. Greetings, small talk or a sentence that needs
  earlier context get 10 or less.
- engagement: the clip holds attention to the end with rising tension, a reaction or a payoff.
- value: the viewer gets something: a laugh, a surprise, a skill, a strong opinion.
- shareability: someone would send it to a friend or comment on it.
""" + STORY_GRADES + """\
Be strict. Most moments total 40-60. A total of 80 or more is rare.
Grade only what is said and shown in the text you get. Do not guess at things that are not there."""

SCHEMA = {
    "type": "object",
    "properties": {
        **{part: {"type": "integer", "minimum": 0, "maximum": 25} for part in (*PARTS, *STORY_PARTS)},
        "arc_type": {"type": "string", "enum": list(ARC_TYPES)},
    },
    "required": [*PARTS, *STORY_PARTS, "arc_type"],
}


def needs_grade(clip: dict) -> bool:
    """Klippet saknar ett riktigt betyg: ingen poäng, eller 0 utan delpoäng (ClipPicks standardvärde)."""
    return clip.get("score") is None or (clip["score"] == 0 and not clip.get("subscores"))


def _length(clip: dict) -> float | None:
    if clip.get("length_s"):
        return float(clip["length_s"])
    if clip.get("start_s") is not None and clip.get("end_s") is not None:
        return float(clip["end_s"]) - float(clip["start_s"])
    return None


def _part(part: str, value: int) -> str:
    word = "stark" if value >= STRONG else "svag" if value <= WEAK else "okej"
    if part in NEUTER and word != "okej":
        word += "t"
    return f"{word} {NAMES[part]} ({value}/25)"


def why(clip: dict) -> str:
    """En mening på svenska om poängen, utan anrop. Tom utan delpoäng."""
    subs = clip.get("subscores")
    if not subs:
        return ""
    values = {part: int(subs.get(part) or 0) for part in PARTS}
    best = max(PARTS, key=lambda p: values[p])
    worst = min(PARTS, key=lambda p: values[p])
    if values[best] == values[worst]:
        parts = f"jämna delar ({values[best]}/25 var)"
    elif values[worst] >= STRONG:  # den svagaste är också stark: nämn bara den starkaste
        parts = f"{_part(best, values[best])}, inga svaga delar"
    else:
        parts = f"{_part(best, values[best])}, {_part(worst, values[worst])}"
    if subs.get("narrative") is not None:  # nya fas 2: berättelsen först
        parts = f"{_part('narrative', int(subs['narrative']))}; {parts[0].lower()}{parts[1:]}"
    # texten i bilden: rubriken, annars titeln (caption.headline_text)
    extra = ["Rubrik finns" if headline_text(clip) else "Ingen rubrik"]
    length = _length(clip)
    if length is not None:
        length = round(
            length
        )  # avrundas först, så att 15,6 s blir 16 s och räknas som virala klipp
        seconds = f"{length} s"
        if length < VIRAL_MIN_S:
            extra.append(f"{seconds}, kortare än virala klipp ({VIRAL_MIN_S}–{VIRAL_MAX_S} s)")
        elif length > VIRAL_MAX_S:
            extra.append(f"{seconds}, längre än virala klipp ({VIRAL_MIN_S}–{VIRAL_MAX_S} s)")
        else:
            extra.append(f"{seconds} som virala klipp")
    return f"{parts[0].upper()}{parts[1:]}. {', '.join(extra)}."


def said(transcript: Path, start: float, end: float) -> str:
    """Det som sägs mellan start och end i transcript.json. Ord när de finns, annars hela meningar som börjar
    i klippet. Kastar ValueError för ett trasigt transkript."""
    segments = json.loads(transcript.read_text(encoding="utf-8")).get("segments", [])
    out = []
    for s in segments:
        if s.get("words"):
            out += [
                w["word"].strip()
                for w in s["words"]
                if start <= w["start"] < end and w["word"].strip()
            ]
        elif start <= s.get("start", -1) < end and (s.get("text") or "").strip():
            out.append(s["text"].strip())
    return " ".join(out)


def _problem(clip: dict, settings: Settings) -> str | None:
    """Varför klippet inte går att betygsätta utan anrop, eller None."""
    if clip.get("start_s") is None or clip.get("end_s") is None:
        return "tider saknas"
    if not (settings.work_dir / clip["vod_id"] / "transcript.json").exists():
        return f"transkript saknas: work/{clip['vod_id']}/transcript.json"
    return None


def grade(clip: dict, brain: Brain, settings: Settings) -> dict:
    """Haikus delpoäng för klippet: {"score": total(), "subscores": {...}}. Kastar ValueError när klippet
    inte går att betygsätta, och Brains fel när anropet misslyckas."""
    problem = _problem(clip, settings)
    if problem:
        raise ValueError(problem)
    text = said(
        settings.work_dir / clip["vod_id"] / "transcript.json", clip["start_s"], clip["end_s"]
    )
    if not text:
        raise ValueError("inget sägs i klippet")
    try:
        profile = load_profile(clip["profile"], settings.profiles_dir)
    except SystemExit as error:  # load_profile avslutar med ett meddelande när profilen saknas
        raise ValueError(f"kampanjen {clip['profile']} går inte att läsa: {error}") from None
    taste = load_taste(profile.style, settings.root)
    length = _length(clip)
    content = (
        f"Title: {clip.get('title') or 'none'}\n"
        f"Headline on screen: {headline_text(clip) or 'none'}\n"
        f"Length: {f'{length:.0f} s' if length is not None else 'unknown'}\n"
        + (f"\nWhat makes clips spread in this campaign:\n{taste}\n" if taste else "")
        + f"\nWhat is said in the clip:\n{text}"
    )
    answer = brain.ask(
        purpose="viralpoang",
        model=MODEL,
        system=SYSTEM,
        content=content,
        schema=SCHEMA,
        max_tokens=300,
    )
    grades = subscores(answer) or dict.fromkeys(PARTS, 0)
    return {"score": total(grades), "subscores": grades}


def _bands(rows: list[dict]) -> list[dict]:
    """Klippen i tre lika stora grupper efter poäng, lägst först."""
    rows = sorted(rows, key=lambda r: r["score"])
    edges = [round(len(rows) * k / 3) for k in range(4)]
    bands = []
    for start, end in zip(edges, edges[1:], strict=False):
        views = [r["views"] for r in rows[start:end]]
        bands.append(
            {
                "score_min": rows[start]["score"],
                "score_max": rows[end - 1]["score"],
                "count": len(views),
                "median_views": round(median(views)),
                "reached": sum(v >= GOAL_VIEWS for v in views),
            }
        )
    return bands


def _state(link: tuple[float, float] | None) -> str:
    if link is None or link[1] > ALPHA:
        return "no_link"
    return "works" if link[0] > 0 else "backwards"


def _link(rows: list[dict], dates: list[float]) -> dict:
    """Svaret om sambandet mellan poäng och visningar, med datumet borträknat."""
    link = spearman_p([r["score"] for r in rows], [r["views"] for r in rows], dates)
    rho, p = link or (None, None)
    return {"state": _state(link), "rho": rho, "p": p, "bands": _bands(rows)}


def _best_posts(posts: list[dict], limit: datetime) -> dict[int, tuple[int, float]]:
    """Per klipp: visningarna för inlägget med flest, och när det kom ut. Bara inlägg från limit eller tidigare."""
    from .visningar import _created

    best: dict[int, tuple[int, float]] = {}
    for post in posts:
        created = _created(post)
        if post["views"] is None or not created:
            continue
        if created <= limit:
            found = (post["views"], created.timestamp())
            best[post["clip_id"]] = max(found, best.get(post["clip_id"], found))
    return best


def _family(clip: dict) -> int:
    """Originalets id. version_of pekar alltid på originalet, aldrig på en annan version (versions._root)."""
    return clip["version_of"] or clip["id"]


def _rows(clips: list[dict], best: dict[int, tuple[int, float]]) -> list[dict]:
    """En rad per familj, för klippet med flest visningar, högst poäng först."""
    mature = sorted((c for c in clips if c["id"] in best), key=lambda c: best[c["id"]])
    top = {_family(c): c for c in mature}  # den sista, med flest visningar, blir kvar
    return [
        {"clip_id": c["id"], "title": c["title"], "score": c["score"], "views": best[c["id"]][0]}
        for c in sorted(top.values(), key=lambda c: -c["score"])
    ]


def _families(clips: list[dict]) -> set[int]:
    return {_family(c) for c in clips}


def check(log: ClipLog, now: datetime | None = None) -> dict:
    """Stämmer poängen med visningarna? Alla kampanjer ihop. Ett klipp och dess versioner har samma poäng och
    räknas därför som ett, med det mogna inlägget som har flest visningar. Samband, p och grupper finns bara
    från CHECK_MIN klipp. Datumet räknas bort, så att ett konto som växer inte ser ut som en poäng som stämmer."""
    posts = log.posts()
    # shortcut: åldern räknas till nu, inte till mätningen. visningar.py sparar bara ökande siffror, så senaste
    # mätningen vore för tidig för ett klipp som stannat av. Byt när varje mätning sparas med sin tid.
    best = _best_posts(posts, (now or datetime.now(UTC)) - timedelta(days=MATURE_DAYS))
    posted = {post["clip_id"] for post in posts}
    clips = [c for c in log.list() if c["id"] in posted]
    scored = [c for c in clips if not needs_grade(c)]
    rows = _rows(scored, best)
    answer = {
        "state": "too_few",
        "n": len(rows),
        "needed": CHECK_MIN,
        "waiting": len(_families(scored)) - len(rows),
        "unscored": len(_families([c for c in clips if c["id"] in best]) - _families(scored)),
        "rho": None,
        "p": None,
        "bands": [],
        "clips": rows,
    }
    if len(rows) < CHECK_MIN:
        return answer
    return {**answer, **_link(rows, [best[r["clip_id"]][1] for r in rows])}


def _run(log: ClipLog, settings: Settings, dry_run: bool) -> int:
    todo = [c for c in log.list() if needs_grade(c)]
    if not todo:
        print("Alla klipp har poäng.")
        return 0
    brain = None
    if not dry_run:
        brain = Brain(settings, budget_from_settings(settings))
        if not brain.available:
            print("ANTHROPIC_API_KEY saknas i .env. Inget gjordes.")
            return 1
    done = 0
    for clip in todo:
        problem = _problem(clip, settings)
        if dry_run:
            print(
                f"#{clip['id']}: "
                + (f"hoppas över, {problem}" if problem else "får poäng av Haiku")
            )
            continue
        try:
            result = grade(clip, brain, settings)
        except BudgetExceeded as error:
            print(f"Budgeten är slut, stoppar: {error}")
            break
        except Exception as error:  # noqa: BLE001  ett klipp som inte går stoppar inte resten
            print(f"#{clip['id']}: hoppas över, {type(error).__name__}: {error}")
            continue
        text = why({**clip, **result})
        log.set_grade(clip["id"], result["score"], result["subscores"])
        done += 1
        print(f"#{clip['id']}: {result['score']}. {text}")
    if not dry_run:
        print(f"Klart: {done} av {len(todo)} klipp fick poäng.")
    return 0


ANSWERS = {
    "works": "Poängen stämmer: högre poäng ger fler visningar.",
    "backwards": "Poängen är baklänges: högre poäng ger färre visningar.",
    "no_link": "Inget samband: poängen säger inget om visningarna.",
}


def _compare(log: ClipLog) -> int:
    """Skriver svaret från check på enkel svenska."""
    answer = check(log)
    for c in answer["clips"]:
        print(f"#{c['clip_id']}  poäng {c['score']:>3}  visningar {c['views']}")
    for b in answer["bands"]:
        print(
            f"Poäng {b['score_min']}-{b['score_max']}: {b['count']} klipp, "
            f"i mitten {b['median_views']} visningar, {b['reached']} nådde målet."
        )
    if answer["state"] == "too_few":
        print(f"För få klipp: {answer['n']} av {answer['needed']}.")
    else:
        print(ANSWERS[answer["state"]])
    if answer["p"] is not None:
        print(f"Samband {answer['rho']:.2f} (-1 till 1). Risk för slump: {percent(answer['p'])}.")
    print(f"Väntar på visningar eller 7 dagar: {answer['waiting']}.")
    print(f"Utan poäng: {answer['unscored']}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m campaign.viralpoang", description=__doc__.split("\n")[0]
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--provkor", action="store_true", help="Visa vad som skulle göras, utan anrop"
    )
    group.add_argument(
        "--jamfor", action="store_true", help="Poäng mot visningar för postade klipp"
    )
    args = parser.parse_args(argv)
    settings = load_settings()
    log = ClipLog(settings.data_dir / "klipp.db")
    if args.jamfor:
        return _compare(log)
    return _run(log, settings, dry_run=args.provkor)


if __name__ == "__main__":
    raise SystemExit(main())
