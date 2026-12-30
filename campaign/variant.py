"""Föreslå ny text: samma klipp på ett annat konto behöver en egen rubrik och caption (Content Rewards), och en ny
version kan behöva en egen hook (texten överst i bilden).

Claude via Brain, så att budgeten gäller. Captionen byggs av kampanjens mall (build_caption), så att taggraden,
must_include och hashtags följer kampanjens regler.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from clipsmith.llm.prompts import headline_rules

from . import editor, fraga
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .caption import build_caption, check_caption
from .cliplog import ClipLog
from .config import Settings
from .editor import _game
from .finish import hook_clean, hook_fits
from .media import probe
from .plattformstext import youtube_text
from .profile import Profile, load_profile
from .schedule import NAMES, Schedule, _norm
from .subtitles import load_words
from .versions import NEW_START_S, VersionError, hook_problem, hooks_used, pieces, plain_spaces

TRIES = 2  # ett svar som redan finns ger ett nytt försök, sedan 400
TITLE_MAX = 100  # YouTubes gräns; TikTok tar mer
SCHEMA = {"type": "object", "properties": {"title": {"type": "string", "description": "The new title, 3 to 10 words."}},
          "required": ["title"]}
SYSTEM = ("You write the title for a short vertical clip that is posted on several accounts. Each account needs its "
          "own wording for the same clip, so write a title that is clearly different from the ones already used, not "
          "the same words in another order. Stay true to what happens in the clip. Write 3 to 10 words in the "
          "language with code {language}. No hashtags, no @mentions, no quotes, no emojis, and never 'coming soon'.")
HOOK_SYSTEM = ("You write the hook: the text on a short vertical clip, shown while it plays. The same clip is posted "
               "on several accounts, so write three hooks, the best first, that are clearly different from the hooks "
               "already used, not the same words in another order. Stay true to what happens in the clip. "
               "Write them in the language with code {language}. No @mentions and no quotes around the hook. Rules for "
               "the hook:\n{rules}")
QUOTES = "\"“”„«»"


class VariantError(Exception):
    """Fel med svensk text och HTTP-status för webben."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _clean(text: object, limit: int) -> str:
    """Claudes text utan < >, utan ord som börjar med # eller @, och högst limit tecken."""
    return fraga.clean(text)[:limit].strip()


def _ask(brain: Brain, **kwargs: Any) -> dict:
    """Brain.ask med svenska fel: budgeten 400, nätverksfel och fel nyckel 502."""
    try:
        return brain.ask(**kwargs)
    except BudgetExceeded as error:
        raise VariantError(str(error)) from error
    except Exception as error:  # nätverksfel, fel nyckel m.m.
        raise VariantError("Claude did not answer. Try again in a while.", 502) from error


def _setup(settings: Settings, clip: dict) -> tuple[Profile, Brain]:
    """Klippets kampanj och Claude. En kampanj som inte går att läsa, eller ingen nyckel, ger 400."""
    try:
        profile = load_profile(clip["profile"], settings.profiles_dir)
    except SystemExit as error:
        raise VariantError("The campaign cannot be read.") from error
    brain = Brain(settings, budget_from_settings(settings))
    if not brain.available:
        raise VariantError("Claude key is missing. Add it under Settings.")
    return profile, brain


def _about(clip: dict, game: str | None) -> str:
    return f"Clip title: {clip['title']}\nWhy the clip was picked: {clip['reason'] or '-'}\nGame: {game or '-'}\n"


def _listed(texts: list[str]) -> str:
    return "\n".join(f"- {text}" for text in texts) or "- none yet"


