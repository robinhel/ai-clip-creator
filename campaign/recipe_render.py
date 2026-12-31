"""Rendera klippet ur receptet (campaign.recipe) med appens vanliga rendering.

Källan skärs mellan source.in och source.out: VOD:en med receptets layout som editor.reframe_clip gör, eller
råklippet som editor._trim. Sedan sätter finish_clip ihop bitarna (kept_pieces), bränner in undertexten och de
fria textlagren (recipe_ass) och ritar rubriken, kampanjtexten och overlayen som i dag. frame() ger en exakt
bildruta och peaks() ljudvågen till tidslinjen.
"""

from __future__ import annotations

import array
import dataclasses
import functools
import math
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from clipsmith.rendering import face
from clipsmith.rendering.clipper import SPLIT_SEAM, _build_ffmpeg_cmd
from clipsmith.settings import ReframeConfig

from . import editor_media
from .audio import SPEECH_GAP_S, mix_tracks
from .config import Settings
from .editor import _trim
from .finish import TRANSITIONS, finish_clip, mellanfil_args
from .media import need, probe, run
from .profile import Profile
from .recipe import headline, kept_pieces, normalize_cuts, output_words, source_path
from .recipe_ass import out_time, write_ass

FRAME_WINDOW_S = 0.2  # frame() renderar bara så mycket av klippet runt tiden t
PEAK_RATE = 8000  # ljudvågen läses i den här takten; mer behövs inte för några hundra staplar
# Kurvorna mellan nyckelbilder som ffmpeg-uttryck i u (0-1), samma som recipe.ease.
EASE_EXPR = {"in": "{u}*{u}", "out": "1-(1-{u})*(1-{u})", "in-out": "{u}*{u}*(3-2*{u})"}


def _reframe(recipe: dict, encoder: str) -> ReframeConfig:
    """Receptets layout som clipsmiths ReframeConfig: andelarna blir pixlar av källans storlek."""
    src, layout = recipe["source"], recipe["layout"]

    def px(rect: list[float] | None) -> list[int] | None:
        if not rect:
            return None
        x, y, w, h = rect
        return [
            round(x * src["width"]),
            round(y * src["height"]),
            round(w * src["width"]),
            round(h * src["height"]),
        ]

    return ReframeConfig(
        mode=layout["mode"],
        webcam_rect=px(layout.get("webcam")),
        gameplay_rect=px(layout.get("game")),
        split_ratio=layout.get("split", 0.4),
        video_args=mellanfil_args(encoder),
    )


def _profile(recipe: dict, profile: Profile) -> Profile:
    """Profilen som finish_clip får: utan kampanjtext eller overlay om receptet har tagit bort dem."""
    roles = {t.get("role") for t in recipe["tracks"]}
    changes: dict = {}
    if "campaign_text" not in roles:
        changes["text"] = ""
    if "campaign_overlay" not in roles:
        changes["overlay_file"] = None
    return dataclasses.replace(profile, **changes) if changes else profile


def _source(recipe: dict, settings: Settings) -> Path:
    path = source_path(recipe, settings)
    if path is None:
        raise ValueError(f"The source video is missing: {recipe['source']['file']}.")
    return path


@functools.lru_cache(maxsize=8)
def _face_points(
    video: str, start: float, end: float, mtime: float
) -> tuple[tuple[float, float], ...]:
    """Ansiktet över hela klippet (källans in till out), en gång per källa och tider. frame() och render() får
    då samma beskärning, och varje scrub slipper öppna VOD:en i OpenCV. mtime: en ny fil spåras om."""
    return tuple(face.smooth(face.track(Path(video), start, end)))


