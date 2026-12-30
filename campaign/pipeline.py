"""En körning från appen: hämta VOD, transkribera via Opper eller lokalt, låt clipsmith välja och klippa,
och gör sedan klippen kampanjklara. Allt med den valda kampanjens inställningar."""

from __future__ import annotations

import contextvars
import logging
import shutil
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from clipsmith.api.worker import _emit, _harvest_clips
from clipsmith.candidates.builder import load_candidates, save_candidates
from clipsmith.config.loaders import load_config, load_secrets
from clipsmith.db.models import Run, RunStatus
from clipsmith.db.session import get_session
from clipsmith.llm import get_provider
from clipsmith.llm.anthropic_provider import AnthropicProvider
from clipsmith.llm.prompts import build_stream_context
from clipsmith.models.transcript import Transcript
from clipsmith.models.twitch import Video
from clipsmith.pipeline import process_vod, save_picks
from clipsmith.rendering.clipper import cut_all_clips, split_reframe
from clipsmith.selection import selector
from clipsmith.selection.selector import PickResult, select_clips
from clipsmith.twitch.client import TwitchClient

from . import bakgrunder, berattelse, explain, fraga, repliker
from .brain import Brain
from .budget import budget_from_settings, current_run_id, run_scope
from .cliplog import ClipLog
from .config import OPPER_MISSING, Settings
from .download import download_vod
from .finish import mellanfil_args
from .link import download_link
from .local_whisper import loading_message, transcribe_local
from .media import probe
from .memory import selection_memory
from .moments import Moments
from .profile import Profile, load_profile
from .prompts import examples_block
from .rules import is_general
from .smak import load_taste
from .subtitles import pick_words, save_words
from .timemap import hook_span
from .transcribe import opper_post, transcribe_vod
from .vodinfo import vod_facts
from .workflow import RunCancelled, finish_vod

Emit = Callable[[str, float, str], None]
log = logging.getLogger(__name__)

CANCELLED = "Du avbröt."  # projektsidan visar "Avbruten", inte ett fel
WINS = "When the campaign's own taste below disagrees with the viral base above, follow the campaign's taste."
DOWNLOAD_STEP_BYTES = 50_000_000  # okänd storlek: en händelse per 50 MB som hämtas
# Körningar i den här processen som går att avbryta, med en flagga som Avbryt sätter. Körningen läser
# flaggan mellan stegen, före varje anrop till Claude och före varje klipp, och stoppar där.
_cancel_flags: dict[int, threading.Event] = {}
_cancel_lock = threading.Lock()


def _track(run_id: int) -> None:
    with _cancel_lock:
        _cancel_flags.setdefault(run_id, threading.Event())


def _untrack(run_id: int) -> None:
    with _cancel_lock:
        _cancel_flags.pop(run_id, None)


@contextmanager
def cancellable(run_id: int) -> Iterator[None]:
    """Medan körningen pågår går den att avbryta med cancel(run_id)."""
    _track(run_id)
    try:
        yield
    finally:
        _untrack(run_id)


def cancel(run_id: int) -> bool:
    """Be körningen stoppa. False när den inte pågår i den här processen."""
    with _cancel_lock:
        flag = _cancel_flags.get(run_id)
    if flag is None:
        return False
    flag.set()
    return True


def is_cancellable(run_id: int) -> bool:
    with _cancel_lock:
        return run_id in _cancel_flags


def _stop_if_cancelled(run_id: int | None) -> None:
    with _cancel_lock:
        flag = _cancel_flags.get(run_id) if run_id is not None else None
    if flag is not None and flag.is_set():
        raise RunCancelled(CANCELLED)


def clipsmith_config(profile: Profile, settings: Settings):
    """clipsmiths inställningar för kampanjen. Saknas filen stoppar körningen."""
    if not profile.clipsmith_config:
        raise ValueError(f"The campaign {profile.name} has no clipsmith_config in its profile.")
    path = settings.root / profile.clipsmith_config
    if not path.exists():
        raise ValueError(f"The campaign {profile.name} points to {profile.clipsmith_config}, which is missing.")
    cfg = load_config(path)
    # bildrutor i urvalet per kampanj; 0 behåller configens värde
    frames = profile.frames
    if frames > 0:
        cfg.llm.frames = frames
    return cfg


