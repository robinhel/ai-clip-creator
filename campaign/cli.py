"""Kommandon: python -m campaign <kommando>. Kör `python -m campaign -h` för hjälp."""

from __future__ import annotations

import argparse
import math
import os
import shutil
from pathlib import Path

from .brain import Brain
from .budget import Budget, budget_from_settings
from .cliplog import METRIC_KEYS, POST_STATUSES, STATUSES, ClipLog, UploadRunning
from .config import Settings, load_settings
from .facit import load_facit, score
from .media import probe
from .profile import Profile, load_profile
from .transcribe import EUR_PER_MINUTE, berget_post, transcribe_vod
from .workflow import finish_vod, load_picks
from .schedule import ScheduleError, _require_campaign  # efter workflow: schedule och editor importerar varandra


def _budget(settings: Settings) -> Budget:
    return budget_from_settings(settings)


def _log(settings: Settings) -> ClipLog:
    return ClipLog(settings.data_dir / "klipp.db")


def _profile(settings: Settings, name: str | None) -> Profile:
    name = name or os.environ.get("KLIPP_PROFILE")
    if not name:
        found = sorted(p.stem for p in settings.profiles_dir.glob("*.yaml") if not p.stem.startswith("_"))
        if len(found) != 1:
            raise SystemExit("Ange profil med --profile, eller sätt KLIPP_PROFILE i .env.")
        name = found[0]
    return load_profile(name, settings.profiles_dir)


def _campaign_problem(clip: dict) -> str | None:
    """Felet för ett klipp utan kampanj (_ingen), som aldrig blir godkänt eller postat. Samma spärr som schemat."""
    try:
        _require_campaign(clip)
    except ScheduleError as error:
        return f"#{clip['id']}: {error}"
    return None


def _with_campaign(clips: list[dict]) -> list[dict]:
    """Klippen som går att godkänna: inte de utan kampanj. De nekas i appen eller med mark."""
    return [clip for clip in clips if not _campaign_problem(clip)]


def _post_problem(clip: dict) -> str | None:
    """Varför klippet inte får markeras som postat, annars None."""
    if clip["status"] not in ("godkand", *POST_STATUSES):  # samma regel som webben: bara godkända klipp postas
        return f"#{clip['id']} är {clip['status']}. Godkänn klippet innan det markeras som postat."
    return _campaign_problem(clip)


def _print_budget(budget: Budget) -> None:
    s = budget.summary()
    print(f"Den här månaden: {s['month_usd']:.2f} av {s['month_cap_usd']:.2f} dollar")
    print(f"I dag:           {s['today_usd']:.2f} av {s['day_cap_usd']:.2f} dollar")
    for purpose, row in s["by_purpose"].items():
        print(f"  {purpose}: {row['calls']} anrop, {row['usd']:.4f} dollar")


def cmd_check_setup(args, settings: Settings) -> int:
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        found = shutil.which(tool)
        print(f"{'OK ' if found else 'FEL'} {tool}")
        ok = ok and bool(found)
    has_key = bool(settings.anthropic_api_key)
    print(f"{'OK ' if has_key else 'FEL'} ANTHROPIC_API_KEY i .env")
    ok = ok and has_key
    has_berget = bool(settings.berget_api_key)
    print(f"{'OK ' if has_berget else 'FEL'} BERGET_API_KEY i .env (transkribering)")
    ok = ok and has_berget
    profile = _profile(settings, args.profile)
    problems = profile.problems(settings.root)
    print(f"{'OK ' if not problems else 'FEL'} profilen {profile.name}")
    for problem in problems:
        print(f"    {problem}")
    ok = ok and not problems
    _print_budget(_budget(settings))
    print("Allt klart." if ok else "Rätta raderna med FEL ovan.")
    return 0 if ok else 1


