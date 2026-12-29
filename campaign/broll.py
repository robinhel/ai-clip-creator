"""b-roll: bilder ur en video som passar i ett snabbt montage, inte prat in i kameran.

find() avkodar videon en gång på låg upplösning (scenbyten och 2 bilder/s), gör en kandidat per skott,
sänker poängen för stora ansikten i mitten och låter Claude sålla ett kontaktark. Svaret sparas i
work/<vod>/broll.json: lista med {vod_id, t_s, dur_s, score, label}, sorterad efter score.
"""

from __future__ import annotations

import base64
import json
import math
import re
import subprocess  # nosec B404
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .brain import Brain
from .budget import budget_from_settings
from .config import Settings, load_settings
from .media import need

SCENE_THRESHOLD = 0.3
FPS = 2
WIDTH = 320
TILE_H = 180
MIN_SHOT_S = 0.6
MAX_PIECE_S = 10.0  # ett långt skott (vlogg) delas i bitar så att det ger flera kandidater
SHEET_COLS, SHEET_ROWS = 6, 4
MAX_TILES = 144  # sex kontaktark till Claude
KEEP = 60
SAME_ROOM = (
    0.9  # histogramkorrelation mot poängens bilder: över detta är bilden ur samma talking head
)
FACE_ROOM = 0.7  # lägre gräns när ett stort ansikte står i mitten: talking head i samma rum
FULL_PENALTY = 80.0  # _face_penalty för ett stort ansikte i mitten
VOD_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # samma kontroll som poanger.find

SCHEMA = {
    "type": "object",
    "properties": {
        "tiles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer", "description": "The tile number."},
                    "score": {
                        "type": "integer",
                        "description": "0-100: how well it fits a fast lifestyle montage.",
                    },
                    "label": {"type": "string", "description": "What the tile shows, 2-5 words."},
                    "talking_to_camera": {
                        "type": "boolean",
                        "description": "True if a person looks into the camera and seems to talk.",
                    },
                    "unsafe": {
                        "type": "boolean",
                        "description": "True if the tile shows anything the system prompt rules out.",
                    },
                },
                "required": ["n", "score", "label", "talking_to_camera", "unsafe"],
            },
        }
    },
    "required": ["tiles"],
}

SYSTEM = (
    "You pick b-roll for a fast lifestyle montage in a short vertical video: cars, houses, views, money, "
    "luxury, the creator moving or doing something. Every tile where a person looks into the camera and "
    "seems to talk counts as talking_to_camera, also when they walk, drive or stand outside; that is not b-roll. "
    "Mark a tile unsafe if it shows gambling or betting sites, a casino, "
    "slots or cards, a screen with stream chat or donation alerts, sponsors, or logos of gambling brands. "
    "Report only what you can see."
)


@dataclass
class _Candidate:
    t_s: float
    dur_s: float
    prescore: float = 100.0


def find(
    vod_id: str,
    *,
    brain: Brain | None = None,
    force: bool = False,
    settings: Settings | None = None,
) -> list[dict]:
    """b-roll för work/<vod_id>/<vod_id>.mp4. Finns broll.json och force=False läses den, utan avkodning
    och utan anrop. En tom lista sparas inte. `settings` pekar ut work-mappen (förval: load_settings())."""
    if not VOD_ID.match(vod_id):
        raise ValueError(f"{vod_id!r} is not a VOD id.")
    settings = settings or load_settings()
    folder = settings.work_dir / vod_id
    cache = folder / "broll.json"
    if cache.exists() and not force:
        return list(json.loads(cache.read_text(encoding="utf-8")))
    brain = brain or Brain(settings, budget_from_settings(settings))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:  # bildrutorna på samma disk som videon
        cuts, frames = _decode(folder / f"{vod_id}.mp4", Path(tmp))
        talk = [_hist(f) for f in _talk_frames(folder, frames)]
        candidates = _screen(cuts, frames, talk)
        picked = _pick(candidates, MAX_TILES)
        tiles = [frames[_frame_index(c.t_s, len(frames))] for c in picked]
        answer = _ask(brain, settings.review_model, tiles)
    result = _merge(vod_id, picked, answer)
    if result:
        cache.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def _screen(cuts: list[float], frames: list[Path], talk: list) -> list[_Candidate]:
    """Kandidaterna utan talking head, med ansiktsstraffet draget från förpoängen."""
    from clipsmith.rendering.detect import _cascade

    out, cascade = [], _cascade()  # en gång: den tar 0,1 till 0,4 s att läsa in
    for cand in _candidates(cuts, len(frames) / FPS):
        frame = frames[_frame_index(cand.t_s, len(frames))]
        penalty = _faces_penalty(frame, cascade)
        if not _drop(_hist(frame), talk, penalty):
            cand.prescore -= penalty
            out.append(cand)
    return out