def _transitions(recipe: dict, k: int, lo: float, length: float) -> list[tuple[str, str, float]]:
    """Övergångarna i bit k av kept_pieces, när biten renderas från källans tid lo (finish._pieces): in i
    början om skarven före har en, ut i slutet om skarven efter har en. Tiderna räknas från lo, så att samma
    övergång kommer på samma ställe när frame() bara renderar en del. Ingen övergång vid cold_open."""
    pieces, fps = kept_pieces(recipe), recipe["source"]["fps"]
    kinds = {
        round(c["end"] * fps): c["transition"]
        for c in normalize_cuts(recipe["cuts"], recipe["source"]["out"] - recipe["source"]["in"])
        if c.get("transition", "none") in TRANSITIONS
    }
    first = 1 if recipe.get("cold_open") else 0
    found = []
    if k > first and (kind := kinds.get(round(pieces[k][0] * fps))):
        at = pieces[k][0] - lo
        if at + TRANSITIONS[kind][0] > 0:  # annars är den redan slut i den renderade delen
            found.append(("in", kind, max(0.0, at)))
    if first <= k < len(pieces) - 1 and (kind := kinds.get(round(pieces[k + 1][0] * fps))):
        at = pieces[k][1] - lo - TRANSITIONS[kind][0]
        if at < length:  # annars syns den inte i den renderade delen
            found.append(("out", kind, at))
    return found


def _expr(keyframes: list[dict], name: str, default: float, var: str, shift: float) -> str:
    """Värdet name ur nyckelbilderna som ffmpeg-uttryck över tiden var, som recipe.value_at. shift dras från
    nyckelbildernas tid (källans tid från source.in) för att få filens tid."""
    by_t = {float(k["t"]): k for k in keyframes}  # samma t: den sista vinner
    keys = [by_t[t] for t in sorted(by_t)]
    if not keys:
        return f"{default:g}"
    values = [
        (float(k["t"]) - shift, float(k.get(name, default)), k.get("ease", "linear")) for k in keys
    ]
    # (delens slut, värdet i delen): före den första nyckelbilden, mellan varje par och efter den sista
    parts = [(values[0][0], f"{values[0][1]:g}")]
    for (t0, v0, kind), (t1, v1, _) in zip(values, values[1:]):
        u = f"(({var}-{t0:.4f})/{t1 - t0:.4f})"
        curve = EASE_EXPR.get(kind, "{u}").format(u=u)
        parts.append((t1, f"{v0:g}+({v1 - v0:g})*({curve})"))
    parts.append((math.inf, f"{values[-1][1]:g}"))

    def tree(part: list[tuple[float, str]]) -> str:
        """Halvera, i stället för en nivå per nyckelbild: ffmpeg läser högst cirka 100 nivåer."""
        if len(part) == 1:
            return part[0][1]
        half = len(part) // 2
        return f"if(lt({var},{part[half - 1][0]:.4f}),{tree(part[:half])},{tree(part[half:])})"

    return tree(parts)


def _media_file(settings: Settings, src: str) -> Path:
    """Mediaspårets fil, src som "editor_media/<clip_id>/<namn>". ValueError när den saknas."""
    parts = str(src).split("/")
    folder, clip_id, name = parts if len(parts) == 3 else ("", "", "")
    found = None
    if folder == editor_media.FOLDER and clip_id.isdigit():
        found = editor_media.path(settings, int(clip_id), name)
    if found is None:
        raise ValueError(f"The file {src} is missing.")
    return found


def _clock(base: Path) -> tuple[str, float]:
    """Bildens takt som bråk, och tiden för den första bildrutan. En lucka sänker probe()s fps, men inte takten.
    Med ojämna bildtider gissar ffprobe upp till 90000. Över 60 gäller därför medeltakten, dock minst 60."""
    ask = ["-show_entries", "stream=r_frame_rate,avg_frame_rate,start_time:format=start_time"]
    form = ["-select_streams", "v:0", "-of", "default=noprint_wrappers=1:nokey=1"]
    found = subprocess.check_output(
        [need("ffprobe"), "-v", "error", *ask, *form, str(base)], text=True
    )
    rate, mean, first, zero = found.split()
    if Fraction(rate) > 60:
        rate = str(max(Fraction(60), Fraction(mean)))
    return rate, float(first) - float(zero)  # ffmpeg räknar från filens början


def _first_picture(path: Path, t: float) -> float:
    """Tiden för källans första bildruta från t (1 ms före räknas som på t). Skärs källan mellan två bildrutor
    kan mellanfilens första bild hamna på 1/fps i stället för 0, och då tappar den första biten sin sista ruta."""
    rate, first = _clock(path)
    fps = float(Fraction(rate))
    return first + max(0, math.ceil((t - first - 0.001) * fps)) / fps


