"""Gör klippen från en clipsmith-körning kampanjklara och lägger dem i godkänn-kön."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from clipsmith.llm.base import subscores
from clipsmith.selection.selector import SIGNALS_REASON
from clipsmith.settings import CaptionConfig, ReframeConfig

from . import bakgrunder, fraga
from .brain import Brain
from .budget import BudgetExceeded
from .caption import PLACEHOLDER, build_caption, headline_text
from .cliplog import ClipLog
from .config import Settings
from .editor import edit_meta, source_path
from .effektfinish import finish as finish_with_effects
from .finish import finish_clip, hook_clean, hook_fits
from .media import probe
from .profile import Profile
from .review import review_clip, stacked_split
from .rubrik import headline_problems
from .rules import check_clip, check_source
from .subtitles import load_words, save_words
from .timemap import prepare

NO_WORD_FILE = ("The bottom half is black: the clip has no word file, so the background video could not be added. "
                "Make the clip in the app instead.")
FORCED_REASON = "Claude valde inte klippet. Det togs med för att nå min_picks."


class RunCancelled(Exception):
    """Robin tryckte Avbryt. Körningen stoppar mellan två steg, så att inga halva filer blir kvar."""


def load_picks(path: Path) -> list[dict]:
    """Läs clipsmiths picks.json. Klipp nummer N hör ihop med rad N i filen."""
    if not path.exists():
        return []
    picks = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        pick = item.get("pick", {})
        reason = pick.get("reason") or ""
        forced = reason.startswith("Force-accepted")  # clipsmiths min_picks, inte Claudes val
        picks.append(
            {
                "start": pick.get("start_offset_s"),
                "end": pick.get("end_offset_s"),
                "title": pick.get("title") or pick.get("title_es") or "",
                # kort rad för bilden (val v2); tom i äldre picks
                "headline": pick.get("headline", ""),
                "headline_warning": pick.get("headline_warning", ""),  # rubriken öppnar ingen fråga
                "tags": pick.get("tags") or [],  # Claudes sökord; tom i äldre picks
                "format": pick.get("format"),
                "signals": item.get("candidate", {}).get("sources", []),
                # None för picks från före betyget och för snabbläget: inget betyg från Claude att visa
                "score": None if forced or reason.startswith(SIGNALS_REASON) else pick.get("score"),
                "reason": FORCED_REASON if forced else reason,
                # Claudes delpoäng 0-25 (val v2, nya fas 2). None när svaret saknade dem: då sparade clipsmith nollor.
                "subscores": None if forced else subscores(pick),
            }
        )
    return picks


TITLE_WORDS = 8


def spoken_title(transcript: Path, start: float | None, end: float | None) -> str:
    """Snabbläget har ingen rubrik från Claude. De första orden som sägs i klippet blir rubriken, så att klippet
    går att granska. Tomt när inget sägs eller transkriptet saknas."""
    if start is None or end is None or not transcript.exists():
        return ""
    try:
        segments = json.loads(transcript.read_text(encoding="utf-8")).get("segments", [])
    except ValueError:
        return ""
    said = [w["word"].strip() for s in segments for w in s.get("words") or []
            if start <= w["start"] < end and w["word"].strip()]
    if not said:
        return ""
    title = " ".join(said[:TITLE_WORDS])
    if len(said) > TITLE_WORDS:
        title = title.rstrip(",;:") + "…"
    return title[0].upper() + title[1:]


def title_from_name(path: Path) -> str:
    """clip_03_too_close_call.mp4 blir 'Too close call'."""
    words = re.sub(r"^clip_\d+_?", "", path.stem).replace("_", " ").strip()
    return words.capitalize() or path.stem


def _save(log: ClipLog, redo: dict | None, common: dict, **fields) -> int | None:
    """Spara klippet i loggen. Ett underkänt klipp som görs om behåller sin rad.

    Returnerar None om klippet har ändrats under tiden, t.ex. nekats i kön.
    """
    if redo is None:
        return log.add(**common, **fields)
    if log.get(redo["id"])["status"] != "underkand":
        return None
    picked = {key: common[key] for key in ("title", "headline", "start_s", "end_s", "score", "reason", "subscores",
                                           "tags")}
    picked["tags"] = picked["tags"] or redo["tags"]  # picks utan taggar: klippets taggar är reserven
    if common.get("clip_format"):
        picked["format"] = common["clip_format"]
    log.update(redo["id"], **picked, **fields)
    return redo["id"]


def _raw_clips(vod_id: str, settings: Settings, subdir: str | None) -> tuple[Path, list[Path], list[dict]]:
    """Mappen med råklippen, råklippen och valen från clipsmith."""
    clip_dir = settings.out_dir / vod_id / subdir if subdir else settings.out_dir / vod_id
    files = sorted(clip_dir.glob("clip_*.mp4"))
    if not files:
        raise SystemExit(f"No clips found in {clip_dir}. Run clipsmith first.")
    own = clip_dir / "picks.json"  # en körning i out/<vod>/run_<id>/ har sina egna val
    return clip_dir, files, load_picks(own if own.exists() else settings.work_dir / vod_id / "picks.json")


def _pick_background(src: Path, words: dict, settings: Settings) -> None:
    """split: nästa bakgrund i tur, sparad i ordfilen, så att klippet behåller den när det görs om."""
    reframe = words["reframe"]
    if reframe["mode"] != "split" or reframe.get("background"):
        return
    reframe["background"] = bakgrunder.next_file(settings.root)
    save_words(src, words["words"], CaptionConfig(**words["caption"]), ReframeConfig(**reframe), source_path(src),
               hook=words.get("hook"), keep=words.get("keep"))


def _black_half(words: dict | None, profile: Profile, settings: Settings) -> list[str]:
    """clipsmith run-vod skriver ingen ordfil. Då vet finish inte att klippet är split, och bakgrunden saknas."""
    return [NO_WORD_FILE] if words is None and bakgrunder.wanted(profile, settings.root) else []


def _usable(headline: str, said: str, mode: str, profile: Profile, settings: Settings) -> str:
    """Rubriken, eller "" när den har fel. I split måste den också rymmas i rutan på skarven."""
    fits = mode != "split" or hook_fits(profile, settings.root, headline, frame=mode)
    return headline if fits and not headline_problems(headline, said, (), mode) else ""


def _headline_notes(pick: dict, headline: str, mode: str, profile: Profile) -> list[str]:
    """Varningen om rubriken. split utan rubrik visar titeln, som ingen har kontrollerat: klipp ur chatten,
    sökningen och egna ögonblick."""
    unchecked = mode == "split" and profile.hook_text and not headline
    warning = pick.get("headline_warning") or (fraga.WARNING if unchecked else "")
    return [warning] if warning else []


def finish_vod(
    vod_id: str,
    profile: Profile,
    settings: Settings,
    log: ClipLog,
    brain: Brain | None = None,
    game: str | None = None,
    review: bool = True,
    subdir: str | None = None,
    stop: Callable[[], None] = lambda: None,  # kastar RunCancelled när Robin har avbrutit
) -> list[dict]:
    """Gå igenom out/<vod_id>/clip_*.mp4 och gör varje klipp kampanjklart."""
    clip_dir, files, picks = _raw_clips(vod_id, settings, subdir)
    existing = {clip["file"]: clip for clip in log.list()}

    results: list[dict] = []
    for src in files:
        stop()  # före varje klipp: klara klipp är sparade, och inget nytt klipp eller anrop till Claude börjar
        # Ordfilen finns bara när appen skar klippet utan undertext. Saknas den, eller hör den till ett annat
        # råklipp, bränns ingen undertext: den kan redan vara inbränd.
        words = load_words(src, source_path(src))
        shape = (words or {}).get("reframe", {})
        mode = shape.get("mode", "")
        index = int(re.match(r"clip_(\d+)", src.name).group(1))
        pick = picks[index - 1] if 0 < index <= len(picks) else {}
        title = pick.get("title") or title_from_name(src)
        headline = hook_clean(pick.get("headline") or "")  # "" utan headline
        start, end = pick.get("start"), pick.get("end")
        from .efterlikna import _said  # här: efterlikna importerar workflow
        transcript = settings.work_dir / vod_id / "transcript.json"
        if headline:
            try:
                # efterliknas bitar (keep, från råklippets start): bara de hörs i klippet, inte den kapade mitten
                keep = (words or {}).get("keep") if None not in (start, end) else None
                spans = [(start + a, start + b) for a, b in keep] if keep else [(start, end)]
                said = " ".join(_said(transcript, a, b) for a, b in spans) \
                    if None not in (start, end) and transcript.exists() else ""
            except ValueError:  # trasigt transkript: kontrollen görs mot tom text
                said = ""
            # en rubrik med fel blir ingen: då visas titeln, eller ingen text om titeln är snabblägets platshållare
            headline = _usable(headline, said, mode, profile, settings)
        hook = headline_text({**pick, "headline": headline})  # captionen byggs av title nedan, aldrig av headline
        # rubrik och caption utan platshållaren, men ingen hook-text av talet. efterlikna (källan viral) satte
        # platshållaren för att repliken var förebildens titel: den ska inte tillbaka.
        if PLACEHOLDER.search(title) and "viral" not in (pick.get("signals") or []):
            title = spoken_title(settings.work_dir / vod_id / "transcript.json", start, end) or title
        out = clip_dir / "klara" / src.name

        before = existing.get(str(out)) or existing.get(str(src))
        redo = before if before and before["status"] == "underkand" else None
        if before and not redo:
            reason = "you rejected the clip" if before["status"] == "nekad" else "already in the clip log"
            results.append({"file": src.name, "skipped": reason})
            continue
        edited = redo and edit_meta(src)  # taggarna följer titeln: redigerat klipp behåller loggens
        if edited:
            # Klippet är redigerat i appen: loggens rubrik och tider gäller, inte picks.json. edit_meta kollar
            # råklippets storlek och ändringstid, så ett nytt råklipp från clipsmith får picks.json igen.
            title, headline, start, end = redo["title"], redo["headline"], redo["start_s"], redo["end_s"]
            # Filnamnsreserven blir ingen text i bilden, men en headline blir det.
            hook = headline_text({"headline": headline, "title": "" if title == title_from_name(src) else title})
        if not redo and start is not None and end is not None and log.overlaps(vod_id, start, end):
            results.append({"file": src.name, "skipped": "the same part of the VOD is already clipped"})
            continue

        common = dict(
            vod_id=vod_id, profile=profile.name, title=title, headline=headline, start_s=start, end_s=end,
            clip_format=pick.get("format"), signals=pick.get("signals"), tags=redo["tags"] if edited else pick.get("tags", []),
            score=pick.get("score"), reason=pick.get("reason", ""), subscores=pick.get("subscores"),
        )

        source_problems = check_source(probe(src))
        if source_problems:
            clip_id = _save(log, redo, common, file=str(src), caption="", status="underkand",
                           problems=source_problems, warnings=[], review=None)
            if clip_id is None:
                results.append({"file": src.name, "skipped": "the clip changed in the meantime"})
                continue
            results.append({"id": clip_id, "file": src.name, "problems": source_problems})
            continue

        ass: Path | None = None
        try:
            plan, in_s = None, 0.0
            if words:
                ass = src.with_name(f".{src.stem}.ass")
                meta = edit_meta(src)
                _pick_background(src, words, settings)
                in_s, out_s = (meta["in_s"], meta["out_s"]) if meta else (0.0, probe(src)["duration"])
                plan = prepare(src, words, in_s, out_s, profile, ass)  # tystnad och ehm bort; samma som redigeraren
            clip = {**common, "id": 0, "file": str(src)}  # klippet får sitt id först i _save
            manifest = finish_with_effects(finish_clip, src, out, profile, settings, clip, title=hook,
                                           subtitles=ass, plan=plan, frame=mode,
                                           background=shape.get("background"))
        finally:
            if ass:
                ass.unlink(missing_ok=True)
        caption = build_caption(title, profile, game)
        out.with_suffix(".txt").write_text(caption + "\n", encoding="utf-8")

        review_result, notes = None, _headline_notes(pick, headline, mode, profile)
        if review and brain is not None and brain.available:
            try:
                review_result = review_clip(
                    out, profile, brain, settings.review_model,
                    settings.work_dir / vod_id / "rutor",
                    split_ratio=stacked_split(profile, settings.root),
                    background=bool(manifest.get("background")),
                )
            except BudgetExceeded as error:
                notes.append(f"The image review was skipped: {error}")
            except Exception as error:  # nätverksfel m.m. ska inte stoppa hela körningen
                notes.append(f"The image review failed: {error}")

        problems, warnings = check_clip(
            probe(out), manifest, profile, caption, pick.get("format"), review_result
        )
        problems += _black_half(words, profile, settings)
        warnings += notes + manifest.get("notes", [])
        clip_id = _save(
            log, redo, common, file=str(out), caption=caption, status="underkand" if problems else "renderad",
            problems=problems, warnings=warnings, review=review_result,
        )
        if clip_id is None:
            results.append({"file": src.name, "skipped": "the clip changed in the meantime"})
            continue
        log.update(clip_id, cold_open=int((manifest.get("cold_open_s") or 0) > 0))  # för vinnare.hook_type
        results.append(
            {"id": clip_id, "file": out.name, "title": title, "caption": caption,
             "problems": problems, "warnings": warnings}
        )
    return results
