"""Transkribering via Opper. Inga riktiga anrop görs."""

from __future__ import annotations

import base64

import httpx
import pytest

from campaign.transcribe import LEAD_S, OPPER_URL, opper_post, to_segments, transcribe_vod
from clipsmith.models.transcript import Transcript

from .conftest import make_clip, needs_ffmpeg


def probe_audio(path) -> float:
    import subprocess

    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout)


def _answer(offset_free_words: list[tuple[str, float, float]], segments: list[tuple[float, float, str]]) -> dict:
    return {
        "text": " ".join(s[2] for s in segments),
        "duration": 2.0,
        "language": "en",
        "segments": [{"id": i, "start": s, "end": e, "text": t} for i, (s, e, t) in enumerate(segments)],
        "words": [{"word": w, "start": s, "end": e, "confidence": 0.8} for w, s, e in offset_free_words],
    }


def test_to_segments_moves_times_and_puts_words_in_their_segment() -> None:
    answer = _answer(
        [("no", 0.1, 0.3), ("way", 0.4, 0.9), ("let's", 2.1, 2.4), ("go", 2.5, 2.8)],
        [(0.0, 1.0, "no way"), (2.0, 3.0, "let's go")],
    )
    segments = to_segments(answer, offset_s=1800.0)

    assert [(s.start, s.end, s.text) for s in segments] == [
        (1800.0, 1801.0, "no way"),
        (1802.0, 1803.0, "let's go"),
    ]
    assert [w.word for w in segments[0].words] == ["no", "way"]
    assert [w.word for w in segments[1].words] == ["let's", "go"]
    assert segments[1].words[0].start == 1802.1
    assert segments[1].words[0].probability == 0.8


def test_to_segments_without_word_times_keeps_the_text() -> None:
    answer = _answer([], [(0.0, 1.0, "hello")])
    del answer["words"]
    segments = to_segments(answer, offset_s=0.0)
    assert segments[0].text == "hello"
    assert segments[0].words == []


@needs_ffmpeg
def test_transcribe_vod_sends_each_part_and_writes_clipsmiths_transcript(settings) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)
    out = mp4.parent / "transcript.json"
    sent: list[dict] = []
    lengths: list[float] = []

    def fake_post(audio: bytes, fields: dict) -> dict:
        sent.append(fields)
        part = settings.root / "del.mp3"
        part.write_bytes(audio)
        lengths.append(probe_audio(part))
        # Opper's times count from the start of the audio it got, which begins with LEAD_S of silence.
        return _answer([("hi", LEAD_S + 0.5, LEAD_S + 0.9)], [(LEAD_S + 0.2, LEAD_S + 1.0, f"part {len(sent)}")])

    transcribe_vod(mp4, "123", out, post=fake_post, model="KBLab/kb-whisper-large", language="en", chunk_s=3)

    # Whisper dropped the first 7 s of speech in a file that talks from 0.1 s; with silence first it did not.
    # mp3 adds some padding, and how much depends on the ffmpeg build (CI: +0.10 s), so 0.25 s slack.
    assert lengths == [pytest.approx(3 + LEAD_S, abs=0.25), pytest.approx(2 + LEAD_S, abs=0.25)]
    assert len(sent) == 2
    assert sent[0]["model"] == "KBLab/kb-whisper-large"
    assert sent[0]["language"] == "en"
    assert "response_format" not in sent[0] and "align" not in sent[0]  # Opper har inte de fälten
    transcript = Transcript.from_json(out.read_text(encoding="utf-8"))
    assert transcript.video_id == "123"
    assert transcript.language == "en"
    assert [(s.start, s.text) for s in transcript.segments] == [(0.2, "part 1"), (3.2, "part 2")]
    assert transcript.segments[1].words[0].start == 3.5


@needs_ffmpeg
def test_transcribe_vod_utan_sprak_skickar_inget_language(settings) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=2)
    sent: list[dict] = []

    def fake_post(audio: bytes, fields: dict) -> dict:
        sent.append(fields)
        return _answer([("hi", LEAD_S + 0.5, LEAD_S + 0.9)], [(LEAD_S + 0.2, LEAD_S + 1.0, "hej")])

    transcribe_vod(mp4, "123", mp4.parent / "transcript.json", post=fake_post, model="m", language=None)

    assert sent and "language" not in sent[0]  # utan språk gissar whisper det


def _fake_send(statuses: list[int], headers: dict | None = None):
    """Svarar med statuskoderna i tur och ordning. Inga riktiga anrop."""
    calls: list[dict] = []

    def send(url, **kwargs) -> httpx.Response:
        calls.append(kwargs)
        status = statuses[len(calls) - 1]
        body = _answer([], [(0.0, 1.0, "ok")]) if status == 200 else {"error": {"message": "fel"}}
        return httpx.Response(status, json=body, headers=headers or {})

    return send, calls


