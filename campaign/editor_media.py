"""Bilder och B-roll per klipp för editorns spår media. Sparas i klippdata/editor_media/<clip_id>/.

Säkra filnamn (audio._free_name), ingen sökväg utanför mappen, bara bild- och videotyper och högst 200 MB.
Fel ger ValueError med engelsk text.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import BinaryIO, NamedTuple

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


class Accept(NamedTuple):
    """Vad en uppladdning får vara: filtyper, högst antal byte och om filen går att läsa."""

    types: Iterable[str]
    max_bytes: int
    readable: Callable[[Path], bool]


def receive(base: Path, file: BinaryIO, filename: str, accept: Accept) -> Path:
    """Spara en uppladdning i mappen base under ett säkert, ledigt namn. Också för bakgrunder."""
    suffix = Path(filename).suffix.lower()
    if suffix not in accept.types:
        raise ValueError(
            f"The file type {suffix or '(none)'} is not supported. Choose {', '.join(accept.types)}."
        )
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f".uppladdning-{uuid.uuid4().hex}{suffix}"  # punkt först: listas inte
    try:
        size = 0
        with tmp.open("wb") as out:
            while chunk := file.read(CHUNK):
                size += len(chunk)
                if size > accept.max_bytes:
                    raise ValueError(f"The file is larger than {accept.max_bytes // (1024 * 1024)} MB.")
                out.write(chunk)
        if not accept.readable(tmp):
            raise ValueError(
                f"The file {Path(filename).name} is not a picture or video that can be read."
            )
        return audio._link_free(tmp, base, Path(filename).name)
    finally:
        tmp.unlink(missing_ok=True)


def inside(base: Path, name: str, types: Iterable[str]) -> Path | None:
    """Filen i mappen base, bara om den finns och inte leder ut ur mappen. Också för bakgrunder."""
    base = base.resolve()
    if "\x00" in name:
        return None
    target = (base / name).resolve()
    ok = (
        target.parent == base and target.suffix.lower() in types and not target.name.startswith(".")
    )
    return target if ok and target.is_file() else None


def _readable(file: Path) -> bool:
    try:
        return bool(probe(file))
    except (RuntimeError, ValueError, KeyError):
        return False


def save(settings: Settings, clip_id: int, file: BinaryIO, filename: str) -> dict:
    """Spara en uppladdning till klippet. Svar som i listing."""
    base = folder(settings, clip_id)
    return _info(receive(base, file, filename, Accept(TYPES, MAX_BYTES, _readable)))


def path(settings: Settings, clip_id: int, name: str) -> Path | None:
    """Filen i klippets mapp, bara om den finns och inte leder ut ur mappen."""
    return inside(folder(settings, clip_id), name, TYPES)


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
