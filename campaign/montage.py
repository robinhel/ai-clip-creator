"""Korta poängklipp i förebildens format (TJR): en poäng i kameran, sedan ett montage av b-roll på musikens takt.

make() gör ett klipp per poäng (campaign.poanger): källan är VOD:en från poängens start, layout square, ett ord i
taget mitt i bilden i turkos. Montaget är mediaspår med "group": "montage" ur b-roll (campaign.broll), först ur
samma video, sedan ur kampanjens andra videor med broll.json. Bitarna byts på låtens beats (campaign.beats), annars
var 0,5 s. Källans ljud är tyst under montaget (receptets mute). Klippet renderas ur receptet (recipe_render),
går igenom regelkontrollen och hamnar i To review. Receptet sparas, så att editorn öppnar klippet med montaget.

run_job() är bakgrundsjobbet för POST /campaign/runs/{id}/short-clips.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from clipsmith.db.models import Run, RunStatus
from clipsmith.db.session import get_session

from . import beats, broll, editor, editor_media, finish, music_library, recipe, recipe_render
from .brain import Brain
from .budget import budget_from_settings, run_scope
from .caption import build_caption
from .cliplog import ClipLog
from .config import Settings
from .media import need, probe, run
from .pipeline import RunCancelled, _emit, _stop_if_cancelled, _track, _untrack
from .profile import Profile, load_profile
from .rules import check_clip

logger = logging.getLogger(__name__)

NOTE = "Förebild: https://www.tiktok.com/@tjr.moments.one/video/7714508187268844820"
LENGTH_S = (8.0, 17.0)  # hela klippet
MONTAGE_S = 6.0  # montagets längd när klippets gränser tillåter det
FIXED_S = 0.5  # bildbyte utan låt eller med osäker takt
SURE = 0.3  # beats.find confidence under detta: fast FIXED_S
MIN_PIECE_S = 0.35  # snabbare takt: en beat hoppas över
RESERVE = 4  # bitar utöver de som används, till Byt bild i editorn
GAP_S = 15.0  # minsta avstånd mellan två bilder ur samma video i ett klipp, när poolen räcker
PIECE_S = 1.2  # varje bit som fil; längre än en bild på montaget
SUBDIR = "korta"  # out/<vod>/korta/klara/
STAGING = (
    0  # editor_media/0/: bitarna innan klippet har ett id (en körning åt gången, körningslåset)
)
TURQUOISE = "#2A9AA0"
SQUARE = "crop=min(iw\\,ih):min(iw\\,ih),scale=1080:1080,setsar=1,fps=30"
FAILED = (RuntimeError, OSError, ValueError)
LONG = "the point is longer than the campaign allows"
JOBS: set[int] = set()  # körningar där jobbet pågår; GET för körningen visar job "short-clips"


def _points(vod_id: str, brain: Any, settings: Settings) -> list[dict]:
    from .poanger import find  # arbetare 1:s modul

    return find(vod_id, brain=brain, settings=settings)


def _own_broll(vod_id: str, brain: Any, settings: Settings) -> list[dict]:
    return broll.find(vod_id, brain=brain, settings=settings)


def _song(profile: Profile, settings: Settings) -> dict | None:
    """Nästa låt med kampanjens stämning (K9). Montaget får musik också vid förvalet off (K1), men aldrig
    när kampanjen förbjuder musik."""
    if profile.music == "forbidden":
        return None
    return music_library.next_track(settings.root, profile.name, profile.music_mood)


def _beats(song: dict | None, settings: Settings) -> dict | None:
    if song is None:
        return None
    file = music_library.path(settings.root, song["id"])
    if file is None:
        return None
    try:
        return beats.find(file)
    except RuntimeError as error:
        logger.warning("montage: the beat of %s could not be read: %s", song["id"], error)
        return None


def _times(point_s: float, hi: float, grid: dict | None) -> tuple[list[float], float, bool]:
    """Möjliga byten i klippets tid och musikens offset: låtens beats när takten är säker, annars var FIXED_S."""
    if grid is not None and grid["confidence"] >= SURE and len(grid["beats"]) > 1:
        offset = float(grid["beats"][0])
        return [point_s + b - offset for b in grid["beats"]], offset, True
    return [point_s + FIXED_S * i for i in range(int((hi - point_s) / FIXED_S) + 1)], 0.0, False


def cut_times(
    point_s: float, bounds: tuple[float, float], grid: dict | None
) -> tuple[list[float], float]:
    """Bildbytena i klippets tid (från poängens start), från point_s till klippets slut, och musikens offset.
    På beats när takten är säker: musiken börjar på sin första beat där montaget börjar. Annars var FIXED_S.
    Ett byte närmare än MIN_PIECE_S hoppas över. Klippet slutar på första bytet efter point_s + MONTAGE_S."""
    lo, hi = bounds
    if point_s > hi - MIN_PIECE_S:
        raise ValueError(LONG)
    target = min(hi, max(lo, point_s + MONTAGE_S))
    times, offset, sure = _times(point_s, hi, grid)
    cuts: list[float] = []
    for t in (t for t in times if t <= hi + 1e-6):
        if not cuts or t - cuts[-1] >= MIN_PIECE_S - 1e-6:
            cuts.append(round(t, 4))
        if cuts[-1] >= target - 1e-6:
            break
    cuts = cuts[: recipe.TRACK_LIMITS["media"] + 1]
    if sure and cuts[-1] < lo - 1e-6:  # låten tog slut för tidigt
        return cut_times(point_s, bounds, None)
    if len(cuts) < 2:  # ingen plats för en enda bild efter poängen
        raise ValueError(LONG)
    return cuts, offset


def _key(piece: dict) -> tuple[str, float]:
    return piece["vod_id"], round(float(piece["t_s"]), 1)


def _pool(vod_id: str, profile: Profile, settings: Settings, brain: Any) -> list[dict]:
    """B-roll ur samma video och ur kampanjens andra videor som redan har broll.json, varannan bit, bäst först."""
    own = sorted(_own_broll(vod_id, brain, settings), key=lambda b: -b["score"])
    others: list[dict] = []
    vods = {
        r["vod_id"]
        for r in ClipLog(settings.data_dir / "klipp.db").runs()  # type: ignore[attr-defined]
        if r["profile"] == profile.name
    }
    for other in sorted(vods - {vod_id}):
        cache = settings.work_dir / other / "broll.json"
        if cache.is_file() and (settings.work_dir / other / f"{other}.mp4").is_file():
            others += json.loads(cache.read_text(encoding="utf-8"))
    return _mix(own, sorted(others, key=lambda b: -b["score"]))


def _mix(own: list[dict], others: list[dict]) -> list[dict]:
    """Varannan bit ur egna och andras videor, resten sist."""
    mixed = [b for pair in zip(own, others) for b in pair]
    n = len(mixed) // 2
    return mixed + own[n:] + others[n:]


def _cut(piece: dict, folder: Path, settings: Settings) -> str:
    """En b-roll-bit som en kvadratisk mp4 på PIECE_S utan ljud. Namnet säger video och tid (tiondelar)."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", piece["vod_id"])
    name = f"broll-{safe}-{round(float(piece['t_s']) * 10):05d}.mp4"
    src = settings.work_dir / piece["vod_id"] / f"{piece['vod_id']}.mp4"
    run(
        [
            need("ffmpeg"),
            "-y",
            "-v",
            "error",
            "-ss",
            f"{float(piece['t_s']):.3f}",
            "-i",
            str(src),
            "-t",
            f"{PIECE_S}",
            "-an",
            "-vf",
            SQUARE,
            *finish.mellanfil_args(settings.encoder),
            "-pix_fmt",
            "yuv420p",
            str(folder / name),
        ]
    )
    return name


