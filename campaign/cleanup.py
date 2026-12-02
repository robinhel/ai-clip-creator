"""Radera och städa: kampanj, klipp, körning, VOD-filer, backupfiler, gamla schemalagda poster och dolda
scout-förslag. Webben når det via cleanup_api.py.

Allt som tas bort ligger under projektmappen, work/ eller out/. En länk tas bort som länk, och följs aldrig ut.
Raderna tas bort i en låst transaktion i klipp.db, och filerna efter COMMIT: blir något fel med filerna ligger
de kvar på disken, men inget klipp pekar på en fil som saknas utan att raden också är borta.
Ändrar inte cliplog.py: egna SQL-satser mot klipp.db."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from sqlalchemy.orm import Session

from . import runinfo, vodfiles
from .cliplog import ClipLog
from .config import Settings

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


# ---------- filer ----------


def _bases(settings: Settings) -> list[Path]:
    return [settings.root.resolve(), settings.work_dir.resolve(), settings.out_dir.resolve()]


def _inside(path: Path, bases: list[Path]) -> bool:
    """Ligger själva sökvägen (länken, inte målet) under en av mapparna, och är inte mappen själv?"""
    real = path.parent.resolve() / path.name
    return any(real != base and real.is_relative_to(base) for base in bases)


def _size(path: Path) -> int:
    """Byte på disken, utan att följa länkar."""
    if path.is_symlink() or not path.is_dir():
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
        if not (path.is_symlink() or path.exists()) or not _inside(path, bases):
            continue
        freed += _size(path)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(path)
    return freed, removed


def _rel(path: Path, settings: Settings) -> str:
    """Sökvägen som webben visar den: från projektmappen, work/ eller out/."""
    for base, prefix in (
        (settings.work_dir, "work"),
        (settings.out_dir, "out"),
        (settings.root, ""),
    ):
        if path.is_relative_to(base):
            rest = path.relative_to(base).as_posix()
            return f"{prefix}/{rest}" if prefix else rest
    return str(path)


def _real(file: str | None) -> Path | None:
    try:
        return Path(file).resolve() if file else None
    except OSError:
        return None


def _clip_files(clip: dict, settings: Settings, taken: set[Path]) -> list[Path]:
    """Klippets filer i out/: filen, filerna med samma namn bredvid (.txt, bilden .<namn>.poster.jpg) och, när
    filen ligger i klara/, clipsmiths råa klipp och originalet i mappen ovanför. Inget när filen ligger utanför
    out/ eller när ett annat klipp pekar på samma fil (taken)."""
    real = _real(clip["file"])
    if real is None or not real.is_relative_to(settings.out_dir.resolve()) or real in taken:
        return []
    file = Path(clip["file"])
    stem, folders = file.stem, [file.parent]
    if file.parent.name == "klara":
        folders += [file.parent.parent, file.parent.parent / "original"]
    found = []
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in folder.iterdir():
            name = path.name
            same = name.startswith(f"{stem}.") and "." not in name[len(stem) + 1 :]
            if (
                (same or name == f".{stem}.poster.jpg")
                and not path.is_dir()
                and _real(str(path)) not in taken
            ):
                found.append(path)
    return sorted(found)


def _run_dir(meta: dict, settings: Settings) -> Path:
    return settings.out_dir / meta["vod_id"] / f"run_{meta['run_id']}"


def _in_dirs(clip: dict, dirs: list[Path]) -> bool:
    real = _real(clip["file"])
    return real is not None and any(real.is_relative_to(d.resolve()) for d in dirs)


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


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
    )


def _clips(db: sqlite3.Connection) -> list[dict]:
    return [
        dict(r)
        for r in db.execute("SELECT id, vod_id, profile, file, title, views, version_of FROM clips")
    ]


def _posts(db: sqlite3.Connection, clip_id: int) -> list[dict]:
    return [
        dict(r)
        for r in db.execute(
            "SELECT id, platform, account, url, status, views FROM posts "
            "WHERE clip_id = ? ORDER BY id",
            (clip_id,),
        )
    ]


def _waiting(db: sqlite3.Connection, clip_id: int, together: set[int] = frozenset()) -> list[str]:
    """Skälen utom poster: väntande schemalagda poster, en uppladdning som pågår, och versioner som inte tas bort
    samtidigt (together)."""
    reasons = []
    if _has_table(db, "scheduled_posts"):
        counts = dict(
            db.execute(
                "SELECT status, COUNT(*) FROM scheduled_posts WHERE clip_id = ? "
                "AND status IN ('waiting', 'running') GROUP BY status",
                (clip_id,),
            ).fetchall()
        )
        if counts.get("waiting"):
            reasons.append(
                f"Clip #{clip_id} has {counts['waiting']} scheduled upload(s) waiting. "
                "Cancel them under Uploads first."
            )
        if counts.get("running"):
            reasons.append(f"Clip #{clip_id} is being uploaded now. Wait until the upload is done.")
    for table, (name, where) in UPLOADING.items():
        if (
            _has_table(db, table)
            and db.execute(
                f"SELECT 1 FROM {table} WHERE clip_id = ? AND {where}", (clip_id,)
            ).fetchone()
        ):
            reasons.append(
                f"Clip #{clip_id} is being uploaded to {name} now. Wait until the upload is done."
            )
    versions = [
        r[0]
        for r in db.execute("SELECT id FROM clips WHERE version_of = ? ORDER BY id", (clip_id,))
        if r[0] not in together
    ]
    if versions:
        reasons.append(
            f"Clip #{clip_id} has versions for other accounts: "
            f"{', '.join(f'#{v}' for v in versions)}. Delete the versions first."
        )
    return reasons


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
    """Raderade klipps rader: avslutade schemalagda poster (väntande och pågående stoppar raderingen)."""
    ids = list(clip_ids)
    if ids and _has_table(db, "scheduled_posts"):
        db.execute(
            f"DELETE FROM scheduled_posts WHERE clip_id IN ({', '.join('?' * len(ids))})", ids
        )
    if ids:
        db.execute(f"DELETE FROM clips WHERE id IN ({', '.join('?' * len(ids))})", ids)


def _delete_clipsmith_runs(session: Session, run_ids: list[int]) -> None:
    from clipsmith.db.models import Clip, PipelineEvent, Run

    if not run_ids:
        return
    session.query(PipelineEvent).filter(PipelineEvent.run_id.in_(run_ids)).delete(
        synchronize_session=False
    )
    session.query(Clip).filter(Clip.run_id.in_(run_ids)).delete(synchronize_session=False)
    session.query(Run).filter(Run.id.in_(run_ids)).delete(synchronize_session=False)
    session.commit()


def _done(freed: int, removed: list[Path], settings: Settings) -> dict:
    return {
        "files_deleted": [_rel(p, settings) for p in removed],
        "freed_bytes": freed,
        "freed_gb": round(freed / GB, 2),
    }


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
        taken = {_real(c["file"]) for i, c in clips.items() if i != clip_id} - {None}
        paths = _clip_files(clips[clip_id], settings, taken)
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


def delete_run(settings: Settings, run_id: int, busy: Busy, session: Session) -> dict:
    """Körningen i klipp.db och clipsmith.db, med klippen och filerna i out/. VOD-filen tas bort när ingen annan
    körning använder den. Blocked när körningen pågår, eller ett klipp har poster eller annat som stoppar."""
    log = ClipLog(settings.data_dir / "klipp.db")
    meta = log.run(run_id)
    if meta is None:
        raise NotFound("The project does not exist.")
    if busy(meta["vod_id"], run_id):
        raise Blocked(
            "The project cannot be deleted.",
            ["The project is getting clips right now. Wait until it is done, or cancel it."],
        )
    with _write(settings) as db:
        clips = _clips(db)
        runs = [dict(r) for r in db.execute("SELECT run_id, vod_id, profile FROM runs")]
        ids = _run_clip_ids(meta, clips, runs, settings)
        reasons = [r for clip_id in ids for r in _blockers(db, clip_id, set(ids))[0]]
        if reasons:
            raise Blocked("The project cannot be deleted.", reasons)
        run_dir = _run_dir(meta, settings)
        taken = {_real(c["file"]) for c in clips if c["id"] not in ids} - {None}
        paths = [run_dir] + [
            p
            for c in clips
            if c["id"] in ids and not _in_dirs(c, [run_dir])
            for p in _clip_files(c, settings, taken)
        ]
        _forget(db, ids)
        db.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
        shared = any(r["vod_id"] == meta["vod_id"] and r["run_id"] != run_id for r in runs)
    _delete_clipsmith_runs(session, [run_id])
    freed, removed = _remove(paths, settings)
    _rmdir_empty(settings.out_dir / meta["vod_id"])
    vod_freed = 0 if shared else _remove_vod(meta["vod_id"], settings)
    return {
        "run_id": run_id,
        "clips_deleted": ids,
        "vod_deleted": vod_freed > 0,
        **_done(freed + vod_freed, removed, settings),
    }


def _rmdir_empty(folder: Path) -> None:
    try:
        folder.rmdir()  # bara när mappen är tom
    except OSError:
        pass


def _remove_vod(vod_id: str, settings: Settings) -> int:
    try:
        return vodfiles.remove(vod_id, settings)
    except vodfiles.UnsafeVod:
        return 0


# ---------- radera kampanj ----------


def _profile_path(profile_id: str, settings: Settings) -> Path:
    if profile_id.startswith("_"):  # dolda kampanjer, som _ingen
        raise NotFound(f"The campaign {profile_id} does not exist.")
    if not PROFILE_ID.fullmatch(profile_id):
        raise BadRequest(
            "The campaign ID may only have lowercase letters, digits and _ (2–40 characters)."
        )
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


def _config_files(profile_id: str, raw: dict, settings: Settings) -> list[Path]:
    """Kampanjens clipsmith-config, och config.<id>.yaml, när ingen annan kampanj använder dem. Aldrig
    clipsmiths egen config.yaml."""
    names = {raw.get("clipsmith_config"), f"config.{profile_id}.yaml"}
    used = {
        _raw(p).get("clipsmith_config")
        for p in settings.profiles_dir.glob("*.yaml")
        if p.stem != profile_id
    }
    return [
        settings.root / name
        for name in names
        if isinstance(name, str)
        and Path(name).name == name
        and name.startswith("config.")
        and name.endswith(".yaml")
        and name != "config.yaml"
        and name not in used
    ]


def delete_campaign(
    settings: Settings, profile_id: str, confirm: str | None, busy: Busy, session: Session
) -> dict:
    """Bara en arkiverad kampanj, och confirm måste vara kampanjens id. Betalningsreglerna sparas först i
    klippdata/raderade/<id>.yaml, så att intjänat fortsätter stämma. Klipp utan poster tas bort helt. Klipp med
    poster, och originalen till deras versioner, behåller raden, men filerna tas bort. Poster och visningar
    sparas. Körningar och projekt tas bort i klipp.db och clipsmith.db, VOD-filerna när ingen annan kampanj
    använder dem, och profilen, config-filen och lärandets filer (viral/<id>.json, smak/<id>.json)."""
    path = _profile_path(profile_id, settings)
    if confirm != profile_id:
        raise BadRequest(f"Type the campaign ID ({profile_id}) to confirm.")
    raw = _raw(path)
    if raw.get("archived") is not True:
        raise Blocked("Archive the campaign first. Only archived campaigns can be deleted.", [])
    log = ClipLog(settings.data_dir / "klipp.db")
    runs = log.runs()
    own_runs = [r for r in runs if r["profile"] == profile_id]
    reasons = [
        f"Project {r['run_id']} ({r['title'] or r['vod_id']}) is getting clips right now. "
        "Wait until it is done, or cancel it."
        for r in own_runs
        if busy(r["vod_id"], r["run_id"])
    ]
    run_ids = [r["run_id"] for r in own_runs]
    run_dirs = [_run_dir(r, settings) for r in own_runs]
    with _write(settings) as db:
        clips = _clips(db)
        own = [c for c in clips if c["profile"] == profile_id]
        ids = {c["id"] for c in own}
        reasons += [r for c in own for r in _waiting(db, c["id"], ids)]
        if reasons:
            raise Blocked("The campaign cannot be deleted yet.", reasons)
        kept = {c["id"] for c in own if _posts(db, c["id"])}
        kept |= {c["version_of"] for c in own if c["id"] in kept and c["version_of"] in ids}
        deleted = sorted(ids - kept)
        saved = settings.data_dir / "raderade" / f"{profile_id}.yaml"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(
            yaml.safe_dump(
                {
                    "id": profile_id,
                    "campaign": raw.get("campaign") or raw.get("name") or profile_id,
                    "deleted": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "payment": raw.get("payment") if isinstance(raw.get("payment"), dict) else {},
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        taken = {_real(c["file"]) for c in clips if c["profile"] != profile_id} - {None}
        paths = run_dirs + [
            p for c in own if not _in_dirs(c, run_dirs) for p in _clip_files(c, settings, taken)
        ]
        _forget(db, deleted)
        db.execute("DELETE FROM runs WHERE profile = ?", (profile_id,))
        projects = db.execute("DELETE FROM projects WHERE profile = ?", (profile_id,)).rowcount
    _delete_clipsmith_runs(session, run_ids)
    others = {r["vod_id"] for r in runs if r["profile"] != profile_id}
    vods = sorted({r["vod_id"] for r in own_runs} - others)
    paths += [
        path,
        *_config_files(profile_id, raw, settings),
        settings.data_dir / "viral" / f"{profile_id}.json",
        settings.data_dir / "smak" / f"{profile_id}.json",
    ]
    freed, removed = _remove(paths, settings)
    for vod_id in {r["vod_id"] for r in own_runs}:
        _rmdir_empty(settings.out_dir / vod_id)
    vods_deleted = []
    for vod_id in vods:
        size = _remove_vod(vod_id, settings)
        if size:
            freed += size
            vods_deleted.append(vod_id)
    return {
        "profile": profile_id,
        "clips_deleted": deleted,
        "clips_kept": sorted(kept),
        "runs_deleted": run_ids,
        "projects_deleted": projects,
        "vods_deleted": vods_deleted,
        "saved": _rel(saved, settings),
        **_done(freed, removed, settings),
    }


# ---------- städa ----------


def _top_clips(clips: list[dict], posted: set[int], vod_id: str) -> list[dict]:
    """Klipp med poster och över TOP_VIEWS visningar från VOD:en. Etapp 4 återskapar sådana från den lokala VOD:en."""
    return [
        {"id": c["id"], "title": c["title"], "views": c["views"], "profile": c["profile"]}
        for c in clips
        if c["vod_id"] == vod_id and c["id"] in posted and (c["views"] or 0) > TOP_VIEWS
    ]


def _read(settings: Settings) -> tuple[list[dict], list[dict], set[int]]:
    log = ClipLog(settings.data_dir / "klipp.db")
    return log.runs(), log.list(), {p["clip_id"] for p in log.posts()}


def _vods(
    profile_id: str,
    runs: list[dict],
    clips: list[dict],
    posted: set[int],
    busy: Busy,
    settings: Settings,
) -> list[dict]:
    """VOD:erna för kampanjens körningar: vad Ta bort frigör, om de används nu, andra kampanjer och toppklipp."""
    out = []
    for vod_id in sorted({r["vod_id"] for r in runs if r["profile"] == profile_id}):
        same = [r for r in runs if r["vod_id"] == vod_id]
        out.append(
            {
                "vod_id": vod_id,
                "run_ids": [r["run_id"] for r in same if r["profile"] == profile_id],
                "bytes": vodfiles.size(vod_id, settings) or 0,
                "in_use": any(busy(vod_id, r["run_id"]) for r in same),
                "other_campaigns": sorted({r["profile"] for r in same} - {profile_id}),
                "top_clips": _top_clips(clips, posted, vod_id),
            }
        )
    return out


def _folder_bytes(path: Path) -> int:
    try:
        return _size(path) if path.is_dir() else 0
    except OSError:
        return 0


def _campaign_disk(
    profile_id: str, runs: list[dict], clips: list[dict], settings: Settings
) -> tuple[int, int]:
    """Byte i work/ (VOD-mapparna, en delad VOD räknas för varje kampanj) och i out/ (körningarnas mappar och
    klippen utanför dem)."""
    own_runs = [r for r in runs if r["profile"] == profile_id]
    work = sum(
        _folder_bytes(settings.work_dir / vod)
        for vod in {r["vod_id"] for r in own_runs}
        if _inside(settings.work_dir / vod, [settings.work_dir.resolve()])
    )
    run_dirs = [_run_dir(r, settings) for r in own_runs]
    out = sum(_folder_bytes(d) for d in run_dirs)
    for clip in clips:
        if clip["profile"] == profile_id and not _in_dirs(clip, run_dirs):
            out += sum(p.lstat().st_size for p in _clip_files(clip, settings, set()))
    return work, out


def backups(settings: Settings) -> list[dict]:
    """Backupfilerna per fil, nyast först: de KEEP_BACKUPS senaste sparas, resten kan tas bort."""
    groups: dict[str, list[dict]] = {}
    for attr, pattern in BACKUPS:
        folder = getattr(settings, attr)
        if not folder.is_dir():
            continue
        for path in folder.iterdir():
            match = pattern.fullmatch(path.name)
            if (
                not match
                or path.name.endswith(".yaml")
                or (path.is_dir() and not path.is_symlink())
            ):
                continue  # en fil som slutar på .yaml läses som profil eller config, och är ingen backup
            stat = path.lstat()
            groups.setdefault(_rel(folder / match[1], settings), []).append(
                {
                    "path": _rel(path, settings),
                    "bytes": stat.st_size,
                    "modified": stat.st_mtime,
                    "_file": path,
                }
            )
    out = []
    for name, files in sorted(groups.items()):
        files.sort(key=lambda f: f["modified"], reverse=True)
        out.append({"file": name, "keep": files[:KEEP_BACKUPS], "remove": files[KEEP_BACKUPS:]})
    return out


def _public_backups(groups: list[dict]) -> list[dict]:
    def show(f: dict) -> dict:
        return {
            "path": f["path"],
            "bytes": f["bytes"],
            "modified": datetime.fromtimestamp(f["modified"], timezone.utc).isoformat(
                timespec="seconds"
            ),
        }

    return [
        {
            "file": g["file"],
            "keep": [show(f) for f in g["keep"]],
            "remove": [show(f) for f in g["remove"]],
        }
        for g in groups
    ]


def remove_backups(settings: Settings, dry_run: bool) -> dict:
    groups = backups(settings)
    doomed = [f for g in groups for f in g["remove"]]
    kept = [f["path"] for g in groups for f in g["keep"]]
    if dry_run:
        freed = sum(f["bytes"] for f in doomed)
        return {
            "removed": [f["path"] for f in doomed],
            "kept": kept,
            "freed_bytes": freed,
            "freed_gb": round(freed / GB, 2),
            "dry_run": True,
        }
    freed, removed = _remove([f["_file"] for f in doomed], settings)
    return {
        "removed": [_rel(p, settings) for p in removed],
        "kept": kept,
        "freed_bytes": freed,
        "freed_gb": round(freed / GB, 2),
        "dry_run": False,
    }


def _cutoff() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=OLD_DAYS)).isoformat(timespec="seconds")


def _old_rows(db: sqlite3.Connection, what: str) -> list:
    """Id:n för gamla schemalagda poster (cancelled eller done) eller ref:arna för dolda scout-förslag som inte
    har synts i sökningen på OLD_DAYS dagar. Ett dolt förslag som fortfarande syns kommer tillbaka odolt om det
    tas bort, så det står kvar."""
    if what == "scheduled":
        if not _has_table(db, "scheduled_posts"):
            return []
        return [
            r[0]
            for r in db.execute(
                "SELECT id FROM scheduled_posts WHERE status IN ('cancelled', 'done') "
                "AND COALESCE(updated, at, '') < ? ORDER BY id",
                (_cutoff(),),
            )
        ]
    if not _has_table(db, "scout_campaigns"):
        return []
    return [
        r[0]
        for r in db.execute(
            "SELECT ref FROM scout_campaigns WHERE dismissed = 1 "
            "AND COALESCE(updated, first_seen, '') < ? ORDER BY ref",
            (_cutoff(),),
        )
    ]


def remove_old(settings: Settings, what: str, dry_run: bool) -> dict:
    """what: "scheduled" eller "scout"."""
    table, key = ("scheduled_posts", "id") if what == "scheduled" else ("scout_campaigns", "ref")
    with _write(settings) as db:
        rows = _old_rows(db, what)
        if rows and not dry_run:
            db.execute(f"DELETE FROM {table} WHERE {key} IN ({', '.join('?' * len(rows))})", rows)
    return {
        "removed": len(rows),
        "ids" if what == "scheduled" else "refs": rows,
        "dry_run": dry_run,
    }


def remove_vods(settings: Settings, profile_id: str, force: bool, busy: Busy) -> dict:
    """VOD-filerna och delarna för kampanjens körningar, inte de som används nu. En VOD med ett toppklipp tas
    bara bort med force: den står i warnings i stället."""
    if not PROFILE_ID.fullmatch(profile_id.lstrip("_")):
        raise BadRequest(
            "The campaign ID may only have lowercase letters, digits and _ (2–40 characters)."
        )
    runs, clips, posted = _read(settings)
    if not (settings.profiles_dir / f"{profile_id}.yaml").is_file() and profile_id not in {
        r["profile"] for r in runs
    }:
        raise NotFound(f"The campaign {profile_id} does not exist.")
    removed, skipped, warnings, freed = [], [], [], 0
    for vod in _vods(profile_id, runs, clips, posted, busy, settings):
        if not vod["bytes"]:
            continue
        if vod["in_use"]:
            skipped.append(
                {"vod_id": vod["vod_id"], "reason": "A project is using the VOD file right now."}
            )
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


def overview(settings: Settings, busy: Busy) -> dict:
    """Det som Städa visar: disk och VOD-filer per kampanj, backupfilerna och antalen som kan tas bort."""
    runs, clips, posted = _read(settings)
    names = {p.stem for p in settings.profiles_dir.glob("*.yaml")} | {r["profile"] for r in runs}
    campaigns = []
    for name in sorted(n for n in names if n):
        path = settings.profiles_dir / f"{name}.yaml"
        raw = _raw(path) if path.is_file() else {}
        work, out = _campaign_disk(name, runs, clips, settings)
        campaigns.append(
            {
                "profile": name,
                "campaign": raw.get("campaign") or raw.get("name") or name,
                "exists": path.is_file(),
                "archived": raw.get("archived") is True,
                "active": raw.get("active", True) is not False if path.is_file() else False,
                "work_bytes": work,
                "out_bytes": out,
                "vods": _vods(name, runs, clips, posted, busy, settings),
            }
        )
    groups = backups(settings)
    db = sqlite3.connect(settings.data_dir / "klipp.db")  # _read har skapat filen
    try:
        scheduled, scout = len(_old_rows(db, "scheduled")), len(_old_rows(db, "scout"))
    finally:
        db.close()
    return {
        "campaigns": campaigns,
        "backups": _public_backups(groups),
        "backups_remove_bytes": sum(f["bytes"] for g in groups for f in g["remove"]),
        "scheduled_old": scheduled,
        "scout_hidden": scout,
    }
