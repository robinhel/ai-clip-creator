"""Stegen cut= och finish= till campaign.efterlikna.run, för klipp i ett viralt format (campaign.formatmall.Mall).

make_cut ger funktionen till cut=: den skär råklippen liggande, så att mallens bildläge går att lägga på, och
från tidigare när momentet är kortare än mallens kortaste längd. make_finish ger funktionen till finish=: den
renderar körningens råklipp i mallens format (campaign.formatrender), kör regelkontrollen och lägger klippen i
klipploggen (Att granska). Run är körningen som båda hör till.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from clipsmith.models.transcript import Transcript
from clipsmith.pipeline import save_picks
from clipsmith.rendering import detect
from clipsmith.settings import CaptionConfig, ReframeConfig

from . import finish, timemap
from .caption import build_caption, headline_text
from .cliplog import ClipLog
from .config import Settings
from .formatrender import Clip, Piece, length_s, render_clip
from .media import need, probe, run
from .pipeline import clipsmith_config
from .profile import Profile
from .rules import check_clip
from .subtitles import load_words, pick_words, save_words, words_path
from .workflow import _raw_clips, title_from_name

if TYPE_CHECKING:
    from clipsmith.llm.base import ClipPick
    from clipsmith.selection.selector import PickResult

    from .formatmall import Mall

logger = logging.getLogger(__name__)

# Det som gör att ett enda klipp inte går att göra: ffmpeg eller ffprobe misslyckades (media.run och probe ger
# RuntimeError), filen gick inte att läsa eller skriva, eller ordfilen eller mallen har ett värde som inte går
# att använda. Körningen fortsätter med nästa klipp.
FAILED = (RuntimeError, OSError, ValueError)


@dataclass
class Run:
    """Körningen som klippen hör till: samma vod_id, profile, settings, log och game som efterlikna.run får.
    log är samma klipplogg som ges till efterlikna.run (log=), som skriver förebildens länk på klippen i den.
    uncut räknas upp av make_cut: så många val gick inte att skära. made räknas upp av make_finish: så många klipp
    kom in i klipploggen. efterlikna.run ger inget av dem, så den som startade körningen läser dem här."""

    vod_id: str
    profile: Profile
    settings: Settings
    log: ClipLog
    game: str | None = None  # spelets namn, till captionens hashtag
    uncut: int = 0
    made: int = 0


def _skipped(src: Path, out: Path, pick: dict, job: Run) -> str | None:
    """Varför klippet inte görs, med samma ord som workflow.finish_vod (appen visar dem): det finns redan i
    klipploggen, eller samma del av VOD:en är redan klippt."""
    if {str(src), str(out)} & {clip["file"] for clip in job.log.list()}:
        return "already in the clip log"
    span = (pick.get("start"), pick.get("end"))
    if None not in span and job.log.overlaps(job.vod_id, *span):
        return "the same part of the VOD is already clipped"
    return None


def _log_fields(pick: dict, title: str, mall: Mall, job: Run) -> dict:
    """Klippets rad i klipploggen, som i workflow.finish_vod. viral_format är mallens namn, för Statistik per
    format."""
    return dict(
        vod_id=job.vod_id, profile=job.profile.name, title=title,
        headline=finish.hook_clean(pick.get("headline") or ""), start_s=pick.get("start"), end_s=pick.get("end"),
        clip_format=pick.get("format"), signals=pick.get("signals"), score=pick.get("score"),
        reason=pick.get("reason", ""), subscores=pick.get("subscores"), viral_format=mall.name,
    )


def candidate_payoff(path: Path, start: float | None, end: float | None) -> float | None:
    """Payoffen i ett råklipp som är start–end i VOD:en, i sekunder från råklippets start: mitten (t_center; för
    ett Twitch-klipp är det klippets mitt) av den kandidat i candidates.json som har högst poäng och ligger i
    klippet. None: filen saknas, eller ingen kandidat ligger i klippet."""
    if None in (start, end) or not path.exists():
        return None
    inside = [c for c in json.loads(path.read_text(encoding="utf-8")) if start <= c["t_center"] <= end]
    return max(inside, key=lambda c: c["score"])["t_center"] - start if inside else None


def _model_middle(pick: dict) -> float | None:
    """Förebildens mitt, i sekunder från råklippets start: valets kandidat, som efterlikna.run lägger mitt i det
    egna spannet runt förebilden. None: valet saknar tider eller kandidat, eller mitten ligger utanför klippet."""
    start, end, middle = pick.get("start"), pick.get("end"), pick.get("model_middle")
    if None in (start, end, middle) or not start <= middle <= end:
        return None
    return middle - start


def _with_middles(picks: list[dict], path: Path) -> list[dict]:
    """Valen (workflow.load_picks) med model_middle: kandidatens tid (t_center) för samma rad i picks.json, som
    load_picks inte tar med. Utan körningens picks.json lämnas valen som de är."""
    if not path.exists():
        return picks
    items = json.loads(path.read_text(encoding="utf-8"))
    return [{**pick, "model_middle": item.get("candidate", {}).get("t_center")} for pick, item in zip(picks, items)]


def _clipsmith(job: Run):
    """clipsmiths inställningar för kampanjen, eller None när kampanjen inte har några."""
    try:
        return clipsmith_config(job.profile, job.settings)
    except ValueError:
        return None


def _wide_reframe(src: Path, seconds: float, job: Run) -> ReframeConfig:
    """Rutorna för ett liggande råklipp: kampanjens kamera, spel och delning ur clipsmiths inställningar. Med
    flera kameralägen väljs det där ansiktet syns, som clipsmith gör (utan OpenCV: det första)."""
    config = _clipsmith(job)
    if config is None:
        return ReframeConfig()
    rects = config.reframe.webcam_rects or []
    if len(rects) < 2:
        return config.reframe
    try:
        rect, _ = detect.choose_webcam_rect(src, 0.0, seconds, rects)
    except (ImportError, RuntimeError):
        rect = list(rects[0])
    return config.reframe.model_copy(update={"webcam_rect": rect})


def _clip(src: Path, pick: dict, job: Run) -> Clip:
    """Det render_clip behöver för ett råklipp i körningens mapp. Orden kommer ur ordfilen, som finns när
    råklippet är skuret utan undertext. Payoffen är Claudes (ordfilens hook), annars förebildens mitt
    (_model_middle), annars den bästa kandidaten i klippet. Förebilden går före en kandidat som bara ligger i
    spannet runt den. Ett liggande råklipp (make_cut) får kampanjens rutor. Ett stående har redan ett bildläge,
    som står i ordfilen."""
    data = load_words(src, src) or {}
    hook = data.get("hook")
    payoff = hook[0] if hook else _model_middle(pick)
    if payoff is None:
        candidates = job.settings.work_dir / job.vod_id / "candidates.json"
        payoff = candidate_payoff(candidates, pick.get("start"), pick.get("end"))
    info = probe(src)
    if info["height"] <= info["width"]:
        reframe = _wide_reframe(src, info["duration"], job)
    else:
        reframe = ReframeConfig(**data["reframe"]) if data else None
    return Clip(words=data.get("words", []), payoff_s=payoff, headline=headline_text(pick), profile=job.profile,
                root=job.settings.root, reframe=reframe, encoder=job.settings.encoder)


def _one_line(error: Exception) -> str:
    """Felet på en rad, så att det går att visa i appen: slutet av ffmpegs utskrift säger vad som gick fel."""
    return " ".join(str(error).split())[-300:]


def _finish_safely(src: Path, pick: dict, mall: Mall, job: Run) -> dict:
    """_finish_one, men ett råklipp som inte går att rendera stoppar inte körningen: det hoppas över med skälet,
    och ett halvfärdigt klipp i klara/ tas bort. Klippet är då inte i klipploggen: _finish_one lägger det där
    sist, och ett klipp som redan är loggat renderas aldrig om."""
    try:
        return _finish_one(src, pick, mall, job)
    except FAILED as error:
        (src.parent / "klara" / src.name).unlink(missing_ok=True)
        return {"file": src.name, "skipped": f"rendering failed: {_one_line(error)}"}


def _finish_one(src: Path, pick: dict, mall: Mall, job: Run) -> dict:
    """Ett råklipp till ett färdigt klipp i klara/, med caption, regelkontroll och en rad i klipploggen.
    payoff_s i resultatet är payoffens tid i råklippet."""
    out = src.parent / "klara" / src.name
    skipped = _skipped(src, out, pick, job)
    if skipped:
        return {"file": src.name, "skipped": skipped}
    # Platshållaren "Moment h:mm:ss" byts inte mot repliken, som workflow.finish_vod gör för källan viral:
    # efterlikna satte den för att repliken var förebildens titel. Regelkontrollen underkänner captionen.
    title = pick.get("title") or title_from_name(src)
    clip = _clip(src, pick, job)
    manifest = render_clip(src, out, mall, clip)
    caption = build_caption(title, job.profile, job.game)
    out.with_suffix(".txt").write_text(caption + "\n", encoding="utf-8")
    problems, warnings = check_clip(probe(out), manifest, job.profile, caption, pick.get("format"), None)
    warnings += manifest["warnings"]
    clip_id = job.log.add(**_log_fields(pick, title, mall, job), file=str(out), caption=caption,
                          status="underkand" if problems else "renderad", problems=problems, warnings=warnings,
                          review=None)
    job.made += 1
    return {"id": clip_id, "file": out.name, "title": title, "caption": caption, "problems": problems,
            "warnings": warnings, "payoff_s": clip.payoff_s}


def make_finish(mall: Mall, job: Run) -> Callable[[str], list[dict]]:
    """Funktionen som skickas som finish= till campaign.efterlikna.run (efterlikna.Finish): den tar körningens
    mapp under out/<VOD>/ och ger ett resultat per råklipp, som workflow.finish_vod.

    Varje clip_NN_*.mp4 renderas i mallens format till klara/, får sin caption, går igenom regelkontrollen och
    läggs i klipploggen, där det väntar i Att granska. Ingen bildgranskning körs, ett klipp som redan finns i
    klipploggen görs inte om, och titeln är valets titel som den är. Ett råklipp som inte går att rendera ger
    {file, skipped: "rendering failed: …"}, och nästa klipp görs ändå."""

    def finish_in_format(subdir: str) -> list[dict]:
        clip_dir, files, picks = _raw_clips(job.vod_id, job.settings, subdir)
        picks = _with_middles(picks, clip_dir / "picks.json")
        results = []
        for src in files:
            index = int(re.match(r"clip_(\d+)", src.name).group(1))  # clip_03_*.mp4 är rad 3 i picks.json
            results.append(_finish_safely(src, picks[index - 1] if 0 < index <= len(picks) else {}, mall, job))
        return results

    return finish_in_format


def _slug(title: str) -> str:
    """Titeln som en del av ett filnamn: gemener i ASCII med understreck, högst 40 tecken. Samma namn som
    clipsmith ger sina råklipp (clipper._title_slug)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[\s_]+", "_", re.sub(r"[^\w\s-]", "", plain))
    return slug.strip("_-")[:40] or "clip"


