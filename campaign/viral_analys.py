"""Mönster i virala klipp: hur långa de är, var de börjar och slutar i VOD:en och hur de ser ut.

Läser klippen som `viral.run` har hämtat och transkriberat (work/<VOD>/viral/*/meta.json). Tiderna räknas fram
ur transkripten utan kostnad. Bara Content Rewards-klipp får bilder och ett Haiku-anrop; TikTok-videor hämtas
inte för det här. Varje klipps analys sparas i analys.json, så en ny körning gör inga nya anrop.
Sammanställningen skrivs i viral/monster.md. Smakfilen ändras inte; förslagen visas för Robin först.
"""

from __future__ import annotations

import base64
import json
import logging
from collections import Counter
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlparse

from clipsmith.models.transcript import Transcript

from . import viral
from .media import grab_frames, probe

log = logging.getLogger(__name__)

VERSION = 1  # höj när analys.json får nytt innehåll, så att gamla analyser görs om
MODEL = "claude-haiku-5-5"  # samma Haiku som repliker.py
FRAMES = 6
WIDTH = 360
MIN_CLIPS = 5  # så många klipp krävs i en grupp innan monster.md föreslår en rad till smakfilen
# Visningarna får avgöra en förslagsrad bara när så här många klipp har kända visningar; annars räknas klippen.
# Robin kan ändra.
VIEWS_MIN_SHARE = 0.5
VIEWS_MIN_CLIPS = 3
TIDER_KEYS = {"langd", "bitar", "cold_open", "start", "slut", "bortklippt"}  # en sparad analys utan dem görs om

SYSTEM = (
    "You study short vertical clips (TikTok, Reels, Shorts) cut from a streamer's Twitch streams. "
    "You get frames from one clip in order, and where in the stream the clip comes from. "
    "Describe only what you see. Answer with the tool."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "rubrik": {"type": "string", "description": "The headline text on screen, exactly. Empty if none."},
        "rubrik_lage": {"type": "string", "enum": ["topp", "mitt", "botten", "ingen"]},
        "layout": {
            "type": "string",
            "enum": ["stacked", "zoom", "helbild", "annat"],
            "description": "stacked: webcam and game in two panels. zoom: cropped close on one part. "
            "helbild: the whole stream frame scaled down. annat: something else.",
        },
        "facecam": {"type": "boolean", "description": "The streamer's webcam is visible."},
        "facecam_lage": {"type": "string", "enum": ["topp", "mitt", "botten", "hörn", "ingen"]},
        "undertext": {"type": "boolean", "description": "Captions of the spoken words are shown."},
        "effekter": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Zoom, shake, emojis, stickers, sound-effect text and so on. Empty if none.",
        },
        "fore_poangen": {
            "type": "string",
            "enum": ["ja", "nej", "oklart"],
            "description": "Does the clip start before the punchline or payoff, with some build-up?",
        },
        "varfor": {"type": "string", "description": "One sentence in Swedish: why this clip works."},
    },
    "required": [
        "rubrik", "rubrik_lage", "layout", "facecam", "facecam_lage",
        "undertext", "effekter", "fore_poangen", "varfor",
    ],
}


def is_content_rewards(meta: dict) -> bool:
    """Content Rewards-klipp sparas av viral._content_rewards med source "contentrewards"."""
    return meta.get("source") == "contentrewards"


def times(pieces: list[dict], length: float | None) -> dict:
    """Tiderna för ett klipp: längd, spannet i VOD:en, antal bitar, sekunder bortklippta mellan bitarna och
    cold open. fore och efter (sekunder före och efter huvudbiten) är rådata: med en bit är de alltid 0, så de
    säger inget om uppbyggnad före poängen och visas inte som mönster."""
    out: dict = {"langd": length, "bitar": len(pieces), "cold_open": viral.cold_open(pieces)}
    if not pieces:
        return {**out, "start": None, "slut": None, "bortklippt": None, "fore": None, "efter": None}
    moment = viral._moment({"pieces": pieces})
    ordered = sorted(pieces, key=lambda p: p["start"])
    cut = sum(max(0.0, b["start"] - a["end"]) for a, b in zip(ordered, ordered[1:], strict=False))
    return {
        **out,
        "start": moment["start"],
        "slut": moment["end"],
        "bortklippt": round(cut, 1),
        "fore": round(moment["main_start"] - moment["start"], 1),
        "efter": round(moment["end"] - moment["main_end"], 1),
    }


