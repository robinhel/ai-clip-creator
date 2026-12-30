"""LLM prompt templates and candidate-message builders.

Ersätter src/clipsmith/llm/prompts.py i din fork (setup_klipp.py kopierar in den).
Originalet var skrivet för en spansk streamer och klipp på cirka 150 sekunder.
Den här versionen är för engelska gaming-streams och korta klipp.

Alla namn och funktioner är desamma som i originalet, så resten av clipsmith
fungerar som förut. Fältet heter fortfarande `title_es`, men innehåller nu en
engelsk rubrik. Byt namn på fältet i fas 2 (se docs/klipp/OMBYGGNAD.md).

Längderna nedan ska stämma med clip.min_seconds och clip.max_seconds i config.
"""

from __future__ import annotations

from ..models.candidates import CandidateMoment

CLIP_MIN_S = 15
CLIP_MAX_S = 45

_STREAM_INTRO = f"""\
You select moments from an English-language Twitch gaming stream for short vertical clips
(TikTok, YouTube Shorts, Instagram Reels).

You get one candidate moment: viewer and audio signals plus the transcript around it.
Decide whether it works as a standalone clip of {CLIP_MIN_S} to {CLIP_MAX_S} seconds.

A good clip:
- is one self-contained moment that a stranger understands without context
- hooks in the first 2 seconds: start right before the action or the line, not on small talk
- ends right after the payoff or the streamer's reaction, not later
- is carried by the streamer's reaction: clutch plays, close escapes, funny fails, rage,
  jump scares, honest hot takes, banter with chat

Reject (include: false) dead air, menu or loading time, mid-story filler, and anything that
needs earlier context to make sense. Prefer fewer, better clips.

"""  # nosec B608 - prompttext till Claude, ingen SQL

# The answer's JSON and rules. A campaign's own instructions (llm.instructions) replace the intro and
# _TRANSCRIPT_RULE.
_ANSWER_HEAD = f"""\
Respond ONLY with a valid JSON object matching this schema (no markdown, no extra text):
{{
  "include": <bool>,           // true = make a clip, false = skip
  "start_offset_s": <number>,  // VOD seconds where the clip starts
  "end_offset_s": <number>,    // VOD seconds where the clip ends ({CLIP_MIN_S}-{CLIP_MAX_S} s after start)
  "title_es": <string>,        // 3-7 word English title, no hashtags, no spoilers
  "reason": <string>,          // 1-2 sentences explaining your decision
  "score": <integer>           // 0-99: hook, flow and chance to go viral on TikTok together
}}

Rules:
- Times are absolute VOD seconds. The transcript lines show offsets relative to the candidate center.
"""

# Twitch only: a campaign's own instructions say how to choose start and end.
_TRANSCRIPT_RULE = "- Choose start and end from what is said in the transcript. Do not just centre a fixed window.\n"

_ANSWER_TAIL = """\
- If include is false, still fill start_offset_s, end_offset_s and title_es with a best estimate.
- score is one overall grade: how strong the hook is, how well the clip flows, and how likely it
  is to go viral on TikTok. 90+ is rare and exceptional, 50 is average, below 30 is weak.\
"""

ANSWER_FORMAT = _ANSWER_HEAD + _ANSWER_TAIL
SYSTEM_PROMPT = _STREAM_INTRO + _ANSWER_HEAD + _TRANSCRIPT_RULE + _ANSWER_TAIL

SYSTEM_PROMPT_V2 = f"""\
You select moments from an English-language Twitch gaming stream for TikTok/Shorts/Reels.

Given one candidate with viewer signals and transcript, decide if it works as a standalone
{CLIP_MIN_S}-{CLIP_MAX_S} s clip.

Reply ONLY with valid JSON (no markdown):
{{"include":<bool>,"start_offset_s":<n>,"end_offset_s":<n>,"title_es":<str 3-7 English words>,"reason":<str 1 sentence>,"score":<int 0-99 hook+flow+TikTok viral chance>}}

Include ONLY moments with a clear hook in the first 2 seconds and a payoff or strong reaction.
Start right before the action, end right after the reaction.
Skip: dead air, filler, anything needing prior context.\
"""  # nosec B608 - prompttext till Claude, ingen SQL