def suggest(settings: Settings, clip: dict, platform: str, account: str) -> dict:
    """Ny rubrik och caption för klippet på kontot, olika texterna på klippets andra konton på plattformen."""
    profile, brain = _setup(settings, clip)
    uses = Schedule(settings)._uses(clip["id"], platform)
    uses.pop(account, None)
    taken = [text for use in uses.values() for text in use["texts"]]
    game = _game(ClipLog(settings.data_dir / "klipp.db"), clip)
    tried: list[str] = []
    for _ in range(TRIES):
        content = (f"{_about(clip, game)}Platform: {NAMES[platform][1]}\n"
                   f"Titles and captions already used for this clip:\n{_listed([*taken, *tried])}")
        answer = _ask(brain, purpose="variant", model=settings.review_model,
                      system=SYSTEM.format(language=profile.language), content=content, schema=SCHEMA, max_tokens=200)
        title = _clean(answer.get("title"), TITLE_MAX)
        caption = build_caption(title, profile, game)
        if title and not {_norm(title), _norm(caption)} & {_norm(text) for text in taken}:
            break
        tried.append(title)
    else:
        raise VariantError("Claude suggested a text that is already on another account. Try again.")
    problems = check_caption(caption, profile)
    if problems:
        raise VariantError(problems[0])
    return _texts({**clip, "title": title}, profile, platform, caption)


def _texts(clip: dict, profile: Profile, platform: str, caption: str) -> dict:
    """Svaret: rubrik, caption och YouTubes beskrivning. Med caption.title_hashtags samma regel som uppladdningen."""
    if platform == "youtube" and profile.caption_title_hashtags is not None:
        try:
            text = youtube_text(clip, profile, caption)
        except ValueError as error:
            raise VariantError(str(error)) from error
        return {"title": text["title"], "caption": caption, "description": text["description"]}
    return {"title": clip["title"], "caption": caption, "description": caption if platform == "youtube" else None}


def _hooks(answer: dict) -> list[dict]:
    """Förslagen med hooken i vanliga blanksteg (som make) och utan citattecken runt."""
    items = answer.get("headlines")
    return [{**o, "headline": plain_spaces(str(o.get("headline") or "")).strip(QUOTES).strip()}
            for o in (items if isinstance(items, list) else []) if isinstance(o, dict)]


def _new_hook(hook: str, taken: list[str], fits: Callable[[str], bool]) -> bool:
    """Hooken är inte tom, ryms i bilden (hook_problem med fits) och finns inte redan (samma jämförelse som schemat,
    _norm). Rubrikkontrollen och den öppna frågan kollas i fraga.headlines."""
    return (bool(hook_clean(hook)) and hook_problem(hook, fits) is None
            and _norm(hook) not in {_norm(text) for text in taken})


def _word_file(settings: Settings, clip: dict) -> tuple[Path | None, dict | None]:
    """Råklippet och ordfilen, som versions._ready läser den. Ordfilen är None när den saknas."""
    raw = editor.raw_path(clip, settings)
    return raw, load_words(raw, editor.source_path(raw)) if raw is not None and raw.is_file() else None


def clip_frame(settings: Settings, clip: dict) -> str:
    """Klippets bildläge ur ordfilen. Tomt när ordfilen saknas."""
    data = _word_file(settings, clip)[1]
    return data["reframe"]["mode"] if data else ""


def _heard(settings: Settings, clip: dict) -> tuple[list[dict] | None, float]:
    """Orden som sägs i klippet, i klippets tid, och klippets längd: mellan start och slut (trimningen i redigeraren,
    annars hela källan). (None, oändlig längd) när ordfilen saknas."""
    raw, data = _word_file(settings, clip)
    if raw is None or data is None:
        return None, float("inf")
    meta = editor.edit_meta(raw)
    start, end = (meta["in_s"], meta["out_s"]) if meta else (0.0, probe(editor.source_path(raw))["duration"])
    return fraga.clip_words((w for w in data["words"] if float(w["end"]) <= end), [(start, end)]), end - start


def _said(words: list[dict] | None, text: str) -> str:
    """Klippets text till Claude, eller att den saknas och att Claude då varken får citera eller hitta på."""
    if words is None:
        return ("The clip's transcript is missing. Do not quote any line, and claim nothing that the clip title and "
                "the reason above do not say.\n")
    return f"What is said in the clip, word for word:\n{text or '(nothing is said)'}\n"