def _zoom(layout: dict, size: tuple[int, int], clock: tuple[str, float], shift: float) -> str:
    """Zoom och panorering ur layoutens nyckelbilder: zoom 1 är hela bilden, x och y mitten av det som visas.
    zoompan numrerar om bildrutorna från 0. Därför fyller fps luckorna före, och setpts lägger tillbaka starten."""
    rate, first = clock
    keys = layout["keyframes"]
    z = f"max(1,{_expr(keys, 'zoom', 1, 'it', shift)})"
    x = f"max(0,min(iw-iw/zoom,({_expr(keys, 'x', 0.5, 'it', shift)})*iw-iw/zoom/2))"
    y = f"max(0,min(ih-ih/zoom,({_expr(keys, 'y', 0.5, 'it', shift)})*ih-ih/zoom/2))"
    pan = f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={size[0]}x{size[1]}:fps={rate}"
    # zoompan flyttar bilden två hela pixlar i taget. I dubbel storlek blir det en, och en långsam zoom darrar inte.
    return f"fps={rate},scale=iw*2:ih*2:flags=bicubic,{pan},setpts=PTS+round({first:.6f}/TB)"


def _layout_zoom(
    layout: dict, size: tuple[int, int], clock: tuple[str, float], shift: float
) -> str:
    """Zoomen över hela bilden. I split bara över klippets bild, så att bakgrunden är orörd."""
    if layout.get("mode") != "split":
        return _zoom(layout, size, clock, shift)
    width, height = size[0], SPLIT_SEAM
    inside = _zoom(layout, (width, height), clock, shift)
    return f"crop={width}:{height}:0:0,{inside},pad={width}:{size[1]}:0:0:black"


def _media_input(track: dict, path: Path, skip: float, span: float, fps: float) -> list[str]:
    """Mediaspårets ingång: en video spelas tyst från sin början (skip in om filen börjar senare), en bild
    upprepas."""
    if track.get("kind") == "video":
        return ["-ss", f"{skip:.3f}", "-t", f"{span:.3f}", "-i", str(path)]
    return ["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{span:.3f}", "-i", str(path)]


def _media_look(track: dict, path: Path, width: int, value: Callable[..., str]) -> str:
    """Rotation och genomskinlighet efter skalningen. Bilden läggs först i en fast kvadrat, så att overlay
    får samma storlek varje bildruta när skalan eller rotationen ändras."""
    tr, keys = track.get("transform") or {}, track.get("keyframes") or []
    turns = any(k.get("rotate") for k in keys) or tr.get("rotate")
    chain = ""
    if turns or any("scale" in k for k in keys):
        info = probe(path)
        most = max([float(tr.get("scale", 1)), *(float(k.get("scale", 0)) for k in keys)])
        side = math.ceil(math.hypot(1, info["height"] / info["width"]) * width * most) + 2
        chain += f",pad=w={side}:h={side}:x=(ow-iw)/2:y=(oh-ih)/2:color=black@0:eval=frame"
    if turns:
        chain += f",rotate=a='({value('rotate', 0)})*PI/180':c=none"
    if any("opacity" in k for k in keys):  # geq är långsam, men colorchannelmixer tar inga uttryck
        chain += (
            f",geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*({value('opacity', 1, 'T')})'"
        )
    elif float(tr.get("opacity", 1)) < 1:
        chain += f",colorchannelmixer=aa={float(tr['opacity']):g}"
    return chain


def _media_part(
    track: dict, n: int, path: Path, base: dict, shift: float, begin: float
) -> tuple[list[str], str, str, tuple[float, float]] | None:
    """Ingången och kedjan för ett mediaspår från ingång n till [m{n}], platsen till overlay och tiden det
    syns, eller None om det inte syns i filen. shift: filens början i källans tid (från source.in).
    begin: klippets början i filens tid, 0 i render() och före 0 i frame(). En video läses därifrån, så att den
    visar samma bildruta som i render(): en sökning mitt i skulle börja på en annan."""
    if track.get("kind") != "video":
        begin = 0.0
    start, end = float(track["start"]) - shift, track.get("end")
    end = base["duration"] if end is None else float(end) - shift
    lo, hi = max(begin, start), min(end, base["duration"])
    if hi <= max(0.0, lo):
        return None
    tr, keys = track.get("transform") or {}, track.get("keyframes") or []

    def value(name: str, default: float, var: str = "t") -> str:
        return _expr(keys, name, float(tr.get(name, default)), var, shift)

    # shortcut: videon avkodas från början, men bara den sista sekunden före filen skalas. En video med längre
    # mellan bildrutorna än så saknas i frame(); byt om Exact frame blir för långsam med långa videor.
    ahead = f"{begin:.6f}/TB,select='gte(t,-1)'" if begin < 0 else ""
    chain = (
        f"[{n}:v]setpts=PTS-STARTPTS+{lo - begin:.4f}/TB{ahead},format=rgba,"
        f"scale=w='max(2,{base['width']}*({value('scale', 1)}))':h=-2:eval=frame"
        + _media_look(track, path, base["width"], value)
    )
    place = f"x='({value('x', 0.5)})*main_w-overlay_w/2':y='({value('y', 0.5)})*main_h-overlay_h/2'"
    inputs = _media_input(track, path, lo - start, hi - lo, base["fps"])
    return inputs, f"{chain}[m{n}]", place, (lo, hi)