def signals_mode(profile: Profile, settings: Settings) -> bool:
    """Väljer kampanjens clipsmith-config klipp av signalerna, utan Claude (clip.select: signals)?"""
    try:
        return clipsmith_config(profile, settings).clip.select == "signals"
    except ValueError:  # ingen config: som förut, med bildgranskning
        return False


def finish(vod_id: str, profile: Profile, settings: Settings, game: str | None,
           run_id: int | None = None, stop: Callable[[], None] = lambda: None) -> list[dict]:
    """I snabbläget ingen bildgranskning och ingen Claude-budget, också när klippen görs klara igen. Inte heller
    i General (_ingen): den har inga bildregler att granska mot."""
    review = not is_general(profile.name) and not signals_mode(profile, settings)
    log = ClipLog(settings.data_dir / "klipp.db")
    brain = Brain(settings, budget_from_settings(settings)) if review else None
    subdir = f"run_{run_id}"
    if not (settings.out_dir / vod_id / subdir).is_dir():
        subdir = None  # en körning från före mapparna per körning har klippen direkt i out/<vod>/
    return finish_vod(vod_id, profile, settings, log, brain=brain, game=game, review=review, subdir=subdir,
                      stop=stop)


def cut_picks(mp4: Path, transcript: Transcript, picks: list[PickResult], run_dir: Path, cfg,
              encoder: str = "libx264") -> list[Path]:
    """Skär klippen. Undertexten bränns in i finish, så att Robin kan rätta orden i redigeraren (ordfilen per
    klipp). Utan omformatering (mode none) skär clipsmith utan undertext med -c copy, och då glider orden:
    där bränner clipsmith in undertexten som förut. split får alltid en ordfil, utan ord när kampanjen inte har
    undertext: finish läser bildläget där och lägger bakgrunden. Råklippet är en mellanfil: nästan förlustfritt med encoder."""
    words_file = cfg.reframe.mode == "split" or (cfg.caption.enabled and cfg.reframe.mode != "none")
    update = {"reframe": cfg.reframe.model_copy(update={"video_args": mellanfil_args(encoder)})}
    if words_file:
        update["caption"] = cfg.caption.model_copy(update={"enabled": False})
    cut_cfg = cfg.model_copy(update=update)
    paths = cut_all_clips(mp4, transcript, picks, run_dir, cut_cfg)  # väljer webbkamera per klipp
    if words_file:
        for path, result in zip(paths, picks, strict=True):
            words = pick_words(transcript, result.pick.start_offset_s, result.pick.end_offset_s) \
                if cfg.caption.enabled else []
            reframe = split_reframe(cfg.reframe, mp4, result.pick.start_offset_s, result.pick.end_offset_s)  # cachad
            save_words(path, words, cfg.caption, reframe, path, hook=hook_span(result.pick))
    return paths


def _whole_transcript(settings: Settings, cfg, profile: Profile, transcript: Transcript, candidates: list,
                      context: str, video_end_s: float) -> list[PickResult] | None:
    """Valet med hela transkriptet när KLIPP_SELECTION=full och Claude väljer, annars None."""
    if (settings.selection, cfg.clip.select, cfg.llm.provider) != ("full", "llm", "anthropic"):
        return None  # dagens val, snabbläget utan Claude eller en annan modell än Claude
    from . import hela_transkriptet  # här: chat importerar pipeline, och hela_transkriptet importerar chat

    return hela_transkriptet.select_full(transcript, candidates, Brain(settings, budget_from_settings(settings)),
                                         context, cfg, max_clips=profile.max_candidates, video_end_s=video_end_s)


