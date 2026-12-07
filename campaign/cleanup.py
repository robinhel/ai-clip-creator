"""Radera och städa: kampanj, klipp, körning, VOD-filer, backupfiler, gamla schemalagda poster och dolda
scout-förslag. Webben når det via cleanup_api.py.

Allt som tas bort ligger under projektmappen, work/ eller out/. En länk tas bort som länk, och följs aldrig ut.
Raderna tas bort i en låst transaktion i klipp.db, och filerna efter COMMIT: blir något fel med filerna ligger
de kvar på disken, men inget klipp pekar på en fil som saknas utan att raden också är borta.
Ändrar inte cliplog.py: egna SQL-satser mot klipp.db."""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import NamedTuple

import yaml
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from . import runinfo, vodfiles
from .cliplog import ClipLog
from .config import Settings
from .moments import TABLE as MOMENTS_TABLE

GB = 1024**3
OLD_DAYS = 30  # schemalagda poster och dolda scout-förslag äldre än så kan tas bort
TOP_VIEWS = 10_000  # en VOD med ett klipp över så många visningar tas bara bort med force
KEEP_BACKUPS = 3  # de senaste backupfilerna per fil som sparas
# Uppladdningar som pågår, per tabell: plattformens namn och villkoret.
UPLOADING = {
    "tiktok_uploads": ("TikTok", "status IN ('uploading', 'processing')"),
    "youtube_uploads": ("YouTube", "status = 'uploading'"),
    "instagram_uploads": ("Instagram", "status IN ('uploading', 'processing', 'publishing')"),
}
# Backupfiler: mappen och mönstret, där första gruppen är filen som backupen är en kopia av.
BACKUPS = (
    ("data_dir", re.compile(r"(klipp\.db)\.(?:backup-|bak-|fore-projekt-).+")),
    ("profiles_dir", re.compile(r"(.+?\.yaml)\.(?:backup-|bak).*")),
    ("root", re.compile(r"(config\..+?\.yaml)\.backup-.+")),
)
PROFILE_ID = re.compile(r"^[a-z0-9][a-z0-9_]{1,39}$")  # samma som profile_edit.ID
BAD_ID = "The campaign ID may only have lowercase letters, digits and _ (2–40 characters)."
logger = logging.getLogger(__name__)

Busy = Callable[
    [str, int], bool
]  # (vod_id, run_id) -> körningen pågår eller VOD:en används just nu


class NotFound(Exception):
    """Ger 404."""


class BadRequest(Exception):
    """Ger 400."""


class Blocked(Exception):
    """Ger 409. reasons: varje skäl som en mening. posts: klippets poster, så att webben kan visa dem."""

    def __init__(self, message: str, reasons: list[str], posts: list[dict] | None = None):
        super().__init__(message)
        self.message, self.reasons, self.posts = message, reasons, posts or []


class Log(NamedTuple):
    """Klipploggen som städningen läser den: körningar, klipp och id:n för klipp med poster."""

    runs: list[dict]
    clips: list[dict]
    posted: set[int]


# ---------- filer ----------


def _bases(settings: Settings) -> list[Path]:
    return [settings.root.resolve(), settings.work_dir.resolve(), settings.out_dir.resolve()]


def _inside(path: Path, bases: list[Path]) -> bool:
    """Ligger själva sökvägen (länken, inte målet) under en av mapparna, och är inte mappen själv?"""
    real = path.parent.resolve() / path.name
    return any(real != base and real.is_relative_to(base) for base in bases)


def _exists(path: Path) -> bool:
    return path.is_symlink() or path.exists()


def _is_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _size(path: Path) -> int:
    """Byte på disken, utan att följa länkar."""
    if not _is_folder(path):
        return path.lstat().st_size
    total = 0
    for folder, dirs, names in os.walk(path):  # följer inte länkade mappar
        links = [d for d in dirs if os.path.islink(os.path.join(folder, d))]
        total += sum(os.lstat(os.path.join(folder, name)).st_size for name in names + links)
    return total


def _remove(paths: Iterable[Path], settings: Settings) -> tuple[int, list[Path]]:
    """Ta bort filer och mappar. Det som inte finns, eller ligger utanför projektmappen, work/ och out/,
    hoppas över. Returnerar byte som frigjordes och det som togs bort."""
    bases, freed, removed = _bases(settings), 0, []
    for path in dict.fromkeys(paths):
        if not _exists(path) or not _inside(path, bases):
            continue
        freed += _size(path)
        if _is_folder(path):
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(path)
    return freed, removed


