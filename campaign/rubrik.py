"""Rubriktestet: är de nya rubrikerna (texten överst i bilden) bättre än de gamla?

Utan --live kontrolleras varje rubrik med headline_problems, utan Claude. Med --live skriver Claude en ny rubrik per
klipp med HEADLINE_RULES, och Haiku betygsätter varje rubrik för stop, gap och truth. Alla anrop går via Brain och
budgeten.

    python -m campaign.rubrik facit/rubriker-lauren.json [--live] [--profile <namn>]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .config import load_settings

MIN_WORDS = 3
MAX_WORDS = 7
MAX_CHARS = 40
MAX_EMOJI = 2
BAIT = ("wait for it", "watch till the end", "agree or disagree", "part 2", "follow for")
# "…", “…”, ”…”, „…“ (eller „…”), «…» och ‘…’. ’ inne i ett ord (don’t) avslutar inte ett ‘…’-citat.
QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”|”([^”]+)”|„([^“”]+)[“”]|«([^»]+)»|‘(.+?)’(?!\w)')
_EMOJI = "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff]"
# En emoji med sin variant (U+FE0F), hudton eller ZWJ-sammansättning räknas som en.
EMOJI = re.compile(rf"{_EMOJI}(?:[\ufe0f\U0001f3fb-\U0001f3ff]|\u200d{_EMOJI})*")
PURPOSE = "headline_test"
SCORES = ("stop", "gap", "truth")
HEADLINE_SCHEMA = {
    "type": "object",
    "properties": {"headline": {"type": "string"}},
    "required": ["headline"],
}
SCORE_SCHEMA = {
    "type": "object",
    "properties": {key: {"type": "integer", "minimum": 0, "maximum": 10} for key in SCORES},
    "required": list(SCORES),
}
WRITE_SYSTEM = (
    "You write the headline: the text at the top of a short vertical clip, shown while it plays. "
    "Write it in the language with code {language}. Follow these rules:\n{rules}\n"
    "Never use these words, the overlay already shows them: {avoid}."
)
SCORE_SYSTEM = (
    "You rate the headline of a short vertical clip, each from 0 to 10. stop: would a stranger scrolling "
    "past stop for it? gap: does it open a question that the clip then closes? truth: is every claim in it "
    "seen or said in the clip text? A claim that is not in the text gives a low truth."
)


def _plain(text: str) -> str:
    """Gemener, utan skiljetecken och med ett blanksteg mellan orden."""
    return " ".join(re.sub(r"[^\w\s]", "", text.lower()).split())


def _has(text: str, phrase: str) -> bool:
    """phrase finns i text som hela ord, utan skiftläge och med valfria blanksteg mellan orden."""
    words = r"\s+".join(re.escape(word) for word in phrase.split())
    return re.search(rf"(?<!\w){words}(?!\w)", text, re.IGNORECASE) is not None


def headline_problems(headline: str, clip_text: str, avoid: Iterable[str] = ()) -> list[str]:
    """En kort engelsk text per fel i rubriken. Tom lista = inga fel.

    Kontrollen ser exakt det här:
    - längd: MIN_WORDS–MAX_WORDS ord och högst MAX_CHARS tecken. Emoji och ord utan bokstäver eller siffror är
      inga ord.
    - citat inom citattecken ("…", “…”, ”…”, „…“, «…» eller ‘…’): de ska sägas ordagrant i clip_text, utan
      skiftläge och skiljetecken och som hela ord.
    - orden i avoid (det som overlayn redan visar), som hela ord och utan skiftläge.
    - bete i BAIT, som hela ord och utan skiftläge.
    - hashtag (#) och fler än MAX_EMOJI emoji.

    Den kan inte avgöra om ett påstående utan citattecken är sant, eller om en replik utan citattecken sägs i
    klippet.
    """
    problems = []
    words = len([w for w in EMOJI.sub(" ", headline).split() if re.search(r"\w", w)])
    if words > MAX_WORDS or len(headline) > MAX_CHARS:
        problems.append(
            f"too long: {words} words, {len(headline)} characters (at most {MAX_WORDS} and {MAX_CHARS})"
        )
    if words < MIN_WORDS:
        problems.append(f"too short: {words} words (at least {MIN_WORDS})")
    said = f" {_plain(clip_text)} "
    for match in QUOTED.finditer(headline):
        quote = next(group for group in match.groups() if group)
        if f" {_plain(quote)} " not in said:
            problems.append(f"the quote is not said in the clip: {quote.strip()}")
    problems += [
        f"uses a word the overlay already shows: {word}" for word in avoid if _has(headline, word)
    ]
    problems += [f"bait: {phrase}" for phrase in BAIT if _has(headline, phrase)]
    if "#" in headline:
        problems.append("hashtag")
    emoji = len(EMOJI.findall(headline))
    if emoji > MAX_EMOJI:
        problems.append(f"too many emoji: {emoji} (at most {MAX_EMOJI})")
    return problems


def load_facit(path: str | Path) -> dict:
    """Facit-filen: {"avoid": [...], "clips": [{"id", "title", "old", "new": [...], "text"}, ...]}."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def count_problems(data: dict) -> dict:
    """Antal fel för gamla och nya rubriker, och gamla rubriker som är kända lögner (said_outside)."""
    avoid = data.get("avoid", [])
    counts = {"old": 0, "new": 0, "old_lies": 0, "old_headlines": 0, "new_headlines": 0}
    for clip in data["clips"]:
        counts["old"] += len(headline_problems(clip["old"], clip["text"], avoid))
        counts["old_lies"] += bool(clip.get("said_outside"))
        counts["old_headlines"] += 1
        for headline in clip["new"]:
            counts["new"] += len(headline_problems(headline, clip["text"], avoid))
            counts["new_headlines"] += 1
    return counts


def _rows(headline: str, problems: list[str]) -> list[str]:
    return [f"    {headline}", *(f"      ! {problem}" for problem in problems)]


def offline_report(data: dict) -> str:
    """Tabellen per klipp: gammal rubrik, nya rubriker och felen, och sist antal fel gamla mot nya."""
    avoid = data.get("avoid", [])
    lines = []
    for clip in data["clips"]:
        lines += [f"#{clip['id']} {clip['title']}", "  old:"]
        lines += _rows(clip["old"], headline_problems(clip["old"], clip["text"], avoid))
        if clip.get("said_outside"):
            lines.append(
                "      ! known lie: said outside the clip (the check cannot see this without quotes)"
            )
        lines.append("  new:")
        for headline in clip["new"]:
            lines += _rows(headline, headline_problems(headline, clip["text"], avoid))
        lines.append("")
    c = count_problems(data)
    lines.append(
        f"Problems: old {c['old']} + {c['old_lies']} known lie in {c['old_headlines']} headlines, "
        f"new {c['new']} in {c['new_headlines']} headlines."
    )
    return "\n".join(lines)


def _clip_content(clip: dict) -> str:
    return (
        f"Clip title: {clip['title']}\nClip text (everything said in the clip):\n{clip['text']}\n"
    )


def _score(brain: Brain, model: str, clip: dict, headline: str) -> dict:
    answer = brain.ask(
        purpose=PURPOSE,
        model=model,
        system=SCORE_SYSTEM,
        schema=SCORE_SCHEMA,
        max_tokens=80,
        content=f"{_clip_content(clip)}Headline: {headline}",
    )
    return {key: float(answer.get(key) or 0) for key in SCORES}


def _mean(scores: list[dict]) -> str:
    if not scores:
        return "-"
    return "  ".join(f"{key} {sum(s[key] for s in scores) / len(scores):.1f}" for key in SCORES)


def live_report(data: dict, brain: Brain, model: str, language: str = "en") -> str:
    """Claude skriver en ny rubrik per klipp, och varje rubrik betygsätts. Kastar BudgetExceeded."""
    from clipsmith.llm.prompts import HEADLINE_RULES  # arbetare A lägger till reglerna samtidigt

    avoid = data.get("avoid", [])
    system = WRITE_SYSTEM.format(
        language=language, rules=HEADLINE_RULES, avoid=", ".join(avoid) or "-"
    )
    groups: dict[str, list[dict]] = {"old": [], "new": [], "claude": []}
    lines = []
    for clip in data["clips"]:
        answer = brain.ask(
            purpose=PURPOSE,
            model=model,
            system=system,
            schema=HEADLINE_SCHEMA,
            max_tokens=120,
            content=_clip_content(clip),
        )
        written = " ".join(str(answer.get("headline") or "").split())
        lines.append(f"#{clip['id']} {clip['title']}")
        for group, headline in [
            ("old", clip["old"]),
            *(("new", h) for h in clip["new"]),
            ("claude", written),
        ]:
            score = _score(brain, model, clip, headline)
            groups[group].append(score)
            problems = headline_problems(headline, clip["text"], avoid)
            lines.append(f"  {group:6} {_mean([score])}  {headline}")
            lines += [f"           ! {problem}" for problem in problems]
        lines.append("")
    lines += [
        "Mean scores (0-10):",
        *(f"  {group:6} {_mean(scores)}" for group, scores in groups.items()),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m campaign.rubrik", description="Test headlines against a facit."
    )
    parser.add_argument("file", help="facit file, e.g. facit/rubriker-lauren.json")
    parser.add_argument(
        "--live", action="store_true", help="let Claude write and rate headlines (costs money)"
    )
    parser.add_argument("--profile", help="campaign whose language the new headlines use")
    args = parser.parse_args(argv)
    data = load_facit(args.file)
    if not args.live:
        print(offline_report(data))
        return 0
    settings = load_settings()
    language = "en"
    if args.profile:
        from .profile import load_profile

        language = load_profile(args.profile, settings.profiles_dir).language
    brain = Brain(settings, budget_from_settings(settings))
    if not brain.available:
        print("Claude key is missing. Add ANTHROPIC_API_KEY to .env.")
        return 1
    try:
        print(live_report(data, brain, settings.review_model, language))
    except BudgetExceeded as error:
        print(f"Budget stop: {error} Nothing more was asked.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