def _image(frame: Path) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(frame.read_bytes()).decode("ascii"),
        },
    }


def _ask(brain, meta: dict, tider: dict, frames: list[Path]) -> dict:
    where = (
        f"In the stream it covers {viral.clock(tider['start'])}–{viral.clock(tider['slut'])} in "
        f"{tider['bitar']} piece(s), {tider['bortklippt']} s cut out between them"
        + (", cold open (a later part is shown first)" if tider["cold_open"] else "")
        + "."
        if tider["bitar"]
        else "It was not found in the stream transcript."
    )
    text = (
        f"{len(frames)} frames, evenly spread over one clip, in order.\n"
        f"Title: {viral._clean(meta.get('title')).strip() or 'none'}. Views: {meta.get('views') or 'unknown'}.\n"
        f"Length: {tider['langd']} s. {where}"
    )
    return brain.ask(
        purpose="viral-analys",
        model=MODEL,
        system=SYSTEM,
        content=[*(_image(f) for f in frames), {"type": "text", "text": text}],
        schema=SCHEMA,
        max_tokens=500,
    )


def _other_picture(folder: Path) -> dict | None:
    """Bilden ur en annan VOD:s analys.json för samma klippmapp (work/*/viral/<namn>/), eller None.
    Det mesta i bildanalysen beskriver videons bild och gäller för alla VOD:er. Men _ask skickar också med var
    klippet låg i den VOD:en som analyserades först, så fore_poangen och varfor kan bygga på den VOD:ens tider.
    De blir därför okända ("oklart" och tom text); resten av bilden används utan ett nytt Haiku-anrop."""
    for other in sorted(folder.parents[2].glob(f"*/viral/{folder.name}/analys.json")):
        if other.parent == folder:
            continue
        try:
            saved = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # trasig eller oläslig fil: prova nästa
            continue
        if isinstance(saved, dict) and saved.get("version") == VERSION and isinstance(saved.get("bild"), dict):
            return {**saved["bild"], "fore_poangen": "oklart", "varfor": ""}
    return None


def _analyse_clip(folder: Path, meta: dict, vod: list, brain) -> dict:
    """analys.json för ett klipp. Misslyckas Haiku-anropet sparas inget, så nästa körning försöker igen."""
    cache = folder / "analys.json"
    if cache.exists():
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:  # trasig fil: analysen görs om
            saved = None
        if (
            isinstance(saved, dict)
            and saved.get("version") == VERSION
            and isinstance(saved.get("tider"), dict)
            and TIDER_KEYS <= saved["tider"].keys()
            and (saved["tider"]["langd"] is None or isinstance(saved["tider"]["langd"], int | float))
            and (saved.get("bild") is None or isinstance(saved.get("bild"), dict))
        ):
            return saved
    clip = Transcript.from_json((folder / "transcript.json").read_text(encoding="utf-8"))
    pieces = viral.find(viral._all_words(clip), vod)
    mp4 = folder / meta.get("file", "video.mp4")
    try:
        length = round(probe(mp4)["duration"], 1)
    except RuntimeError:  # ingen videoström: bildspel eller bara ljud
        length = None
    tider = times(pieces, length)
    bild = None
    if is_content_rewards(meta):
        if length is None:
            log.warning("Viral analys: hoppar över %s: videon gick inte att läsa", folder.name)
            return {"version": VERSION, "tider": tider, "bild": None, "ofullstandig": True}
        try:
            bild = _other_picture(folder)
            if bild is None:
                frames = grab_frames(mp4, folder / "bilder", count=FRAMES, width=WIDTH)
                bild = _ask(brain, meta, tider, frames)
        except Exception as error:  # budgeten, nätverket, ffmpeg: klippet hoppas över
            log.warning("Viral analys: hoppar över %s: %s: %s", folder.name, type(error).__name__, error)
            return {"version": VERSION, "tider": tider, "bild": None, "ofullstandig": True}
    result = {"version": VERSION, "tider": tider, "bild": bild}
    cache.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _by_views(rows: list[dict], hits: list[dict]) -> float | None:
    """Andelen av visningarna som träffarna har. None när något klipp i gruppen saknar visningar: då räknas
    antal klipp i stället, eftersom ett klipp utan visningar annars väger noll."""
    total = sum(r["views"] or 0 for r in rows)
    if not rows or not total or any(r["views"] is None for r in rows):
        return None
    return sum(r["views"] for r in hits) / total