def _captions(words: list[dict]) -> dict:
    """Ett ord i taget mitt i bilden, Montserrat ExtraBold i turkos med mörk kontur, som förebilden."""
    return {
        "id": "captions",
        "type": "captions",
        "enabled": True,
        "preset": "ord-for-ord",
        "animation": "word-by-word",
        "words_per_page": 1,
        "max_lines": 1,
        "style": recipe._style(
            size=0.073,
            spoken=TURQUOISE,
            active=TURQUOISE,
            upcoming=TURQUOISE,
            stroke="#101010",
            stroke_width=0.0036,
            shadow=False,
        ),
        "position": {"x": 0.5, "y": 0.5},
        "words": words,
    }


@dataclass
class _Job:
    """Det som är lika för alla klipp ur en video: b-roll-poolen och skotten som redan används (_shots)."""

    vod_id: str
    profile: Profile
    settings: Settings
    log: ClipLog
    game: str | None
    pool: list[dict]
    used: set = field(default_factory=set)


def _campaign_tracks(job: _Job) -> list[dict]:
    """Kampanjtexten och overlayen, som default_recipe. Ingen rubrik."""
    profile = job.profile
    tracks: list[dict] = []
    if profile.text:
        tracks.append(
            {"id": "kampanjtext", "type": "text", "role": "campaign_text", "text": profile.text}
        )
    if editor._has_overlay(profile, job.settings):
        tracks.append(
            {
                "id": "overlay",
                "type": "image",
                "role": "campaign_overlay",
                "src": profile.overlay_file,
            }
        )
    return tracks


