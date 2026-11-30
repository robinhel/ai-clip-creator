"""Delad data för testerna av campaign/formatprov.py: en mall, measures.json som measure.py skriver den,
mätvärdena som följer mallen och en låtsas-measure.py."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from campaign.formatmall import MIN_VIEWS, Mall

REAL_RUN = subprocess.run


HOOK = {"seconds": 3, "position": "top", "max_words": 4, "style": "sans", "box": False}
CAPTIONS = {"words_per_chunk": 2, "position": "bottom", "caps": True, "size_px": 45, "highlight": False}


def make_mall(length_s=(20, 30), hook: dict | None = None, captions: dict | None = None) -> Mall:
    """En formatmall som del F bygger den. hook och captions byter bara de fält som anges: hook.seconds 0
    är ingen hook och captions.words_per_chunk 0 ingen undertext."""
    return Mall(
        name="prov", title="Prov", why="", source_clips=[], length_s=list(length_s), cold_open=True,
        layout="stacked", hook={**HOOK, **(hook or {})}, captions={**CAPTIONS, **(captions or {})},
        zoom={"on_payoff": True, "scale": 1.2},
    )


# measures.json som measure.py skriver den, bara de delar som formatprov läser
RAW = {
    "format": {"duration": 24.0, "width": 1080, "height": 1920},
    "shots": {"first_cut_at": 3.0, "cuts_per_min": 17.5},
    "text": {"captions": {"words_per_caption_median": 2.0, "y_centre_pct": 78.0,
                          "all_caps_pct": 100.0, "approx_cap_height_px_at_1080w": 45,
                          "hold_median_s": 0.83}},
    "text_events": [
        {"kind": "title", "start": 0.0, "end": 3.0, "text": "WAIT FOR IT",
         "box": {"y0": 0.13, "y1": 0.17}},
        {"kind": "caption", "start": 0.0, "end": 0.8, "text": "OKAY SO",
         "box": {"y0": 0.76, "y1": 0.80}},
        {"kind": "ui/small", "start": 0.0, "end": 24.0, "text": "12:04",
         "box": {"y0": 0.50, "y1": 0.51}},
        {"kind": "text", "start": 12.0, "end": 14.0, "text": "a sign in the game",
         "box": {"y0": 0.50, "y1": 0.53}},
    ],
    "faces": {"on_screen_pct": 0.0},
    "speech": {"wpm_overall": 150},
}
GOOD = {
    "length_s": 24.0,
    "first_cut_s": 3.0,
    "cuts_per_min": 17.5,
    "caption_words": 2.0,
    "caption_position": "bottom",
    "hook_text": True,
    "has_face": False,
    "words_per_min": 150,
    "hook_seconds": 3.0,
    "hook_position": "top",
    "hook_words": 3,
    "hook_box": False,
    "caption_caps": True,
    "caption_size_px": 45,
    "caption_hold_s": 0.83,
    "width": 1080,
    "height": 1920,
}
NO_CAPTIONS = {"caption_words": None, "caption_position": None, "caption_caps": None,
               "caption_size_px": None, "caption_hold_s": None}
NO_HOOK = {"hook_seconds": None, "hook_position": None, "hook_words": None, "hook_box": None}


def fake_measure(raw: dict | None = RAW, returncode: int = 0, calls: list | None = None):
    """Låtsas-measure.py: sparar kommandot och skriver measures.json i arbetsmappen."""

    def run(cmd, **kwargs):
        if Path(cmd[2]).name != "measure.py":  # ffmpeg och annat körs som vanligt
            return REAL_RUN(cmd, **kwargs)
        workdir = Path(cmd[3])
        if calls is not None:
            calls.append({"cmd": cmd, "kwargs": kwargs, "workdir": workdir,
                          "files": sorted(p.name for p in workdir.iterdir())})
        if raw is not None:
            (workdir / "measures.json").write_text(json.dumps(raw), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr="boom in measure")

    return run


def fake_video(tmp_path: Path) -> Path:
    """En fil som heter som en video men inte är en."""
    path = tmp_path / "klipp.mp4"
    path.write_bytes(b"inte en riktig video")
    return path


# ---------------------------------------------------------------- källklippen i format/matningar.json
FORMAT = Path(__file__).resolve().parent.parent / "format"
ALL_CLIPS = json.loads((FORMAT / "matningar.json").read_text(encoding="utf-8"))["clips"]
# Källklippen: klippen med ett format och minst MIN_VIEWS visningar, de som bygger mallarna. Klipp under gränsen
# ligger kvar i matningar.json som underlag men räknas inte.
SOURCE_CLIPS = [clip for clip in ALL_CLIPS if clip["format"] and clip["views"] >= MIN_VIEWS]
OWN_SCORE = 80  # ett källklipp ska få minst så mycket mot sin egen mall
MARGIN = 10  # och minst så mycket lägre mot varje annan mall
# Källklipp som skiljer sig från sin egen mall. Betyget säger det, och det är inte ett fel i distance. Testet
# säger till (strict) när mallen eller klippets format ändras så att kravet hålls.
# rubrik-och-ordtext blandar två former, en kort rubrik (2–4 s) och en rubrik som står kvar nästan hela klippet, och mallens 25,5 s passar ingen av dem. Klippen nedan har den form som mallen inte beskriver, eller en annan undertext än medianen.
BELOW_OWN_SCORE = {
    "https://tiktok.com/@quality.clipssz/video/7678706404546596099": "rubrik-och-ordtext: kort rubrik (2 s, mallen "
    "25,5 s) i vit ruta (mallen ingen ruta), ett ord per bit (mallen 2): betyg 67",
    "https://www.tiktok.com/@malleprime/video/7698402202146131222": "rubrik-och-ordtext: rubriken i vit ruta mitt i "
    "bilden (mallen uppe, ingen ruta), undertexten uppe (mallen mitt i bilden): betyg 76",
    "https://www.tiktok.com/@clipwerkhq/video/7707278014157049110": "rubrik-och-ordtext: kort rubrik (3,3 s, mallen "
    "25,5 s), 3 ord per bit (mallen 2) i versaler (mallen gemener): betyg 76",
    "https://youtube.com/shorts/D9GO9S0FvQ4": "rubrik-och-ordtext: rubriken står kvar 67 s (mallen 25,5 s) i vit "
    "ruta (mallen ingen ruta), 3 ord per bit (mallen 2): betyg 64",
    "https://www.instagram.com/p/DgKdTc4vpKT/": "rubrik-och-ordtext: kort rubrik (3,3 s, mallen 25,5 s) i vit ruta "
    "mitt i bilden (mallen uppe, ingen ruta), undertext i versaler (mallen gemener): betyg 70",
    "https://www.youtube.com/watch?v=Mrzj_jVp7bE": "rubrik-och-ordtext: ett ord per bit (mallen 2) i versaler "
    "(mallen gemener) nertill (mallen mitt i bilden): betyg 76",
    "https://www.tiktok.com/@notyomi.edit/video/7690867948025597217": "rubrik-och-ordtext: kort rubrik (4,3 s, "
    "mallen 25,5 s) i vit ruta mitt i bilden (mallen uppe, ingen ruta): betyg 77",
    "https://www.tiktok.com/@devter4/video/7694329185174588685": "rubrik-och-ordtext: kort rubrik (3 s, mallen "
    "25,5 s), ett ord per bit (mallen 2) i versaler (mallen gemener) nertill: betyg 71",
    "https://www.tiktok.com/@randomclipz_01/video/7706588496634465542": "rubrik-och-ordtext: rubriken står kvar 41 s "
    "(mallen 25,5 s), ett ord per bit (mallen 2) i versaler (mallen gemener): betyg 78",
}
# Källklipp som får nästan lika mycket mot en annan mall som mot sin egen.
CLOSER_TO_ANOTHER = {
    "https://tiktok.com/@quality.clipssz/video/7678706404546596099": "rubrik-och-ordtext 67, rubrik-over-bilden 64: "
    "den korta rubriken i vit ruta liknar rubrik-over-bilden mer än mallens rubrik utan ruta",
    "https://www.tiktok.com/@devter4/video/7694329185174588685": "rubrik-och-ordtext 71, ett-ord-i-taget 63: ett "
    "ord i taget i versaler, som i ett-ord-i-taget, och bara en kort rubrik",
    "https://www.instagram.com/reel/DcwSdjNSOeo/?igsi=YXkyMzN1MHAxeXVr": "text-pa-bilden 86, rubrik-over-bilden 84: "
    "texten står uppe som i rubrik-over-bilden, men utan ruta",
    "https://www.tiktok.com/@gtz0_clips/video/7702606659616591105": "text-pa-bilden 90, rubrik-over-bilden 88: "
    "texten står uppe som i rubrik-over-bilden, men utan ruta",
}
# Källklipp i text-pa-bilden som rutan bakom rubriken inte skiljer från rubrik-over-bilden med 20 poäng.
OVER_AND_ON_CLOSE = {
    "https://www.instagram.com/reel/DcwSdjNSOeo/?igsi=YXkyMzN1MHAxeXVr": "text-pa-bilden 86, rubrik-over-bilden 84: "
    "texten står uppe, och bara rutan skiljer",
    "https://www.tiktok.com/@3bd.tns/video/7702379122051370246": "text-pa-bilden 90, rubrik-over-bilden 79: texten "
    "står uppe, och bara rutan skiljer",
    "https://www.tiktok.com/@gtz0_clips/video/7702606659616591105": "text-pa-bilden 90, rubrik-over-bilden 88: "
    "texten står uppe, och bara rutan skiljer",
}
