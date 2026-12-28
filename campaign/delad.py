"""Byte till och från läget split (delad skärm) i ett recept. Samma regler som withLayout och withMode i
web/components/editor/editorMath.ts, så att en mall på flera klipp ger samma sak som i editorn.
"""

from __future__ import annotations

from clipsmith.rendering.clipper import SPLIT_SEAM, SQUARE_TOP, split_rect

from . import bakgrunder
from .config import Settings

CAPTION_Y = 0.44  # undertextens mitt, så att två rader slutar före skarven
FULL = [0, 0, 1, 1]
HEIGHT = 1920


def _size(recipe: dict) -> tuple[int, int]:
    return recipe["source"]["width"], recipe["source"]["height"]


def settle(recipe: dict, saved: dict, settings: Settings) -> bool:
    """Läget split i ett ändrat recept, från webben, MCP eller en mall. Ett färdigt 9:16-klipp (raw) är redan
    skuret, så det byter inte till eller från split, och behåller då sin bakgrund. En ruta med en annan form än 2:1 hör till ett annat läge.
    Utan vald bakgrund: klippets gamla, annars nästa i tur. Sant när klippet har bytt till eller från split."""
    layout, old = recipe["layout"], saved["layout"]
    crosses = (layout["mode"] == "split") != (old["mode"] == "split")
    if crosses and recipe["source"]["kind"] == "raw":
        layout["mode"], layout["background"], crosses = old["mode"], old.get("background"), False
    if layout["mode"] != "split":
        return crosses
    if layout.get("game"):
        size = _size(recipe)
        pixels = [round(share * size[i % 2]) for i, share in enumerate(layout["game"])]
        layout["game"] = layout["game"] if split_rect(pixels) else None
    layout["background"] = (
        layout.get("background") or old.get("background") or bakgrunder.next_file(settings.root)
    )
    return crosses


def captions_above_seam(captions: dict) -> None:
    """Undertexten till sin plats i split, också i nyckelbilderna."""
    for spot in (captions["position"], *(captions.get("keyframes") or [])):
        if "y" in spot:
            spot["y"] = CAPTION_Y


# ---------- zoomens nyckelbilder ----------

Picture = tuple[
    tuple[float, float, float, float], float, float
]  # källrutan i pixlar, överkant och höjd


def _cover(box: list[float] | None, size: tuple[int, int], top: float, height: float) -> Picture:
    """Rutan beskuren med samma mitt till ett fält i 9:16 med full bredd, som coverRect i webben."""
    aspect = 1080 / (HEIGHT * height)
    x, y, w, h = (share * size[i % 2] for i, share in enumerate(box or FULL))
    width, tall = min(w, h * aspect), min(h, w / aspect)
    return (x + (w - width) / 2, y + (h - tall) / 2, width, tall), top, height


def _picture(layout: dict, y: float, size: tuple[int, int]) -> Picture:
    """Bilden på höjden y i läget, som pictureAt i webben. I split räknas y i klippets bild, annars i hela 9:16."""
    mode, split, game = layout["mode"], layout["split"], layout.get("game")
    if mode == "split":
        tall = size[0] * 3 / 8 / size[1]
        band = (SPLIT_SEAM - SQUARE_TOP) / HEIGHT
        return _cover(game or [1 / 8, (1 - tall) / 4, 3 / 4, tall], size, 0, band)[0], 0, 1
    if mode in ("stacked", "webcam"):
        camera = y < split
        return (
            _cover(layout.get("webcam"), size, 0, split)
            if camera
            else _cover(game, size, split, 1 - split)
        )
    height = {"square": 1080 / HEIGHT, "fit": 1080 * size[1] / size[0] / HEIGHT}.get(mode, 1)
    return _cover(game if mode == "zoom" else None, size, (1 - height) / 2, height)


def move_zoom(recipe: dict, old: dict) -> None:
    """Zoomens nyckelbilder från läget old till receptets läge, så att de pekar på samma plats i källan. En plats
    utanför den nya bilden hamnar på kanten."""
    layout, size = recipe["layout"], _size(recipe)
    to, top, height = _picture(layout, 1, size)  # y 1: spelrutan i stacked och webcam
    for key in layout.get("keyframes") or []:
        x, y = key.get("x", 0.5), key.get("y", 0.5)
        box, above, tall = _picture(old, y, size)
        across = (box[0] + x * box[2] - to[0]) / to[2]
        down = (box[1] + (y - above) / tall * box[3] - to[1]) / to[3]
        key["x"] = min(1.0, max(0.0, across))
        key["y"] = min(1.0, max(0.0, top + down * height))