def _montage_tracks(
    cuts: list[float], offset: float, song: dict | None, names: list[str]
) -> list[dict]:
    """Musiken från montagets början och en bit per bild, i editor_media/STAGING tills klippet har ett id."""
    music = (
        [
            {
                "id": "m1",
                "type": "music",
                "src": song["id"],
                "start": cuts[0],
                "end": None,
                "offset": offset,
                "volume": 0.8,
                "duck": False,
                "fade_in": 0.0,
                "fade_out": 0.5,
            }
        ]
        if song
        else []
    )
    return music + [
        {
            "id": f"b{i}",
            "type": "media",
            "kind": "video",
            "group": "montage",
            "src": f"{editor_media.FOLDER}/{STAGING}/{name}",
            "start": a,
            "end": b,
            "transform": {"x": 0.5, "y": 0.5, "scale": 1, "rotate": 0, "opacity": 1},
        }
        for i, (name, a, b) in enumerate(zip(names, cuts, cuts[1:]), 1)
    ]


def _recipe(job: _Job, start: float, cuts: list[float], tracks: list[dict]) -> dict:
    """Receptet: VOD:en från poängens start till klippets slut, square, ingen rubrik, montaget och mute."""
    vod = job.settings.work_dir / job.vod_id / f"{job.vod_id}.mp4"
    info = probe(vod)
    length = cuts[-1]
    captions = _captions([])
    r = {
        "version": 1,
        "rendered_version": None,
        "clip_id": 1,
        "source": {
            "kind": "vod",
            "file": os.path.relpath(vod, job.settings.root),
            "in": start,
            "out": start + length,
            "min": 0.0,
            "max": max(info["duration"], start + length),
            "offset": 0.0,
            "width": info["width"],
            "height": info["height"],
            "fps": info["fps"],
        },
        "format": {"width": 1080, "height": 1920, "fps": int(round(info["fps"])) or 30},
        "layout": {"mode": "square", "webcam": None, "game": None, "split": 0.4},
        "cuts": [],
        "cold_open": None,
        "tracks": [captions, *_campaign_tracks(job), *tracks],
        "mute": [[cuts[0], length]],
    }
    words = recipe._source_words(r, {"vod_id": job.vod_id}, job.profile, job.settings) or []
    # Bara orden i poängen: ord under montaget skulle annars ge cuts inne i montaget (auto-cuts).
    captions["words"] = [w for w in words if w["end"] <= cuts[0] + 1e-6]
    return recipe.validate(r)


def _title(point: dict) -> str:
    """Poängens krok-titel (poanger.find). Äldre poänger utan titel: texten fram till sista hela meningen
    inom 80 tecken, annars på helt ord."""
    text = " ".join(str(point.get("title") or "").split()) or " ".join(
        str(point.get("text") or "").split()
    )
    if len(text) <= 80:
        return text
    head = text[:80]
    end = max(head.rfind(c) for c in ".!?")
    return head[: end + 1] if end > 0 else head.rsplit(" ", 1)[0]


def _made(log: ClipLog, vod_id: str, start: float, end: float) -> bool:
    """Samma poäng finns redan som kort klipp (inte nekat)."""
    return any(
        c["vod_id"] == vod_id
        and c["note"] == NOTE
        and c["status"] != "nekad"
        and None not in (c["start_s"], c["end_s"])
        and c["start_s"] < end
        and start < c["end_s"]
        for c in log.list()
    )


def _shots(pieces: list[dict]) -> dict[tuple[str, float], tuple[str, float]]:
    """Varje bits skott (nyckeln för skottets första bit). broll._candidates delar ett långt skott i lika
    långa bitar som ligger kant i kant; sådana bitar räknas som samma skott.
    shortcut: två olika skott med exakt samma längd kant i kant räknas som ett; spara skottets id i broll.json
    om det blir ett problem."""
    shot: dict[tuple[str, float], tuple[str, float]] = {}
    prev: dict | None = None
    for b in sorted(pieces, key=lambda b: (b["vod_id"], float(b["t_s"]))):
        same = (
            prev is not None
            and prev["vod_id"] == b["vod_id"]
            and abs(float(prev["dur_s"]) - float(b["dur_s"])) < 0.02
            and abs(float(b["t_s"]) - float(prev["t_s"]) - float(b["dur_s"])) < 0.05
        )
        shot[_key(b)] = shot[_key(prev)] if same and prev is not None else _key(b)
        prev = b
    return shot


