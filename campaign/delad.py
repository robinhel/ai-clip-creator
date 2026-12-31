"""Byte till och från läget split (delad skärm) i ett recept. Samma regler som withLayout och withMode i
web/components/editor/layoutChange.ts, så att en mall på flera klipp ger samma sak som i editorn.
"""

from __future__ import annotations

import math

from clipsmith.rendering import face
from clipsmith.rendering.clipper import SPLIT_SEAM, split_box, split_rect

from . import bakgrunder
from .config import Settings

CAPTION_Y = 0.395  # undertextens mitt, ovanför rubrikrutan
FULL = [0, 0, 1, 1]
HEIGHT = 1920


def _size(recipe: dict) -> tuple[int, int]:
    return recipe["source"]["width"], recipe["source"]["height"]


def settle(recipe: dict, saved: dict, settings: Settings) -> bool:
    """Läget split i ett ändrat recept, från webben, MCP eller en mall. Ett färdigt 9:16-klipp (raw) är redan
    skuret, så det byter inte till eller från split, och behåller då sin bakgrund.
    Utan vald bakgrund: klippets gamla, annars nästa i tur. Ut ur split utan en egen ruta: den förvalda i det nya
    läget, för renderingen drar ut bilden annars. Sant när klippet har bytt till eller från split."""
    layout, old = recipe["layout"], saved["layout"]
    crosses = (layout["mode"] == "split") != (old["mode"] == "split")
    if crosses and recipe["source"]["kind"] == "raw":
        layout["mode"], layout["background"], crosses = old["mode"], old.get("background"), False
    if layout["mode"] != "split":
        if crosses and layout.get("game") in (None, old.get("game")):
            layout["game"] = _default_game(layout, _size(recipe))
        return crosses
    settle_box(recipe, settings)
    layout["background"] = (
        layout.get("background") or old.get("background") or bakgrunder.next_file(settings.root)
    )
    return crosses


def settle_box(recipe: dict, settings: Settings) -> None:
    """split: klippets ruta. En ruta med en annan form än 9:8 hör till ett annat läge. Utan ruta: den förvalda, med
    ansiktet i mitten. Ett färdigt 9:16-klipp (raw) är redan skuret och får ingen."""
    layout, source, size = recipe["layout"], recipe["source"], _size(recipe)
    if layout["mode"] != "split":
        return
    game = layout.get("game")
    if game and split_rect([round(share * size[i % 2]) for i, share in enumerate(game)]):
        return
    layout["game"] = None
    if source["kind"] == "vod":
        video = settings.root / source.get("file", "")
        box = split_box(*size, face.typical(video, source["in"], source["out"]))
        layout["game"] = [round(v / size[i % 2], 4) for i, v in enumerate(box)]


def _default_game(layout: dict, size: tuple[int, int]) -> list[float]:
    """Spelrutan när ingen är vald, som defaultGame i webben: mitten av källan i lägets form."""
    width, height = size
    aspect = 1080 / HEIGHT if layout["mode"] == "zoom" else 1080 / (HEIGHT * (1 - layout["split"]))
    w = min(0.6 * width, height * aspect)
    h = w / aspect
    return [round(v, 4) for v in ((1 - w / width) / 2, (1 - h / height) / 2, w / width, h / height)]


def captions_off_seam(captions: dict, box: int) -> None:
    """Robins egen undertext i split: bara höjden ändras, och bara där blocket ligger på rubrikrutan (höjden box px)
    eller skarven. Också i nyckelbilderna."""
    top, bottom = (SPLIT_SEAM - box / 2) / HEIGHT, (SPLIT_SEAM + box / 2) / HEIGHT
    for spot in (captions["position"], *(captions.get("keyframes") or [])):
        half = captions["max_lines"] * captions["style"]["size"] / 2 * spot.get("scale", 1)
        if "y" in spot and top - half < spot["y"] < bottom + half:
            spot["y"] = min(CAPTION_Y, math.floor((top - half) * 1000) / 1000)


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
        return _cover(game, size, 0, SPLIT_SEAM / HEIGHT)[0], 0, 1
    if mode == "webcam":
        return _cover(layout.get("webcam"), size, 0, 1)
    if mode == "stacked":
        camera = y < split
        return (
            _cover(layout.get("webcam"), size, 0, split)
            if camera
            else _cover(game, size, split, 1 - split)
        )
    height = {"square": 1080 / HEIGHT, "fit": 1080 * size[1] / size[0] / HEIGHT}.get(mode, 1)
    return _cover(game if mode == "zoom" else None, size, (1 - height) / 2, height)


def _anchor_effects(layout: dict) -> list[dict]:
    """Effekternas nyckelbilder får lägets fasta punkt. x är kvar, för där sitter etapp 1:s märke. Ger Robins egna."""
    from . import effekter  # här: effekter importerar recipe, som importerar den här modulen

    anchor, own = effekter._spot(layout).anchor, []
    for key in layout.get("keyframes") or []:
        if effekter._own_mark(key):
            key["y"] = effekter._fixed_y(anchor, key.get("zoom", 1))
        else:
            own.append(key)
    return own


def move_zoom(recipe: dict, old: dict) -> None:
    """Zoomens nyckelbilder från läget old till receptets läge, så att de pekar på samma plats i källan. En plats
    utanför den nya bilden hamnar på kanten."""
    layout, size = recipe["layout"], _size(recipe)
    to, top, height = _picture(layout, 1, size)  # y 1: spelrutan i stacked
    for key in _anchor_effects(layout):
        x, y = key.get("x", 0.5), key.get("y", 0.5)
        box, above, tall = _picture(old, y, size)
        across = (box[0] + x * box[2] - to[0]) / to[2]
        down = (box[1] + (y - above) / tall * box[3] - to[1]) / to[3]
        key["x"] = min(1.0, max(0.0, across))
        key["y"] = min(1.0, max(0.0, top + down * height))