# The rules for the line shown on screen (headline, also called the hook). One place, used by the
# selection (SCORED_ANSWER_FORMAT), Föreslå hook (campaign.variant.HOOK_SYSTEM), efterlikna
# (campaign.efterlikna.SYSTEM), the new try (campaign.fraga) and the headline test (campaign.rubrik). No curly braces: HOOK_SYSTEM
# is .format()-ed.
HEADLINE_RULES = """\
- 3 to 7 words and at most 40 characters, so it fits in the picture. Of two equally good headlines, the shorter one comes first.
- Open one question in the viewer's head that only the clip answers. It needs no question mark. Name a concrete thing from the clip, such as an amount, an object or an event, not general words such as "a person" or "a situation", but never give the answer away. Closed: "she burned the cake". Open: "what she did with the burnt cake".
- Read the headline alone. If it tells or hints at the outcome (a win or a loss, who won, good or bad) or the turn, it is closed, also when it asks how much or why: leave that part out. What the first second already tells is not the outcome. Closed: "she led until a tyre burst". Open: "what stopped her one lap from the win".
- The answer is a line said in the clip after its first second, and it answers the question fully. What the first line already tells is no answer. Promise nothing that does not happen or is not said there.
- What the headline states must be found in what is said in the clip, between its start and its end: word for word, or clearly reworded with the same meaning. Put no words in anyone's mouth.
- A line spoken in the clip works when it leaves something open, such as "I know a shortcut, no way". The reaction is the viewer's own, like lol, no way or 💀. It adds no new fact.
- Show the before state or tease the after state, so the viewer waits for the change.
- Pick what makes a stranger feel something at once: a laugh, shock, cringe or awe.
- Do not interpret the picture. Never claim an intent, a feeling or a fact that is not said in the clip. A feeling given to the streamer, such as panic, counts as a claim. Never state it harder than the clip does: no "only", "never", "always", "best", and no loaded word such as "insane", unless it is said there. No invented facts, numbers or names.
- If nothing is said in the clip, such as a trailer: write what is at stake, using only the clip title and reason; describe nothing you cannot read.
- No swear words unless the campaign's rules allow them.
- Write it like a comment under the clip, in plain words that a friend would say out loud, in sentence case or lowercase, never a title-case label. Never put the headline in quotation marks.
- The game's name may be used when it fits naturally, but it is never needed. Name the streamer only when the joke needs it.
- No calls to action or bait: no "wait for it", "watch till the end", "agree or disagree", "part 2". At most 2 emoji, at the end. No hashtags.
- The campaign's own rules about headlines go before these rules.
"""

# Split screen: the headline is a sentence in a box on the seam. Sent after HEADLINE_RULES. No curly
# braces here either.
SPLIT_HEADLINE_RULES = """\
This clip is shown in split screen. This applies instead of the length and the letter case in the headline rules:
- One sentence on one or two lines. Aim for 4 to 10 words; the limits are 3 to 14 words and 75 characters.
- One or two words in CAPITALS, the ones that make the viewer curious, and exactly one emoji, last.
- Example of the form: "She shows what was HIDING under the old floor 😳".
"""


def headline_rules(frame: str = "") -> str:
    """The headline rules for the clip's picture layout (reframe.mode)."""
    return HEADLINE_RULES + (SPLIT_HEADLINE_RULES if frame == "split" else "")


# The new parts (nya fas 2), the same text in the selection and in campaign.viralpoang.
STORY_GRADES = """\
- story: the setup and the tension. A stranger understands what is going on and wants to see how
  it ends. Small talk or a moment that needs earlier context gets 10 or less.
- payoff: the turn, the reaction or the laugh the clip builds up to. No payoff gets 5 or less.
- arc: a clear before state and after state that you can see and hear, such as a quiet chat that
  explodes, sound that goes from low to high, or lines that change tone. No change gets 10 or less.
- opening: only the first 3 seconds. 20 or more ONLY when something happens within 2 seconds.
  Silence, loading, a greeting or empty talk at the start gets 10 or less.
- arc_type: the kind of change, or none when there is no clear one.
"""

