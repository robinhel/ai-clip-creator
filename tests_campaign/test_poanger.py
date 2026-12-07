"""Korta klipp: självständiga poänger på 4-12 s ur transkriptet (campaign.poanger). Falsk Brain, inga anrop."""

from __future__ import annotations

import json

import pytest

from campaign import poanger

VOD = "123456"


def _w(word: str, start: float, end: float) -> dict:
    return {"word": word, "start": start, "end": end, "probability": 0.9}


# Meningar: 0 (10.0-12.0), 1 (12.5-17.0), 2 (17.5-19.0), 3 (30.0-31.0), 4 (40.0-60.0), 5 (61.0-66.0)
SEGMENTS = [
    {
        "start": 10.0,
        "end": 19.0,
        "text": " Love is fake. Money is real, you know that. Trust me.",
        "words": [
            _w(" Love", 10.0, 10.5),
            _w(" is", 10.5, 11.0),
            _w(" fake.", 11.0, 12.0),
            _w(" Money", 12.5, 13.0),
            _w(" is", 13.0, 13.5),
            _w(" real,", 13.5, 14.0),
            _w(" you", 14.0, 15.0),
            _w(" know", 15.0, 16.0),
            _w(" that.", 16.0, 17.0),
            _w(" Trust", 17.5, 18.0),
            _w(" me.", 18.0, 19.0),
        ],
    },
    {"start": 30.0, "end": 31.0, "text": " Okay.", "words": [_w(" Okay.", 30.0, 31.0)]},
    {
        "start": 40.0,
        "end": 60.0,
        "text": " This is a very long story",
        "words": [
            _w(" This", 40.0, 41.0),
            _w(" is", 41.0, 50.0),
            _w(" a", 50.0, 55.0),
            _w(" long", 55.0, 60.0),
        ],
    },
    {
        "start": 61.0,
        "end": 66.0,
        "text": " Use code TJR on stake.",
        "words": [
            _w(" Use", 61.0, 62.0),
            _w(" code", 62.0, 63.0),
            _w(" TJR", 63.0, 64.0),
            _w(" on", 64.0, 65.0),
            _w(" stake.", 65.0, 66.0),
        ],
    },
]


def _point(start: int, end: int, kind: str = "claim", score: int = 80) -> dict:
    return {"start": start, "end": end, "kind": kind, "score": score, "reason": "stark poäng"}


class FakeBrain:
    available = True
    last_usd = 0.0

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def ask(self, **kwargs):
        self.calls.append(kwargs)
        return self.answers.pop(0)


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("KLIPP_ROOT", str(tmp_path))
    folder = tmp_path / "work" / VOD
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": VOD, "language": "en", "segments": SEGMENTS}), encoding="utf-8"
    )
    return folder


def test_sentence_indexes_become_seconds_on_whole_sentences(work) -> None:
    brain = FakeBrain({"points": [_point(0, 1, "joke", 90)]})
    found = poanger.find(VOD, brain=brain)
    assert found == [
        {
            "vod_id": VOD,
            "start_s": 10.0,
            "end_s": 17.0,
            "text": "Love is fake. Money is real, you know that.",
            "kind": "joke",
            "score": 90,
            "reason": "stark poäng",
            "title": "",
        }
    ]
    assert len(brain.calls) == 1
    call = brain.calls[0]
    assert (
        call["purpose"] == "poanger" and "[1]" in call["content"] and "Trust me." in call["content"]
    )
    assert json.loads((work / "poanger.json").read_text(encoding="utf-8")) == found


def test_too_short_and_too_long_points_are_dropped(work) -> None:
    brain = FakeBrain({"points": [_point(3, 3), _point(4, 4), _point(0, 2)]})
    found = poanger.find(VOD, brain=brain)
    assert [(p["start_s"], p["end_s"]) for p in found] == [(10.0, 19.0)]


def test_gambling_is_dropped(work) -> None:
    brain = FakeBrain({"points": [_point(5, 5), _point(1, 2)]})
    found = poanger.find(VOD, brain=brain)
    assert all("stake" not in p["text"].lower() for p in found)
    assert [p["start_s"] for p in found] == [12.5]


def test_bad_indexes_are_dropped(work) -> None:
    brain = FakeBrain({"points": [_point(2, 1), _point(0, 99), _point(-1, 1)]})
    assert poanger.find(VOD, brain=brain) == []


def test_the_word_filter() -> None:
    assert poanger.banned("Use code TJR on stake")
    assert poanger.banned("go to the casino and play slots")
    assert poanger.banned("buy this memecoin now")
    assert poanger.banned("you should invest in this stock")
    assert not poanger.banned("Love is fake, money is real")


def test_the_cache_is_read_without_a_new_call_and_force_asks_again(work) -> None:
    first = poanger.find(VOD, brain=FakeBrain({"points": [_point(0, 1)]}))
    idle = FakeBrain()
    assert poanger.find(VOD, brain=idle) == first and idle.calls == []
    again = FakeBrain({"points": [_point(1, 2, "tip", 70)]})
    found = poanger.find(VOD, brain=again, force=True)
    assert len(again.calls) == 1 and found[0]["kind"] == "tip"