def _twitch_ids(vod_id: str, channel: str, secrets) -> tuple[str, str]:
    """Kanalens id och VOD:ens start. clipsmith behöver båda för att hämta tittarnas klipp (+100).
    Utan nycklar, eller när Twitch inte svarar, går körningen ändå, men utan tittarklipp."""
    if not (secrets.twitch_client_id and secrets.twitch_client_secret):
        log.warning("Twitch-nycklarna saknas: tittarnas klipp räknas inte i körningen för %s", vod_id)
        return "", ""
    try:
        with TwitchClient(secrets.twitch_client_id, secrets.twitch_client_secret) as client:
            user_id = client.get_user_id(channel)
        created_at = vod_facts(vod_id).get("created_at") or ""
    except Exception as error:  # nätverk eller nycklar: körningen går vidare utan tittarklipp
        log.warning("Twitch svarade inte (%s): tittarnas klipp räknas inte för %s", type(error).__name__, vod_id)
        return "", ""
    return user_id, created_at


def _channel(cfg, profile: Profile, meta: dict, vod_id: str = "") -> str:
    """Kanalen som körningen gäller. General: videons kanal. En VOD ger kanalens login från Twitch (vod_facts,
    oftast redan i cachen sedan körningen startade). Annars, eller när Twitch inte svarar: namnet i körningen."""
    if is_general(profile.name):
        login = ""
        if vod_id.isdigit():
            try:
                login = vod_facts(vod_id).get("channel") or ""
            except Exception as error:  # nätverk: namnet i körningen duger
                log.warning("Twitch svarade inte (%s): kanalens namn används för %s", type(error).__name__, vod_id)
        if login or meta.get("channel_name"):
            return login or meta["channel_name"]
    return cfg.channels[0] if cfg.channels else profile.streamer.lower()


def _with_memory(focus: str, profile: Profile, settings: Settings) -> str:
    """Körningens focus, viral-grunden (campaign/grund.py), smaken från virala klipp (campaign/taste.py),
    smakfilen (campaign/smak.py) och sist minnet om kampanjens tidigare klipp (campaign/memory.py).
    Kampanjens smak vinner när den säger emot grunden (beslut 20 i planen för fas 2)."""
    from . import grund
    from .taste import taste_text

    base = grund.prompt_text(profile, settings.data_dir)
    style = load_taste(profile.style, settings.root)
    taste = taste_text(profile, settings.data_dir)
    memory = selection_memory(ClipLog(settings.data_dir / "klipp.db"), profile.name, profile.min_views or 2000)
    parts = (
        focus.strip(),
        base,
        WINS if base and (taste or style) else "",  # bara när det finns en smak som kan säga emot
        taste,
        f"What makes clips in this style spread:\n{style}" if style else "",
        memory,
    )
    return "\n\n".join(part for part in parts if part)