def _effects(recipe: dict, settings: Settings, base: Path, shift: float) -> None:
    """Zoom och panorering (layout.keyframes), sedan media ovanpå, i ett eget pass på base.mp4. Filens tid är
    källans tid minus shift. Media zoomas inte. Bara när receptet har zoom eller media."""
    media = [t for t in recipe["tracks"] if t.get("type") == "media"]
    zoom = recipe["layout"].get("keyframes")
    if not media and not zoom:
        return
    info = probe(base)
    size = (info["width"], info["height"])
    look = _layout_zoom(recipe["layout"], size, _clock(base), shift) if zoom else "null"
    parts = [f"[0:v]{look}[v0]"]
    inputs: list[str] = []
    begin = min(a for a, _ in kept_pieces(recipe)) - shift if media else 0.0
    last, n = "v0", 0
    for track in media:
        found = _media_part(track, n + 1, _media_file(settings, track["src"]), info, shift, begin)
        if found is None:
            continue
        n += 1
        more, chain, place, (lo, hi) = found
        inputs += more
        # En montagebit (30 fps) kan ta slut en bildruta före hi; repeat håller sista rutan i stället för källan.
        eof = "repeat" if track.get("group") == "montage" else "pass"
        parts += [
            chain,
            f"[{last}][m{n}]overlay={place}:eof_action={eof}:enable='between(t,{lo:.4f},{hi:.4f})'[o{n}]",
        ]
        last = f"o{n}"
    out = base.with_name("effekter.mp4")
    run(
        [
            need("ffmpeg"),
            "-y",
            "-v",
            "error",
            "-i",
            str(base),
            *inputs,
            "-filter_complex",
            ";".join(parts),
            "-map",
            f"[{last}]",
            "-map",
            "0:a?",
            *mellanfil_args(settings.encoder),
            "-c:a",
            "copy",
            str(out),
        ]
    )
    os.replace(out, base)


def _silence(recipe: dict, base: Path, shift: float) -> None:
    """Källans ljud tyst i receptets mute (tider från source.in) i base.mp4, vars tid är källans minus shift.
    Bilden kopieras. Musiken blandas in efteråt och hörs."""
    spans = recipe.get("mute") or []
    if not spans or not probe(base)["has_audio"]:
        return
    when = "+".join(f"between(t,{a - shift:.4f},{b - shift:.4f})" for a, b in spans)
    out = base.with_name("tyst.mp4")
    run(
        [
            need("ffmpeg"),
            "-y",
            "-v",
            "error",
            "-i",
            str(base),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-c:v",
            "copy",
            "-af",
            f"volume=0:enable='{when}'",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            str(out),
        ]
    )
    os.replace(out, base)


def _speech(words: list[dict]) -> list[tuple[float, float]]:
    """Talet på det färdiga klippet: orden, sammanslagna när uppehållet är kortare än SPEECH_GAP_S."""
    found: list[tuple[float, float]] = []
    for w in words:
        if found and w["start"] - found[-1][1] < SPEECH_GAP_S:
            found[-1] = (found[-1][0], max(found[-1][1], w["end"]))
        else:
            found.append((w["start"], w["end"]))
    return found