def test_a_bad_vod_id_is_refused(work) -> None:
    with pytest.raises(ValueError):
        poanger.find("../x", brain=FakeBrain())


# Fixrunda 1


def test_the_word_filter_catches_more_gambling_and_advice() -> None:
    for text in (
        "we play for high stakes",
        "I won at poker",
        "roulette is fun",
        "blackjack all night",
        "the casino was crazy",
        "I bet on the game",
        "never gamble",
        "you should buy this now",
        "buy bitcoin today",
        "put your money in index funds",
    ):
        assert poanger.banned(text), text
    assert not poanger.banned("I bought a house for cash")


def test_the_answer_goes_through_brain_with_sonnet_and_is_logged_in_the_budget(
    settings, budget
) -> None:
    from campaign.brain import Brain

    from .conftest import FakeClient

    folder = settings.work_dir / VOD
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(json.dumps({"segments": SEGMENTS}), encoding="utf-8")
    brain = Brain(settings, budget, client=FakeClient({"points": [_point(0, 1)]}))

    found = poanger.find(VOD, brain=brain, settings=settings)

    assert len(found) == 1
    call = brain._client.messages.calls[0]
    assert "sonnet" in call["model"]
    assert budget.summary()["by_purpose"]["poanger"]["calls"] == 1


def test_settings_point_out_the_work_folder(settings) -> None:
    """Utan KLIPP_ROOT: settings styr var transkriptet och cachen ligger."""
    folder = settings.work_dir / VOD
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(json.dumps({"segments": SEGMENTS}), encoding="utf-8")
    found = poanger.find(VOD, brain=FakeBrain({"points": [_point(0, 1)]}), settings=settings)
    assert len(found) == 1 and (folder / "poanger.json").exists()


def test_an_empty_answer_is_not_cached(work) -> None:
    assert poanger.find(VOD, brain=FakeBrain({"points": []})) == []
    assert not (work / "poanger.json").exists()
    again = FakeBrain({"points": [_point(0, 1)]})
    assert len(poanger.find(VOD, brain=again)) == 1 and len(again.calls) == 1


def _long_segments() -> list[dict]:
    """En mening var 50:e sekund i 70 minuter (rad i börjar på i * 50 s och är 5 s lång)."""
    return [
        {
            "start": i * 50.0,
            "end": i * 50.0 + 5,
            "text": f" Point number {i}.",
            "words": [_w(f" Point number {i}.", i * 50.0, i * 50.0 + 5)],
        }
        for i in range(84)
    ]


def test_a_long_video_is_asked_in_windows_of_30_minutes_without_duplicates(work) -> None:
    (work / "transcript.json").write_text(
        json.dumps({"segments": _long_segments()}), encoding="utf-8"
    )
    # Rad 35 (1750 s) ligger i överlappet mellan fönster 1 och 2.
    brain = FakeBrain(
        {"points": [_point(35, 35, score=70)]},
        {"points": [_point(35, 35, score=80), _point(40, 40)]},
        {"points": []},
    )
    found = poanger.find(VOD, brain=brain)

    assert len(brain.calls) == 3
    first, second, third = (call["content"] for call in brain.calls)
    assert "[0]" in first and "[35]" in first and "[36]" not in first
    assert "[35]" in second and "[71]" in second and "[0]" not in second
    assert "[72]" in third and "[83]" in third
    assert sorted(p["start_s"] for p in found) == [1750.0, 2000.0]
    assert next(p for p in found if p["start_s"] == 1750.0)["score"] == 80


# Fixrunda 3


def test_the_point_gets_its_hook_title(work) -> None:
    """D3: Claude skriver en kort krok-titel i samma anrop. Den kortas på helt ord till högst 80 tecken."""
    answer = {**_point(0, 1), "title": "  Love is   fake, money is real "}
    long = {**_point(4, 5) , "title": "x"}  # för lång poäng, släpps ändå
    found = poanger.find(VOD, brain=FakeBrain({"points": [answer, long]}))
    assert [p["title"] for p in found] == ["Love is fake, money is real"]
    assert "title" in poanger.SCHEMA["properties"]["points"]["items"]["required"]


def test_points_with_swear_words_are_dropped(work) -> None:
    """D5: regelkontrollen nekar svordomar (rubrik.SWEAR), så sådana poänger tas bort, i texten och i titeln."""
    assert poanger.banned("this is fucking crazy") and poanger.banned("that's bullshit")
    assert not poanger.banned("love is fake")
    swear_title = {**_point(0, 1), "title": "Holy shit"}
    assert poanger.find(VOD, brain=FakeBrain({"points": [swear_title]})) == []


def test_the_prompt_asks_for_all_points_and_no_swearing() -> None:
    """D5: alla självständiga poänger, 8-12 per 30 min när de finns, inga svordomar."""
    assert "8 to 12" in poanger.SYSTEM and "swear" in poanger.SYSTEM.lower()
    assert "title" in poanger.SYSTEM
