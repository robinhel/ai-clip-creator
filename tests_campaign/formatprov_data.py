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
# Ett källklipp som skiljer sig från sin egen mall i fyra saker. Betyget säger det, och det är inte ett fel
# i distance. Testet säger till (strict) när mallen eller klippets format ändras så att kravet hålls.
BELOW_OWN_SCORE = {
    "https://www.youtube.com/watch?v=eFDqyeWubuQ": "rubrik-och-ordtext: rubriken står kvar hela klippet "
    "(mallen 4,3 s), ett ord per bit (mallen 2), gemener (mallen versaler) och ingen ruta bakom rubriken "
    "(mallen en vit ruta): betyg 62",
}
CLOSER_TO_ANOTHER: dict[str, str] = {}