def _decode(mp4: Path, tmp: Path) -> tuple[list[float], list[Path]]:
    """En avkodning: scenbyten (tider) och 2 bilder/s i 320 px bredd."""
    graph = (
        f"[0:v]scale={WIDTH}:-2,split[a][b];"
        f"[a]select='gt(scene,{SCENE_THRESHOLD})',metadata=print:file=cuts.txt,nullsink;"
        f"[b]fps={FPS}[f]"
    )
    cmd = [
        need("ffmpeg"),
        "-v",
        "error",
        "-threads",
        "4",
        "-i",
        str(mp4),
        "-an",
        "-filter_complex",
        graph,
        "-map",
        "[f]",
        "-threads",
        "4",
        "-q:v",
        "5",
        "%06d.jpg",
    ]
    result = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, check=False)  # nosec B603
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg could not decode {mp4.name}: {result.stderr.strip()[-300:]}")
    cuts_file = tmp / "cuts.txt"
    text = cuts_file.read_text(encoding="utf-8") if cuts_file.exists() else ""
    cuts = [float(t) for t in re.findall(r"pts_time:(\S+)", text)]
    return cuts, sorted(tmp.glob("*.jpg"))


def _candidates(cuts: list[float], duration: float) -> list[_Candidate]:
    """En kandidat mitt i varje skott på minst 0,6 s. Långa skott delas i bitar på högst 10 s."""
    bounds = [0.0, *sorted(c for c in cuts if 0 < c < duration), duration]
    out: list[_Candidate] = []
    for start, end in zip(bounds, bounds[1:]):
        length = end - start
        if length < MIN_SHOT_S:
            continue
        pieces = math.ceil(length / MAX_PIECE_S)
        piece = length / pieces
        out += [
            _Candidate(round(start + piece * (i + 0.5), 2), round(piece, 2)) for i in range(pieces)
        ]
    return out


