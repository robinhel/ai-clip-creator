"""Biblioteket med bakgrundsvideor för läget split (delad skärm). Gemensamt för alla kampanjer.

Mappen bakgrunder/ ligger bredvid mappen som work/ pekar på, alltså på SSD:n. En fil som läggs direkt i mappen
syns. python -m campaign backgrounds gör filmerna som finns från början (bakgrundsfilm). Fel ger ValueError med
engelsk text.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from . import audio
from .media import probe

TYPES = (".mp4", ".mov", ".webm")
MAX_BYTES = 500 * 1024 * 1024
CHUNK = 1024 * 1024
_lock = threading.Lock()  # två klipp samtidigt får inte samma bakgrund


def folder(root: Path) -> Path:
    return (Path(root) / "work").resolve().parent / "bakgrunder"


def ensure_folder(root: Path) -> Path:
    """Mappen, skapad om den saknas. Mappen ovanför skapas aldrig: saknas den sitter SSD:n inte i."""
    base = folder(root)
    if not base.parent.is_dir():
        raise ValueError(f"The folder {base.parent} is missing. Connect the SSD.")
    base.mkdir(exist_ok=True)
    return base


def path(root: Path, name: str) -> Path | None:
    """Filen i biblioteket, bara om den finns och inte leder ut ur mappen."""
    base = folder(root).resolve()
    if "\x00" in name:
        return None
    target = (base / name).resolve()
    ok = (
        target.parent == base and target.suffix.lower() in TYPES and not target.name.startswith(".")
    )
    return target if ok and target.is_file() else None


def _files(root: Path) -> list[Path]:
    base = folder(root)
    return sorted(p for p in base.glob("*") if path(root, p.name)) if base.is_dir() else []


def _duration(file: Path) -> float:
    """Längden i sekunder. 0 för en fil som inte går att läsa som video."""
    try:
        return probe(file)["duration"]
    except (RuntimeError, ValueError, KeyError):
        return 0.0


def _first_readable(files: Iterable[Path]) -> Path | None:
    return next((f for f in files if _duration(f) > 0), None)


def _info(file: Path, duration: float) -> dict:
    return {
        "file": file.name,
        "title": " ".join(file.stem.replace("-", " ").replace("_", " ").split()),
        "duration_s": round(duration, 3),
        "url": f"/campaign/backgrounds/{quote(file.name)}/file",
    }


def listing(root: Path) -> list[dict]:
    """Bakgrunderna i bokstavsordning. Trasiga filer hoppas över."""
    found = ((file, _duration(file)) for file in _files(root))
    return [_info(file, duration) for file, duration in found if duration > 0]


def resolve(root: Path, name: str | None) -> Path:
    """Filen med namnet, annars den första i biblioteket. ValueError när biblioteket är tomt."""
    wanted = path(root, name) if name else None
    file = _first_readable([*([wanted] if wanted else []), *_files(root)])
    if file is None:
        raise ValueError(
            "There are no background videos. Run python -m campaign backgrounds, "
            f"or put a video in {folder(root)}."
        )
    return file


def next_file(root: Path) -> str | None:
    """Nästa bakgrund i tur och ordning, efter den som användes senast. None när biblioteket är tomt.
    Den senaste sparas i klippdata/senaste_bakgrund.json, så att klipp i rad får olika bakgrund (K7)."""
    state = Path(root) / "klippdata" / "senaste_bakgrund.json"
    with _lock:
        try:
            last = json.loads(state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = None
        files = _files(root)
        names = [f.name for f in files]
        start = names.index(last) + 1 if last in names else 0
        file = _first_readable(files[start:] + files[:start])
        if file is None:
            return None
        state.parent.mkdir(parents=True, exist_ok=True)
        tmp = state.with_name(f".{state.name}.tmp")
        tmp.write_text(json.dumps(file.name, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, state)
    return file.name


def save(root: Path, file: BinaryIO, filename: str) -> dict:
    """Spara en uppladdning under ett säkert, ledigt namn. Svar som i listing."""
    suffix = Path(filename).suffix.lower()
    if suffix not in TYPES:
        raise ValueError(
            f"The file type {suffix or '(none)'} is not supported. Choose {', '.join(TYPES)}."
        )
    base = ensure_folder(root)
    tmp = base / f".uppladdning-{uuid.uuid4().hex}{suffix}"  # punkt först: listas inte
    try:
        size = 0
        with tmp.open("wb") as out:
            while chunk := file.read(CHUNK):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
                out.write(chunk)
        duration = _duration(tmp)
        if duration <= 0:
            raise ValueError(f"The file {Path(filename).name} is not a video that can be read.")
        target = audio._link_free(tmp, base, Path(filename).name)
    finally:
        tmp.unlink(missing_ok=True)
    return _info(target, duration)
