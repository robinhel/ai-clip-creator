"""Lärandet når valet (etapp 1, del B): 5 exempel med transkript, drag och varför i den cachade delen av
prompten, ett nekat motexempel, och smaken som uppdateras före en körning. Påhittade Claude och viral-modul."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from clipsmith.models.transcript import Segment, Transcript, Word

from campaign import pipeline, prompts, taste, viral
from campaign.brain import Brain
from campaign.cliplog import ClipLog
from campaign.profile import load_profile

from .conftest import FakeClient
from .test_natt_korning import FakePicker, _make, _no, _yes, vod  # noqa: F401  (vod är en fixture)

# conftest stänger av start_taste_refresh i alla tester; här provas den riktiga.
START_REFRESH = pipeline.start_taste_refresh

TASTE = {
    "length_s": 31.0,
    "first_cut_s": 0.8,
    "cuts_per_min": 20.0,
    "caption_words": 3.0,
    "caption_position": "bottom",
    "hook_text": True,
    "has_face": True,
    "words_per_min": 170,
}
ANSWER = {
    "rules": ["Start on the reaction."],
    "summary_en": "Loud reactions win.",
    "examples": [{"n": n, "why": f"Principle {n}: the payoff lands fast."} for n in range(1, 6)],
}


@pytest.fixture
def root(settings, monkeypatch) -> Path:
    monkeypatch.setenv("KLIPP_ROOT", str(settings.root))
    return settings.root


def _vod_transcript(root: Path, vod_id: str, seconds: int) -> None:
    """Ett ord per sekund: ordet heter w<sekund>."""
    words = [
        Word(start=float(i), end=i + 0.5, word=f" w{i}", probability=0.9) for i in range(seconds)
    ]
    transcript = Transcript(
        video_id=vod_id,
        language="en",
        segments=[Segment(start=0.0, end=float(seconds), text="", words=words)],
    )
    path = root / "work" / vod_id / "transcript.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(transcript.to_json(), encoding="utf-8")


def _place(start: float, end: float = 0.0) -> dict:
    return {"vod_id": "2000", "start_s": start, "end_s": end or start + 20, "method": "vod_offset"}


def _clips() -> list[dict]:
    """Sju klipp: Content Rewards och Twitch blandat. Två går inte att använda (inga ord och ingen mätning)."""
    return [
        {
            "id": "tw-small",
            "source": "twitch",
            "title": "Small",
            "views": 1500,
            "outlier": 3.0,
            "duration": 25.0,
            "location": _place(10),
        },
        {
            "id": "cr-big",
            "source": "content_rewards",
            "title": "SECRET TITLE",
            "views": 56300,
            "outlier": 9.0,
            "url": "https://www.tiktok.com/@x/video/1",
            "measured": True,
            "taste": TASTE,
            "location": _place(100, 131),
        },
        {
            "id": "tw-big",
            "source": "twitch",
            "title": "Twitch title",
            "views": 31983,
            "outlier": 8.0,
            "url": "https://clips.twitch.tv/a",
            "duration": 28.0,
            "location": _place(200),
        },
        {
            "id": "cr-noplace",
            "source": "content_rewards",
            "title": "Measured only",
            "views": 17949,
            "outlier": 7.0,
            "measured": True,
            "taste": dict(TASTE, length_s=22.0, hook_text=False),
        },
        {
            "id": "tw-none",
            "source": "twitch",
            "title": "No VOD",
            "views": 90000,
            "outlier": 20.0,
            "location": None,
        },
        {
            "id": "cr-none",
            "source": "content_rewards",
            "title": "Not measured",
            "views": 80000,
            "outlier": 15.0,
            "measured": False,
            "video_url": None,
        },
        {
            "id": "tw-mid",
            "source": "twitch",
            "title": "Mid",
            "views": 5000,
            "outlier": 4.0,
            "duration": 20.0,
            "location": _place(300),
        },
        {
            "id": "link-low",
            "source": "link",
            "title": "Link",
            "views": 1241,
            "outlier": 1.0,
            "measured": True,
            "taste": TASTE,
            "location": _place(400),
        },
    ]


def _analyse(settings, budget, answer=ANSWER) -> tuple[dict, list[dict]]:
    _vod_transcript(settings.root, "2000", 500)
    viral.save("testkamp", _clips())
    client = FakeClient(answer)
    result = taste.analyse("testkamp", top_n=3, brain=Brain(settings, budget, client=client))
    return result, client.messages.calls


# ---------- 1. Fem exempel i smakfilen ----------


@pytest.mark.usefixtures("root")
def test_analyse_saves_the_five_most_viewed_usable_clips_as_examples(settings, budget) -> None:
    result, _ = _analyse(settings, budget)

    examples = result["examples"]
    assert [e["id"] for e in examples] == ["cr-big", "tw-big", "cr-noplace", "tw-mid", "tw-small"]
    assert {e["source"] for e in examples} == {
        "content_rewards",
        "twitch",
    }  # inte bara Twitch-klipp
    big = examples[0]
    assert big["views"] == 56300 and big["platform"] == "tiktok"
    assert (
        big["transcript"].startswith("w100 w101")
        and len(big["transcript"].split()) <= taste.EXAMPLE_WORDS
    )
    assert (big["length_s"], big["hook_text"], big["first_cut_s"]) == (31.0, True, 0.8)
    assert big["why"] == "Principle 1: the payoff lands fast."
    assert (
        examples[1]["length_s"] == 28.0 and examples[1]["hook_text"] is None
    )  # oredigerat Twitch-klipp
    assert (
        examples[2]["transcript"] == "" and examples[2]["length_s"] == 22.0
    )  # mätt men inte hittat i VOD:en
    assert all("title" not in e for e in examples)  # titlar sparas inte, så de når aldrig prompten
    assert taste.load_taste("testkamp")["examples"] == examples


@pytest.mark.usefixtures("root")
def test_haiku_gets_the_examples_without_titles_and_writes_one_why_each(settings, budget) -> None:
    _, calls = _analyse(settings, budget)

    sent = json.loads(calls[0]["messages"][0]["content"])
    assert [e["n"] for e in sent["examples"]] == [1, 2, 3, 4, 5]
    assert "SECRET TITLE" not in json.dumps(sent["examples"])
    assert "examples" in calls[0]["tools"][0]["input_schema"]["required"]
    assert "principle" in calls[0]["system"].lower()


@pytest.mark.usefixtures("root")
def test_an_answer_without_whys_still_saves_the_examples(settings, budget) -> None:
    result, _ = _analyse(settings, budget, answer={"rules": [], "summary_en": ""})
    assert len(result["examples"]) == 5 and all(e["why"] == "" for e in result["examples"])


# ---------- 2 och 3. Exemplen i den cachade delen av prompten, mot kopiering ----------


def _taste_file(
    settings, examples: list[dict] | None = None, updated: datetime | None = None
) -> None:
    path = settings.data_dir / "smak" / "skiimasktimmy.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    examples = (
        examples
        if examples is not None
        else [
            {
                "id": f"x{n}",
                "source": "content_rewards",
                "platform": "tiktok",
                "views": 50000 - n * 1000,
                "transcript": " ".join(f"word{i}" for i in range(taste.EXAMPLE_WORDS)),
                "length_s": 31.0,
                "hook_text": True,
                "first_cut_s": 0.8,
                "payoff_s": 6.0,
                "why": "The reaction comes before any setup.",
            }
            for n in range(1, 6)
        ]
    )
    path.write_text(
        json.dumps(
            {
                "updated": (updated or datetime.now(UTC)).isoformat(timespec="seconds"),
                "rules": [],
                "summary_en": "",
                "numbers": {},
                "examples": examples,
            }
        ),
        encoding="utf-8",
    )


def _rejected(settings, reason: str | None = "Slow start") -> int:
    _vod_transcript(settings.root, "2000", 100)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(
        vod_id="2000",
        profile="skiimasktimmy",
        file="a.mp4",
        title="Rejected title",
        caption="",
        start_s=40.0,
        end_s=50.0,
    )
    log.update(clip_id, status="nekad", **({"reject_reason": reason} if reason else {}))
    return clip_id


def test_the_block_marks_the_examples_as_guidance_and_shows_traits_and_why(settings) -> None:
    _taste_file(settings)

    text = prompts.examples_block("skiimasktimmy", settings)

    assert "guidance, not templates" in text
    assert text.count("Why: The reaction comes before any setup.") == 5
    assert "31 s long" in text and "text hook in the first 3 s" in text and "payoff 6 s in" in text
    assert "word0 word1" in text
    assert "Counterexample" not in text  # inget nekat klipp i loggen


def test_a_rejected_clip_from_the_clip_log_is_a_counterexample_without_its_title(settings) -> None:
    _taste_file(settings)
    _rejected(settings)

    text = prompts.examples_block("skiimasktimmy", settings)

    assert "Counterexample" in text and "Slow start" in text
    assert "w40 w41" in text
    assert "Rejected title" not in text


def test_no_taste_file_gives_no_block(settings) -> None:
    _rejected(settings)
    assert prompts.examples_block("skiimasktimmy", settings) == ""


def test_the_block_stays_small_so_the_run_costs_under_a_cent(settings) -> None:
    _taste_file(settings)
    _rejected(settings, reason=None)
    # ca 4 tecken per token: högst ca 650 tokens, som Claude läser ur cachen i varje val
    text = prompts.examples_block("skiimasktimmy", settings)
    assert (
        len(text) <= prompts.BLOCK_MAX
        and text.count("\nExample ") == 5
        and "Counterexample" in text
    )


def test_a_too_long_block_drops_the_least_viewed_example_and_keeps_the_counterexample(
    settings,
) -> None:
    long = " ".join("supercalifragilistic" for _ in range(taste.EXAMPLE_WORDS))
    _taste_file(
        settings,
        [
            {
                "source": "twitch",
                "platform": "twitch",
                "views": 9 - n,
                "transcript": long,
                "why": "x",
            }
            for n in range(5)
        ],
    )
    _rejected(settings)
    text = prompts.examples_block("skiimasktimmy", settings)
    assert len(text) <= prompts.BLOCK_MAX and "Counterexample" in text and "Example 5" not in text


def test_claude_sees_the_examples_in_the_stream_context(settings, vod) -> None:  # noqa: F811
    _taste_file(settings)
    vod.picker = FakePicker([_yes("clutch"), _no()])

    _make(settings, vod)

    assert vod.picker.contexts
    assert all("Why: The reaction comes before any setup." in c for c in vod.picker.contexts)


# ---------- 4. Smaken uppdateras före körningen ----------


@pytest.fixture
def fake_refresh(settings, monkeypatch):
    """Påhittad insamling och analys: sparar anropen, och en händelse som släpper analysen."""
    calls: list[str] = []
    release = threading.Event()

    def collect(profile):
        calls.append(f"collect {getattr(profile, 'name', profile)}")
        return []

    def analyse(
        profile, top_n=5, *, brain
    ):  # refresh anropar _analyse: pipeline håller redan låset
        release.wait(5)
        calls.append(f"analyse {getattr(profile, 'name', profile)}")
        _taste_file(settings)
        return {}

    monkeypatch.setattr(viral, "collect", collect)
    monkeypatch.setattr(taste, "_analyse", analyse)
    return calls, release


def _profile(settings):
    return load_profile("skiimasktimmy", settings.profiles_dir)


@pytest.mark.parametrize("age_days", [None, 8])
def test_old_or_missing_taste_is_collected_and_analysed_in_the_background(
    settings, fake_refresh, age_days
) -> None:
    calls, release = fake_refresh
    if age_days:
        _taste_file(settings, updated=datetime.now(UTC) - timedelta(days=age_days))

    thread = START_REFRESH(_profile(settings), settings)

    assert thread is not None and thread.daemon  # körningen väntar inte på tråden
    release.set()
    thread.join(5)
    assert calls == ["collect skiimasktimmy", "analyse skiimasktimmy"]
    assert not taste.is_stale("skiimasktimmy", settings.data_dir)


def test_fresh_taste_starts_nothing(settings, fake_refresh) -> None:
    _taste_file(settings, updated=datetime.now(UTC) - timedelta(days=6))
    assert START_REFRESH(_profile(settings), settings) is None
    assert fake_refresh[0] == []


def test_a_second_run_does_not_start_a_second_refresh(settings, fake_refresh) -> None:
    calls, release = fake_refresh
    first = START_REFRESH(_profile(settings), settings)
    assert START_REFRESH(_profile(settings), settings) is None
    release.set()
    first.join(5)
    assert calls.count("collect skiimasktimmy") == 1


@pytest.mark.parametrize("broken", ["collect", "analyse"])
def test_an_error_in_the_refresh_is_logged_and_never_raised(
    settings, monkeypatch, caplog, broken
) -> None:
    def boom(*a, **k):
        raise RuntimeError("Content Rewards is down")

    monkeypatch.setattr(viral, "collect", boom if broken == "collect" else lambda p: [])
    monkeypatch.setattr(taste, "_analyse", boom)

    thread = START_REFRESH(_profile(settings), settings)
    thread.join(5)

    assert "Content Rewards is down" in caplog.text
    assert START_REFRESH(_profile(settings), settings) is None  # nästa försök väntar 24 timmar
    assert taste.claim("skiimasktimmy")  # låset släpptes
    taste.release("skiimasktimmy")


@pytest.fixture
def db(tmp_path):
    from clipsmith.db.session import init_db

    init_db(tmp_path / "clipsmith.db")


@pytest.mark.usefixtures("db")
def test_run_campaign_vod_starts_the_refresh_before_the_vod_is_downloaded(
    settings, monkeypatch
) -> None:
    order: list[str] = []
    monkeypatch.setattr(
        pipeline, "start_taste_refresh", lambda profile, s: order.append(f"refresh {profile.name}")
    )
    monkeypatch.setattr(
        pipeline, "make_clips", lambda *a, **k: order.append("make_clips") or (None, "none")
    )
    monkeypatch.setattr(pipeline, "_harvest_clips", lambda *a: None)
    monkeypatch.setattr(pipeline, "_emit", lambda *a, **k: None)

    pipeline.run_campaign_vod(1, "123", "skiimasktimmy", None, settings)

    assert order == ["refresh skiimasktimmy", "make_clips"]


@pytest.mark.usefixtures("db")
def test_a_refresh_that_cannot_start_does_not_stop_the_run(settings, monkeypatch) -> None:
    done: list[str] = []

    def broken(profile, s):
        raise OSError("disk full")

    monkeypatch.setattr(pipeline, "start_taste_refresh", broken)
    monkeypatch.setattr(pipeline, "make_clips", lambda *a, **k: (None, None))
    monkeypatch.setattr(pipeline, "_harvest_clips", lambda *a: None)
    monkeypatch.setattr(pipeline, "_emit", lambda db, run_id, stage, *a, **k: done.append(stage))

    pipeline.run_campaign_vod(1, "123", "skiimasktimmy", None, settings)

    assert done == ["done"]


# ---------- Fixrunda 1 ----------


def test_the_examples_block_is_last_in_the_stream_context(settings, vod) -> None:  # noqa: F811
    _taste_file(settings)
    vod.picker = FakePicker([_yes("clutch"), _no()])

    _make(settings, vod)

    block = prompts.examples_block(_profile(settings), settings)
    assert block and all(
        c.endswith(block) for c in vod.picker.contexts
    )  # efter focus och formaten: cachen


def test_the_api_and_the_background_never_analyse_the_same_campaign_at_once(
    settings, budget
) -> None:
    assert taste.claim("testkamp")  # bakgrundsanalysen håller låset
    try:
        with pytest.raises(taste.Busy):
            taste.analyse("testkamp", brain=Brain(settings, budget, client=FakeClient(ANSWER)))
    finally:
        taste.release("testkamp")
    assert taste.claim("testkamp")
    taste.release("testkamp")


def test_a_running_analysis_from_the_api_stops_the_background_refresh(
    settings, fake_refresh
) -> None:
    assert taste.claim("skiimasktimmy")
    try:
        assert START_REFRESH(_profile(settings), settings) is None
    finally:
        taste.release("skiimasktimmy")
    assert fake_refresh[0] == []


@pytest.mark.usefixtures("root")
def test_two_writers_never_share_a_tmp_file(settings) -> None:
    errors: list[BaseException] = []

    def write(n: int) -> None:
        try:
            for i in range(20):
                taste._save_taste("testkamp", {"n": n, "i": i})
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert errors == []
    assert "n" in taste.load_taste("testkamp")
    assert list((settings.data_dir / "smak").glob("*.tmp")) == []


@pytest.mark.parametrize(
    "broken",
    ["transcript", "example", "cliplog"],
)
def test_an_error_anywhere_in_the_block_gives_no_block_and_is_logged(
    settings, caplog, broken
) -> None:
    if broken == "example":
        _taste_file(settings, [{"source": "twitch", "length_s": "long"}])
    else:
        _taste_file(settings)
    _rejected(settings)
    if broken == "transcript":
        (settings.root / "work" / "2000" / "transcript.json").write_text(
            "{trasig", encoding="utf-8"
        )
    if broken == "cliplog":
        (settings.data_dir / "klipp.db").write_bytes(b"inte en databas" * 100)

    assert prompts.examples_block("skiimasktimmy", settings) == ""
    assert "exemplen i claudes val" in caplog.text.lower()


def test_without_a_claude_key_no_refresh_starts(settings, fake_refresh) -> None:
    settings.anthropic_api_key = ""
    assert START_REFRESH(_profile(settings), settings) is None
    assert fake_refresh[0] == []


def test_a_failed_refresh_waits_24_hours(settings, fake_refresh) -> None:
    taste.mark_failed("skiimasktimmy", settings.data_dir, datetime.now(UTC) - timedelta(hours=23))
    assert START_REFRESH(_profile(settings), settings) is None

    taste.mark_failed("skiimasktimmy", settings.data_dir, datetime.now(UTC) - timedelta(hours=25))
    thread = START_REFRESH(_profile(settings), settings)
    assert thread is not None
    fake_refresh[1].set()
    thread.join(5)


def test_a_thread_that_cannot_start_releases_the_campaign(
    settings, fake_refresh, monkeypatch
) -> None:
    class Broken(threading.Thread):
        def start(self) -> None:
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(pipeline.threading, "Thread", Broken)
    with pytest.raises(RuntimeError):
        START_REFRESH(_profile(settings), settings)
    assert taste.claim("skiimasktimmy")
    taste.release("skiimasktimmy")


def test_a_taste_file_without_examples_or_with_a_naive_time_is_stale(settings) -> None:
    path = settings.data_dir / "smak" / "skiimasktimmy.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"updated": datetime.now(UTC).isoformat(), "rules": []}), encoding="utf-8"
    )
    assert taste.is_stale("skiimasktimmy", settings.data_dir)

    path.write_text(
        json.dumps({"updated": "2026-12-01T10:00:00", "examples": []}), encoding="utf-8"
    )
    assert taste.is_stale("skiimasktimmy", settings.data_dir)


def test_a_long_why_is_cut_and_its_spaces_joined() -> None:
    examples = taste._with_whys(
        [{"id": "a"}], {"examples": [{"n": 1, "why": "Fast  payoff\n" + "x " * 200}]}
    )
    why = examples[0]["why"]
    assert (
        why.startswith("Fast payoff x") and len(why) <= 160 and "  " not in why and "\n" not in why
    )


@pytest.mark.parametrize("reason", ["Bad picture", "Too long"])
def test_a_clip_rejected_for_the_picture_or_length_is_no_counterexample(settings, reason) -> None:
    _taste_file(settings)
    _rejected(settings, reason)
    assert "Counterexample" not in prompts.examples_block("skiimasktimmy", settings)


@pytest.mark.usefixtures("root")
def test_a_measurable_twitch_clip_is_always_among_the_examples(settings) -> None:
    _vod_transcript(settings.root, "2000", 900)
    clips = [
        {
            "id": f"cr{n}",
            "source": "content_rewards",
            "views": 90000 - n,
            "taste": TASTE,
            "location": None,
        }
        for n in range(6)
    ] + [{"id": "tw", "source": "twitch", "views": 10, "duration": 20.0, "location": _place(800)}]

    examples = taste._examples(clips, settings.work_dir)

    assert len(examples) == taste.EXAMPLES_N
    assert [e["id"] for e in examples] == ["cr0", "cr1", "cr2", "cr3", "tw"]


@pytest.mark.usefixtures("root")
def test_a_successful_analysis_removes_the_failed_mark(settings, budget) -> None:
    taste.mark_failed("testkamp", settings.data_dir)
    _analyse(settings, budget)
    assert not taste._failed_path("testkamp", settings.data_dir).exists()