def cmd_transcribe(args, settings: Settings) -> int:
    mp4 = settings.work_dir / args.vod_id / f"{args.vod_id}.mp4"
    out = mp4.parent / "transcript.json"
    next_step = (f"Kör sedan: clipsmith run-vod {args.vod_id} --config config.timmy.yaml "
                 "--skip-download --skip-transcribe")
    if not mp4.exists():
        raise SystemExit(f"Videon saknas: {mp4}")
    if out.exists() and not args.overwrite:
        print(f"{out} finns redan. Lägg till --overwrite för att göra om den.")
        print(next_step)
        return 0
    if not settings.berget_api_key:
        raise SystemExit("Fyll i BERGET_API_KEY i .env först.")
    model = args.model or settings.transcribe_model
    language = _profile(settings, args.profile).language
    minutes = probe(mp4)["duration"] / 60
    print(f"Transkriberar {minutes:.0f} minuter med {model} ({language}), "
          f"cirka {minutes * EUR_PER_MINUTE:.2f} euro.")
    transcript = transcribe_vod(mp4, args.vod_id, out, post=berget_post(settings.berget_api_key),
                                model=model, language=language)
    print(f"Klart: {len(transcript.segments)} meningar i {out}")
    print(next_step)
    return 0


def cmd_finish(args, settings: Settings) -> int:
    profile = _profile(settings, args.profile)
    for problem in profile.problems(settings.root):
        print(f"VARNING: {problem}")
    from .pipeline import signals_mode

    review = not args.no_review and not signals_mode(profile, settings)  # snabbläget: ingen Claude-budget
    brain = Brain(settings, _budget(settings)) if review else None
    results = finish_vod(
        args.vod_id, profile, settings, _log(settings), brain=brain,
        game=args.game, review=review, subdir=args.subdir,
    )
    for result in results:
        if "skipped" in result:
            print(f"HOPPAR ÖVER {result['file']}: {result['skipped']}")
            continue
        state = "UNDERKÄND" if result["problems"] else "KLAR"
        print(f"{state} #{result['id']} {result['file']}")
        for problem in result["problems"]:
            print(f"    problem: {problem}")
        for warning in result.get("warnings", []):
            print(f"    obs: {warning}")
    ready = sum(1 for r in results if "id" in r and not r["problems"])
    print(f"\n{ready} klipp väntar på ditt ja eller nej. Kör: python -m campaign approve")
    return 0


def cmd_local(args, settings: Settings) -> int:
    """En egen videofil som ett projekt i appen. Samma kedja som en körning från appen, utan Twitch."""
    from clipsmith.api.worker import _emit, _harvest_clips
    from clipsmith.db.models import Run, RunStatus
    from clipsmith.db.session import get_session, init_db
    from clipsmith.models.chat import ChatLog

    from .pipeline import clipsmith_config, run_campaign_vod

    src = Path(args.file)
    if not src.is_file() or src.suffix.lower() != ".mp4":
        raise SystemExit(f"Hittar ingen .mp4-fil: {src}")
    profile = _profile(settings, args.profile)
    vod_id = src.stem
    mp4 = settings.work_dir / vod_id / f"{vod_id}.mp4"
    if args.only_register and not mp4.exists():
        raise SystemExit(f"{src.name} är inte körd: {mp4} saknas. Kör utan --only-register.")
    if not mp4.exists():
        print(f"Kopierar {src.name} till {mp4.parent}")
        mp4.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, mp4)
    chat = mp4.parent / "chat.json"
    if not chat.exists():  # en egen fil har ingen chatt; annars frågar clipsmith Twitch efter den
        chat.write_text(ChatLog(video_id=vod_id, messages=[]).to_json(), encoding="utf-8")

    init_db(settings.work_dir / "clipsmith.db")  # samma databas som servern
    db = get_session()
    try:
        run = Run(vod_id=vod_id, channel=profile.streamer, status=RunStatus.pending)
        db.add(run)
        db.commit()
        run_id = run.id
    finally:
        db.close()
    _log(settings).add_run(run_id, vod_id, profile.name, args.game, title=vod_id.replace("_", " ").strip(),
                           channel_name=profile.streamer, thumbnail_url=None,
                           duration_s=round(probe(mp4)["duration"]))
    if args.only_register:
        db = get_session()
        try:
            _harvest_clips(db, run_id, vod_id, clipsmith_config(profile, settings))
            _emit(db, run_id, "done", 100.0, "Registrerad. Klippen gjordes utanför appen.", status=RunStatus.done)
        finally:
            db.close()
    else:
        run_campaign_vod(run_id, vod_id, profile.name, args.game, settings, local=True)
    db = get_session()
    try:
        run = db.get(Run, run_id)
        status, error = run.status, run.error
    finally:
        db.close()
    print(f"Projekt {run_id}: {status.value}" + (f". {error}" if error else ""))
    return 0 if status == RunStatus.done else 1