def suggest_hook(settings: Settings, clip: dict) -> dict:
    """Ny hook för en ny version av klippet (originalet, om klippet är en version). Den ryms i bilden, skiljer sig
    från hookarna på originalet och dess versioner, och öppnar en fråga. Gör den inte det efter det nya försöket
    följer en varning med ("warning")."""
    log = ClipLog(settings.data_dir / "klipp.db")
    root = log.get(clip["version_of"]) if clip.get("version_of") else clip
    profile, brain = _setup(settings, root)
    taken = f"Hooks already used for this clip:\n{_listed(used := hooks_used(log, root))}"
    frame = clip_frame(settings, root)
    words, length = _heard(settings, root)
    rules = fraga.campaign_rules(profile, settings)
    fits = partial(hook_fits, profile, settings.root, frame=frame)  # stil, overlay, bildläge
    heard = fraga.Clip(words=words or [], length=length, mode=frame, language=profile.language,
                       fits=lambda hook: _new_hook(hook, used, fits), rules=f"{rules}\n{taken}")
    answer = _ask(brain, purpose="version_hook", model=settings.review_model,
                  system=HOOK_SYSTEM.format(language=profile.language, rules=headline_rules(frame))
                  + fraga.own_rules(rules),
                  content=f"{_about(root, _game(log, root))}{_said(words, heard.said)}{taken}", schema=fraga.SCHEMA,
                  max_tokens=500)
    found, warning = fraga.headlines(_hooks(answer), heard, brain, settings.review_model)
    if not found:
        raise VariantError("Claude suggested a hook that already exists, does not fit in the frame or breaks the "
                           "headline rules. Try again.")
    return {"hook": found[0], **({"warning": warning} if warning else {})}


MAX_CUTS = 2  # bitar i mitten som en variant tar bort
CUT_SCHEMA = {"type": "object", "properties": {
    "start": {"type": "number", "description": "Where the variant starts, in seconds, like the word times."},
    "end": {"type": "number", "description": "Where the variant ends, in seconds."},
    "cuts": {"type": "array", "maxItems": MAX_CUTS, "description": "At most 2 parts in the middle to remove, each "
             "[from, to] in seconds. Empty when nothing is removed.",
             "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
    "headlines": fraga.OPTIONS,
    "title": {"type": "string", "description": "The new title, 3 to 10 words."}},
    "required": ["start", "end", "cuts", "headlines", "title"]}
CUT_SYSTEM = ("You make a variant of a short vertical clip. The platforms refuse reused edits, so the variant needs its "
              "own start, its own end and may remove at most 2 dull parts in the middle. Start and end must differ by "
              "at least {new:g} seconds from the original and from the other variants at the start or the end. Keep "
              "the moment that makes the clip worth watching. The variant must be {min:g} to {max:g} seconds long "
              "after the removed parts. Use the word times. Also write three new hooks in headlines (the "
              "text shown while it plays), the best first, and a new title, all different from the ones already used, in "
              "the language with code {language}. The answer to each hook must be heard in the "
              "variant. No hashtags, no @mentions, no quotes around the hooks. Rules for the hooks:\n{rules}")


def _differs(start: float, end: float, taken: list[tuple[float, float]]) -> bool:
    """Start eller slut flyttat minst NEW_START_S från varje snitt i familjen."""
    return all(abs(start - a) >= NEW_START_S - 1e-6 or abs(end - b) >= NEW_START_S - 1e-6 for a, b in taken)


def _inside(start: float, end: float, cuts: list[list[float]]) -> bool:
    """Bitarna ligger i ordning inne i snittet och går inte in i varandra."""
    bounds = [start, *(x for cut in cuts for x in cut), end]
    return all(a < b for a, b in zip(bounds, bounds[1:], strict=False))


def _length(start: float, end: float, cuts: list[list[float]], keep: list[list[float]] | None) -> float:
    """Variantens längd: bitarna som blir kvar (versions.pieces), med originalets bitar (keep)."""
    return sum(b - a for a, b in pieces(start, end, cuts, keep) or [[start, end]])


def _checked(answer: dict, profile: Profile, taken: list[tuple[float, float]], duration: float,
             keep: list[list[float]] | None = None) -> dict | None:
    """Claudes snitt, eller None när det inte går: utanför råklippet, fel längd, fler än MAX_CUTS bitar, bitar
    utanför snittet eller som går in i varandra, eller samma som originalet eller ett syskon. keep: originalets
    bitar, när det har flera; längden räknas bara inom dem."""
    try:
        start, end = round(float(answer["start"]), 2), round(float(answer["end"]), 2)
        cuts = sorted([round(float(a), 2), round(float(b), 2)] for a, b in answer.get("cuts") or [])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= start < end <= duration) or len(cuts) > MAX_CUTS or not _differs(start, end, taken):
        return None
    if not _inside(start, end, cuts):
        return None
    if not profile.min_seconds <= _length(start, end, cuts, keep) <= profile.max_seconds:
        return None
    return {"start": start, "end": end, "cuts": cuts}