def test_opper_post_tries_again_after_500() -> None:
    send, calls = _fake_send([500, 500, 200])
    pauses: list[float] = []
    post = opper_post("hemlig-nyckel", send=send, sleep=pauses.append)

    assert post(b"ljud", {})["segments"][0]["text"] == "ok"
    assert len(calls) == 3
    assert pauses == [10, 30]


def test_opper_post_respects_retry_after_up_to_120_s() -> None:
    send, _ = _fake_send([429, 200], headers={"Retry-After": "500"})
    pauses: list[float] = []
    opper_post("k", send=send, sleep=pauses.append)(b"ljud", {})
    assert pauses == [120]


def test_opper_post_tries_again_after_network_error() -> None:
    calls: list[int] = []

    def send(url, **kwargs) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("nätet borta")
        return httpx.Response(200, json=_answer([], [(0.0, 1.0, "ok")]))

    opper_post("k", send=send, sleep=lambda s: None)(b"ljud", {})
    assert len(calls) == 2


def test_opper_post_gives_up_at_once_on_400() -> None:
    send, calls = _fake_send([400, 200])
    with pytest.raises(RuntimeError, match="400"):
        opper_post("k", send=send, sleep=lambda s: None)(b"ljud", {})
    assert len(calls) == 1


@needs_ffmpeg
def test_four_500_in_a_row_names_the_part_and_hides_the_key(settings) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)
    send, calls = _fake_send([500] * 4)
    pauses: list[float] = []
    post = opper_post("hemlig-nyckel", send=send, sleep=pauses.append)

    with pytest.raises(RuntimeError) as error:
        transcribe_vod(mp4, "123", mp4.parent / "transcript.json", post=post, model="m", language="en", chunk_s=3)

    assert len(calls) == 4
    assert pauses == [10, 30, 60]
    message = str(error.value)
    assert "Part 1 of 2" in message
    assert "saved" in message
    assert "Run the project again" in message and "continues" in message
    assert "run " not in message.lower().replace("run the project", "")  # samma ord i hela appen: projekt
    assert "hemlig-nyckel" not in message


def _scripted_post(texts: list[str | None]):
    """Ett svar per anrop, None betyder att anropet misslyckas."""
    sent: list[dict] = []

    def post(audio: bytes, fields: dict) -> dict:
        sent.append(fields)
        text = texts[len(sent) - 1]
        if text is None:
            raise RuntimeError("Opper svarade 500")
        return _answer([("hi", 0.5, 0.9)], [(0.2, 1.0, text)])

    return post, sent


@needs_ffmpeg
def test_a_new_run_sends_only_the_missing_parts(settings) -> None:
    clean = make_clip(settings.work_dir / "ren" / "ren.mp4", size="320x180", seconds=5)
    post, _ = _scripted_post(["a", "b", "c"])
    transcribe_vod(clean, "123", clean.parent / "transcript.json", post=post, model="m", language="en", chunk_s=2)

    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)
    out = mp4.parent / "transcript.json"
    post, _ = _scripted_post(["a", None])
    with pytest.raises(RuntimeError, match="Part 2 of 3"):
        transcribe_vod(mp4, "123", out, post=post, model="m", language="en", chunk_s=2)
    assert (mp4.parent / "delar" / "del_01.json").exists()
    assert not (mp4.parent / "delar" / "del_02.json").exists()

    post, sent = _scripted_post(["b", "c"])
    transcribe_vod(mp4, "123", out, post=post, model="m", language="en", chunk_s=2)

    assert len(sent) == 2
    assert out.read_text(encoding="utf-8") == (clean.parent / "transcript.json").read_text(encoding="utf-8")
    assert not (mp4.parent / "delar").exists()


@needs_ffmpeg
def test_saved_parts_are_not_used_when_the_model_changes(settings) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)
    out = mp4.parent / "transcript.json"
    post, _ = _scripted_post(["gammal", None])
    with pytest.raises(RuntimeError):
        transcribe_vod(mp4, "123", out, post=post, model="gammal-modell", language="en", chunk_s=2)

    post, sent = _scripted_post(["a", "b", "c"])
    transcript = transcribe_vod(mp4, "123", out, post=post, model="ny-modell", language="en", chunk_s=2)

    assert len(sent) == 3
    assert {f["model"] for f in sent} == {"ny-modell"}
    assert [s.text for s in transcript.segments] == ["a", "b", "c"]


def test_opper_post_sends_json_with_the_audio_as_a_data_uri() -> None:
    send, calls = _fake_send([200])
    urls: list[str] = []

    def spy(url, **kwargs):
        urls.append(url)
        return send(url, **kwargs)

    opper_post("hemlig-nyckel", send=spy, sleep=lambda s: None)(b"ljud", {"model": "m", "language": "en"})

    assert urls == [OPPER_URL] == ["https://api.opper.ai/v3/audio/transcriptions"]
    assert calls[0]["headers"] == {"Authorization": "Bearer hemlig-nyckel"}
    assert calls[0]["json"] == {"model": "m", "language": "en",
                                "audio": "data:audio/mpeg;base64," + base64.b64encode(b"ljud").decode()}
    assert "files" not in calls[0] and "data" not in calls[0]