def cmd_approve(args, settings: Settings) -> int:
    log = _log(settings)
    waiting = _with_campaign(log.list("renderad"))
    if not waiting:
        print("Inga klipp väntar.")
        return 0
    for clip in waiting:
        profile = load_profile(clip["profile"], settings.profiles_dir)
        print(f"\n#{clip['id']}  {clip['title']}")
        print(f"  fil:     {clip['file']}")
        print(f"  caption: {clip['caption']}")
        for warning in clip["warnings"] or []:
            print(f"  obs:     {warning}")
        answer = input("  Godkänn? [j]a / [n]ej / [h]oppa över / [a]vsluta: ").strip().lower()
        if answer == "a":
            break
        if answer == "n":
            reason = input("  Varför inte? ").strip()
            log.update(clip["id"], status="nekad", note=reason)
        elif answer == "j":
            fields = {"status": "godkand"}
            if profile.formats and not clip["format"]:
                for number, fmt in enumerate(profile.formats, 1):
                    print(f"    {number}. {fmt['name']}")
                choice = input("  Vilket format? (nummer) ").strip()
                if choice.isdigit() and 0 < int(choice) <= len(profile.formats):
                    fields["format"] = profile.formats[int(choice) - 1]["id"]
            log.update(clip["id"], **fields)
    return cmd_status(args, settings)


def cmd_posted(args, settings: Settings) -> int:
    log = _log(settings)
    problem = _post_problem(log.get(args.clip_id))
    if problem:
        print(problem)
        return 1
    platform = args.platform or "tiktok"
    same = [p for p in log.posts(args.clip_id) if p["platform"] == platform]
    if load_profile(log.get(args.clip_id)["profile"], settings.profiles_dir).multi(platform):
        same = [p for p in same if p["account"] is None]  # kontonas inlägg står kvar; för hand ett utan konto
    if same:  # samma plattform igen: byt länken
        log.update_post(same[0]["id"], url=args.url)
    else:  # ett inlägg per plattform (eller per konto)
        log.add_post(args.clip_id, platform, args.url)
    print("Sparat. Skicka nu in länken i Content Rewards, och kör sedan:")
    print(f"  python -m campaign mark {args.clip_id} inskickad")
    return 0


def cmd_reframe(args, settings: Settings) -> int:
    from . import editor

    log, failed = _log(settings), 0
    for clip_id in args.clip_ids:
        clip = log.get(clip_id)
        try:
            if clip is None:
                raise ValueError("Klippet finns inte.")
            editor.reframe_clip(clip, _profile(settings, clip["profile"]), settings, log)
        except (ValueError, RuntimeError, UploadRunning) as error:
            failed += 1
            print(f"FEL #{clip_id}: {error}")
            continue
        clip = log.get(clip_id)
        print(f"{'UNDERKÄND' if clip['problems'] else 'KLAR'} #{clip_id} {clip['file']}")
        for problem in clip["problems"] or []:
            print(f"    problem: {problem}")
    return 1 if failed else 0


def cmd_mark(args, settings: Settings) -> int:
    log = _log(settings)
    problem = _campaign_problem(log.get(args.clip_id)) if args.status in ("godkand", *POST_STATUSES) else None
    if problem:
        print(problem)
        return 1
    posts = log.posts(args.clip_id)
    if posts and args.status in POST_STATUSES:  # steget gäller alla klippets inlägg
        for post in posts:
            log.update_post(post["id"], status=args.status)
    else:
        log.update(args.clip_id, status=args.status)
    print(f"#{args.clip_id} har nu status {args.status}.")
    return 0


def _decimal(value: str) -> float:
    """Ett tal på svenska eller engelska (6,4 eller 6.4), 0 eller mer."""
    try:
        number = float(value.replace(",", "."))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} är inget tal.") from error
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError(f"{value!r} är inget tal.")
    if number < 0:
        raise argparse.ArgumentTypeError("Talet får inte vara mindre än 0.")
    return number


def _count(value: str) -> int:
    """Ett heltal, 0 eller mer."""
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} är inget heltal.") from error
    if number < 0:
        raise argparse.ArgumentTypeError("Talet får inte vara mindre än 0.")
    return number


def _percent(value: str) -> float:
    number = _decimal(value)
    if number > 100:
        raise argparse.ArgumentTypeError("En andel är högst 100 procent.")
    return number


