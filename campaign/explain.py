"""Förklarad poäng: en kort text per signal för ett ögonblick, på engelska som webben. Sparas i kolumnen why
i moments när ögonblicket sparas, eftersom chat.json och kandidaterna kan vara borta senare."""

from __future__ import annotations

import json
import re
from pathlib import Path

from clipsmith.models.candidates import CandidateMoment

CHAT_DENSE = 2.0  # chatten nämns när den är minst så här många gånger tätare än snittet
VIEWS = re.compile(r"\((\d+) views\)")  # builder.py: "Twitch clip 'id' (N views): ..."
SIGNAL_TEXT = {
    "transcript_hype": "hype words",
    "audio_energy": "loud audio",
    "funny_line": "funny line",
}


def load_chat(folder: Path) -> list[dict]:
    """Chattens meddelanden ur work/<vod>/chat.json. Tom lista när filen saknas eller är trasig."""
    try:
        return list(json.loads((folder / "chat.json").read_text(encoding="utf-8"))["messages"])
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _chat_ratio(chat: list[dict], start: float, end: float) -> float:
    """Meddelanden per minut i fönstret delat med snittet för hela VOD:en (fram till sista meddelandet)."""
    total = max((m["time_in_seconds"] for m in chat), default=0.0)
    if not chat or total <= 0 or end <= start:
        return 0.0
    inside = sum(1 for m in chat if start <= m["time_in_seconds"] <= end)
    return (inside / (end - start)) / (len(chat) / total)


def why(
    candidate: CandidateMoment,
    start: float,
    end: float,
    chat: list[dict],
    matches: dict[str, int] | None = None,
) -> list[str]:
    """Texterna i fast ordning: chatten, Twitch-klipp, !clip, de andra signalerna och sist sökordens träffar."""
    texts = []
    ratio = _chat_ratio(chat, start, end)
    if ratio >= CHAT_DENSE:
        texts.append(f"chat ×{round(ratio)}")
    if "existing_clip" in candidate.sources:
        views = [int(v) for reason in candidate.reasons for v in VIEWS.findall(reason)]
        texts.append(f"Twitch clip with {max(views):,} views" if views else "Twitch clip")
    clips = sum(
        1 for m in chat if m.get("is_clip_command") and start <= m["time_in_seconds"] <= end
    )
    if clips:
        texts.append(f"!clip ×{clips}")
    texts += [text for name, text in SIGNAL_TEXT.items() if name in candidate.sources]
    texts += [f"matches '{term}' ×{count}" for term, count in (matches or {}).items()]
    return texts