def _rel(path: Path, settings: Settings) -> str:
    """Sökvägen som webben visar den: från projektmappen, work/ eller out/."""
    for base, prefix in (
        (settings.work_dir, "work/"),
        (settings.out_dir, "out/"),
        (settings.root, ""),
    ):
        if path.is_relative_to(base):
            return prefix + path.relative_to(base).as_posix()
    return str(path)


def _real(file: str | None) -> Path | None:
    try:
        return Path(file).resolve() if file else None
    except OSError:
        return None


def _taken(clips: Iterable[dict]) -> set[Path]:
    """Filerna som klippen pekar på."""
    return {real for real in (_real(c["file"]) for c in clips) if real is not None}


def _sidecar(name: str, stem: str) -> bool:
    """<namn>.<ändelse>, eller bilden .<namn>.poster.jpg."""
    same = name.startswith(f"{stem}.") and "." not in name[len(stem) + 1 :]
    return same or name == f".{stem}.poster.jpg"


def _clip_folders(file: Path) -> list[Path]:
    """Mappen med klippets fil och, när den är klara/, mappen ovanför (clipsmiths råa klipp) och original/."""
    if file.parent.name != "klara":
        return [file.parent]
    return [file.parent, file.parent.parent, file.parent.parent / "original"]


def _clip_files(clip: dict, settings: Settings, taken: set[Path]) -> list[Path]:
    """Klippets filer i out/: filen och filerna med samma namn bredvid och i _clip_folders. Inget när filen
    ligger utanför out/ eller när ett annat klipp pekar på samma fil (taken)."""
    real = _real(clip["file"])
    if real is None or real in taken or not real.is_relative_to(settings.out_dir.resolve()):
        return []
    file = Path(clip["file"])
    found = [
        path
        for folder in _clip_folders(file)
        if folder.is_dir()
        for path in folder.iterdir()
        if _sidecar(path.name, file.stem) and not path.is_dir()
    ]
    return sorted(path for path in found if _real(str(path)) not in taken)


def _vod_out(vod_id: str, settings: Settings) -> Path:
    """out/<vod>/. Ett VOD-id som inte är en mapp direkt i out/ (till exempel '..') ger en mapp som inte finns,
    så att inget utanför out/<vod>/ tas bort."""
    folder = settings.out_dir / vod_id
    if not vod_id or folder.resolve().parent != settings.out_dir.resolve():
        return settings.out_dir / ".unsafe-vod-id"
    return folder


def _run_dir(meta: dict, settings: Settings) -> Path:
    return _vod_out(meta["vod_id"], settings) / f"run_{meta['run_id']}"


def _in_dirs(clip: dict, dirs: list[Path]) -> bool:
    real = _real(clip["file"])
    return real is not None and any(real.is_relative_to(d.resolve()) for d in dirs)


def _loose_files(
    clips: Iterable[dict], run_dirs: list[Path], settings: Settings, taken: set[Path]
) -> list[Path]:
    """Filerna för klippen som inte ligger i någon av körningarnas mappar."""
    return [p for c in clips if not _in_dirs(c, run_dirs) for p in _clip_files(c, settings, taken)]


def _rmdir_empty(folder: Path) -> None:
    try:
        folder.rmdir()  # bara när mappen är tom
    except OSError:
        pass


EDITING = "A clip from the VOD is in Editing. Finish or close it first."


def _in_editing(vod_id: str, settings: Settings) -> bool:
    """Ett klipp i Editing kan ha VOD:en som källa (campaign.recipe), så VOD:en får inte tas bort då."""
    return any(
        c["vod_id"] == vod_id for c in ClipLog(settings.data_dir / "klipp.db").list("redigeras")
    )


def _recipes(clip_ids: Iterable[int], settings: Settings) -> list[Path]:
    """Klippens recept i klippdata/recept/ (campaign.recipe)."""
    return [settings.data_dir / "recept" / f"{int(i)}.json" for i in clip_ids]


def _remove_vod(vod_id: str, settings: Settings) -> int:
    if _in_editing(vod_id, settings):
        return 0
    try:
        return vodfiles.remove(vod_id, settings)
    except vodfiles.UnsafeVod:
        return 0


def _done(freed: int, removed: list[Path], settings: Settings) -> dict:
    return {
        "files_deleted": [_rel(p, settings) for p in removed],
        "freed_bytes": freed,
        "freed_gb": round(freed / GB, 2),
    }


# ---------- klipp.db ----------