def _sound(recipe: dict) -> list[dict]:
    """Musik- och ljudeffektspåren med tider på det färdiga klippet. Musiken spelar i följd från start."""
    pieces, cold = kept_pieces(recipe), bool(recipe.get("cold_open"))
    total = sum(b - a for a, b in pieces)
    found = []
    for track in recipe["tracks"]:
        if track.get("type") in ("music", "sfx"):
            end = track.get("end")
            found.append(
                {
                    **track,
                    "start": out_time(float(track.get("start") or 0.0), pieces, cold),
                    "end": total if end is None else out_time(float(end), pieces, cold),
                }
            )
    return found


def _render(
    recipe: dict,
    clip: dict,
    profile: Profile,
    settings: Settings,
    out: Path,
    pieces: list[tuple[float, float]],
    cold_open: bool,
    shift: float = 0.0,
    fades: list[list[tuple[str, str, float]]] | None = None,
    sound: bool = True,
    effects_at: float | None = None,
) -> dict:
    """Rendera bitarna (tider från source.in) till out. shift: första bildrutans tid på det färdiga klippet,
    så att undertexten och bakgrundsvideon (split) följer med när bara en del renderas. fades: övergångarna per bit
    (_transitions). sound: blanda in receptets musik (inte i frame). effects_at: källans tid för zoomens och
    mediernas nolla, annars bitarnas början."""
    src = recipe["source"]
    path = _source(recipe, settings)
    first, last = min(a for a, _ in pieces), max(b for _, b in pieces)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".recipe-", dir=out.parent
    ) as tmp:  # punkt först, som editor._tmp
        base, ass, done = Path(tmp) / "base.mp4", Path(tmp) / "text.ass", Path(tmp) / "done.mp4"
        # Bild och ljud skärs på samma bildruta. 1 ms före: -ss med tre decimaler kan annars hoppa över den.
        a = max(0.0, _first_picture(path, src["in"]) + first - 0.001)
        b = a + last - first
        if src["kind"] == "vod":
            points = None
            if recipe["layout"]["mode"] == "face":
                found = _face_points(str(path), src["in"], src["out"], path.stat().st_mtime)
                points = list(found)
            reframe = _reframe(recipe, settings.encoder)
            run(_build_ffmpeg_cmd(path, a, b, None, reframe, base, face_points=points))
        else:
            _trim(path, base, a, b, settings.encoder)
        _effects(recipe, settings, base, first if effects_at is None else effects_at)
        if sound:  # frame() har inget ljud
            _silence(recipe, base, a - src["in"])  # ljudets egen tid, så att inget av ordet hörs
        write_ass(
            recipe,
            output_words(recipe),
            ass,
            (recipe["format"]["width"], recipe["format"]["height"]),
        )
        moved = [(round(x - first, 6), round(y - first, 6)) for x, y in pieces]
        cuts = recipe["cuts"]
        # borttagen början (timemap.plan via _plan_cuts): den enda tystnaden som börjar vid 0
        head = next((c["end"] for c in cuts if c["start"] <= 0 and c.get("why") == "tystnad"), 0.0)
        plan = {
            "pieces": moved,
            "cold_open": cold_open,
            "silence_cut_s": round(
                sum(c["end"] - c["start"] for c in cuts if c.get("why") in ("paus", "tystnad"))
                - head,
                2,
            ),
            "head_cut_s": round(head, 2),
            "fillers_cut": sum(1 for c in cuts if c.get("why") == "utfyllnad"),
            "cold_open_s": round(moved[0][1] - moved[0][0], 3) if cold_open else 0.0,
        }
        if fades and any(fades):
            plan["fades"] = fades
        manifest = finish_clip(
            base,
            done,
            _profile(recipe, profile),
            settings.root,
            settings.encoder,
            title=headline(recipe, clip) or "",
            subtitles=ass,
            plan=plan,
            frame=recipe["layout"]["mode"],
            background=recipe["layout"].get("background"),
            background_at=shift,
            subtitles_at=shift,
        )
        tracks = _sound(recipe) if sound else []
        if tracks:
            manifest |= mix_tracks(
                done, tracks, _speech(output_words(recipe)), settings.root, profile.lufs
            )
        os.replace(done, out)
    return {**manifest, "source": str(path), "file": str(out)}


