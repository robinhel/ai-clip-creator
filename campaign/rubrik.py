"""Rubriktestet: är de nya rubrikerna (texten överst i bilden) bättre än de gamla?

Utan --live kontrolleras varje rubrik med headline_problems, utan Claude. Med --live skriver Claude (review_model)
en ny rubrik per klipp med HEADLINE_RULES, och review_model betygsätter varje rubrik för stop, gap och truth. Alla
anrop går via Brain och budgeten.

    python -m campaign.rubrik facit/rubriker-lauren.json [--live]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

from clipsmith.llm.prompts import HEADLINE_RULES

from .brain import Brain
from .budget import BudgetExceeded, budget_from_settings
from .config import load_settings

# Gränserna och betet följer HEADLINE_RULES i clipsmith.llm.prompts. Ändras reglerna där, ändra här också.
MIN_WORDS = 3
MAX_WORDS = 7
MAX_CHARS = 40
# I delad skärm (split) ligger rubriken på skarven och får vara en hel mening: (ord, tecken).
SPLIT_MAX = (14, 75)
MAX_EMOJI = 2
BAIT = ("wait for it", "watch till the end", "agree or disagree", "part 2", "follow for")
# "…", “…”, ”…”, „…“ (eller „…”), «…» och ‘…’. ’ inne i ett ord (don’t) avslutar inte ett ‘…’-citat.
QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”|”([^”]+)”|„([^“”]+)[“”]|«([^»]+)»|‘(.+?)’(?!\w)')
_EMOJI = "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff]"
# En emoji med sin variant (U+FE0F), hudton eller ZWJ-sammansättning räknas som en. En flagga (två regional
# indicators, 🇸🇪) är också en, och står först så att den inte läses som två.
EMOJI = re.compile(rf"[\U0001f1e6-\U0001f1ff]{{2}}|{_EMOJI}(?:[\ufe0f\U0001f3fb-\U0001f3ff]|\u200d{_EMOJI})*")
# Vanliga engelska svordomar. Alla bokstäver utom den första får vara maskerade (f*ck, f***, sh!t, a**hole).
# Sista bokstaven får inte vara !, så att it's!!! inte läses som s!!! (shit).
SWEARS = ("fuck", "motherfuck", "shit", "bullshit", "horseshit", "dipshit", "batshit")
SWEARS += ("bitch", "cunt", "dick", "asshole", "bastard")
_SWEAR_ENDINGS = "(?:s|es|ed|er|ers|in|ing|ings|y|ty|ted|ter|ting|head|heads)?"
SWEAR = re.compile(
    r"(?<![\w*])(?:"
    + "|".join(
        w[0] + "".join(f"(?:{c}|[*#@$%!])" for c in w[1:-1]) + f"(?:{w[-1]}|[*#@$%])"
        for w in SWEARS
    )
    + rf"){_SWEAR_ENDINGS}(?![\w*])",
    re.IGNORECASE,
)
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
    "said in the clip text? You see only the text, not the picture, so a claim, an intent or a feeling that "
    "is not in the text gives a low truth. A line from the text, word for word or reworded with the same "
    "meaning, is true. A short reaction to it that is the viewer's own, such as lol, no way or 💀, is not a "
    "claim and does not lower truth. A feeling given to the streamer, such as panic, is a claim."
)


def _plain(text: str) -> str:
    """Gemener, utan skiljetecken och med ett blanksteg mellan orden."""
    return " ".join(re.sub(r"[^\w\s]", "", text.lower()).split())


def _has(text: str, phrase: str) -> bool:
    """phrase finns i text som hela ord, utan skiftläge och med valfria blanksteg mellan orden."""
    words = r"\s+".join(re.escape(word) for word in phrase.split())
    return re.search(rf"(?<!\w){words}(?!\w)", text, re.IGNORECASE) is not None


def limits(mode: str = "") -> tuple[int, int]:
    """Högst antal ord och tecken i rubriken för bildläget mode."""
    return SPLIT_MAX if mode == "split" else (MAX_WORDS, MAX_CHARS)


def headline_problems(
    headline: str, clip_text: str, avoid: Iterable[str] = (), mode: str = ""
) -> list[str]:
    """En kort engelsk text per fel i rubriken. Tom lista = inga fel.

    Kontrollen ser exakt det här:
    - längd: minst MIN_WORDS ord och högst limits(mode), där mode är bildläget. Emoji och ord utan bokstäver eller siffror är
      inga ord.
    - citat inom citattecken ("…", “…”, ”…”, „…“, «…» eller ‘…’): de ska sägas ordagrant i clip_text, utan
      skiftläge och skiljetecken och som hela ord.
    - orden i avoid (det som overlayn redan visar), som hela ord och utan skiftläge.
    - bete i BAIT, som hela ord och utan skiftläge.
    - hashtag (#) och fler än MAX_EMOJI emoji.
    - svordomar i SWEARS, som hela ord, utan skiftläge och även maskerade (f*ck).

    Den kan inte avgöra om ett påstående utan citattecken är sant, eller om en replik utan citattecken sägs i
    klippet (ordagrant eller omskriven med samma betydelse). Det bedömer domaren i --live med truth.
    """
    problems = []
    max_words, max_chars = limits(mode)
    words = len([w for w in EMOJI.sub(" ", headline).split() if re.search(r"\w", w)])
    if words > max_words or len(headline) > max_chars:
        problems.append(
            f"too long: {words} words, {len(headline)} characters (at most {max_words} and {max_chars})"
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
    problems += [f"swear word: {match.group()}" for match in SWEAR.finditer(headline)]
    if "#" in headline:
        problems.append("hashtag")
    emoji = len(EMOJI.findall(headline))
    if emoji > MAX_EMOJI:
        problems.append(f"too many emoji: {emoji} (at most {MAX_EMOJI})")
    return problems


def offline_report(data: dict) -> str:
    """Tabellen per klipp: gammal rubrik, nya rubriker och felen, och sist antal fel gamla mot nya.

    said_outside (en känd lögn som kontrollen inte ser) visas på raden men räknas inte in i jämförelsen.
    """
    avoid = data.get("avoid", [])
    lines = []
    counts = {"old": [0, 0], "new": [0, 0]}  # [fel, rubriker]
    for clip in data["clips"]:
        lines.append(f"#{clip['id']} {clip['title']}")
        for group, headlines in (("old", [clip["old"]]), ("new", clip["new"])):
            lines.append(f"  {group}:")
            for headline in headlines:
                problems = headline_problems(headline, clip["text"], avoid)
                counts[group][0] += len(problems)
                counts[group][1] += 1
                lines += [f"    {headline}", *(f"      ! {problem}" for problem in problems)]
            if group == "old" and clip.get("said_outside"):
                lines.append(
                    "      ! known lie: said outside the clip (the check cannot see this without quotes)"
                )
        lines.append("")
    (old, old_n), (new, new_n) = counts["old"], counts["new"]
    lines.append(f"Problems: old {old} in {old_n} headlines, new {new} in {new_n} headlines.")
    return "\n".join(lines)


def _clip_content(clip: dict) -> str:
    return (
        f"Clip title: {clip['title']}\nClip text (everything said in the clip):\n{clip['text']}\n"
    )


def _mean(scores: list[dict]) -> str:
    if not scores:
        return "-"
    return "  ".join(f"{key} {sum(s[key] for s in scores) / len(scores):.1f}" for key in SCORES)


def _truth_verdict(groups: dict[str, list[dict]]) -> str:
    """Sista raden i --live: truth ok när medel-truth för både new och claude är minst lika högt som för old."""
    truth = {
        group: sum(s["truth"] for s in scores) / len(scores) for group, scores in groups.items()
    }
    return (
        "truth ok" if min(truth["new"], truth["claude"]) >= truth["old"] else "truth lower than old"
    )


def live_report(data: dict, brain: Brain, model: str, language: str = "en") -> Iterator[str]:
    """Claude skriver en ny rubrik per klipp, och varje rubrik betygsätts. Raderna kommer en i taget.

    Sist kommer medelvärdena och raden "truth ok" eller "truth lower than old". Vid BudgetExceeded kommer
    bara medelvärdena för det som hunnit räknas, utan truth-raden, och sedan kastas felet vidare.
    """
    avoid = data.get("avoid", [])
    system = WRITE_SYSTEM.format(
        language=language, rules=HEADLINE_RULES, avoid=", ".join(avoid) or "-"
    )
    groups: dict[str, list[dict]] = {"old": [], "new": [], "claude": []}
    stop = None
    try:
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
            yield f"#{clip['id']} {clip['title']}"
            for group, headline in [
                ("old", clip["old"]),
                *(("new", h) for h in clip["new"]),
                ("claude", written),
            ]:
                answer = brain.ask(
                    purpose=PURPOSE,
                    model=model,
                    system=SCORE_SYSTEM,
                    schema=SCORE_SCHEMA,
                    max_tokens=80,
                    content=f"{_clip_content(clip)}Headline: {headline}",
                )
                score = {key: float(answer.get(key) or 0) for key in SCORES}
                groups[group].append(score)
                yield f"  {group:6} {_mean([score])}  {headline}"
                for problem in headline_problems(headline, clip["text"], avoid):
                    yield f"           ! {problem}"
            yield ""
    except BudgetExceeded as error:
        stop = error
    yield "Mean scores (0-10):"
    for group, scores in groups.items():
        yield f"  {group:6} {_mean(scores)}"
    if stop is not None:
        raise stop
    if all(groups.values()):  # en facit utan klipp har inga betyg att jämföra
        yield _truth_verdict(groups)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m campaign.rubrik", description="Test headlines against a facit."
    )
    parser.add_argument("file", help="facit file, e.g. facit/rubriker-lauren.json")
    parser.add_argument(
        "--live", action="store_true", help="let Claude write and rate headlines (costs money)"
    )
    args = parser.parse_args(argv)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if not args.live:
        print(offline_report(data))
        return 0
    settings = load_settings()
    brain = Brain(settings, budget_from_settings(settings))
    if not brain.available:
        print("Claude key is missing. Add ANTHROPIC_API_KEY to .env.")
        return 1
    try:
        for line in live_report(data, brain, settings.review_model):
            print(line)
    except BudgetExceeded as error:
        print(f"Budget stop: {error} Nothing more was asked.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