@pytest.mark.parametrize("status", [401, 403])
def test_opper_post_says_the_key_is_missing_or_wrong_on_401_and_403(status) -> None:
    send, calls = _fake_send([status, 200])
    with pytest.raises(RuntimeError) as error:
        opper_post("hemlig-nyckel", send=send, sleep=lambda s: None)(b"ljud", {})
    message = str(error.value)
    assert message.startswith(f"Opper answered {status}:")
    assert "OPPER_API_KEY" in message and "Settings" in message
    assert "hemlig-nyckel" not in message
    assert len(calls) == 1


@needs_ffmpeg
def test_a_model_without_word_times_warns_once_and_keeps_the_text(settings, capsys) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)

    def fake_post(audio: bytes, fields: dict) -> dict:
        answer = _answer([], [(LEAD_S + 0.2, LEAD_S + 1.0, "utan ord")])
        del answer["words"]
        return answer

    transcript = transcribe_vod(mp4, "123", mp4.parent / "transcript.json", post=fake_post, model="m",
                                language="en", chunk_s=2)

    assert [s.text for s in transcript.segments] == ["utan ord"] * 3
    assert all(s.words == [] for s in transcript.segments)
    assert capsys.readouterr().out.count("no word times") == 1


# Oppers svar för 5 s tyst ljud (provat 2026-12-07): ingen segments-nyckel och ingen words-nyckel alls.
SILENT = {"text": "", "language": "en", "duration": 5.076, "usage": {"cost": 0.000180925391, "seconds": 5.076}}


@needs_ffmpeg
def test_a_silent_part_gives_no_sentences_is_saved_and_gives_no_warning(settings, capsys) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)
    out = mp4.parent / "transcript.json"
    answers: list[dict | None] = [dict(SILENT), None]

    def post(audio: bytes, fields: dict) -> dict:
        answer = answers.pop(0)
        if answer is None:
            raise RuntimeError("Opper svarade 500")
        return answer

    with pytest.raises(RuntimeError, match="Part 2 of 2"):
        transcribe_vod(mp4, "123", out, post=post, model="m", language="en", chunk_s=3)
    assert (mp4.parent / "delar" / "del_01.json").exists()

    transcript = transcribe_vod(mp4, "123", out, post=lambda audio, fields: dict(SILENT), model="m",
                                language="en", chunk_s=3)

    assert transcript.segments == []
    assert "warning" not in capsys.readouterr().out


@needs_ffmpeg
def test_text_without_segments_stops_logs_the_cost_once_and_saves_nothing(settings, budget) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=2)
    answer = {"text": "hello there", "language": "en", "duration": 2.0, "usage": {"cost": 0.0001, "seconds": 2.0}}

    with pytest.raises(RuntimeError) as error:
        transcribe_vod(mp4, "123", mp4.parent / "transcript.json", post=lambda audio, fields: answer,
                       model="mistral/voxtral-mini-2602", language="en", budget=budget)

    message = str(error.value)
    assert "Part 1 of 1 failed" in message
    assert "mistral/voxtral-mini-2602" in message and "segments" in message and "OPPER_TRANSCRIBE_MODEL" in message
    assert not (mp4.parent / "delar" / "del_01.json").exists()
    assert not (mp4.parent / "transcript.json").exists()
    assert budget.summary()["by_purpose"]["transkribering"]["calls"] == 1


@needs_ffmpeg
def test_the_budget_gets_one_row_per_sent_part_and_none_for_a_saved_part(settings, budget) -> None:
    mp4 = make_clip(settings.work_dir / "123" / "123.mp4", size="320x180", seconds=5)
    out = mp4.parent / "transcript.json"
    post, _ = _scripted_post(["a", None])
    with pytest.raises(RuntimeError, match="Part 2 of 3"):
        transcribe_vod(mp4, "123", out, post=post, model="m", language="en", chunk_s=2, budget=budget)
    assert budget.summary()["by_purpose"]["transkribering"]["calls"] == 1  # del 2 gav fel, inget svar att betala

    post, sent = _scripted_post(["b", "c"])
    transcribe_vod(mp4, "123", out, post=post, model="m", language="en", chunk_s=2, budget=budget)

    assert len(sent) == 2
    assert budget.summary()["by_purpose"]["transkribering"]["calls"] == 3  # del 1 var sparad och loggas inte igen


def test_audio_price_reads_the_price_list_and_gives_none_for_an_unknown_model(budget) -> None:
    assert budget.audio_price("berget/Systran/faster-whisper-large-v3") == 0.0021
    assert budget.audio_price("okänd/modell") is None
