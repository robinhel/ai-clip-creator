"""Musikbiblioteket för editorn: filerna i kampanjens mapp musik/<kampanj>/ (audio.music_list), med stämning, BPM
och licens i musik/index.json.

En låts id är "<kampanj>/<fil>", relativt mappen musik/. index.json har id som nyckel. En fil utan rad där listas
med license None, och editorn använder bara låtar med licens. Fel ger ValueError med engelsk text, som receptet.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import BinaryIO

from . import audio

MOODS = ("hype", "chaos", "calm", "sfx")
TEXT_MAX = 200
CAMPAIGN = re.compile(r"^[A-Za-z0-9_-]{1,60}$")  # ett kampanjnamn, ingen sökväg
_lock = threading.Lock()  # index.json läses och skrivs utan att två anrop blandas


def _index(root: Path) -> Path:
    return Path(root) / audio.FOLDER / "index.json"


def _infos(root: Path, writing: bool = False) -> dict[str, dict]:
    """Raderna i index.json. Tom när filen saknas eller är trasig. writing: en trasig fil flyttas till
    index.json.bad (med tidsstämpel om den finns) innan den skrivs om, så att inga licenser försvinner."""
    index = _index(root)
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except OSError:
        return {}
    except ValueError:
        data = None
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if isinstance(v, dict)}
    if writing:
        bad = index.with_name("index.json.bad")
        if bad.exists():
            bad = index.with_name(f"index.json.bad-{time.time_ns()}")
        os.replace(index, bad)
    return {}


def _write(root: Path, infos: dict[str, dict]) -> None:
    target = _index(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        tmp.write_text(json.dumps(infos, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _split(song_id: object) -> tuple[str, str] | None:
    if not isinstance(song_id, str) or "/" not in song_id:
        return None
    profile, file = song_id.split("/", 1)
    return (profile, file) if CAMPAIGN.match(profile) and file else None


def path(root: Path, song_id: str) -> Path | None:
    """Låtens fil, bara om den finns i kampanjens mapp (audio.music_path)."""
    parts = _split(song_id)
    if parts is None:
        return None
    from .versions import VersionError  # här: versions importerar finish, som importerar audio

    try:
        return audio.music_path(Path(root), *parts)
    except VersionError:
        return None


def _song(profile: str, file: str, duration_s: float, info: dict) -> dict:
    return {
        "id": f"{profile}/{file}",
        "title": info.get("title") or Path(file).stem,
        "file": file,
        "mood": info.get("mood"),
        "bpm": info.get("bpm"),
        "license": info.get("license") or None,
        "source_url": info.get("source_url"),
        "duration_s": duration_s,
    }


def load(root: Path, profile: str) -> list[dict]:
    """Kampanjens låtar. Tom lista om mappen saknas eller namnet inte är en kampanj."""
    if not CAMPAIGN.match(profile):
        return []
    infos = _infos(root)
    return [
        _song(profile, f["file"], f["duration_s"], infos.get(f"{profile}/{f['file']}", {}))
        for f in audio.music_list(Path(root), profile)
    ]


def get(root: Path, song_id: str) -> dict | None:
    """En låt med sin rad i index.json. None när filen saknas."""
    file = path(root, song_id)
    if file is None:
        return None
    info = audio.sound_info(file)
    profile, name = song_id.split("/", 1)
    return _song(profile, name, info["duration_s"] if info else 0.0, _infos(root).get(song_id, {}))


def pick(root: Path, profile: str, mood: str) -> dict | None:
    """Den första låten i kampanjens mapp med stämningen och en licens."""
    return next((s for s in load(root, profile) if s["mood"] == mood and s["license"]), None)


def _last_path(root: Path) -> Path:
    return Path(root) / "klippdata" / "senaste_lat.json"


def next_track(root: Path, profile: str, mood: str) -> dict | None:
    """Nästa låt i tur och ordning (bokstavsordning) bland kampanjens låtar med stämningen och en licens, efter den
    som användes senast. None när ingen låt passar. Den senaste sparas per kampanj och stämning i
    klippdata/senaste_lat.json, så att korta klipp i rad får olika låtar (K9)."""
    songs = [s for s in load(root, profile) if s["mood"] == mood and s["license"]]
    if not songs:
        return None
    key, state = f"{profile}/{mood}", _last_path(root)
    with _lock:
        try:
            last = json.loads(state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = {}
        last = last if isinstance(last, dict) else {}
        ids = [s["id"] for s in songs]
        song = songs[(ids.index(last[key]) + 1) % len(songs) if last.get(key) in ids else 0]
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(
            json.dumps({**last, key: song["id"]}, ensure_ascii=False), encoding="utf-8"
        )
    return song


def _clean(value: str | None, name: str, required: bool = False) -> str | None:
    text = " ".join((value or "").split())
    if required and not text:
        raise ValueError(f"Write the song's {name}.")
    if len(text) > TEXT_MAX:
        raise ValueError(f"The song's {name} can be at most {TEXT_MAX} characters.")
    return text or None


def _info(
    title: str | None,
    mood: str | None,
    bpm: float | None,
    license: str | None,
    source_url: str | None,
) -> dict:
    """Raden i index.json, kontrollerad. Licens krävs."""
    license_text = _clean(license, "license", required=True)
    if mood not in MOODS:
        raise ValueError(f"The mood must be one of {', '.join(MOODS)}.")
    if bpm is not None and not 20 <= bpm <= 400:
        raise ValueError("bpm must be from 20 to 400.")
    return {
        "title": _clean(title, "title"),
        "mood": mood,
        "bpm": bpm,
        "license": license_text,
        "source_url": _clean(source_url, "source"),
    }


def set_info(
    root: Path,
    song_id: str,
    title: str | None,
    mood: str | None,
    bpm: float | None,
    license: str | None,
    source_url: str | None,
) -> dict:
    """Spara stämning, BPM och licens för en fil som finns. KeyError när filen saknas."""
    info = _info(title, mood, bpm, license, source_url)
    if path(root, song_id) is None:
        raise KeyError(song_id)
    with _lock:
        _write(root, {**_infos(root, writing=True), song_id: info})
    song = get(root, song_id)
    assert song is not None
    return song


def add(
    root: Path,
    profile: str,
    file: BinaryIO,
    filename: str,
    title: str | None,
    mood: str | None,
    bpm: float | None,
    license: str | None,
    source_url: str | None,
) -> dict:
    """Spara filen i kampanjens mapp (audio.add_music) och raden i index.json. Raden kontrolleras först, så att
    ingen fil sparas utan licens."""
    info = _info(title, mood, bpm, license, source_url)
    if not CAMPAIGN.match(profile):
        raise ValueError(f"The campaign {profile} does not exist.")
    from .versions import VersionError  # här: se path

    try:
        saved = audio.add_music(Path(root), profile, file, filename)
    except VersionError as error:
        raise ValueError(str(error)) from error
    song_id = f"{profile}/{saved['file']}"
    with _lock:
        _write(root, {**_infos(root, writing=True), song_id: info})
    return _song(profile, saved["file"], saved["duration_s"], info)


def forget(root: Path, song_id: str) -> None:
    """Ta bort låtens rad i index.json, när en ny fil utan licens har fått samma namn som en gammal."""
    with _lock:
        infos = _infos(root, writing=True)
        if infos.pop(song_id, None) is not None:
            _write(root, infos)