def _cut_raw(vod: Path, span: Piece, raw: Path, encoder: str) -> None:
    """Skär span ur VOD:en med ny kodning, så att råklippet börjar på rätt bildruta (med -c copy börjar det på
    en nyckelbild, och då glider orden). Bilden ändras inte."""
    start, end = span
    run([need("ffmpeg"), "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(vod), "-t", f"{end - start:.3f}",
         *finish.ENCODER_ARGS.get(encoder, finish.ENCODER_ARGS["libx264"]), "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(raw)])


@dataclass(frozen=True)
class _Vod:
    """VOD:en som råklippen skärs ur, och det ordfilen behöver: transkriptet och clipsmiths inställningar."""

    path: Path
    transcript: Transcript
    caption: CaptionConfig
    reframe: ReframeConfig


def _vod(job: Run) -> _Vod:
    path = job.settings.work_dir / job.vod_id / f"{job.vod_id}.mp4"
    if not path.exists():
        raise SystemExit(f"VOD:en saknas: {path}. Hämta den först.")
    transcript = Transcript.from_json((path.parent / "transcript.json").read_text(encoding="utf-8"))
    config = _clipsmith(job)
    reframe = ReframeConfig(mode="none", split_ratio=config.reframe.split_ratio if config else 0.4)
    return _Vod(path, transcript, config.caption if config else CaptionConfig(), reframe)


def _cut_one(vod: _Vod, pick: ClipPick, raw: Path, encoder: str) -> bool:
    """Ett val till ett liggande råklipp med ordfil. False: valet gick inte att skära, för att det saknar tider,
    ligger utanför VOD:en eller för att ffmpeg misslyckades. Råklippet och ordfilen tas då bort, så att
    make_finish inte får ett trasigt råklipp, och nästa val skärs ändå."""
    span = (pick.start_offset_s, pick.end_offset_s)
    try:
        if None in span:
            raise ValueError("the pick has no times")
        _cut_raw(vod.path, span, raw, encoder)
        probe(raw)  # ett val efter VOD:ens slut ger en fil utan bild, utan att ffmpeg säger ifrån
        save_words(raw, pick_words(vod.transcript, *span), vod.caption, vod.reframe, hook=timemap.hook_span(pick))
    except FAILED as error:
        raw.unlink(missing_ok=True)
        words_path(raw).unlink(missing_ok=True)
        logger.warning("formatrender: %s could not be cut and is skipped: %s", raw.name, _one_line(error))
        return False
    return True


def cut_span(span: Piece, mall: Mall, profile: Profile) -> Piece:
    """Tiderna i VOD:en som ett val skärs på. Ett val som är kortare än klippets kortaste längd (length_s) börjar
    tidigare, så att uppbyggnaden före momentet kommer med, men inte före VOD:ens början. Slutet flyttas aldrig:
    efterlikna har redan lagt det 1,5 s efter förebildens slut (efterlikna.AFTER_S)."""
    start, end = span
    low, _ = length_s(mall, profile)
    return max(0.0, min(start, round(end - low, 3))), end


def _widened(result: PickResult, mall: Mall, profile: Profile) -> PickResult:
    """Valet med tiderna det skärs på (cut_span). Ett val utan tider lämnas: _cut_one räknar det som oskuret."""
    span = (result.pick.start_offset_s, result.pick.end_offset_s)
    if None in span:
        return result
    start, end = cut_span(span, mall, profile)
    return replace(result, pick=replace(result.pick, start_offset_s=start, end_offset_s=end))


def make_cut(mall: Mall, job: Run) -> Callable[[list[PickResult], Path], None]:
    """Funktionen som skickas som cut= till campaign.efterlikna.run (efterlikna.Cut): den skär varje val ur
    VOD:en (work/<VOD>/<VOD>.mp4) till clip_NN_*.mp4 i körningens mapp, liggande och utan bildläge, så att
    make_finish lägger på mallens. Orden sparas i ordfilen bredvid, som pipeline.cut_picks gör. Utan cut= skär
    efterlikna råklippen i kampanjens bildläge, och då behåller klippet det.

    Ett val som är kortare än mallens kortaste längd skärs från tidigare (cut_span). picks.json i körningens
    mapp skrivs om med tiderna som skärs, så att make_finish räknar payoffen från råklippets start och
    klipploggen får klippets verkliga tider. Ett val som inte går att skära hoppas över och räknas i job.uncut."""

    def cut_wide(picks: list[PickResult], clip_dir: Path) -> None:
        vod = _vod(job)
        clip_dir.mkdir(parents=True, exist_ok=True)
        picks = [_widened(result, mall, job.profile) for result in picks]
        save_picks(picks, clip_dir / "picks.json")  # före klippningen, som efterlikna.run gör
        for index, result in enumerate(picks, 1):
            raw = clip_dir / f"clip_{index:02d}_{_slug(result.pick.title)}.mp4"
            if not _cut_one(vod, result.pick, raw, job.settings.encoder):
                job.uncut += 1

    return cut_wide