def render(recipe: dict, clip: dict, profile: Profile, settings: Settings, out: Path) -> dict:
    """Det färdiga klippet ur receptet till out, atomiskt. Manifestet som finish_clip ger, plus recipe_version."""
    pieces = kept_pieces(recipe)
    fades = [_transitions(recipe, k, a, b - a) for k, (a, b) in enumerate(pieces)]
    manifest = _render(
        recipe, clip, profile, settings, out, pieces, bool(recipe.get("cold_open")), fades=fades
    )
    return {**manifest, "recipe_version": recipe["version"]}


def frame(
    recipe: dict,
    clip: dict,
    profile: Profile,
    settings: Settings,
    t: float,
    out_png: Path,
    size: tuple[int, int] | None = None,
) -> None:
    """Bildrutan vid tiden t på det färdiga klippet som PNG, i storleken size eller receptets format. Bara
    FRAME_WINDOW_S av klippet runt t renderas, med samma steg som render(), så att rutan blir densamma."""
    pieces, fps = kept_pieces(recipe), recipe["source"]["fps"]
    total = sum(b - a for a, b in pieces)
    t = (
        math.floor(min(max(0.0, t), total - 1 / fps) * fps + 1e-3) / fps
    )  # på en hel bildruta, före slutet
    at = 0.0
    for k, (a, b) in enumerate(pieces):
        if t < at + (b - a) - 1e-6 or k == len(pieces) - 1:
            break
        at += b - a
    start = a + t - at
    # Biten börjar en stund före t: vid källans sista bildruta ger en bit som börjar på t ingen bild alls.
    # Hela bildrutor (vid 25 fps är halva fönstret 2,5): annars väljs fel bildruta nedan.
    before = min(start - a, round(FRAME_WINDOW_S / 2 * fps) / fps)
    width, height = size or (recipe["format"]["width"], recipe["format"]["height"])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="recipe-frame-") as tmp:
        clip_part = Path(tmp) / "part.mp4"
        # 1 ms före: -ss med tre decimaler kan annars hoppa över bitens första bildruta. Inte mer: kodaren rundar
        # bildernas tider till hela bildrutor, och de ska rundas åt samma håll som i render().
        lo = max(start - before - 0.001, -recipe["source"]["in"])
        hi = min(b, start + FRAME_WINDOW_S)
        try:
            _render(
                recipe,
                clip,
                profile,
                settings,
                clip_part,
                [(lo, hi)],
                False,
                shift=t - round(before * fps) / fps,  # den första bildrutan, som är hel
                # Filen börjar med första bildrutan efter lo, så övergångarnas tider räknas därifrån.
                fades=[_transitions(recipe, k, math.ceil(lo * fps - 1e-6) / fps, hi - lo)],
                sound=False,
                effects_at=start - before,  # utan den extra ms, som inte finns i de rundade tiderna
            )
        except ValueError as error:  # en fil saknas: vägen för Exact frame visar bara RuntimeError
            raise RuntimeError(str(error)) from error
        run(
            [
                need("ffmpeg"),
                "-y",
                "-v",
                "error",
                "-i",
                str(clip_part),
                "-frames:v",
                "1",
                "-vf",
                # reverse: den sista av dem, också när källan tar slut en bildruta före receptet
                f"select=lte(n\\,{round(before * fps)}),reverse,scale={width}:{height}:flags=lanczos",
                str(out_png),
            ]
        )


def peaks(path: Path, start: float, end: float, buckets: int) -> list[float]:
    """Ljudets toppar mellan start och end (källans tid) i buckets delar, 0-1. Utan ljud: nollor."""
    if buckets < 1 or end <= start:
        raise ValueError("The waveform needs an end after the start and at least one bucket.")
    if not probe(path)["has_audio"]:
        return [0.0] * buckets
    result = subprocess.run(
        [
            need("ffmpeg"),
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{end - start:.3f}",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(PEAK_RATE),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg could not read the sound:\n{result.stderr.decode(errors='replace')[-1500:]}"
        )
    samples = array.array("h", result.stdout[: len(result.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return _bucket_peaks(samples, buckets)


def _bucket_peaks(samples: array.array, buckets: int) -> list[float]:
    """Största utslaget i varje del, 0-1."""
    n = len(samples)
    out = []
    for i in range(buckets):
        part = samples[i * n // buckets : (i + 1) * n // buckets]
        out.append(round(min(1.0, max(max(part), -min(part)) / 32768), 4) if part else 0.0)
    return out