@contextmanager
def _write(settings: Settings) -> Iterator[sqlite3.Connection]:
    """En transaktion med skrivlås: schemaläggaren hinner inte starta en uppladdning mellan kollen och raderingen."""
    ClipLog(settings.data_dir / "klipp.db")  # tabellerna finns
    db = sqlite3.connect(settings.data_dir / "klipp.db", isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.execute("COMMIT")
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")
        db.close()


@contextmanager
def _reader(settings: Settings) -> Iterator[sqlite3.Connection]:
    """En vanlig anslutning som bara läser, utan skrivlås."""
    db = sqlite3.connect(settings.data_dir / "klipp.db")
    try:
        yield db
    finally:
        db.close()


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    query = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    return bool(db.execute(query, (name,)).fetchone())


def _marks(ids: list) -> str:
    return ", ".join("?" * len(ids))


def _clips(db: sqlite3.Connection) -> list[dict]:
    query = "SELECT id, vod_id, profile, file, title, views, version_of FROM clips"
    return [dict(r) for r in db.execute(query)]


def _posts(db: sqlite3.Connection, clip_id: int) -> list[dict]:
    query = (
        "SELECT id, platform, account, url, status, views FROM posts WHERE clip_id = ? ORDER BY id"
    )
    return [dict(r) for r in db.execute(query, (clip_id,))]


def _schedule_reasons(db: sqlite3.Connection, clip_id: int) -> list[str]:
    if not _has_table(db, "scheduled_posts"):
        return []
    counts = dict(
        db.execute(
            "SELECT status, COUNT(*) FROM scheduled_posts WHERE clip_id = ? "
            "AND status IN ('waiting', 'running') GROUP BY status",
            (clip_id,),
        ).fetchall()
    )
    reasons = []
    if counts.get("waiting"):
        reasons.append(
            f"Clip #{clip_id} has {counts['waiting']} scheduled upload(s) waiting. Cancel them under Uploads first."
        )
    if counts.get("running"):
        reasons.append(f"Clip #{clip_id} is being uploaded now. Wait until the upload is done.")
    return reasons


def _upload_reasons(db: sqlite3.Connection, clip_id: int) -> list[str]:
    return [
        f"Clip #{clip_id} is being uploaded to {name} now. Wait until the upload is done."
        for table, (name, where) in UPLOADING.items()
        if _has_table(db, table)
        and db.execute(
            f"SELECT 1 FROM {table} WHERE clip_id = ? AND {where}", (clip_id,)
        ).fetchone()
    ]


def _version_reasons(db: sqlite3.Connection, clip_id: int, together: set[int]) -> list[str]:
    rows = db.execute("SELECT id FROM clips WHERE version_of = ? ORDER BY id", (clip_id,))
    versions = [f"#{r[0]}" for r in rows if r[0] not in together]
    if not versions:
        return []
    return [
        f"Clip #{clip_id} has versions for other accounts: {', '.join(versions)}. Delete the versions first."
    ]


def _waiting(db: sqlite3.Connection, clip_id: int, together: set[int] = frozenset()) -> list[str]:
    """Skälen utom poster: väntande schemalagda poster, en uppladdning som pågår, och versioner som inte tas bort
    samtidigt (together)."""
    return (
        _schedule_reasons(db, clip_id)
        + _upload_reasons(db, clip_id)
        + _version_reasons(db, clip_id, together)
    )


def _blockers(
    db: sqlite3.Connection, clip_id: int, together: set[int] = frozenset()
) -> tuple[list[str], list[dict]]:
    """Varför klippet inte får raderas, och dess poster."""
    posts = _posts(db, clip_id)
    reasons = (
        [
            f"Clip #{clip_id} has {len(posts)} post(s). The posts keep their views and earnings, "
            "so the clip cannot be deleted."
        ]
        if posts
        else []
    )
    return reasons + _waiting(db, clip_id, together), posts


def _forget(db: sqlite3.Connection, clip_ids: Iterable[int]) -> None:
    """Klippens rader, och deras avslutade schemalagda poster (väntande och pågående stoppar raderingen)."""
    ids = list(clip_ids)
    if not ids:
        return
    if _has_table(db, "scheduled_posts"):
        db.execute(f"DELETE FROM scheduled_posts WHERE clip_id IN ({_marks(ids)})", ids)
    db.execute(f"DELETE FROM clips WHERE id IN ({_marks(ids)})", ids)


def _delete_clipsmith_runs(session: Session, run_ids: list[int]) -> None:
    """Körningarna i clipsmith.db. Klipp.db är redan committad, så ett fel här loggas, och filerna tas ändå
    bort: annars pekar inget längre på dem."""
    from clipsmith.db.models import Clip, PipelineEvent, Run

    if not run_ids:
        return
    try:
        session.query(PipelineEvent).filter(PipelineEvent.run_id.in_(run_ids)).delete(
            synchronize_session=False
        )
        session.query(Clip).filter(Clip.run_id.in_(run_ids)).delete(synchronize_session=False)
        session.query(Run).filter(Run.id.in_(run_ids)).delete(synchronize_session=False)
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        logger.exception("Körningarna %s kunde inte tas bort i clipsmith.db", run_ids)


# ---------- radera klipp ----------


def delete_clip(settings: Settings, clip_id: int) -> dict:
    """Raden och filerna. Blocked med alla skälen när klippet har poster, väntande schemalagda poster, en
    pågående uppladdning eller versioner."""
    with _write(settings) as db:
        clips = {c["id"]: c for c in _clips(db)}
        if clip_id not in clips:
            raise NotFound("The clip does not exist.")
        reasons, posts = _blockers(db, clip_id)
        if reasons:
            raise Blocked("The clip cannot be deleted.", reasons, posts)
        taken = _taken(c for i, c in clips.items() if i != clip_id)
        paths = [*_clip_files(clips[clip_id], settings, taken), *_recipes([clip_id], settings)]
        _forget(db, [clip_id])
    return {"clip_id": clip_id, **_done(*_remove(paths, settings), settings)}


# ---------- radera körning ----------


def _run_clip_ids(meta: dict, clips: list[dict], runs: list[dict], settings: Settings) -> list[int]:
    """Klippen som körningen gjorde: filerna i out/<vod>/run_<id>/. En gammal körning utan egen mapp har
    VOD:ens och kampanjens klipp, men bara när ingen annan körning delar dem."""
    run_dir = _run_dir(meta, settings)
    if run_dir.is_dir():
        return [c["id"] for c in clips if _in_dirs(c, [run_dir])]
    same = [r for r in runs if r["vod_id"] == meta["vod_id"] and r["profile"] == meta["profile"]]
    return [c["id"] for c in runinfo.run_clips(meta, clips)] if len(same) == 1 else []


def _run_meta(settings: Settings, run_id: int, busy: Busy) -> dict:
    meta = ClipLog(settings.data_dir / "klipp.db").run(run_id)
    if meta is None:
        raise NotFound("The project does not exist.")
    if busy(meta["vod_id"], run_id):
        raise Blocked(
            "The project cannot be deleted.",
            ["The project is getting clips right now. Wait until it is done, or cancel it."],
        )
    return meta


def _check_run_clips(db: sqlite3.Connection, ids: list[int]) -> None:
    """Blocked med skälen och posterna för alla klippen."""
    found = [_blockers(db, clip_id, set(ids)) for clip_id in ids]
    reasons = [r for clip_reasons, _ in found for r in clip_reasons]
    if reasons:
        posts = [p for _, clip_posts in found for p in clip_posts]
        raise Blocked("The project cannot be deleted.", reasons, posts)


def delete_run(settings: Settings, run_id: int, busy: Busy, session: Session) -> dict:
    """Körningen i klipp.db och clipsmith.db, med klippen och filerna i out/. VOD-filen tas bort när ingen annan
    körning använder den. Blocked när körningen pågår, eller ett klipp har poster eller annat som stoppar."""
    meta = _run_meta(settings, run_id, busy)
    run_dir = _run_dir(meta, settings)
    with _write(settings) as db:
        clips = _clips(db)
        runs = [dict(r) for r in db.execute("SELECT run_id, vod_id, profile FROM runs")]
        ids = _run_clip_ids(meta, clips, runs, settings)
        _check_run_clips(db, ids)
        taken = _taken(c for c in clips if c["id"] not in ids)
        paths = [
            run_dir,
            *_loose_files((c for c in clips if c["id"] in ids), [run_dir], settings, taken),
            *_recipes(ids, settings),
        ]
        _forget(db, ids)
        db.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
        db.execute(MOMENTS_TABLE)
        db.execute("DELETE FROM moments WHERE run_id = ?", (run_id,))
    _delete_clipsmith_runs(session, [run_id])
    freed, removed = _remove(paths, settings)
    _rmdir_empty(_vod_out(meta["vod_id"], settings))
    shared = any(r["vod_id"] == meta["vod_id"] and r["run_id"] != run_id for r in runs)
    vod_freed = 0 if shared else _remove_vod(meta["vod_id"], settings)
    return {
        "run_id": run_id,
        "clips_deleted": ids,
        "vod_deleted": vod_freed > 0,
        **_done(freed + vod_freed, removed, settings),
    }


# ---------- radera kampanj ----------


def _check_id(profile_id: str) -> None:
    if profile_id.startswith("_"):  # dolda kampanjer, som _ingen
        raise NotFound(f"The campaign {profile_id} does not exist.")
    if not PROFILE_ID.fullmatch(profile_id):
        raise BadRequest(BAD_ID)


def _profile_path(profile_id: str, settings: Settings) -> Path:
    _check_id(profile_id)
    path = settings.profiles_dir / f"{profile_id}.yaml"
    if not path.is_file():
        raise NotFound(f"The campaign {profile_id} does not exist.")
    return path


def _raw(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _deletable_config(name: str, used: set[str]) -> bool:
    """En config.<något>.yaml direkt i projektmappen som ingen annan kampanj använder. Aldrig config.yaml."""
    return (
        Path(name).name == name
        and name.startswith("config.")
        and name.endswith(".yaml")
        and name not in used | {"config.yaml"}
    )


def _config_files(profile_id: str, raw: dict, settings: Settings) -> list[Path]:
    """Kampanjens clipsmith-config, och config.<id>.yaml, när ingen annan kampanj använder dem."""
    names = {raw.get("clipsmith_config"), f"config.{profile_id}.yaml"}
    others = (_raw(p) for p in settings.profiles_dir.glob("*.yaml") if p.stem != profile_id)
    used = {name for raw in others if isinstance(name := raw.get("clipsmith_config"), str)}
    return [
        settings.root / name
        for name in names
        if isinstance(name, str) and _deletable_config(name, used)
    ]


def _saved_path(profile_id: str, settings: Settings) -> Path:
    return settings.data_dir / "raderade" / f"{profile_id}.yaml"


def _save_payment(profile_id: str, raw: dict, settings: Settings) -> Path:
    """Betalningsreglerna och namnet i klippdata/raderade/<id>.yaml, så att intjänat fortsätter stämma.
    En fil som redan finns skrivs aldrig över: Blocked."""
    payment = raw.get("payment")
    saved = _saved_path(profile_id, settings)
    saved.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "id": profile_id,
        "campaign": raw.get("campaign") or raw.get("name") or profile_id,
        "deleted": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "payment": payment if isinstance(payment, dict) else {},
    }
    try:
        with saved.open("x", encoding="utf-8") as file:
            file.write(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    except FileExistsError as error:
        raise _saved_before(profile_id, settings) from error
    return saved


def _saved_before(profile_id: str, settings: Settings) -> Blocked:
    return Blocked(
        "The campaign cannot be deleted.",
        [
            f"A deleted campaign with the ID {profile_id} is already saved in {_rel(_saved_path(profile_id, settings), settings)}. "
            "Its earnings use that file, so it is not written over."
        ],
    )


def _kept(db: sqlite3.Connection, own: list[dict]) -> set[int]:
    """Klipp med poster, och originalen till deras versioner: ClipLog.family behöver originalets rad."""
    ids = {c["id"] for c in own}
    kept = {c["id"] for c in own if _posts(db, c["id"])}
    return kept | {c["version_of"] for c in own if c["id"] in kept and c["version_of"] in ids}


def _check_campaign(profile_id: str, confirm: str | None, settings: Settings) -> tuple[Path, dict]:
    path = _profile_path(profile_id, settings)
    if confirm != profile_id:
        raise BadRequest(f"Type the campaign ID ({profile_id}) to confirm.")
    raw = _raw(path)  # arkiverad eller inte: Delete finns också på kampanjkortet (beslut 7)
    if _saved_path(profile_id, settings).exists():
        raise _saved_before(profile_id, settings)
    return path, raw


def _busy_reasons(runs: list[dict], busy: Busy) -> list[str]:
    return [
        f"Project {r['run_id']} ({r['title'] or r['vod_id']}) is getting clips right now. "
        "Wait until it is done, or cancel it."
        for r in runs
        if busy(r["vod_id"], r["run_id"])
    ]


def _remove_vods_of(vod_ids: Iterable[str], settings: Settings) -> tuple[int, list[str]]:
    freed, removed = 0, []
    for vod_id in sorted(vod_ids):
        size = _remove_vod(vod_id, settings)
        if size:
            freed += size
            removed.append(vod_id)
    return freed, removed


def _stop_watching(profile_id: str, settings: Settings) -> None:
    """Kampanjen bort ur livebevakningen i klippdata/live.json."""
    from .live import LiveState

    live = LiveState(settings)
    if profile_id in live.watching():
        live.set_watching(profile_id, False)


def delete_campaign(
    settings: Settings, profile_id: str, confirm: str | None, busy: Busy, session: Session
) -> dict:
    """Arkiverad eller inte, men confirm måste vara kampanjens id. Betalningsreglerna sparas först. Klipp
    utan poster tas bort helt. Klipp med poster, och originalen till deras versioner, behåller raden, men filerna
    tas bort. Poster och visningar sparas. Körningar och projekt tas bort i klipp.db och clipsmith.db,
    kanalpaketen i klipp.db, VOD-filerna när ingen annan kampanj använder dem, och profilen, config-filen
    och lärandets filer (viral/<id>.json, smak/<id>.json)."""
    path, raw = _check_campaign(profile_id, confirm, settings)
    runs = ClipLog(settings.data_dir / "klipp.db").runs()
    own_runs = [r for r in runs if r["profile"] == profile_id]
    run_dirs = [_run_dir(r, settings) for r in own_runs]
    reasons = _busy_reasons(own_runs, busy)
    with _write(settings) as db:
        clips = _clips(db)
        own = [c for c in clips if c["profile"] == profile_id]
        ids = {c["id"] for c in own}
        reasons += [r for c in own for r in _waiting(db, c["id"], ids)]
        if reasons:
            raise Blocked("The campaign cannot be deleted yet.", reasons)
        kept = _kept(db, own)
        files = _loose_files(
            own, run_dirs, settings, _taken(c for c in clips if c["profile"] != profile_id)
        )
        _forget(db, ids - kept)
        db.execute("DELETE FROM runs WHERE profile = ?", (profile_id,))
        projects = db.execute("DELETE FROM projects WHERE profile = ?", (profile_id,)).rowcount
        # kanalpaketen bort, så att YouTube-kanalen kan läggas i ett nytt paket
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'channel_packs'").fetchone():
            db.execute("DELETE FROM channel_packs WHERE profile = ?", (profile_id,))
        saved = _save_payment(
            profile_id, raw, settings
        )  # sist: ett fel före COMMIT lämnar ingen fil
    _delete_clipsmith_runs(session, [r["run_id"] for r in own_runs])
    _stop_watching(profile_id, settings)
    learned = [settings.data_dir / folder / f"{profile_id}.json" for folder in ("viral", "smak")]
    freed, removed = _remove(
        [
            *run_dirs,
            *files,
            path,
            *_config_files(profile_id, raw, settings),
            *learned,
            *_recipes(ids - kept, settings),
        ],
        settings,
    )
    for vod_id in {r["vod_id"] for r in own_runs}:
        _rmdir_empty(_vod_out(vod_id, settings))
    others = {r["vod_id"] for r in runs if r["profile"] != profile_id}
    vod_freed, vods = _remove_vods_of({r["vod_id"] for r in own_runs} - others, settings)
    return {
        "profile": profile_id,
        "clips_deleted": sorted(ids - kept),
        "clips_kept": sorted(kept),
        "runs_deleted": [r["run_id"] for r in own_runs],
        "projects_deleted": projects,
        "vods_deleted": vods,
        "saved": _rel(saved, settings),
        **_done(freed + vod_freed, removed, settings),
    }


# ---------- städa ----------


def _read(settings: Settings) -> Log:
    log = ClipLog(settings.data_dir / "klipp.db")
    return Log(log.runs(), log.list(), {p["clip_id"] for p in log.posts()})


def _top_clips(log: Log, vod_id: str) -> list[dict]:
    """Klipp med poster och över TOP_VIEWS visningar från VOD:en. Etapp 4 återskapar sådana från den lokala VOD:en."""
    return [
        {"id": c["id"], "title": c["title"], "views": c["views"], "profile": c["profile"]}
        for c in log.clips
        if c["vod_id"] == vod_id and c["id"] in log.posted and (c["views"] or 0) > TOP_VIEWS
    ]


def _vods(profile_id: str, log: Log, busy: Busy, size: Callable[[str], int | None]) -> list[dict]:
    """VOD:erna för kampanjens körningar: vad Ta bort frigör (size), om de används nu, andra kampanjer och
    toppklipp."""
    out = []
    for vod_id in sorted({r["vod_id"] for r in log.runs if r["profile"] == profile_id}):
        same = [r for r in log.runs if r["vod_id"] == vod_id]
        out.append(
            {
                "vod_id": vod_id,
                "run_ids": [r["run_id"] for r in same if r["profile"] == profile_id],
                "bytes": size(vod_id) or 0,
                "in_use": any(busy(vod_id, r["run_id"]) for r in same),
                "other_campaigns": sorted({r["profile"] for r in same} - {profile_id}),
                "top_clips": _top_clips(log, vod_id),
            }
        )
    return out


def _folder_bytes(path: Path) -> int:
    try:
        return _size(path) if path.is_dir() else 0
    except OSError:
        return 0


def _vod_disk(vod_ids: Iterable[str], settings: Settings) -> dict[str, tuple[int, int]]:
    """Per VOD, räknat en gång: byte i work/<vod>/ och det som Ta bort frigör."""
    work_base = [settings.work_dir.resolve()]
    out = {}
    for vod_id in vod_ids:
        folder = settings.work_dir / vod_id
        work = _folder_bytes(folder) if _inside(folder, work_base) else 0
        out[vod_id] = (work, vodfiles.size(vod_id, settings) or 0)
    return out


def _campaign_disk(
    profile_id: str, log: Log, disk: dict[str, tuple[int, int]], settings: Settings
) -> tuple[int, int]:
    """Byte i work/ (VOD-mapparna ur disk, en delad VOD räknas för varje kampanj) och i out/ (körningarnas
    mappar och klippen utanför dem)."""
    own_runs = [r for r in log.runs if r["profile"] == profile_id]
    work = sum(disk[vod][0] for vod in {r["vod_id"] for r in own_runs})
    run_dirs = [_run_dir(r, settings) for r in own_runs]
    own = (c for c in log.clips if c["profile"] == profile_id)
    loose = sum(p.lstat().st_size for p in _loose_files(own, run_dirs, settings, set()))
    return work, sum(_folder_bytes(d) for d in run_dirs) + loose


def _backup_files(settings: Settings) -> Iterator[tuple[str, Path]]:
    """Varje backupfil med namnet på filen den är en kopia av. En fil som slutar på .yaml läses som profil
    eller config, och är ingen backup."""
    for attr, pattern in BACKUPS:
        folder = getattr(settings, attr)
        paths = sorted(folder.iterdir()) if folder.is_dir() else []
        for path in paths:
            match = pattern.fullmatch(path.name)
            if match and not path.name.endswith(".yaml") and not _is_folder(path):
                yield _rel(folder / match[1], settings), path


def backups(settings: Settings) -> list[dict]:
    """Backupfilerna per fil, nyast först: de KEEP_BACKUPS senaste sparas, resten kan tas bort."""
    groups: dict[str, list[dict]] = {}
    for name, path in _backup_files(settings):
        stat = path.lstat()
        file = {
            "path": _rel(path, settings),
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "_file": path,
        }
        groups.setdefault(name, []).append(file)
    out = []
    for name, files in sorted(groups.items()):
        files.sort(key=lambda f: f["modified"], reverse=True)
        out.append({"file": name, "keep": files[:KEEP_BACKUPS], "remove": files[KEEP_BACKUPS:]})
    return out


def _show_backup(file: dict) -> dict:
    modified = datetime.fromtimestamp(file["modified"], timezone.utc).isoformat(timespec="seconds")
    return {"path": file["path"], "bytes": file["bytes"], "modified": modified}


def _public_backups(groups: list[dict]) -> list[dict]:
    return [
        {
            "file": g["file"],
            "keep": [_show_backup(f) for f in g["keep"]],
            "remove": [_show_backup(f) for f in g["remove"]],
        }
        for g in groups
    ]


def remove_backups(settings: Settings, dry_run: bool) -> dict:
    """De KEEP_BACKUPS senaste per fil sparas, resten tas bort. dry_run: bara listan."""
    groups = backups(settings)
    doomed = [f for g in groups for f in g["remove"]]
    if dry_run:
        freed, removed = sum(f["bytes"] for f in doomed), [f["path"] for f in doomed]
    else:
        freed, paths = _remove([f["_file"] for f in doomed], settings)
        removed = [_rel(p, settings) for p in paths]
    return {
        "removed": removed,
        "kept": [f["path"] for g in groups for f in g["keep"]],
        "freed_bytes": freed,
        "freed_gb": round(freed / GB, 2),
        "dry_run": dry_run,
    }


def _cutoff() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=OLD_DAYS)).isoformat(timespec="seconds")