# selection_mode "v2": four part grades instead of one score, plus the payoff. Own text, nothing copied.
_SCORED_HEAD = (
    """\
Respond ONLY with a valid JSON object matching this schema (no markdown, no extra text):
{
  "include": <bool>,           // true = make a clip, false = skip
  "start_offset_s": <number>,  // VOD seconds where the clip starts
  "end_offset_s": <number>,    // VOD seconds where the clip ends
  "payoff_start_s": <number>,  // VOD seconds where the payoff starts: the play, the punchline, the reaction
  "payoff_end_s": <number>,    // VOD seconds where the payoff ends
  "start_quote": <string>,     // the clip's first 3-6 words, copied exactly from the transcript
  "end_quote": <string>,       // the clip's last 3-6 words, copied exactly from the transcript
  "title": <string>,           // 3-7 word title, no hashtags, no spoilers
  "headlines": [               // three different headlines, the best first, see the headline rules below
    {"question": <string>,     // first pick a question the clip answers, at most 10 words
     "answer": <string>,       // the words in the clip that give the answer, at most 8, copied exactly from the transcript
     "headline": <string>}     // the short line shown on screen: it opens the question and hides the answer
  ],
  "tags": [<string>],          // 5-8 search terms about the creator, the content and the moment: lowercase, 1-3 words each, no #, only what the clip shows
  "reason": <string>,          // 1-2 sentences: why, and the first sentence of the clip
  "hook": <integer>,           // 0-25
  "engagement": <integer>,     // 0-25
  "value": <integer>,          // 0-25
  "shareability": <integer>,   // 0-25
  "story": <integer>,          // 0-25
  "payoff": <integer>,         // 0-25
  "arc": <integer>,            // 0-25
  "opening": <integer>,        // 0-25
  "arc_type": <string>         // underdog_comeback, cocky_fail, calm_chaos, frustration_breakthrough, expectation_shock or none
}

Grade each part from 0 to 25:
- hook: read only the first sentence of the clip, as a stranger scrolling past with no context.
  Give 20 or more ONLY when that sentence alone stops them: a bold claim, a number, something
  at stake, or a question they want answered. Greetings, small talk or a sentence that needs
  earlier context get 10 or less.
- engagement: the clip holds attention to the end with rising tension, a reaction or a payoff.
- value: the viewer gets something: a laugh, a surprise, a skill, a strong opinion.
- shareability: someone would send it to a friend or comment on it.
"""
    + STORY_GRADES
    + """\
Be strict. Most moments total 40-60. A total of 80 or more is rare.
The story counts most: a clip is only as strong as the weakest of hook, story and payoff.

Rules:
- Times are absolute VOD seconds. The transcript lines show offsets relative to the candidate center.
- Start on the first word of a sentence and end after the last word of a sentence.
- The quotes decide where the clip is cut, so copy the words exactly as the transcript has them.
- If include is false, still fill the times and title with a best estimate. Leave headlines empty.
- headline is shown on screen for the whole clip, in the language of the title. Follow the
  headline rules below. The campaign's rules for title also apply to headline.
- Make the clip as long as the moment needs: end right after the payoff, with no wind-down, outro or next topic.
- Start early enough that the before state is seen, and end right after the after state.
- Something must happen within 2 seconds of the start: never start on silence or empty talk.
"""
)

_HEADLINE_BLOCK = "\nHeadline rules:\n" + HEADLINE_RULES

SCORED_ANSWER_FORMAT = _SCORED_HEAD + _HEADLINE_BLOCK
# _TRANSCRIPT_RULE belongs to the rules above, not to the headline rules
SCORED_SYSTEM_PROMPT = _STREAM_INTRO + _SCORED_HEAD + _TRANSCRIPT_RULE + _HEADLINE_BLOCK

# One extra call per VOD: the accepted clips side by side, so a score means the same in every VOD.
RANK_PROMPT = """\
You get every clip accepted from one stream, each with its title, its first grades and what is said
at its start. Compare the clips with each other and give each one a final score from 0 to 100.
Use a fixed scale, the same for every stream:
- 85-95: the strongest clips. A stranger stops at the first sentence and watches to the end.
- 60-84: good clips with a clear hook and a payoff.
- 40-59: usable but ordinary.
- below 40: weak. The hook needs context or the payoff is missing.
The story counts most: the narrative grade, the weakest of hook, story and payoff. A clip without a
payoff stays under 40, whatever its other grades. A clear before and after (arc) and a strong opening
lift a clip within its band.
Spread the scores so the order is clear, but do not lift weak clips: if all are weak, all stay low.
Respond ONLY with JSON, one score per clip in the given order: {"scores": [<integer>, ...]}\
"""


