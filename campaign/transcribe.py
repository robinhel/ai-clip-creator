"""Transkribering via Opper i stället för på den egna datorn.

Ljudet delas i bitar på 30 minuter (cirka 11 MB; Opper tar högst 25 MB ljud per
anrop). Resultatet sparas som clipsmiths transcript.json, så att
`clipsmith run-vod ... --skip-transcribe` använder det.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from clipsmith.models.transcript import Segment, Transcript, Word

from .budget import Budget
from .media import need, probe

OPPER_URL = "https://api.opper.ai/v3/audio/transcriptions"  # docs.opper.ai/v3-api-reference/audio
PAUSES_S = (10, 30, 60)  # paus före omförsök 1, 2 och 3
# Tystnad före varje bit. Whisper tappade talet i början av en fil som pratar från 0,1 s: texten började
# först vid 7,1 s. Med en sekunds tystnad först kom allt med (provat mot Berget 17 november 2026).
LEAD_S = 1.0

Post = Callable[[bytes, dict], dict]


def to_segments(answer: dict, offset_s: float) -> list[Segment]:
    """Gör om Oppers svar till clipsmiths meningar med ord.

    Opper ger meningarna och orden i två platta listor. Varje ord läggs i den
    mening där det börjar. Utan ord får meningarna tomma ordlistor. En tyst bit har
    varken segments eller words och ger inga meningar. Alla tider flyttas med
    offset_s, bitens start i videon.
    """
    words = sorted(answer.get("words") or [], key=lambda w: w["start"])
    segments: list[Segment] = []
    for seg in answer.get("segments") or []:
        mine = [
            Word(
                start=round(w["start"] + offset_s, 3),
                end=round(w["end"] + offset_s, 3),
                word=w["word"],
                probability=w.get("confidence", 1.0),
            )
            for w in words
            if seg["start"] <= w["start"] < seg["end"]
        ]
        segments.append(
            Segment(start=round(seg["start"] + offset_s, 3), end=round(seg["end"] + offset_s, 3), text=seg["text"], words=mine)
        )
    return segments


def _audio_part(mp4: Path, start_s: float, length_s: float) -> bytes:
    """En bit av ljudet som mp3, mono, 16 kHz (cirka 11 MB per 30 minuter), med LEAD_S tystnad först."""
    result = subprocess.run(
        [need("ffmpeg"), "-v", "error", "-ss", str(start_s), "-t", str(length_s), "-i", str(mp4),
         "-vn", "-ac", "1", "-ar", "16000", "-af", f"adelay={int(LEAD_S * 1000)}:all=1",
         "-b:a", "48k", "-f", "mp3", "pipe:1"],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg could not extract the audio:\n{result.stderr.decode()[-1500:]}")
    return result.stdout


def opper_post(
    api_key: str,
    timeout_s: float = 1800.0,
    *,
    send: Callable[..., httpx.Response] = httpx.post,
    sleep: Callable[[float], None] = time.sleep,
) -> Post:
    """Skicka en ljudbit till Opper och returnera svaret. Ljudet går som base64 data-URI i JSON.

    Vid 429, 5xx och nätverksfel görs upp till tre omförsök. Övriga fel ger fel direkt.
    """

    def post(audio: bytes, fields: dict) -> dict:
        body = {**fields, "audio": "data:audio/mpeg;base64," + base64.b64encode(audio).decode()}
        for pause in (*PAUSES_S, None):
            try:
                response = send(
                    OPPER_URL,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=body,
                    timeout=timeout_s,
                )
            except httpx.TransportError as exc:
                if pause is None:
                    raise RuntimeError(f"Network error talking to Opper: {exc}") from exc
                print(f"  network error talking to Opper, trying again in {pause} s", flush=True)
                sleep(pause)
                continue
            if response.status_code == 200:
                return response.json()
            error = f"Opper answered {response.status_code}: {response.text[:500]}"
            if response.status_code in (401, 403):
                raise RuntimeError(f"{error}\nThe Opper key (OPPER_API_KEY) is missing or does not work. "
                                   "Check it under Settings.")
            if pause is None or (response.status_code != 429 and response.status_code < 500):
                raise RuntimeError(error)
            try:
                wait = min(float(response.headers["Retry-After"]), 120.0)
            except (KeyError, ValueError):
                wait = pause  # saknas eller är ett datum: använd vår egen paus
            print(f"  {error[:80]}, trying again in {wait:.0f} s", flush=True)
            sleep(wait)
        raise AssertionError("unreachable")

    return post


def _check_segments(answer: dict, model: str) -> None:
    """Text utan meningar går inte att klippa. En tyst del har varken text eller meningar och är normal."""
    if "segments" not in answer and str(answer.get("text") or "").strip():
        raise RuntimeError(f"Opper model {model} gave text but no sentence times (segments). "
                           "Choose a Whisper model in OPPER_TRANSCRIBE_MODEL.")


def _lacks_word_times(answer: dict) -> bool:
    """Meningar utan ord. En tyst del har inga meningar och räknas inte."""
    return bool(answer.get("segments")) and answer.get("words") is None


def _save_json(path: Path, data: dict) -> None:
    """Skriv atomiskt, så att en avbruten körning aldrig lämnar en halv fil."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def transcribe_vod(
    mp4: Path,
    video_id: str,
    out_path: Path,
    *,
    post: Post,
    model: str,
    language: str | None,
    chunk_s: float = 1800.0,
    on_part: Callable[[int, int], None] | None = None,
    budget: Budget | None = None,
) -> Transcript:
    """Transkribera hela videon bit för bit och spara transcript.json.

    Varje dels svar sparas i delar/ bredvid out_path, så att en ny körning efter
    ett fel bara skickar de delar som saknas. Mappen tas bort när allt är klart.
    """
    duration = probe(mp4)["duration"]
    fields = {"model": model}
    if language is not None:  # utan språk gissar whisper det
        fields["language"] = language
    saved = out_path.parent / "delar"
    settings = {"model": model, "language": language, "chunk_s": chunk_s, "lead_s": LEAD_S}  # sparade delar utan tystnad gäller inte
    meta = saved / "inställningar.json"
    if saved.exists() and (not meta.exists() or json.loads(meta.read_text(encoding="utf-8")) != settings):
        shutil.rmtree(saved)
    saved.mkdir(parents=True, exist_ok=True)
    _save_json(meta, settings)

    segments: list[Segment] = []
    warned = False
    parts = int(-(-duration // chunk_s))
    for number in range(1, parts + 1):
        if on_part:
            on_part(number, parts)
        start = (number - 1) * chunk_s
        part_file = saved / f"del_{number:02d}.json"
        if part_file.exists():
            print(f"  part {number} of {parts} is already saved", flush=True)
            answer = json.loads(part_file.read_text(encoding="utf-8"))
        else:
            print(f"  part {number} of {parts} ...", flush=True)
            length = min(chunk_s, duration - start)
            audio = _audio_part(mp4, start, length)
            try:
                answer = post(audio, fields)
                if budget is not None:  # varje svar kostar, också ett utan meningar; sparade delar är redan betalda
                    budget.record_audio(model, length / 60)
                _check_segments(answer, model)
            except Exception as exc:
                raise RuntimeError(
                    f"Part {number} of {parts} failed: {exc}\n"
                    f"Finished parts are saved in {saved}. Run the project again and it continues where it stopped."
                ) from exc
            _save_json(part_file, answer)
        if not warned and _lacks_word_times(answer):
            print(f"  warning: {model} gave no word times. The text is kept, without times per word.", flush=True)
            warned = True
        segments += to_segments(answer, offset_s=start - LEAD_S)  # svarets tider räknar med tystnaden
    transcript = Transcript(video_id=video_id, language=language, segments=segments)
    out_path.write_text(transcript.to_json(), encoding="utf-8")
    shutil.rmtree(saved)
    return transcript