# Gamla rader: schemalagda poster som är cancelled eller done, och dolda scout-förslag som inte har synts i
# sökningen på OLD_DAYS dagar. Ett dolt förslag som fortfarande syns kommer tillbaka odolt om det tas bort,
# så det står kvar.
OLD_ROWS = {
    "scheduled": (
        "scheduled_posts",
        "id",
        "status IN ('cancelled', 'done') AND COALESCE(updated, at, '') < ?",
    ),
    "scout": ("scout_campaigns", "ref", "dismissed = 1 AND COALESCE(updated, first_seen, '') < ?"),
}


def _old_rows(db: sqlite3.Connection, what: str) -> list:
    table, key, where = OLD_ROWS[what]
    if not _has_table(db, table):
        return []
    return [
        r[0]
        for r in db.execute(f"SELECT {key} FROM {table} WHERE {where} ORDER BY {key}", (_cutoff(),))
    ]


def remove_old(settings: Settings, what: str, dry_run: bool) -> dict:
    """what: "scheduled" eller "scout". dry_run: bara antalet och listan."""
    table, key, _ = OLD_ROWS[what]
    with _reader(settings) if dry_run else _write(settings) as db:
        rows = _old_rows(db, what)
        if rows and not dry_run:
            db.execute(f"DELETE FROM {table} WHERE {key} IN ({_marks(rows)})", rows)
    return {
        "removed": len(rows),
        "ids" if what == "scheduled" else "refs": rows,
        "dry_run": dry_run,
    }