def _stats_blocked(posts: list[dict], fields: dict) -> str | None:
    """Varför siffrorna inte går att spara här, None när de går."""
    if len(posts) > 1:
        return "Klippet har flera inlägg. Fyll i siffrorna per inlägg under Statistik i appen."
    if not posts and set(METRIC_KEYS) & fields.keys():
        return "Fler mått sparas per inlägg. Spara länken först med python -m campaign posted."
    return None


def cmd_stats(args, settings: Settings) -> int:
    log = _log(settings)
    fields = {k: getattr(args, k) for k in ("views", "likes", "comments", "shares", *METRIC_KEYS)
              if getattr(args, k) is not None}
    posts = log.posts(args.clip_id)
    blocked = _stats_blocked(posts, fields)
    if blocked:
        print(blocked)
        return 1
    if posts:
        log.update_post(posts[0]["id"], **fields)
    else:
        log.update(args.clip_id, **fields)
    clip = log.get(args.clip_id)
    profile = load_profile(clip["profile"], settings.profiles_dir)
    rate = log.engagement(clip)
    print(f"#{clip['id']}: {clip['views']} visningar")
    if rate is not None:
        need = profile.engagement_min(clip["views"])
        verdict = "" if need is None else (" (klarar kravet)" if rate >= need else f" (kravet är {need} %)")
        print(f"  engagemang: {rate:.2f} %{verdict}")
    for item in log.todo(profile.min_views or 2000):
        if item.startswith(f"#{clip['id']} "):
            print(f"  ATT GÖRA: {item}")
    return 0


def cmd_status(args, settings: Settings) -> int:
    log = _log(settings)
    clips = log.list()
    print("\nKlipp per status:")
    for status in STATUSES:
        count = sum(1 for c in clips if c["status"] == status)
        if count:
            print(f"  {status}: {count}")
    todo = log.todo()
    if todo:
        print("\nAtt göra:")
        for item in todo:
            print(f"  {item}")
    print()
    _print_budget(_budget(settings))
    return 0


def cmd_budget(args, settings: Settings) -> int:
    _print_budget(_budget(settings))
    return 0


def cmd_facit(args, settings: Settings) -> int:
    facit = load_facit(Path(args.file))
    vod_id = args.vod or facit["vod"]
    if not vod_id:
        raise SystemExit("Ange VOD med --vod, eller skriv vod: i facit-filen.")
    picks = load_picks(settings.work_dir / vod_id / "picks.json")
    clips = [(p["start"], p["end"]) for p in picks if p["start"] is not None]
    result = score(facit["moments"], clips, args.tolerance)
    print(f"Verktyget hittade {result['hits']} av {result['total']} ögonblick i facit.")
    for moment in result["missed"]:
        minutes, seconds = divmod(int(moment["time"]), 60)
        print(f"  missade {minutes // 60}:{minutes % 60:02d}:{seconds:02d}  {moment['note']}")
    return 0


def cmd_viral(args, settings: Settings) -> int:
    from . import viral
    from .budget import BudgetExceeded

    vod_transcript = settings.work_dir / args.vod_id / "transcript.json"

    def transcribe(mp4: Path, out: Path):
        if not settings.berget_api_key:
            raise SystemExit("Fyll i BERGET_API_KEY i .env först.")
        budget = _budget(settings)
        try:
            budget.check()
        except BudgetExceeded as error:
            raise SystemExit(str(error)) from None
        language = viral.Transcript.from_json(vod_transcript.read_text(encoding="utf-8")).language  # som VOD:en
        return transcribe_vod(mp4, out.parent.name, out, post=berget_post(settings.berget_api_key),
                              model=settings.transcribe_model, language=language, budget=budget)

    return viral.run(args.vod_id, args.sources, settings.work_dir, transcribe)


def cmd_efterlikna(args, settings: Settings) -> int:
    from . import efterlikna

    profile = _profile(settings, args.profile)
    if args.dry_run:  # inget anrop till Claude och inget skrivs i klipploggen
        db = settings.data_dir / "klipp.db"
        return efterlikna.run(args.vod_id, profile, settings, log=ClipLog(db) if db.exists() else None,
                              max_n=args.max, dry_run=True)
    return efterlikna.run(args.vod_id, profile, settings, log=_log(settings),
                          brain=Brain(settings, _budget(settings)), game=args.game, max_n=args.max)