def _own_cut(profile: Profile, taken: list[tuple[float, float]], duration: float,
             keep: list[list[float]] | None = None) -> dict:
    """Ett enkelt eget snitt utan Claude: originalets start och slut flyttade i steg om NEW_START_S, inom råklippet
    och kampanjens längd, olika originalet och syskonen. Inget går: VersionError."""
    a, b = taken[0]
    for step in range(1, 21):
        d = step * NEW_START_S
        for s, e in ((a + d, b), (a, b - d), (a - d, b), (a, b + d), (a + d, b + d), (a - d, b - d)):
            s, e = round(max(0.0, s), 2), round(min(duration, e), 2)
            if s < e and profile.min_seconds <= _length(s, e, [], keep) <= profile.max_seconds and _differs(s, e, taken):
                return {"start": s, "end": e, "cuts": []}
    raise VersionError("No new start and end fit in the raw clip. The clip cannot get another variant.")


def suggest_cut(settings: Settings, profile: Profile, words: list[dict], original: tuple[float, float],
                siblings: list[tuple[float, float]], duration: float, about: str = "", hooks: list[str] | None = None,
                fits: Callable[[str], bool] | None = None, keep: list[list[float]] | None = None,
                frame: str = "") -> dict:
    """Variantens snitt från Haiku: {start, end, cuts, hook, hook_warning, title}, i källans tid som orden. Svaret
    kontrolleras i kod. Ett dåligt svar, eller ingen Claude, ger ett enkelt eget snitt (_own_cut) i stället för ett
    fel. hook och title är None när de saknas eller inte går att använda (fits: hook_fits med klippets bildläge, frame)."""
    taken = [original, *siblings]
    hooks = hooks or []
    rules = fraga.campaign_rules(profile, settings)
    brain = Brain(settings, budget_from_settings(settings))
    answer: dict = {}
    if brain.available:
        listed = "\n".join(f"{float(w['start']):.2f}-{float(w['end']):.2f} {w['word']}" for w in words)
        content = (f"{about}Raw clip length: {duration:.2f} s\nThe original: {original[0]:.2f}-{original[1]:.2f} s\n"
                   f"Other variants:\n{_listed([f'{a:.2f}-{b:.2f} s' for a, b in siblings])}\n"
                   f"Hooks already used:\n{_listed(hooks)}\nWords with times:\n{listed}")
        system = CUT_SYSTEM.format(new=NEW_START_S, min=profile.min_seconds, max=profile.max_seconds,
                                   language=profile.language, rules=headline_rules(frame)) + fraga.own_rules(rules)
        try:
            answer = brain.ask(purpose="variant_cut", model=settings.review_model, system=system, content=content,
                               schema=CUT_SCHEMA, max_tokens=800)
        except Exception:  # budget, nätverk, fel nyckel: ett eget snitt i stället
            answer = {}
    cut = _checked(answer, profile, taken, duration, keep) or _own_cut(profile, taken, duration, keep)
    kept = pieces(cut["start"], cut["end"], cut["cuts"], keep) or [[cut["start"], cut["end"]]]
    clip = fraga.Clip(words=fraga.clip_words(words, kept), length=sum(b - a for a, b in kept), mode=frame,
                      language=profile.language, fits=lambda text: bool(fits) and _new_hook(text, hooks, fits),
                      rules=f"{rules}\nHooks already used for this clip:\n{_listed(hooks)}")
    # utan svar eller utan text i bilden finns inget att fråga om igen
    found, warning = fraga.headlines(_hooks(answer), clip, brain if answer and fits else None,
                                     settings.review_model)
    # inget förslag går att använda: None ger originalets hook, som varningen inte gäller
    return {**cut, "hook": found[0] if found else None, "hook_warning": warning if found else "",
            "title": _clean(answer.get("title"), TITLE_MAX) or None}
