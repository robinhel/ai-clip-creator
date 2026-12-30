"""Rubriken (texten i bilden) öppnar en fråga som bara klippet svarar på.

Claude ger flera förslag, vilken fråga varje förslag öppnar och svaret som ett citat. Koden letar upp citatet i
klippet och tar det första förslaget som klarar kontrollen. Klarar inget den görs ett nytt försök, högst ett. Fäller det också: den bästa sanna rubriken är
kvar, med en varning. Används av urvalet, editorns förslag, efterlikna och varianterna.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial

from clipsmith.llm.prompts import headline_rules

from .brain import Brain
from .budget import budget_from_settings
from .config import Settings
from .finish import hook_fits
from .profile import Profile
from .rubrik import headline_problems

log = logging.getLogger(__name__)

ANSWER_AFTER_S = 1.0  # kommer svaret i första sekunden är frågan för svag
MAX_TOKENS = 2000  # Sonnet 5.5 tänker först; svaret är cirka 120 tokens
WARNING = "The headline may not open a question that the clip answers. Check it, or write your own."
OPTIONS = {"type": "array", "maxItems": 3, "description": "Three different headlines, the best first.", "items": {
    "type": "object", "required": ["question", "answer", "headline"], "properties": {
        "question": {"type": "string", "description": "First pick a question the clip answers, at most 10 words."},
        "answer": {"type": "string", "description": "The words in the clip that give the answer, at most 8, copied "
                                                    "exactly from the transcript."},
        "headline": {"type": "string", "description": "The short line shown on screen: it opens the question and "
                                                      "hides the answer."}}}}
SCHEMA = {"type": "object", "properties": {"headlines": OPTIONS}, "required": ["headlines"]}
SYSTEM = ("You write the headline: the text shown on a short vertical clip while it plays. Write it in the language "
          "with code {language}. Give three different headlines, the best first. Follow these rules:\n{rules}")


@dataclass
class Clip:
    """Det rubriken kontrolleras mot. words: {"start", "text"} i sekunder från klippets början. mode: bildläget.
    fits: ryms texten i bilden och får den användas? rules: det som går före de vanliga reglerna, t.ex. kampanjens."""

    words: list[dict]
    length: float
    mode: str = ""
    language: str = "en"
    fits: Callable[[str], bool] = lambda text: True
    rules: str = ""

    @property
    def said(self) -> str:
        return " ".join(w["text"] for w in self.words)


def clip_time(t: float, pieces: Iterable[Iterable[float]]) -> float | None:
    """Källans tid t räknad från klippets början, när klippet är bitarna pieces. None utanför dem."""
    at = 0.0
    for a, b in pieces:
        if a <= t <= b:
            return round(at + t - a, 3)
        at += b - a
    return None


def clip_words(words: Iterable[dict], pieces: list) -> list[dict]:
    """Källans ord ({"start", "word"}) som hörs i klippet, i klippets tid."""
    placed = ((clip_time(float(w["start"]), pieces), str(w["word"]).strip()) for w in words)
    return [{"start": start, "text": text} for start, text in placed if start is not None and text]


def clean(text: object) -> str:
    """Claudes text med vanliga blanksteg, utan < > och utan ord som börjar med # eller @."""
    words = str(text or "").replace("<", "").replace(">", "").split()
    return " ".join(w for w in words if not w.startswith(("#", "@")))


def _bare(text: object) -> str:
    """Bara bokstäver och siffror, små: "Seventy-two" och "seventy two" blir samma."""
    return "".join(c for c in str(text or "").casefold() if c.isalnum())


def said_at(quote: object, words: list[dict]) -> float | None:
    """Sekunden där citatet börjar första gången det sägs, hela ord i följd. None när det inte sägs."""
    wanted, spoken = _bare(quote), [(w["start"], bare) for w in words if (bare := _bare(w["text"]))]
    for i, (start, _) in enumerate(spoken):
        heard = ""
        for _, word in spoken[i:]:
            heard += word
            if heard == wanted:
                return start
            if not wanted.startswith(heard):
                break
    return None


def _options(answer: object) -> list[dict]:
    """Förslagen ur svaret med ren rubrik. Det som inte är ett förslag tas bort."""
    items = [o for o in answer if isinstance(o, dict)] if isinstance(answer, list) else []
    return [{**o, "headline": clean(o.get("headline"))} for o in items]


def _untrue(option: dict, clip: Clip) -> list[str]:
    """Felen som gör att rubriken aldrig får användas, också när ingen fråga öppnas."""
    text = option["headline"]
    found = headline_problems(text, clip.said, (), clip.mode)
    return found if clip.fits(text) else [*found, "does not fit in the picture or is already used"]