def _share(rows: list[dict], test) -> str:
    """"2 av 3", och andelen vägd med visningar när alla klipp i gruppen har visningar."""
    hits = [r for r in rows if test(r)]
    text = f"{len(hits)} av {len(rows)}"
    if (share := _by_views(rows, hits)) is not None:
        text += f" (vägt med visningar {100 * share:.0f} %)"
    return text


def _seconds(value: float) -> str:
    return f"{value:.0f} s" if value == int(value) else f"{value:.1f} s".replace(".", ",")


def _count(values: list) -> str:
    """"topp 4, ingen 1". Listor och annat än text räknas som sin text, så att ett udda svar inte kraschar."""
    counts = Counter(str(v) for v in values)
    return ", ".join(f"{k} {n}" for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


PLACES = {"topp": "top", "mitt": "middle", "botten": "bottom"}  # bara de här lägena namnges i förslaget


def _has_headline(bild: dict) -> bool:
    """Klippet har en rubrik: en icke-tom text och ett läge. Samma villkor i sammanställningen och förslaget."""
    text = bild.get("rubrik")
    return isinstance(text, str) and bool(text.strip()) and bild.get("rubrik_lage") not in (None, "", "ingen")


def _enough_views(rows: list[dict]) -> bool:
    """Har tillräckligt många klipp kända visningar för att visningarna ska prövas (VIEWS_MIN_SHARE, VIEWS_MIN_CLIPS)?"""
    known = [r for r in rows if r["views"]]
    return len(known) >= VIEWS_MIN_CLIPS and len(known) >= VIEWS_MIN_SHARE * len(rows)


def _weighted(rows: list[dict], hits: list[dict]) -> str:
    """Märkningen efter en förslagsrad, med samma regel som _verdict: " (67 % of the known views)" när
    visningarna prövats, annars " (counted by clips)", med en varning när de kända visningarna pekar åt andra hållet."""
    total = sum(r["views"] or 0 for r in rows)
    part = sum(r["views"] or 0 for r in hits)
    if total and _enough_views(rows):
        return f" ({100 * part / total:.0f} % of the known views)"
    if total and _side(part, total) == -_side(len(hits), len(rows)) != 0:
        return " (counted by clips; known views point the other way)"
    return " (counted by clips)"


def _side(part: float, whole: float) -> int:
    """1 över hälften, -1 under hälften, 0 exakt hälften."""
    return (2 * part > whole) - (2 * part < whole)


def _verdict(rows: list[dict], hits: list[dict]) -> bool | None:
    """True när över hälften av klippen träffar, False när under hälften gör det. När tillräckligt många klipp har
    kända visningar (VIEWS_MIN_SHARE, VIEWS_MIN_CLIPS) måste andelen av deras visningar peka åt samma håll.
    Exakt hälften, eller antal och visningar som pekar olika, ger None, och då föreslås ingen rad."""
    by_count = _side(len(hits), len(rows))
    if _enough_views(rows) and _side(sum(r["views"] or 0 for r in hits), sum(r["views"] or 0 for r in rows)) != by_count:
        return None
    return None if by_count == 0 else by_count > 0


def _proposals(rows: list[dict]) -> list[str]:
    """Högst tre rader till smak/gta.md, räknade ur datan. Engelska, som smakfilen. Varje rad kräver minst
    MIN_CLIPS klipp i sin egen grupp, och att antal klipp och andel av visningarna pekar åt samma håll."""
    lines: list[str] = []
    # bara klipp som hittades i VOD:en: andras klipp från andra streams säger inget om den här streamerns längd
    timed = sorted((r for r in rows if r["tider"]["langd"] and r["tider"]["bitar"]), key=lambda r: r["tider"]["langd"])
    if len(timed) >= MIN_CLIPS:
        lengths = [r["tider"]["langd"] for r in timed]
        k = len(lengths) // 2 + 1  # det kortaste spannet som rymmer över hälften av klippen
        i = min(range(len(lengths) - k + 1), key=lambda i: lengths[i + k - 1] - lengths[i])
        low, high = lengths[i], lengths[i + k - 1]
        inside = [r for r in timed if low <= r["tider"]["langd"] <= high]
        if _verdict(timed, inside):  # över hälften av klippen och, när det går, av visningarna
            spread = f"about {low:.0f} s" if f"{low:.0f}" == f"{high:.0f}" else f"{low:.0f}–{high:.0f} s"
            lines.append(f"- Aim for about {median(lengths):.0f} s; most viral clips we studied run {spread}.")
    seen = [r for r in rows if r["bild"]]
    judged = [r for r in seen if r["bild"].get("fore_poangen") in ("ja", "nej")]
    if len(judged) >= MIN_CLIPS:
        yes = [r for r in judged if r["bild"]["fore_poangen"] == "ja"]
        verdict = _verdict(judged, yes)
        if verdict is True:
            lines.append(
                f"- Start with some build-up before the payoff: {len(yes)} of {len(judged)} viral clips do"
                f"{_weighted(judged, yes)}."
            )
        elif verdict is False:
            lines.append(
                f"- Get to the payoff fast: only {len(yes)} of {len(judged)} viral clips start before it"
                f"{_weighted(judged, yes)}."
            )
    with_headline = [r for r in seen if _has_headline(r["bild"])]
    if len(seen) >= MIN_CLIPS and _verdict(seen, with_headline):
        places = Counter(str(r["bild"]["rubrik_lage"]) for r in with_headline)
        place = sorted(places.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]  # fast ordning vid lika
        same = [r for r in with_headline if str(r["bild"]["rubrik_lage"]) == place]
        where = (
            f"at the {PLACES[place]} of the frame"
            if place in PLACES and _verdict(with_headline, same)  # över hälften i klipp och i kända visningar
            else "on screen"
        )
        lines.append(
            f"- Put the headline {where}; {len(with_headline)} of {len(seen)} viral clips have one"
            f"{_weighted(seen, with_headline)}."
        )
    found = [r for r in rows if r["tider"]["bitar"]]
    cold = [r for r in found if r["tider"]["cold_open"]]
    if len(found) >= MIN_CLIPS and _verdict(found, cold):
        lines.append(
            f"- A cold open (payoff first, then the build-up) works: {len(cold)} of {len(found)} viral clips "
            f"use one{_weighted(found, cold)}."
        )
    return lines[:3]


def _report(vod_id: str, rows: list[dict]) -> str:
    found = [r for r in rows if r["tider"]["bitar"]]
    lengths = [r["tider"]["langd"] for r in found if r["tider"]["langd"]]
    seen = [r for r in rows if r["bild"]]
    out = [
        f"# Mönster i virala klipp, VOD {vod_id}",
        "",
        f"Klipp: {len(rows)} ({len(seen)} med bilder analyserade, bara Content Rewards)",
    ]
    if lengths:
        out.append(f"Medianlängd (klipp i VOD:en): {_seconds(median(lengths))}")
    out.append(f"Hittade i VOD:en: {_share(rows, lambda r: r['tider']['bitar'])}")
    if found:
        out += [
            f"Cold open: {_share(found, lambda r: r['tider']['cold_open'])}",
            f"Mer än en bit: {_share(found, lambda r: r['tider']['bitar'] > 1)}",
        ]
        if cuts := [r["tider"]["bortklippt"] for r in found if r["tider"]["bitar"] > 1]:
            out.append(f"Bortklippt mellan bitar, median (klipp med fler än en bit): {_seconds(median(cuts))}")
    if seen:
        b = [r["bild"] for r in seen]
        out += [
            "",
            f"## Bilderna ({len(seen)} klipp)",
            "",
            f"Rubrik: {_share(seen, lambda r: _has_headline(r['bild']))}",
            f"Rubrikens läge: {_count([x.get('rubrik_lage') if _has_headline(x) else 'ingen' for x in b])}",
            f"Layout: {_count([x.get('layout') or 'annat' for x in b])}",
            f"Facecam: {_share(seen, lambda r: r['bild'].get('facecam'))}",
            f"Undertext: {_share(seen, lambda r: r['bild'].get('undertext'))}",
            f"Zoom eller effekter: {_share(seen, lambda r: r['bild'].get('effekter'))}",
            f"Börjar före poängen: "
            f"{_share([r for r in seen if r['bild'].get('fore_poangen') in ('ja', 'nej')], lambda r: r['bild']['fore_poangen'] == 'ja')}"
            f" (oklart: {sum(x.get('fore_poangen') not in ('ja', 'nej') for x in b)})",
        ]
    out += ["", "## Klippen", ""]
    for r in sorted(rows, key=lambda r: -(r["views"] or 0)):
        t = r["tider"]
        views = ", " + f"{r['views']:,}".replace(",", " ") + " visningar" if r["views"] else ""
        where = (
            f"{viral.clock(t['start'])}–{viral.clock(t['slut'])}, {t['bitar']} bit(ar)"
            + (", cold open" if t["cold_open"] else "")
            if t["bitar"]
            else "inte i VOD:en"
        )
        length = f"{_seconds(t['langd'])}, " if t["langd"] else ""
        line = f"- {r['title'] or r['name']}{views}: {length}{where}."
        if r["bild"]:
            headline = viral._clean(r["bild"]["rubrik"]).strip() if _has_headline(r["bild"]) else ""
            line += (f" Rubrik: {headline}." if headline else "") + f" {viral._clean(r['bild'].get('varfor')).strip()}"
        out.append(line.rstrip())
    out += [
        "",
        "## Förslag till smakfilen",
        "",
        "Rader att lägga till i smak/gta.md om Robin säger ja. Filen har inte ändrats.",
        "",
        *(_proposals(rows) or [f"(för lite data för ett förslag: varje rad kräver minst {MIN_CLIPS} klipp)"]),
    ]
    return "\n".join(out) + "\n"


def _same_url(url) -> str:
    """Länken utan mellanslag, fragment, avslutande / och query utom v (YouTubes watch?v=<id>), så att samma
    video känns igen. Tom utan länk."""
    parts = urlparse(str(url or "").strip())
    video = parse_qs(parts.query).get("v")
    return parts._replace(path=parts.path.rstrip("/"), params="", query=f"v={video[0]}" if video else "",
                          fragment="").geturl()


def _without_duplicates(rows: list[dict]) -> list[dict]:
    """En rad per video: samma video kan finnas både från Content Rewards och från TikTok. Raden med bild
    behålls, annars den första. Rader utan länk är aldrig dubbletter."""
    keep: dict[str, dict] = {}
    for row in rows:
        if row["url"] and (row["url"] not in keep or (row["bild"] and not keep[row["url"]]["bild"])):
            keep[row["url"]] = row
    return [r for r in rows if not r["url"] or keep[r["url"]] is r]


def analyse(vod_id: str, work_dir: Path, brain) -> Path:
    """Analysera alla transkriberade virala klipp för VOD:en och skriv viral/monster.md. Ger sökvägen till filen.

    smak/gta.md ändras inte; förslagen i monster.md visas för Robin först."""
    vod_dir = Path(work_dir) / vod_id
    path = vod_dir / "transcript.json"
    if not path.exists():
        raise SystemExit(f"{path} saknas. Hämta och transkribera VOD:en först.")
    vod = viral._all_words(Transcript.from_json(path.read_text(encoding="utf-8")))
    viral_dir = vod_dir / "viral"
    rows = []
    for meta_path in sorted(viral_dir.glob("*/meta.json")):
        folder = meta_path.parent
        if not (folder / "transcript.json").exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("meta.json är inget objekt")
            result = _analyse_clip(folder, meta, vod, brain)
        except (ValueError, KeyError, TypeError) as error:  # trasig meta.json eller transcript.json
            log.warning("Viral analys: hoppar över %s: %s: %s", folder.name, type(error).__name__, error)
            continue
        rows.append(
            {
                "name": folder.name,
                "title": viral._clean(meta.get("title")).strip(),
                "views": v if isinstance(v := meta.get("views"), int) and v > 0 else None,  # 0 är okänt
                "url": _same_url(meta.get("url")),
                **result,
            }
        )
    rows = _without_duplicates(rows)
    out = viral_dir / "monster.md"
    viral_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(_report(vod_id, rows), encoding="utf-8")
    return out
