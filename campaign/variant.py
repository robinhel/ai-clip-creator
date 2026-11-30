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

from clipsmith.llm.prompts import HEADLINE_RULES

from . import editor
from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .caption import build_caption, check_caption
from .cliplog import ClipLog
from .config import Settings
from .editor import _game
from .finish import hook_fits
from .profile import Profile, load_profile
from .rubrik import headline_problems
from .schedule import NAMES, Schedule, _norm
from .subtitles import load_words
from .versions import hook_problem, hooks_used, plain_spaces

TRIES = 2  # ett svar som redan finns ger ett nytt försök, sedan 400
TITLE_MAX = 100  # YouTubes gräns; TikTok tar mer
SCHEMA = {"type": "object", "properties": {"title": {"type": "string", "description": "The new title, 3 to 10 words."}},
          "required": ["title"]}
SYSTEM = ("You write the title for a short vertical clip that is posted on several accounts. Each account needs its "
          "own wording for the same clip, so write a title that is clearly different from the ones already used, not "
          "the same words in another order. Stay true to what happens in the clip. Write 3 to 10 words in the "
          "language with code {language}. No hashtags, no @mentions, no quotes, no emojis, and never 'coming soon'.")
HOOK_SCHEMA = {"type": "object", "properties": {"hook": {"type": "string", "description": "The new hook, at most "
                                                         "40 characters."}}, "required": ["hook"]}
HOOK_SYSTEM = ("You write the hook: the text at the top of a short vertical clip, shown while it plays. The same clip "
               "is posted on several accounts, so write a hook that is clearly different from the hooks already used, "
               "not the same words in another order. Stay true to what happens in the clip. Write it in the language "
               "with code {language}. No @mentions and no quotes around the hook. Rules for the hook:\n"
               + HEADLINE_RULES)
QUOTES = "\"“”„«»"


class VariantError(Exception):
    """Fel med svensk text och HTTP-status för webben."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _clean(text: object, limit: int) -> str:
    """Claudes text utan < >, utan ord som börjar med # eller @, och högst limit tecken."""
    words = str(text or "").replace("<", "").replace(">", "").split()
    return " ".join(w for w in words if not w.startswith(("#", "@")))[:limit].strip()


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
    return {"title": title, "caption": caption, "description": caption if platform == "youtube" else None}


def _clean_hook(answer: dict) -> str:
    """Hooken rensad som en rubrik, med vanliga blanksteg (som make) och utan citattecken runt."""
    return _clean(plain_spaces(str(answer.get("hook") or "")).strip(QUOTES), TITLE_MAX).strip(QUOTES).strip()


def _new_hook(hook: str, taken: list[str], fits: Callable[[str], bool], clip_text: str = "") -> bool:
    """Hooken är inte tom, ryms i bilden (hook_problem med fits), följer rubrikkontrollen (headline_problems mot
    det som sägs i klippet) och finns inte redan (samma jämförelse som schemat, _norm)."""
    return (bool(hook) and hook_problem(hook, fits) is None and not headline_problems(hook, clip_text, ())
            and _norm(hook) not in {_norm(text) for text in taken})


def _word_file(settings: Settings, clip: dict) -> tuple[Path | None, dict | None]:
    """Råklippet och ordfilen, som versions._ready läser den. Ordfilen är None när den saknas."""
    raw = editor.raw_path(clip, settings)
    return raw, load_words(raw, editor.source_path(raw)) if raw is not None and raw.is_file() else None


def _frame(settings: Settings, clip: dict) -> str:
    """Klippets bildläge ur ordfilen. Tomt när ordfilen saknas."""
    data = _word_file(settings, clip)[1]
    return data["reframe"]["mode"] if data else ""


def _clip_text(settings: Settings, clip: dict) -> str | None:
    """Det som sägs i klippet: orden i ordfilen mellan klippets start och slut (trimningen i redigeraren, annars
    hela källan). None när ordfilen saknas."""
    raw, data = _word_file(settings, clip)
    if raw is None or data is None:
        return None
    meta = editor.edit_meta(raw) or {}
    start, end = float(meta.get("in_s", 0.0)), float(meta.get("out_s", float("inf")))
    return " ".join(str(w["word"]) for w in data["words"] if start <= float(w["start"]) and float(w["end"]) <= end)


def _said(text: str | None) -> str:
    """Klippets text till Claude, eller att den saknas och att Claude då varken får citera eller hitta på."""
    if text is None:
        return ("The clip's transcript is missing. Do not quote any line, and claim nothing that the clip title and "
                "the reason above do not say.\n")
    return f"What is said in the clip, word for word:\n{text or '(nothing is said)'}\n"


def suggest_hook(settings: Settings, clip: dict) -> dict:
    """Ny hook för en ny version av klippet (originalet, om klippet är en version). Den ryms i bilden och skiljer sig
    från hookarna på originalet och dess versioner."""
    log = ClipLog(settings.data_dir / "klipp.db")
    root = log.get(clip["version_of"]) if clip.get("version_of") else clip
    profile, brain = _setup(settings, root)
    taken = hooks_used(log, root)
    game = _game(log, root)
    frame = _frame(settings, root)
    text = _clip_text(settings, root)
    tried: list[str] = []
    for _ in range(TRIES):
        content = (f"{_about(root, game)}{_said(text)}"
                   f"Hooks already used for this clip:\n{_listed([*taken, *tried])}")
        answer = _ask(brain, purpose="version_hook", model=settings.review_model,
                      system=HOOK_SYSTEM.format(language=profile.language), content=content, schema=HOOK_SCHEMA,
                      max_tokens=150)
        hook = _clean_hook(answer)
        fits = partial(hook_fits, profile, settings.root, frame=frame)  # stil, overlay, bildläge
        if _new_hook(hook, taken, fits, text or ""):
            return {"hook": hook}
        tried.append(hook)
    raise VariantError("Claude suggested a hook that already exists, does not fit in the frame or breaks the headline "
                       "rules. Try again.")