def _pick(candidates: list[_Candidate], count: int) -> list[_Candidate]:
    """De `count` bästa efter förpoäng. Vid lika poäng på gränsen tas de jämnt utspridda i tid,
    så att inte bara början av videon kommer med."""
    if len(candidates) <= count:
        return candidates
    cutoff = sorted((c.prescore for c in candidates), reverse=True)[count - 1]
    above = [c for c in candidates if c.prescore > cutoff]
    ties = [c for c in candidates if c.prescore == cutoff]
    need = count - len(above)
    return above + [ties[i * len(ties) // need] for i in range(need)]


def _frame_index(t_s: float, count: int) -> int:
    return min(count - 1, max(0, round(t_s * FPS)))


def _talk_frames(folder: Path, frames: list[Path]) -> list[Path]:
    """Tre bilder inne i varje poäng (en fjärdedel, mitten, tre fjärdedelar) när poanger.json finns, annars inga.
    Inte på kanterna, där nästa skott kan börja."""
    cache = folder / "poanger.json"
    if not frames or not cache.is_file():
        return []
    points = json.loads(cache.read_text(encoding="utf-8"))
    times = {
        p["start_s"] + (p["end_s"] - p["start_s"]) * q for p in points for q in (0.25, 0.5, 0.75)
    }
    return [frames[_frame_index(t, len(frames))] for t in sorted(times)]


def _hist(frame: Path) -> Any:  # numpy-array
    """Färghistogram (HSV, 8x8x8) som jämför rummet och ljuset, inte vad personen gör."""
    import cv2

    image = cv2.imread(str(frame))
    if image is None:
        return None
    hist = cv2.calcHist(
        [cv2.cvtColor(image, cv2.COLOR_BGR2HSV)],
        [0, 1, 2],
        None,
        [8, 8, 8],
        [0, 180, 0, 256, 0, 256],
    )
    return cv2.normalize(hist, hist).flatten()


def _drop(hist: Any, talk: list, penalty: float) -> bool:
    """Talking head: bilden liknar poängens rum, eller ett stort ansikte i mitten i ett rum som liknar det
    lite mindre. Ett ansikte i bilen eller ute har andra färger och får vara kvar."""
    return _like_talk(hist, talk) or (penalty >= FULL_PENALTY and _like_talk(hist, talk, FACE_ROOM))


def _like_talk(hist: Any, talk: list, threshold: float = SAME_ROOM) -> bool:
    """Bilden liknar någon av poängens bilder: troligen samma rum där han pratar in i kameran.
    shortcut: färghistogram missar talking head i ett annat rum med samma färger; Claude-prompten tar resten."""
    import cv2

    return hist is not None and any(
        t is not None and cv2.compareHist(hist, t, cv2.HISTCMP_CORREL) >= threshold for t in talk
    )


def _faces_penalty(frame: Path, cascade: Any) -> float:
    import cv2  # type: ignore[import-untyped]

    image = cv2.imread(str(frame))
    if image is None:
        return 0.0
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(20, 20))
    return _face_penalty([tuple(f) for f in faces], width=image.shape[1], height=image.shape[0])


def _face_penalty(faces: list[tuple], *, width: int, height: int) -> float:
    """Stort ansikte i mitten betyder troligen prat i kameran: upp till 80 poäng av, hälften utanför mitten."""
    if not faces:
        return 0.0
    x, _, w, h = max(faces, key=lambda f: f[3])
    penalty = min(FULL_PENALTY, h / height * 200)
    centered = abs((x + w / 2) / width - 0.5) < 0.2
    return penalty if centered else penalty / 2


def _sheets(tiles: list[Path]) -> list[bytes]:
    """Kontaktark (jpg) med 24 numrerade rutor vardera, numrerade från 1 över alla ark."""
    import cv2
    import numpy as np

    per_sheet = SHEET_COLS * SHEET_ROWS
    sheets: list[bytes] = []
    for first in range(0, len(tiles), per_sheet):
        sheet = np.zeros((SHEET_ROWS * TILE_H, SHEET_COLS * WIDTH, 3), dtype=np.uint8)
        for i, path in enumerate(tiles[first : first + per_sheet]):
            image = cv2.imread(str(path))
            if image is None:
                continue
            row, col = divmod(i, SHEET_COLS)
            y, x = row * TILE_H, col * WIDTH
            sheet[y : y + TILE_H, x : x + WIDTH] = cv2.resize(image, (WIDTH, TILE_H))
            cv2.rectangle(sheet, (x, y), (x + 52, y + 30), (0, 0, 0), -1)
            cv2.putText(
                sheet,
                str(first + i + 1),
                (x + 4, y + 23),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                (0, 255, 255),
                2,
            )
        sheets.append(cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes())
    return sheets


def _ask(brain: Brain, model: str, tiles: list[Path]) -> dict:
    if not tiles:
        return {"tiles": []}
    content: list[dict] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.standard_b64encode(s).decode(),
            },
        }
        for s in _sheets(tiles)
    ]
    content.append(
        {
            "type": "text",
            "text": (
                f"These contact sheets show {len(tiles)} numbered tiles (number in the top left corner), "
                "each a frame from the same video. For every tile give a score 0-100 for how well it fits a fast "
                "lifestyle montage, a short label, whether someone is talking into the camera, and whether it "
                "is unsafe."
            ),
        }
    )
    return brain.ask(
        purpose="broll",
        model=model,
        system=SYSTEM,
        content=content,
        schema=SCHEMA,
        max_tokens=60 * len(tiles) + 200,
    )


def _merge(vod_id: str, picked: list[_Candidate], answer: dict) -> list[dict]:
    """Claudes poäng och etikett per ruta. Prat i kameran, osäkra rutor och rutor utan svar kommer inte med."""
    by_n = {int(tile.get("n", 0)): tile for tile in answer.get("tiles", [])}  # en ruta per nummer
    result: list[dict] = []
    for n, tile in by_n.items():
        if (
            n not in range(1, len(picked) + 1)
            or tile.get("talking_to_camera")
            or tile.get("unsafe")
        ):
            continue
        cand = picked[n - 1]
        score = max(0, min(100, int(tile.get("score", 0))))
        result.append(
            {
                "vod_id": vod_id,
                "t_s": cand.t_s,
                "dur_s": cand.dur_s,
                "score": score,
                "label": str(tile.get("label", "")),
            }
        )
    return sorted(result, key=lambda r: -r["score"])[:KEEP]
