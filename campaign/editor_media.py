"""Bilder och B-roll per klipp för editorns spår media. Sparas i klippdata/editor_media/<clip_id>/.

Säkra filnamn (audio._free_name), ingen sökväg utanför mappen, bara bild- och videotyper och högst 200 MB.
Fel ger ValueError med engelsk text.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import BinaryIO

from . import audio
from .config import Settings
from .media import probe

TYPES = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".mp4": "video",
    ".mov": "video",
    ".webm": "video",
}
MAX_BYTES = 200 * 1024 * 1024
CHUNK = 1024 * 1024
FOLDER = "editor_media"


def folder(settings: Settings, clip_id: int) -> Path:
    return settings.data_dir / FOLDER / str(int(clip_id))


def _info(file: Path) -> dict:
    found = probe(file)
    clip_id = file.parent.name
    return {
        "src": f"{FOLDER}/{clip_id}/{file.name}",
        "kind": TYPES[file.suffix.lower()],
        "width": found["width"],
        "height": found["height"],
        "duration_s": round(found["duration"], 3)
        if TYPES[file.suffix.lower()] == "video"
        else None,
        "url": f"/campaign/edit/media/{clip_id}/{file.name}",
    }


def save(settings: Settings, clip_id: int, file: BinaryIO, filename: str) -> dict:
    """Spara en uppladdning under ett säkert, ledigt namn. Svar som i listing."""
    suffix = Path(filename).suffix.lower()
    if suffix not in TYPES:
        raise ValueError(
            f"The file type {suffix or '(none)'} is not supported. Choose {', '.join(TYPES)}."
        )
    base = folder(settings, clip_id)
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f".uppladdning-{uuid.uuid4().hex}{suffix}"  # punkt först: listas inte
    try:
        size = 0
        with tmp.open("wb") as out:
            while chunk := file.read(CHUNK):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
                out.write(chunk)
        try:
            probe(tmp)
        except (RuntimeError, ValueError, KeyError) as error:
            raise ValueError(
                f"The file {Path(filename).name} is not a picture or video that can be read."
            ) from error
        target = audio._link_free(tmp, base, Path(filename).name)
    finally:
        tmp.unlink(missing_ok=True)
    return _info(target)


def path(settings: Settings, clip_id: int, name: str) -> Path | None:
    """Filen i klippets mapp, bara om den finns och inte leder ut ur mappen."""
    base = folder(settings, clip_id).resolve()
    if "\x00" in name:
        return None
    target = (base / name).resolve()
    ok = (
        target.parent == base and target.suffix.lower() in TYPES and not target.name.startswith(".")
    )
    return target if ok and target.is_file() else None


def listing(settings: Settings, clip_id: int) -> list[dict]:
    base = folder(settings, clip_id)
    files = (
        sorted(p for p in base.glob("*") if path(settings, clip_id, p.name))
        if base.is_dir()
        else []
    )
    out = []
    for file in files:
        try:
            out.append(_info(file))
        except RuntimeError:  # trasig fil: visas inte
            continue
    return out