def _near(a: dict, b: dict, shot: dict, gap: float) -> bool:
    """Samma skott, eller närmare än gap i samma video."""
    if a["vod_id"] != b["vod_id"]:
        return False
    return shot[_key(a)] == shot[_key(b)] or abs(float(a["t_s"]) - float(b["t_s"])) < gap


def _spread(pieces: list[dict], count: int) -> list[dict]:
    """count bitar till montaget och RESERVE reserver, i poolens ordning. Först med minst GAP_S mellan bitar ur
    samma video, sedan utan avståndet. Aldrig två bitar ur samma skott."""
    shot = _shots(pieces)
    chosen: list[dict] = []
    for gap in (GAP_S, 0.0):
        for b in pieces:
            if len(chosen) < count + RESERVE and not any(_near(b, c, shot, gap) for c in chosen):
                chosen.append(b)
    if len(chosen) < count:
        raise ValueError("too little b-roll")
    return chosen


def _choose(job: _Job, count: int, seed: float) -> list[dict]:
    """count bitar och RESERVE reserver, skott som inget klipp i jobbet har använt först. Montagets ordning
    blandas med poängens start som frö (samma poäng ger samma klipp); den bästa biten står kvar först."""
    shot = _shots(job.pool)
    pieces = _spread(
        [b for b in job.pool if shot[_key(b)] not in job.used]
        + [b for b in job.pool if shot[_key(b)] in job.used],
        count,
    )
    job.used.update(shot[_key(b)] for b in pieces[:count])
    rest = pieces[1:count]
    random.Random(round(seed * 10)).shuffle(rest)  # nosec B311: ordning i ett montage, inte säkerhet
    return pieces[:1] + rest + pieces[count:]


def _stage(job: _Job, count: int, seed: float) -> tuple[Path, list[str]]:
    """_choose:s bitar skurna till editor_media/STAGING."""
    pieces = _choose(job, count, seed)
    stage = editor_media.folder(job.settings, STAGING)
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    names = [_cut(b, stage, job.settings) for b in pieces]
    return stage, names


UNREVIEWED = "The montage pictures are not reviewed. Check them yourself."


def _log_clip(job: _Job, point: dict, out: Path, rendered: dict) -> dict:
    """Regelkontrollen och raden i klipploggen (To review), med förebildens note. Tiderna är poängens egna,
    så att nästa poäng och vanliga klipp strax efter inte räknas som samma del av videon."""
    profile, start = job.profile, float(point["start_s"])
    title = _title(point)
    caption = build_caption(title, profile, job.game)
    out.with_suffix(".txt").write_text(caption + "\n", encoding="utf-8")
    manifest = {
        "overlay_applied": rendered["overlay_applied"],
        "text_applied": rendered["text_applied"],
    }
    problems, warnings = check_clip(probe(out), manifest, profile, caption, None, None)
    # review.review_clip letar facecam och text, inte vad montagets bilder visar: ingen bildgranskning här.
    warnings.append(UNREVIEWED)
    clip_id = job.log.add(
        vod_id=job.vod_id,
        profile=profile.name,
        file=str(out),
        title=title,
        caption=caption,
        status="underkand" if problems else "renderad",
        start_s=start,
        end_s=float(point["end_s"]),
        problems=problems,
        warnings=warnings,
        score=point.get("score"),
        reason=point.get("reason", ""),
        headline="",
    )
    job.log.update(clip_id, note=NOTE)
    return {
        "id": clip_id,
        "file": out.name,
        "title": title,
        "problems": problems,
        "warnings": warnings,
    }


def _keep(job: _Job, r: dict, stage: Path, clip_id: int) -> None:
    """Bitarna till editor_media/<clip_id>/ och receptet sparat, så att editorn öppnar klippet med montaget."""
    final = editor_media.folder(job.settings, clip_id)
    shutil.rmtree(final, ignore_errors=True)
    os.replace(stage, final)
    staged = f"{editor_media.FOLDER}/{STAGING}/"
    for t in r["tracks"]:
        if t.get("type") == "media":
            t["src"] = t["src"].replace(staged, f"{editor_media.FOLDER}/{clip_id}/")
    recipe.save({**r, "clip_id": clip_id}, job.settings)


