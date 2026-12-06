"""Musikbiblioteket för editorn: låtar med sparad licens i musik/_bibliotek/, listade i index.json.

Bara låtar med en licenstext kommer in. Filerna sparas som audio.add_music sparar kampanjens musik.
Fel ger ValueError med engelsk text, som receptet.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import BinaryIO

from . import audio

MOODS = ("hype", "chaos", "calm", "sfx")
TEXT_MAX = 200
_lock = threading.Lock()  # index.json läses och skrivs utan att två anrop blandas


def folder(root: Path) -> Path:
    return Path(root) / audio.FOLDER / "_bibliotek"


def _index(root: Path) -> Path:
    return folder(root) / "index.json"


def load(root: Path) -> list[dict]:
    """Låtarna i biblioteket. Tom lista när index.json saknas eller är trasig."""
    try:
        data = json.loads(_index(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return (
        [s for s in data if isinstance(s, dict) and isinstance(s.get("id"), str)]
        if isinstance(data, list)
        else []
    )


def _write(root: Path, songs: list[dict]) -> None:
    target = _index(root)
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        tmp.write_text(json.dumps(songs, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _clean(value: str | None, name: str, required: bool = False) -> str | None:
    text = " ".join((value or "").split())
    if required and not text:
        raise ValueError(f"Write the song's {name}.")
    if len(text) > TEXT_MAX:
        raise ValueError(f"The song's {name} can be at most {TEXT_MAX} characters.")
    return text or None


def add(
    root: Path,
    file: BinaryIO,
    filename: str,
    title: str,
    mood: str,
    bpm: float | None,
    license: str,
    source_url: str | None,
) -> dict:
    """Spara en låt med licens. Ett filnamn som finns får ett tillägg (audio._link_free)."""
    license_text = _clean(license, "license", required=True)
    if mood not in MOODS:
        raise ValueError(f"The mood must be one of {', '.join(MOODS)}.")
    suffix = Path(filename).suffix.lower()
    if suffix not in audio.SOUND_TYPES:
        raise ValueError(
            f"The file type {suffix or '(none)'} is not supported. Choose {', '.join(audio.SOUND_TYPES)}."
        )
    if bpm is not None and not 20 <= bpm <= 400:
        raise ValueError("bpm must be from 20 to 400.")
    base = folder(root)
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f".uppladdning-{uuid.uuid4().hex}{suffix}"  # punkt först: inte en låt än
    try:
        with tmp.open("wb") as out:
            shutil.copyfileobj(file, out)
        info = audio.sound_info(tmp)
        if info is None:
            raise ValueError(audio.NO_SOUND.format(filename))
        target = audio._link_free(tmp, base, filename)
    finally:
        tmp.unlink(missing_ok=True)
    song = {
        "id": uuid.uuid4().hex[:12],
        "title": _clean(title, "title") or Path(filename).stem,
        "file": target.name,
        "mood": mood,
        "bpm": bpm,
        "license": license_text,
        "source_url": _clean(source_url, "source"),
        "duration_s": info["duration_s"],
    }
    with _lock:
        _write(root, [*load(root), song])
    return song


def get(root: Path, song_id: str) -> dict | None:
    return next((s for s in load(root) if s["id"] == song_id), None)


def path(root: Path, song_id: str) -> Path | None:
    """Låtens fil, bara om den finns och ligger i biblioteket."""
    song = get(root, song_id)
    if song is None or not isinstance(song.get("file"), str):
        return None
    base = folder(root).resolve()
    target = (base / song["file"]).resolve()
    return target if target.is_relative_to(base) and target.is_file() else None


def remove(root: Path, song_id: str) -> None:
    """Ta bort låten och filen. KeyError när låten inte finns."""
    with _lock:
        songs = load(root)
        song = next((s for s in songs if s["id"] == song_id), None)
        if song is None:
            raise KeyError(song_id)
        file = path(root, song_id)
        _write(root, [s for s in songs if s["id"] != song_id])
    if file is not None:
        file.unlink(missing_ok=True)


def pick(root: Path, mood: str) -> dict | None:
    """Den första låten med stämningen och en licens."""
    return next((s for s in load(root) if s.get("mood") == mood and s.get("license")), None)