def get_system_prompt(version: str = "v1", instructions: str = "", *, mode: str = "legacy") -> str:
    """Return the system prompt for the given version string, or the campaign's own instructions
    followed by the answer format. mode "v2" asks for the four part grades and the payoff."""
    answer_format = SCORED_ANSWER_FORMAT if mode == "v2" else ANSWER_FORMAT
    if instructions.strip():
        return f"{instructions.strip()}\n\n{answer_format}"
    if mode == "v2":
        return SCORED_SYSTEM_PROMPT
    return SYSTEM_PROMPT_V2 if version == "v2" else SYSTEM_PROMPT


# JSON schema returned by the LLM — used for validation and provider prompts.
CLIP_PICK_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "include": {
            "type": "boolean",
            "description": "true = make a clip from this moment, false = skip it",
        },
        "start_offset_s": {
            "type": "number",
            "description": "Seconds into the VOD where the clip should start",
        },
        "end_offset_s": {
            "type": "number",
            "description": (
                f"Seconds into the VOD where the clip should end "
                f"({CLIP_MIN_S}-{CLIP_MAX_S} s after start)"
            ),
        },
        "title_es": {
            "type": "string",
            "description": "3-7 word English title for TikTok/Shorts (catchy, no spoilers)",
        },
        "reason": {
            "type": "string",
            "description": "1-2 sentence explanation of why this moment is (or isn't) clip-worthy",
        },
        "score": {
            "type": "integer",
            "minimum": 0,
            "maximum": 99,
            "description": (
                "One overall grade 0-99 for hook, flow and chance to go viral on TikTok"
            ),
        },
    },
    "required": ["include", "start_offset_s", "end_offset_s", "title_es", "reason", "score"],
    "additionalProperties": False,
}


def build_candidate_prompt(transcript_window: str, candidate: CandidateMoment) -> str:
    """Build the per-candidate user message sent to any LLM provider."""
    signals = "\n".join(f"- {r}" for r in candidate.reasons)
    return (
        f"## Candidate moment\n"
        f"Center: t={candidate.t_center:.1f}s (VOD seconds)\n"
        f"Score: {candidate.score:.1f}\n"
        f"Signal sources: {', '.join(candidate.sources)}\n\n"
        f"### Viewer signals\n{signals}\n\n"
        f"### Transcript window around center\n"
        f"{transcript_window}\n\n"
        f"Respond with JSON only."
    )


def build_stream_context(
    channel: str,
    vod_title: str,
    vod_duration: str,
    *,
    focus: str = "",
    clip_range: tuple[int, int] | None = None,
    game: str = "",
    language: str = "English",
    formats: list[dict] | None = None,
    mode: str = "legacy",
    frame: str = "",
) -> str:
    """Build the stable per-VOD context block sent before candidate prompts.

    formats: the campaign's clip formats (id, name, description). Claude then answers with "format".
    frame: the clips' picture layout (reframe.mode); split has its own form for the headline.
    """
    context = (
        f"Stream context:\n"
        f"Channel: {channel}\n"
        f"VOD title: {vod_title}\n"
        + (f"Game: {game}\n" if game else "")
        + f"Duration: {vod_duration}\n"
        f"Language: {language}\n"
        f"Platform: Twitch (clips for TikTok/YouTube Shorts)\n"
    )
    if language.lower() not in ("english", "en"):
        # the names the answer format uses
        field = "title and headline" if mode == "v2" else "title_es"
        context += (
            f"Write {field} in {language}, not English. This applies instead of the instructions.\n"
        )
    if formats:
        lines = [
            f"- {f['id']}: {f.get('name') or f['id']}. {f.get('description') or ''}".rstrip()
            for f in formats
        ]
        context += (
            "Clip formats for this campaign. Only include moments that fit one of them, and add the "
            'field "format" to your JSON with the id of the format the clip fits best:\n'
            + "\n".join(lines)
            + "\n"
        )
    if clip_range:
        context += (
            f"Clip length for this run: end_offset_s must be {clip_range[0]}-{clip_range[1]} "
            f"seconds after start_offset_s. This applies instead of the clip length in the "
            f"instructions.\n"
        )
    if frame == "split" and mode == "v2":
        context += SPLIT_HEADLINE_RULES
    if focus.strip():
        context += f"The user is especially looking for: {focus.strip()}\n"
    return context