def _one(job: _Job, point: dict) -> dict:
    start, end = float(point["start_s"]), float(point["end_s"])
    if _made(job.log, job.vod_id, start, end):
        return {"skipped": "already a short clip"}
    profile, settings = job.profile, job.settings
    song = _song(profile, settings)
    bounds = (max(LENGTH_S[0], profile.min_seconds), min(LENGTH_S[1], profile.max_seconds))
    cuts, offset = cut_times(end - start, bounds, _beats(song, settings))
    stage, names = _stage(job, len(cuts) - 1, start)
    r = _recipe(job, start, cuts, _montage_tracks(cuts, offset, song, names))
    out = settings.out_dir / job.vod_id / SUBDIR / "klara" / f"kort_{round(start * 10):06d}.mp4"
    rendered = recipe_render.render(r, {"id": 0, "title": ""}, profile, settings, out)
    result = _log_clip(job, point, out, rendered)
    try:
        _keep(job, r, stage, result["id"])
    except FAILED:  # inget klipp utan recept i To review; nekat, så att poängen kan göras igen
        job.log.update(result["id"], status="nekad")
        raise
    return result


def make(
    vod_id: str,
    profile: Profile,
    settings: Settings,
    *,
    game: str | None = None,
    brain: Any = None,
    stop: Callable[[], None] | None = None,
    say: Callable[[str], None] | None = None,
) -> list[dict]:
    """Ett kort klipp per poäng i videon. Ett resultat per poäng: {id, ...} eller {skipped: skäl}. Ett klipp som
    inte går att göra hoppas över med skälet, och nästa görs ändå."""
    stop, say = stop or (lambda: None), say or (lambda text: None)
    if not (settings.work_dir / vod_id / f"{vod_id}.mp4").is_file():
        raise ValueError("The video file is missing. Download the video again first.")
    brain = brain or Brain(settings, budget_from_settings(settings))
    say("Finding the points in the transcript")
    points = _points(vod_id, brain, settings)
    if not points:  # ingen avkodning av b-roll och inget anrop i onödan
        return []
    stop()
    say("Finding b-roll in the video")
    pool = _pool(vod_id, profile, settings, brain)
    job = _Job(vod_id, profile, settings, ClipLog(settings.data_dir / "klipp.db"), game, pool)
    results = []
    try:
        for i, point in enumerate(points, 1):
            stop()
            say(f"Making short clip {i} of {len(points)}")
            try:
                results.append(_one(job, point))
            except FAILED as error:
                logger.warning("montage: a short clip failed: %s", error)
                results.append({"skipped": f"failed: {' '.join(str(error).split())[-300:]}"})
    finally:
        shutil.rmtree(editor_media.folder(settings, STAGING), ignore_errors=True)
    return results


def summary(results: list[dict]) -> str:
    made = sum(1 for r in results if "id" in r)
    text = f"{made} short clip{'' if made == 1 else 's'} {'was' if made == 1 else 'were'} made."
    skipped = [r["skipped"] for r in results if "skipped" in r]
    return (
        f"{text} {len(skipped)} skipped: {'; '.join(dict.fromkeys(skipped))}." if skipped else text
    )


def run_job(
    run_id: int,
    vod_id: str,
    profile_name: str,
    game: str | None,
    settings: Settings,
    app: Any = None,
) -> None:
    """Bakgrundsjobbet för POST /campaign/runs/{id}/short-clips. Visas under steget finish med egen text. Videon
    behåller sin status hela tiden (aldrig running), så att en omstart av servern inte gör den failed. Ett fel
    stoppar bara jobbet, och felet står i texten. Körningslåset släpps alltid."""
    db, before = None, RunStatus.done
    try:
        JOBS.add(run_id)
        db = get_session()
        _track(run_id)
        row = db.get(Run, run_id)
        if row is not None and row.status != RunStatus.running:
            before = row.status

        def say(text: str) -> None:
            _emit(db, run_id, "finish", 90.0, text, status=before)

        say("Making short clips")
        with run_scope(run_id):
            results = make(
                vod_id,
                load_profile(profile_name, settings.profiles_dir),
                settings,
                game=game,
                stop=lambda: _stop_if_cancelled(run_id),
                say=say,
            )
        _emit(db, run_id, "done", 100.0, summary(results), status=before)
    except RunCancelled:
        _emit(
            db,
            run_id,
            "done",
            100.0,
            "You cancelled. The short clips made in time are saved.",
            status=before,
        )
    except Exception as error:  # jobbet får aldrig sätta videon till failed (K8)
        logger.exception("short clips failed for run %d", run_id)
        if db is not None:
            _emit(
                db,
                run_id,
                "done",
                100.0,
                f"The short clips stopped: {' '.join(str(error).split())[-300:]}",
                status=before,
            )
    finally:
        JOBS.discard(run_id)
        _untrack(run_id)
        if db is not None:
            db.close()
        if app is not None:
            app.state.active_run_id = None