def _check_vod_campaign(profile_id: str, log: Log, settings: Settings) -> None:
    if not PROFILE_ID.fullmatch(profile_id.lstrip("_")):
        raise BadRequest(BAD_ID)
    known = (settings.profiles_dir / f"{profile_id}.yaml").is_file() or any(
        r["profile"] == profile_id for r in log.runs
    )
    if not known:
        raise NotFound(f"The campaign {profile_id} does not exist.")


def remove_vods(settings: Settings, profile_id: str, force: bool, busy: Busy) -> dict:
    """VOD-filerna och delarna för kampanjens körningar, inte de som används nu. En VOD med ett toppklipp tas
    bara bort med force: den står i warnings i stället."""
    log = _read(settings)
    _check_vod_campaign(profile_id, log, settings)
    removed, skipped, warnings, freed = [], [], [], 0
    size = partial(vodfiles.size, settings=settings)
    for vod in (v for v in _vods(profile_id, log, busy, size) if v["bytes"]):
        if vod["in_use"]:
            skipped.append(
                {"vod_id": vod["vod_id"], "reason": "A project is using the VOD file right now."}
            )
        elif _in_editing(vod["vod_id"], settings):
            skipped.append({"vod_id": vod["vod_id"], "reason": EDITING})
        elif vod["other_campaigns"]:
            others = ", ".join(vod["other_campaigns"])
            reason = f"The campaign {others} also uses the VOD file. Delete it from there."
            skipped.append({"vod_id": vod["vod_id"], "reason": reason})
        elif vod["top_clips"] and not force:
            warnings.append(
                {"vod_id": vod["vod_id"], "bytes": vod["bytes"], "clips": vod["top_clips"]}
            )
        else:
            size = _remove_vod(vod["vod_id"], settings)
            freed += size
            removed.append({"vod_id": vod["vod_id"], "bytes": size})
    return {
        "profile": profile_id,
        "removed": removed,
        "skipped": skipped,
        "warnings": warnings,
        "freed_bytes": freed,
        "freed_gb": round(freed / GB, 2),
    }