def _closed(option: dict, clip: Clip) -> list[str]:
    """Varför rubriken inte öppnar en fråga som klippet svarar på."""
    if not str(option.get("question") or "").strip():
        return ["no question"]
    if not clip.words:  # inget sägs: då finns inget att citera
        return []
    at = said_at(option.get("answer"), clip.words)
    if at is None:
        return ["the answer is not said in the clip, word for word"]
    if not ANSWER_AFTER_S < at <= clip.length:
        return ["the answer is in the first second or outside the clip"]
    return []


def _split(options: list[dict], clip: Clip) -> tuple[list[str], list[str], list[str]]:
    """Rubrikerna som öppnar en fråga, de som bara är sanna, och en rad per fel till det nya försöket."""
    good, true, why = [], [], []
    for option in options:
        untrue, closed = _untrue(option, clip), _closed(option, clip)
        if not untrue:
            (true if closed else good).append(option["headline"])
        if untrue or closed:
            why.append(f"- {option['headline']}: {'; '.join([*untrue, *closed])}")
    return list(dict.fromkeys(good)), list(dict.fromkeys(true)), why


def own_rules(rules: str) -> str:
    """Klippets eller kampanjens egna regler sist i systemtexten. Tomt utan regler."""
    return f"\nThis goes before the rules above:\n{rules.strip()}" if rules.strip() else ""


def system(clip: Clip) -> str:
    return SYSTEM.format(language=clip.language, rules=headline_rules(clip.mode)) + own_rules(clip.rules)


def campaign_rules(profile: Profile, settings: Settings) -> str:
    """Kampanjens instruktioner till Claude, med dess regler om rubriker. Tomt när kampanjens config saknas."""
    from .pipeline import clipsmith_config  # här: pipeline importerar fraga

    try:
        return clipsmith_config(profile, settings).llm.instructions
    except ValueError:
        return ""


def _again(clip: Clip, brain: Brain | None, model: str, why: list[str]) -> list[dict]:
    """Det enda nya försöket. Ingen Claude eller ett fel (budget, nätverk, trasigt svar) ger inga förslag: klippet görs ändå."""
    if brain is None or not brain.available:
        return []
    content = (f"The clip is {clip.length:.1f} s. What is said in it, word for word:\n"
               f"{clip.said or '(nothing is said)'}\n\nThese headlines were turned down:\n{chr(10).join(why) or '-'}")
    try:
        answer = brain.ask(purpose="headline_question", model=model, system=system(clip), content=content, schema=SCHEMA,
                           max_tokens=MAX_TOKENS, force_tool=False)  # Sonnet 5.5 tar inget tvingat verktyg
        return _options(answer.get("headlines"))
    except Exception as error:  # noqa: BLE001
        log.warning("Inget nytt försök på rubriken: %s", error)
        return []


def headlines(options: object, clip: Clip, brain: Brain | None, model: str) -> tuple[list[str], str]:
    """(rubrikerna som öppnar en fråga, "") med den bästa först. Klarar ingen kontrollen, inte heller efter det nya
    försöket: (de sanna rubrikerna, WARNING). Listan kan då vara tom."""
    good, true, why = _split(_options(options), clip)
    if not good:
        good, more, _ = _split(_again(clip, brain, model, why), clip)
        true = list(dict.fromkeys([*true, *more]))  # det nya försöket kan ge samma rubrik igen
    return (good, "") if good else (true, WARNING)


def settle_picks(picks: list, transcript, profile: Profile, settings: Settings, cfg,
                 stop: Callable[[], None] = lambda: None) -> None:
    """Väljer rubriken för varje valt klipp i en körning, efter att klippens tider är klara. Gamla svar utan
    förslag, och kampanjer som inte visar rubriken, lämnas som de är. stop kastar när Robin har avbrutit."""
    if not profile.hook_text:
        return
    brain, mode = Brain(settings, budget_from_settings(settings)), cfg.reframe.mode
    words = [{"start": w.start, "word": w.word} for seg in transcript.segments for w in seg.words or []]
    for pick in (result.pick for result in picks if result.pick.headlines):
        stop()
        span = [(pick.start_offset_s, pick.end_offset_s)]
        clip = Clip(words=clip_words(words, span), length=pick.duration_s, mode=mode, language=profile.language,
                    fits=partial(hook_fits, profile, settings.root, frame=mode), rules=cfg.llm.instructions)
        found, pick.headline_warning = headlines(pick.headlines, clip, brain, cfg.llm.model_anthropic)
        pick.headline, pick.headlines = found[0] if found else "", []