def cmd_repliker(args, settings: Settings) -> int:
    """Bara Haikus repliker på work/<VOD>/transcript.json: inget Claude-val, repliker.json skrivs bara med --save."""
    from clipsmith.models.transcript import Transcript

    from . import repliker

    path = settings.work_dir / args.vod_id / "transcript.json"
    if not path.exists():
        raise SystemExit(f"Transkriptet saknas: {path}")
    if not settings.anthropic_api_key:
        raise SystemExit("Fyll i ANTHROPIC_API_KEY i .env först.")
    segments = [s for s in Transcript.from_json(path.read_text(encoding="utf-8")).segments
                if s.start >= args.from_s and (args.to_s is None or s.start <= args.to_s)]
    if not segments:
        raise SystemExit("Inget tal i den delen av transkriptet.")
    budget = _budget(settings)
    before = budget.spent_month()
    problems: list[str] = []
    lines = repliker.find_lines(segments, Brain(settings, budget), problems=problems)
    usd = budget.spent_month() - before
    for line in lines:
        minutes, seconds = divmod(int(line["t"]), 60)
        print(f"{minutes // 60}:{minutes % 60:02d}:{seconds:02d}  {line['funny']:>2}/10  "
              f"\"{line['quote']}\"  ({line['why']})")
    for problem in problems:
        print(f"FEL {problem}")
    print(f"\n{len(lines)} repliker. Kostnad: {usd:.4f} dollar.")
    if args.save and not problems:
        repliker.save(path.parent / "repliker.json", repliker.span_of(segments), lines)
        print(f"Sparat i {path.parent / 'repliker.json'}")
    elif args.save:
        print("Inte sparat, eftersom någon bit gav fel.")
    return 1 if problems else 0