def make_clips(
    vod_id: str,
    profile: Profile,
    settings: Settings,
    *,
    game: str | None,
    emit: Emit,
    start_s: float = 0.0,
    end_s: float = 0.0,
    focus: str = "",
    min_s: int | None = None,
    max_s: int | None = None,
    run_id: int | None = None,
    local: bool = False,
    url: str = "",
    mode: str = "klipp",
    query: str = "",
):
    """Hela kedjan för en VOD. mode ogonblick: stannar efter Claudes urval och sparar valen som ögonblick
    (campaign/moments.py), utan att klippa. mode sok: söker efter query (campaign/search.py) i stället för
    urvalet, utan repliker och utan att klippa. local: en egen fil som redan ligger i work/<id>/, utan Twitch. url: en länk till
    en video var som helst; den hämtas till work/<id>/ och går sedan samma väg som en egen fil. Returnerar clipsmiths inställningar, som behövs efteråt, och en förklaring
    när körningen inte gav några nya klipp (annars None).

    Körningens råklipp och val hamnar i out/<vod>/run_<id>/, så att två körningar på samma VOD inte blandas.
    Utan run_id hamnar de direkt i out/<vod>/, som före mapparna per körning.

    Avbryter Robin körningen (cancel) kastas RunCancelled vid nästa steg, före nästa anrop till Claude eller
    före nästa klipp. En halv nedladdning tas bort.
    """
    def stop() -> None:
        _stop_if_cancelled(run_id)

    def report(stage: str, pct: float, message: str) -> None:
        stop()
        emit(stage, pct, message)

    cfg = clipsmith_config(profile, settings)
    bakgrunder.require(profile, settings.root)
    if min_s or max_s:  # körningens längd i en kopia, kampanjens fil ändras inte
        clip = cfg.clip.model_copy(update={"min_seconds": min_s or cfg.clip.min_seconds,
                                           "max_seconds": max_s or cfg.clip.max_seconds})
        cfg = cfg.model_copy(update={"clip": clip})
    meta = (ClipLog(settings.data_dir / "klipp.db").run(run_id) if run_id is not None else None) or {}
    channel = _channel(cfg, profile, meta, vod_id)
    title = meta.get("title") or vod_id  # VOD-fakta sparades när körningen startade
    duration = _duration(meta["duration_s"]) if meta.get("duration_s") else ""

    shown: set[int] = set()
    shown_mb: set[int] = set()

    def downloading(done: int, total: int) -> None:
        stop()  # vid varje del: med bild och ljud är procenten för den andra filen redan visade
        if total <= 0:  # okänd storlek, som en direktlänk utan längd: megabyte, en händelse per 50 MB
            if done // DOWNLOAD_STEP_BYTES not in shown_mb:
                shown_mb.add(done // DOWNLOAD_STEP_BYTES)
                emit("download", 5.0, f"Downloading: {done // 1_000_000} MB")
            return
        percent = round(100 * done / total)
        if percent not in shown:  # en händelse per procent, inte en per del (1 400 delar på 4 timmar)
            shown.add(percent)
            emit("download", 5.0 + percent / 10, f"Downloading: {percent} %")

    if local:
        report("download", 5.0, "Own file, nothing to download")  # steget blir klart, inte fel
        mp4 = cfg.work_dir.expanduser() / vod_id / f"{vod_id}.mp4"
    elif url:  # download_link tar bort det som hann hämtas när Robin avbryter
        report("download", 5.0, "Downloading the video from the link")
        mp4 = download_link(url, cfg.work_dir.expanduser(), vod_id, on_progress=downloading)
    else:
        report("download", 5.0, "Downloading the VOD")
        try:
            mp4 = download_vod(vod_id, cfg.work_dir.expanduser(), on_progress=downloading)
        except RunCancelled:  # twitch-dl är stoppad; delarna tas bort, så att ingen halv VOD blir kvar
            shutil.rmtree(cfg.work_dir.expanduser() / vod_id / "delar", ignore_errors=True)
            raise

    transcript = mp4.parent / "transcript.json"
    if not transcript.exists() and settings.engine == "local":
        model = settings.local_whisper_model
        report("transcribe", 15.0, loading_message(model))  # första gången laddas modellen ner
        transcribe_local(mp4, vod_id, transcript, cfg.transcribe, model=model, language=profile.language,
                         on_part=lambda n, total: report("transcribe", 15.0 + 25.0 * (n - 1) / total,
                                                         f"Transcribing locally with Whisper {model}, "
                                                         f"part {n} of {total}"))
    elif not transcript.exists():
        # Steget först, så att ett fel här syns på Transkriberar och inte på hämtningen.
        report("transcribe", 15.0, f"Transcribing with Opper ({settings.transcribe_model})")
        if not settings.opper_api_key:
            raise ValueError(OPPER_MISSING)
        budget = budget_from_settings(settings)
        budget.check()  # som cli.py: inget betalt anrop när ett tak är nått
        transcribe_vod(mp4, vod_id, transcript, post=opper_post(settings.opper_api_key),
                       model=settings.transcribe_model, language=profile.language,
                       on_part=lambda n, total: report("transcribe", 15.0 + 25.0 * (n - 1) / total,
                                                       f"Part {n} of {total}"),
                       budget=budget)

    own = local or bool(url)  # en egen fil eller en länk: ingen Twitch
    secrets = load_secrets()
    user_id, created_at = ("", "") if own else _twitch_ids(vod_id, channel, secrets)
    video_url = "" if own else f"https://www.twitch.tv/videos/{vod_id}"
    video = Video(id=vod_id, user_id=user_id, user_login=channel, title=title, created_at=created_at,
                  published_at="", url=video_url, duration=duration,
                  type="archive")
    # clipsmith hittar kandidaterna. Valet och klippningen görs här, med kampanjens format och språk.
    process_vod(
        video, cfg, secrets,
        skip_download=True,
        skip_transcribe=True,
        skip_chat=(mp4.parent / "chat.json").exists(),
        skip_select=True,
        on_stage=lambda stage, pct: report(stage, pct, ""),
        start_s=start_s,
        end_s=end_s,
    )
    stop()  # Avbryt under clipsmiths sista steg
    candidates = load_candidates(mp4.parent / "candidates.json")
    run_dir = settings.out_dir / vod_id
    if run_id is not None:
        run_dir /= f"run_{run_id}"
        # work/<vod>/candidates.json skrivs över av nästa körning; tidslinjen läser körningens kopia.
        run_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(mp4.parent / "candidates.json", run_dir / "candidates.json")
    if mode == "sok":  # före `if candidates:`: sökningen hittar också utan kandidater
        from . import search  # här: search importerar chat, som importerar pipeline

        assert run_id is not None  # läget sok startas bara från appen, med en körning

        report("select", 60.0, f"Searching for {query!r}")
        found = len(search.search_run(settings, run_id, query)["rows"])
        return cfg, f"{found} moment{'' if found == 1 else 's'} found for {query!r}. Choose the ones to clip."
    picks: list[PickResult] = []
    asked = 0
    if candidates:
        report("select", 60.0, "")
        transcript = Transcript.from_json((mp4.parent / "transcript.json").read_text(encoding="utf-8"))
        transcript.segments = [s for s in transcript.segments  # samma del av VOD:en som kandidaterna
                               if s.start >= start_s and (not end_s or s.start <= end_s)]
        fast = cfg.clip.select == "signals"  # snabbläget: inget anrop till Claude och ingen Claude-budget
        picker = None if fast else get_provider(cfg, secrets, video=mp4)
        if isinstance(picker, AnthropicProvider) and repliker.enabled():  # Haiku letar repliker när Claude väljer
            stop()  # inget anrop till Haiku efter Avbryt
            candidates = repliker.add_lines(candidates, transcript.segments, mp4.parent / "repliker.json",
                                            Brain(settings, budget_from_settings(settings)), cfg.clip.min_clip_gap_s,
                                            max_n=profile.max_candidates, pre_s=profile.window_before_s)
        # alla kandidater efter replikerna, med poängen; Claude ser topp max_candidates
        save_candidates(candidates, mp4.parent / "candidates.valda.json")

        asked_lock = threading.Lock()  # select_clips kör clip.parallel_picks anrop samtidigt

        def ask(*args):
            nonlocal asked
            stop()  # inget nytt anrop till Claude efter Avbryt
            with asked_lock:
                asked += 1
            return picker.pick(*args)

        def rank(*args):
            stop()
            return picker.rank(*args)

        context = build_stream_context(
            channel, title, duration, focus=_with_memory(focus, profile, settings), clip_range=(cfg.clip.min_seconds, cfg.clip.max_seconds),
            game=game or "", language=profile.language, formats=profile.formats, mode=cfg.clip.selection_mode,
            frame=cfg.reframe.mode,
        ) + examples_block(profile, settings)  # sist i det cachade blocket; smaken läses nu, ny om analysen hann klart
        # Filens längd: Claudes slut efter filens slut gav ett för kort klipp. Egen fil: exakt från ffprobe.
        video_end_s = probe(mp4)["duration"] if own else float(meta.get("duration_s") or 0)
        stop()  # inget anrop till Claude efter Avbryt
        on_pick: Callable[[PickResult], None] | None = None
        if mode == "ogonblick":  # varje godkänt val syns i ögonblickslistan direkt, medan Claude väljer vidare
            store = Moments(settings.data_dir / "klipp.db")
            chat_log = explain.load_chat(mp4.parent)
            rate = explain.chat_rate(chat_log)  # en gång per VOD

            def why(result: PickResult) -> list[str]:
                return explain.why(result.candidate, result.pick.start_offset_s, result.pick.end_offset_s,
                                   chat_log, rate=rate)

            # Avbryts körningen ligger de sparade valen kvar: de är riktiga val som Robin kan klippa ändå.
            def save_now(result: PickResult) -> None:
                # rubriken kontrolleras nu; efter valet är förslagen tomma, så klippet får inget anrop till
                stopped: RunCancelled | None = None
                try:
                    fraga.settle_picks([result], transcript, profile, settings, cfg, stop)
                except RunCancelled as error:  # valet sparas ändå, utan rubriken som inte hann kontrolleras
                    stopped, pick = error, result.pick
                    pick.headline, pick.headlines, pick.headline_warning = "", [], fraga.WARNING
                try:  # ett fel här får inte fälla valet: replace_auto sparar slutlistan ändå
                    store.add(run_id, vod_id, [result], transcript, whys=[why(result)])
                except Exception:
                    log.exception("Could not save a moment during the choice for run %s", run_id)
                if stopped:
                    raise stopped

            on_pick = save_now

        whole = _whole_transcript(settings, cfg, profile, transcript, candidates, context, video_end_s)
        if whole is not None:
            picks, asked = whole, len(candidates)
        else:  # dagens val, ett anrop per kandidat; också när transkriptet är för långt för ett anrop
            # kampanjens fönster före mitten (clip.window_before_s) under valet, sedan selector.py:s eget igen
            # Värdet gäller hela processen: clipsmiths egen POST /runs ska inte köras samtidigt (den har inte
            # _start_lock).
            window_pre_s, selector.WINDOW_PRE_S = selector.WINDOW_PRE_S, profile.window_before_s
            try:
                picks = select_clips(candidates, transcript,
                                     SimpleNamespace(pick=ask, rank=rank if getattr(picker, "rank", None) else None),
                                     context, cfg.clip, max_candidates=profile.max_candidates,
                                     video_end_s=video_end_s, on_pick=on_pick)
            finally:
                selector.WINDOW_PRE_S = window_pre_s
        berattelse.weak_start(picks, profile.cold_open)  # efter kalibreringen, för båda sätten att välja
        fraga.settle_picks(picks, transcript, profile, settings, cfg, stop)  # rubriken, när klippens tider är klara
        for result in picks:
            if result.pick.format not in profile.format_ids:
                result.pick.format = None  # ett id som kampanjen inte har blir inget format
        if not picks and mode == "ogonblick":
            store.replace_auto(run_id, vod_id, [], transcript)  # ett val under valet som föll bort efteråt
        if picks and mode == "ogonblick":  # Robin väljer själv i ögonblickslistan; inget klipps här
            # de slutliga valen, efter kalibreringen, i stället för de som sparades under valet
            found = len(store.replace_auto(run_id, vod_id, picks, transcript, [why(r) for r in picks]))
            run_dir.mkdir(parents=True, exist_ok=True)  # tidslinjen läser valen här, inte i work/<vod>/
            save_picks(picks, run_dir / "picks.json")
            return cfg, f"{found} moment{'' if found == 1 else 's'} found. Choose the ones to clip."
        if picks:
            report("clip", 85.0, "")
            cut_picks(mp4, transcript, picks, run_dir, cfg, settings.encoder)
    legacy = settings.out_dir / vod_id / "picks.json"
    if not legacy.exists() and (mp4.parent / "picks.json").exists() and any(legacy.parent.glob("clip_*.mp4")):
        shutil.copy(mp4.parent / "picks.json", legacy)  # gamla klipp i out/<vod>/ behåller sina val
    run_dir.mkdir(parents=True, exist_ok=True)
    for path in (run_dir / "picks.json", mp4.parent / "picks.json"):  # work/<vod>/: senaste körningen, för facit
        save_picks(picks, path)
    if not picks:
        return cfg, f"Claude chose none of {asked} candidates." if asked else "No candidates were found."
    chooser = "The signals" if cfg.clip.select == "signals" else "Claude"

    report("finish", 90.0, "Adding overlay, text and caption and checking the rules")
    results = finish(vod_id, profile, settings, game, run_id, stop)
    if not any("id" in result for result in results):
        reasons = ", ".join(dict.fromkeys(result["skipped"] for result in results if "skipped" in result))
        return cfg, f"No new clips. {chooser} chose {len(picks)}, but {reasons}."
    return cfg, None


def _duration(seconds: int) -> str:
    """13950 blir 3h52m30s, som i Twitchs API."""
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours}h{rest // 60}m{rest % 60}s"


def _learning_round(profile: Profile, settings: Settings) -> None:
    """Lärandets runda efter en ny smak (etapp 3). Ett fel loggas och stoppar aldrig körningen."""
    from . import larande

    try:
        larande.run_round(profile, settings)
    except Exception as error:
        log.warning("Lärandet för %s gick inte: %s: %s", profile.name, type(error).__name__, error)


def start_taste_refresh(profile: Profile, settings: Settings) -> threading.Thread | None:
    """Samla och analysera kampanjens virala klipp i bakgrunden när smaken saknas eller är äldre än 7 dagar
    (beslut 7). Körningen väntar inte: valet läser smakfilen när det börjar, ny om analysen hann klart under
    nedladdningen och transkriberingen, annars den gamla. Inget görs utan kampanj, i snabbläget (ingen Claude)
    eller när samma kampanj redan analyseras (taste.claim, samma lås som knappen Analyse). Utan Claude-nyckel
    görs inget, och efter ett misslyckat försök väntar nästa 24 timmar."""
    from . import taste

    if is_general(profile.name) or signals_mode(profile, settings) or \
            not taste.due(profile, settings.data_dir):
        return None
    brain = Brain(settings, budget_from_settings(settings))
    if not brain.available or not taste.claim(profile):
        return None

    def work() -> None:
        try:
            taste.refresh(profile, brain)
        except Exception as error:  # ett fel i insamlingen eller analysen stoppar aldrig körningen
            log.warning("Smaken för %s uppdaterades inte: %s: %s", profile.name, type(error).__name__, error)
            taste.mark_failed(profile, settings.data_dir)
        else:
            _learning_round(profile, settings)
        finally:
            taste.release(profile)
        try:  # efter smakens lås: grunden har ett eget lås per genre
            from . import larande

            larande.refresh_base(profile, settings)
        except Exception as error:
            log.warning("Grunden för %s uppdaterades inte: %s: %s", profile.name, type(error).__name__, error)

    context = contextvars.copy_context()  # kostnaden räknas på kampanjsessionens ram
    context.run(current_run_id.set, None)  # men inte på körningen: smaken hör till kampanjen
    thread = threading.Thread(target=context.run, args=(work,), name=f"smak-{profile.name}", daemon=True)
    try:
        thread.start()
    except BaseException:
        taste.release(profile)  # annars står kampanjen som upptagen tills appen startas om
        raise
    return thread


def _fail(db, run_id: int, error: BaseException) -> None:
    """Markera körningen som misslyckad, så att sidan slutar vänta. En avbruten körning får texten CANCELLED."""
    if isinstance(error, RunCancelled):
        log.info("kampanjkörning %d avbröts", run_id)
    else:
        log.error("kampanjkörning %d misslyckades", run_id, exc_info=error)
    try:
        db.rollback()  # ett fel vid commit lämnar sessionen trasig
        run = db.get(Run, run_id)
        if run:
            run.status = RunStatus.failed
            run.error = str(error) or type(error).__name__
            run.updated_at = datetime.now(UTC)
            db.commit()
    except Exception:
        log.exception("kunde inte spara att körning %d misslyckades", run_id)


def run_campaign_vod(
    run_id: int,
    vod_id: str,
    profile_name: str,
    game: str | None,
    settings: Settings,
    *,
    start_s: float = 0.0,
    end_s: float = 0.0,
    focus: str = "",
    min_s: int | None = None,
    max_s: int | None = None,
    app: Any = None,
    local: bool = False,
    url: str = "",
    mode: str = "klipp",
    query: str = "",
) -> None:
    """Bakgrundsjobb för POST /campaign/runs, och för python -m campaign local. Skriver förloppet som clipsmiths händelser."""
    db = get_session()
    _track(run_id)  # Avbryt på projektsidan
    try:
        profile = load_profile(profile_name, settings.profiles_dir)
        try:  # medan VOD:en laddas ner
            start_taste_refresh(profile, settings)
        except Exception:
            log.exception("Smaken för %s kunde inte börja uppdateras", profile_name)
        with run_scope(run_id):  # kostnaden per körning; smaken ovan hör till kampanjen
            cfg, why_none = make_clips(vod_id, profile, settings, game=game, start_s=start_s, end_s=end_s,
                                       focus=focus, min_s=min_s, max_s=max_s, run_id=run_id, local=local,
                                       url=url, mode=mode, query=query,
                                       emit=lambda stage, pct, msg: _emit(db, run_id, stage, pct, msg))
        if mode not in ("ogonblick", "sok"):  # work/<vod>/picks.json är då förra körningens
            _harvest_clips(db, run_id, vod_id, cfg)
        _emit(db, run_id, "done", 100.0, why_none or "Klart", status=RunStatus.done)
    except BaseException as error:  # SystemExit från kampanjlagret ska också synas i appen
        _fail(db, run_id, error)
        if not isinstance(error, Exception | SystemExit):
            raise
    finally:
        _untrack(run_id)
        db.close()
        if app is not None:
            app.state.active_run_id = None


# Varför finish_vod lät ett klipp vara, i ental och flertal, som Robin läser det på projektsidan.
SKIPPED_TEXT = {
    "already in the clip log": ("is already reviewed or posted", "are already reviewed or posted"),
    "you rejected the clip": ("is rejected", "are rejected"),
    "the same part of the VOD is already clipped": ("has a part of the VOD that is already clipped",
                                                    "have parts of the VOD that are already clipped"),
    "the clip changed in the meantime": ("changed while it was redone", "changed while they were redone"),
}


def finish_summary(results: list[dict]) -> str:
    """Vad Gör klippen kampanjklara igen gjorde. Blir körningens meddelande."""
    done = sum(1 for result in results if "id" in result)
    skipped = Counter(result["skipped"] for result in results if "skipped" in result)
    text = (f"{done} clip was redone." if done == 1 else f"{done} clips were redone.") if done else \
        "No clips were redone."
    if skipped:
        reasons = ", ".join(f"{count} {SKIPPED_TEXT.get(reason, (reason, reason))[count > 1]}"
                            for reason, count in skipped.most_common())
        untouched = sum(skipped.values())
        text += f" {untouched} clip{'' if untouched == 1 else 's'} {'was' if untouched == 1 else 'were'} not touched: {reasons}."
    return text


def finish_run(run_id: int, vod_id: str, profile_name: str, game: str | None, settings: Settings,
               app: Any = None) -> None:
    """Bakgrundsjobb för POST /campaign/runs/{id}/finish: gör klippen kampanjklara igen."""
    db = get_session()
    _track(run_id)
    try:
        _emit(db, run_id, "finish", 90.0, "Making the clips campaign-ready again")
        with run_scope(run_id):
            results = finish(vod_id, load_profile(profile_name, settings.profiles_dir), settings, game, run_id,
                             lambda: _stop_if_cancelled(run_id))
        _emit(db, run_id, "done", 100.0, finish_summary(results), status=RunStatus.done)
    except RunCancelled:  # klippen som hann göras om är hela och sparade; projektet är fortfarande klart
        _emit(db, run_id, "done", 100.0, "You cancelled. The clips that were redone in time are saved.", status=RunStatus.done)
    except BaseException as error:
        _fail(db, run_id, error)
        if not isinstance(error, Exception | SystemExit):
            raise
    finally:
        _untrack(run_id)
        db.close()
        if app is not None:
            app.state.active_run_id = None