def _describe(
    name: str, log: Log, busy: Busy, disk: dict[str, tuple[int, int]], settings: Settings
) -> dict:
    path = settings.profiles_dir / f"{name}.yaml"
    exists = path.is_file()
    raw = _raw(path) if exists else {}
    work, out = _campaign_disk(name, log, disk, settings)
    return {
        "profile": name,
        "campaign": raw.get("campaign") or raw.get("name") or name,
        "exists": exists,
        "archived": raw.get("archived") is True,
        "active": exists and raw.get("active", True) is not False,
        "work_bytes": work,
        "out_bytes": out,
        "vods": _vods(name, log, busy, lambda vod_id: disk[vod_id][1]),
    }


def overview(settings: Settings, busy: Busy) -> dict:
    """Det som Städa visar: disk och VOD-filer per kampanj, backupfilerna och antalen som kan tas bort."""
    log = _read(settings)
    names = {p.stem for p in settings.profiles_dir.glob("*.yaml")} | {
        r["profile"] for r in log.runs
    }
    groups = backups(settings)
    with _reader(settings) as db:
        scheduled, scout = len(_old_rows(db, "scheduled")), len(_old_rows(db, "scout"))
    disk = _vod_disk({r["vod_id"] for r in log.runs}, settings)
    return {
        "campaigns": [
            _describe(name, log, busy, disk, settings) for name in sorted(n for n in names if n)
        ],
        "backups": _public_backups(groups),
        "backups_remove_bytes": sum(f["bytes"] for g in groups for f in g["remove"]),
        "scheduled_old": scheduled,
        "scout_hidden": scout,
    }