def cmd_samla(args, settings: Settings) -> int:
    from datetime import UTC, datetime

    from . import samling

    con = samling.connect(settings.data_dir / "samling.db")
    now = datetime.now(UTC)
    if args.samla == "lagg-till":
        lines = samling.add_links(con, args.links, now)
    elif args.samla == "mat":
        lines = samling.measure(con, samling.load_config(settings.root), settings.apify_token, now)
    else:
        lines = samling.lista(con, settings.data_dir / "samling" / "utvalda.txt", now, args.min)
    print("\n".join(lines))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m campaign", description="Kampanjlagret ovanpå clipsmith.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check-setup", help="Kontrollera ffmpeg, nyckel, profil och budget")
    p.add_argument("--profile")
    p.set_defaults(func=cmd_check_setup)

    p = sub.add_parser("transcribe", help="Transkribera en nedladdad VOD via Berget")
    p.add_argument("vod_id", help="VOD-id, samma som mappnamnet i work/")
    p.add_argument("--model", help="Bergets modell, t.ex. Systran/faster-whisper-large-v3")
    p.add_argument("--profile")
    p.add_argument("--overwrite", action="store_true", help="Gör om en transkribering som finns")
    p.set_defaults(func=cmd_transcribe)

    p = sub.add_parser("finish", help="Gör klippen från en VOD kampanjklara")
    p.add_argument("vod_id", help="VOD-id, samma som mappnamnet i out/")
    p.add_argument("--profile")
    p.add_argument("--game", help="Spelets namn, blir en hashtag")
    p.add_argument("--no-review", action="store_true", help="Hoppa över bildgranskningen")
    p.add_argument("--subdir", help="Undermapp i out/<vod>/, t.ex. stacked")
    p.set_defaults(func=cmd_finish)

    p = sub.add_parser("local", help="Gör en egen videofil till ett projekt i appen och kör kedjan")
    p.add_argument("file", help="Sökväg till en .mp4-fil, till exempel en trailer från kampanjens mapp")
    p.add_argument("--profile")
    p.add_argument("--game", help="Spelets namn, blir en hashtag")
    p.add_argument("--only-register", action="store_true",
                   help="Filen är redan körd: gör bara projektet, kör inget om och anropa inte Claude")
    p.set_defaults(func=cmd_local)

    p = sub.add_parser("approve", help="Säg ja eller nej till klippen som väntar")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("posted", help="Markera ett klipp som postat")
    p.add_argument("clip_id", type=int)
    p.add_argument("url")
    p.add_argument("--platform", default="tiktok")
    p.set_defaults(func=cmd_posted)

    p = sub.add_parser("reframe", help="Gör om klipp i kampanjens bildläge; rubrik och ord är kvar")
    p.add_argument("clip_ids", type=int, nargs="+")
    p.set_defaults(func=cmd_reframe)

    p = sub.add_parser("mark", help="Sätt status på ett klipp")
    p.add_argument("clip_id", type=int)
    p.add_argument("status", choices=STATUSES)
    p.set_defaults(func=cmd_mark)

    p = sub.add_parser("stats", help="Spara visningar och engagemang för ett klipp")
    p.add_argument("clip_id", type=int)
    p.add_argument("--views", type=int, required=True)
    p.add_argument("--likes", type=int)
    p.add_argument("--comments", type=int)
    p.add_argument("--shares", type=int)
    p.add_argument("--watch-s", dest="avg_watch_s", type=_decimal, help="genomsnittlig tittartid i sekunder")
    p.add_argument("--full-pct", dest="full_pct", type=_percent, help="andel som ser klart, i procent")
    p.add_argument("--fyp-pct", dest="fyp_pct", type=_percent, help="andel visningar från För dig, i procent")
    p.add_argument("--countries-pct", dest="countries_pct", type=_percent,
                   help="andel visningar från kampanjens länder, i procent")
    p.add_argument("--saves", type=_count, help="antal sparningar")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("status", help="Klipplogg, att göra-lista och budget")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("budget", help="Visa vad AI-anropen har kostat")
    p.set_defaults(func=cmd_budget)

    p = sub.add_parser("facit", help="Mät träffar mot dina handplockade ögonblick")
    p.add_argument("file", help="Facit-fil, t.ex. facit/min-vod.yaml")
    p.add_argument("--vod")
    p.add_argument("--tolerance", type=float, default=10.0)
    p.set_defaults(func=cmd_facit)

    p = sub.add_parser("viral", help="Hitta var i VOD:en virala klipp kommer ifrån och jämför med appens klipp")
    p.add_argument("vod_id", help="VOD-id, samma som mappnamnet i work/")
    p.add_argument("sources", nargs="+",
                   help="mp4-fil, mapp med mp4-filer, Content Rewards-kampanjlänk eller länk till TikTok, Instagram, YouTube")
    p.set_defaults(func=cmd_viral)

    p = sub.add_parser("efterlikna", help="Gör egna versioner av de virala momenten ur streamerns VOD")
    p.add_argument("vod_id", help="VOD-id; work/<VOD>/viral/facit.yaml från viral behövs")
    p.add_argument("--profile")
    p.add_argument("--game", help="Spelets namn, blir en hashtag")
    p.add_argument("--max", type=int, default=5, help="högst så många klipp, flest visningar först (förval 5)")
    p.add_argument("--dry-run", action="store_true", help="Visa bara listan: ingen klippning och ingen Claude")
    p.set_defaults(func=cmd_efterlikna)

    p = sub.add_parser("repliker", help="Prova bara Haikus roliga repliker på en VOD:s transkript")
    p.add_argument("vod_id", help="VOD-id, samma som mappnamnet i work/")
    p.add_argument("--from", dest="from_s", type=_decimal, default=0.0, help="från sekund")
    p.add_argument("--to", dest="to_s", type=_decimal, help="till sekund")
    p.add_argument("--save", action="store_true", help="Spara svaret i repliker.json för nästa körning")
    p.set_defaults(func=cmd_repliker)

    p = sub.add_parser("samla", help="Samla virala klipp, mät dem två gånger och välj ut de som växer snabbast")
    samla = p.add_subparsers(dest="samla", required=True)
    q = samla.add_parser("lagg-till", help="Lägg dina egna länkar i samlingen")
    q.add_argument("links", nargs="+", help="länk till ett inlägg på TikTok, Instagram eller YouTube")
    samla.add_parser("mat", help="Mät alla källor i samling.yaml och dina länkar en gång")
    q = samla.add_parser("lista", help="Rangordna efter fart jämfört med liknande inlägg och spara utvalda.txt")
    q.add_argument("--min", type=float, default=3.0, help="lägsta kvot för utvalda.txt (förval 3)")
    p.set_defaults(func=cmd_samla)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args, load_settings())
