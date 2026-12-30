# ruff: noqa: F811
"""Fas 2: läget "Sök efter något". Textsök plus Haiku-tolkning och -rankning, sparat som ögonblick med källan
sok. Inga riktiga anrop till Claude, Twitch eller ffmpeg: Brain är en fejk."""

from __future__ import annotations

import json
import shutil

import pytest

from campaign import api, chat, pipeline, search
from campaign.budget import BudgetExceeded, current_run_id
from campaign.cliplog import ClipLog
from campaign.moments import Moments
from clipsmith.db.session import init_db
from clipsmith.models.candidates import CandidateMoment
from clipsmith.models.transcript import Transcript

from .conftest import PAKET
from .test_api import client  # noqa: F401  (fixture)
from .test_fas1_ogonblick import _pick
from .test_natt_lage import _run

VOD = "2925991945"
SEGMENTS = [
    {"start": 100.0, "end": 105.0, "text": " I am so angry, rage quit now", "words": []},
    {"start": 110.0, "end": 115.0, "text": " rage again and again", "words": []},
    {"start": 300.0, "end": 305.0, "text": " calm talk about the average day", "words": []},
    {"start": 600.0, "end": 605.0, "text": " what a story that was", "words": []},
    {"start": 1000.0, "end": 1010.0, "text": " thanks for watching", "words": []},
]
CHAT = [
    {
        "time_in_seconds": 302.0,
        "message": "RAGE RAGE",
        "author": "a",
        "is_clip_command": False,
        "hype_emote_count": 0,
    },
    {
        "time_in_seconds": 305.0,
        "message": "!clip",
        "author": "b",
        "is_clip_command": True,
        "hype_emote_count": 0,
    },
    {
        "time_in_seconds": 900.0,
        "message": "KEKW KEKW",
        "author": "c",
        "is_clip_command": False,
        "hype_emote_count": 2,
    },
]
LINES = {
    "version": 2,
    "span": [0, 1010],
    "lines": [{"t": 610.0, "quote": "the best story ever", "funny": 8}],
}
CANDIDATES = [
    CandidateMoment(
        t_center=700.0,
        score=30.0,
        sources=["existing_clip"],
        reasons=["Twitch clip 'x' (1200 views): 'big clutch'"],
        signal_scores={"existing_clip": 30.0},
    ),
]


class FakeBrain:
    """Svarar med answers i tur och ordning. Ett undantag kastas. Sparar modell och körning per anrop."""

    available = True
    last_usd = 0.0

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def ask(self, **kwargs):
        self.calls.append({**kwargs, "run_id": current_run_id.get()})
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def _work(settings, *, chat_log: bool = True, lines: bool = True) -> None:
    folder = settings.work_dir / VOD
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "transcript.json").write_text(
        json.dumps({"video_id": VOD, "language": "en", "segments": SEGMENTS}), encoding="utf-8"
    )
    (folder / f"{VOD}.mp4").write_bytes(b"video")
    if chat_log:
        (folder / "chat.json").write_text(
            json.dumps({"video_id": VOD, "messages": CHAT}), encoding="utf-8"
        )
    if lines:
        (folder / "repliker.json").write_text(json.dumps(LINES), encoding="utf-8")


def _done_run(settings, mode: str = "sok", query: str | None = "rage") -> int:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    init_db(settings.root / "clipsmith.db")  # samma fil som client, så att testet också går ensamt
    run_id = _run("done", VOD)
    ClipLog(settings.data_dir / "klipp.db").add_run(
        run_id,
        VOD,
        "skiimasktimmy",
        "Bodycam",
        title="Stream",
        channel_name="skiimasktimmy",
        duration_s=1010,
        mode=mode,
        query=query,
    )
    run_dir = settings.out_dir / VOD / f"run_{run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "candidates.json").write_text(
        json.dumps([c.to_dict() for c in CANDIDATES]), encoding="utf-8"
    )
    return run_id


def _terms(*terms, alternatives=()):
    return {"terms": list(terms), "alternatives": list(alternatives)}


# ---------- S1: start, sparat och Kör igen ----------


def test_s1_sok_needs_a_query_which_is_saved_and_kept_by_run_again(
    client,
    settings,
    monkeypatch,
) -> None:
    started: list[dict] = []
    monkeypatch.setattr(api, "run_campaign_vod", lambda *args, **kwargs: started.append(kwargs))
    body = {"profile": "skiimasktimmy", "vod_id": VOD, "mode": "sok"}
    assert client.post("/campaign/runs", json=body).status_code == 422
    assert client.post("/campaign/runs", json={**body, "query": "   "}).status_code == 422
    assert client.post("/campaign/runs", json={**body, "query": "x" * 201}).status_code == 422
    answer = client.post("/campaign/runs", json={**body, "query": " rage "})
    assert answer.status_code == 201, answer.text
    assert started[0]["mode"] == "sok" and started[0]["query"] == "rage"
    log = ClipLog(settings.data_dir / "klipp.db")
    assert log.run(answer.json()["id"])["query"] == "rage"
    assert client.get(f"/campaign/runs/{answer.json()['id']}").json()["query"] == "rage"

    client.app.state.active_run_id = None
    failed = _run("failed", VOD)
    log.add_run(failed, VOD, "skiimasktimmy", None, mode="sok", query="clutch")
    again = client.post(f"/campaign/runs/{failed}/retry")
    assert again.status_code == 201, again.text
    assert (started[-1]["mode"], started[-1]["query"]) == ("sok", "clutch")
    assert log.run(again.json()["id"])["query"] == "clutch"


def test_s1_the_query_is_ignored_for_other_modes(client, settings, monkeypatch) -> None:
    monkeypatch.setattr(api, "run_campaign_vod", lambda *args, **kwargs: None)
    answer = client.post(
        "/campaign/runs", json={"profile": "skiimasktimmy", "vod_id": VOD, "query": "rage"}
    )
    assert answer.status_code == 201, answer.text
    assert ClipLog(settings.data_dir / "klipp.db").run(answer.json()["id"])["query"] is None


# ---------- S2, S4, S5: körningen i läget sok ----------


def _pipeline_setup(settings, monkeypatch, candidates: list[CandidateMoment]) -> dict:
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    _work(settings)
    mp4 = settings.work_dir / VOD / f"{VOD}.mp4"
    calls: dict = {}

    def never(name):
        return lambda *a, **k: calls.update({name: calls.get(name, 0) + 1})

    monkeypatch.setattr(pipeline, "download_vod", lambda vod_id, work_dir, **k: mp4)
    monkeypatch.setattr(pipeline, "_twitch_ids", lambda *a: ("", ""))
    monkeypatch.setattr(
        pipeline,
        "process_vod",
        lambda *a, **k: (mp4.parent / "candidates.json").write_text(
            json.dumps([c.to_dict() for c in candidates]), encoding="utf-8"
        ),
    )
    for name in ("get_provider", "select_clips", "cut_picks", "finish", "_whole_transcript"):
        monkeypatch.setattr(pipeline, name, never(name))
    monkeypatch.setattr(pipeline.repliker, "add_lines", never("repliker"))
    return calls


@pytest.mark.parametrize("candidates", [CANDIDATES, []])
def test_s2_s5_sok_mode_searches_instead_of_selecting(
    client,
    settings,
    monkeypatch,
    candidates,
) -> None:
    calls = _pipeline_setup(settings, monkeypatch, candidates)
    fake = FakeBrain(
        _terms("rage", "story"),
        {
            "moments": [
                {
                    "id": 1,
                    "score": 90,
                    "title": "Rage quit",
                    "reason": "He rages",
                    "start_s": 98,
                    "end_s": 125,
                }
            ]
        },
    )
    monkeypatch.setattr(chat, "brain", lambda settings: fake)
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="sok", query="rage moments")

    pipeline.run_campaign_vod(
        run_id, VOD, "skiimasktimmy", None, settings, mode="sok", query="rage moments"
    )

    assert calls == {}  # inget urval, inga repliker, ingen klippning, ingen finish
    detail = client.get(f"/campaign/runs/{run_id}").json()
    assert detail["status"] == "done", detail
    assert "1 moment" in detail["message"]
    assert detail["moments"] == 1
    assert [(c["model"], c["run_id"]) for c in fake.calls] == [(settings.review_model, run_id)] * 2
    rows = Moments(log.db_path).of_run(run_id)
    assert [(r["source"], r["title"], r["start_s"], r["score"]) for r in rows] == [
        ("sok", "Rage quit", 98.0, 90)
    ]


def test_s4_at_most_20_ranked_moments_and_clip_these_clips_a_search_moment(
    client,
    settings,
    monkeypatch,
) -> None:
    run_id = _done_run(settings)
    many = [
        {"id": 1, "score": 80, "title": f"T{i}", "reason": "r", "start_s": 100, "end_s": 125}
        for i in range(30)
    ]
    monkeypatch.setattr(
        chat, "brain", lambda settings: FakeBrain(_terms("rage"), {"moments": many})
    )
    found = search.search_run(settings, run_id, "rage")
    assert len(found["rows"]) <= 20

    seen: dict = {}
    monkeypatch.setattr(
        pipeline,
        "cut_picks",
        lambda mp4, transcript, picks, run_dir, cfg, encoder: seen.update(
            cut=[(p.pick.start_offset_s, p.pick.end_offset_s, p.pick.include) for p in picks]
        ),
    )
    monkeypatch.setattr(pipeline, "finish", lambda *a, **k: [{"file": "clip_01.mp4", "id": 7}])
    moment = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    assert moment["source"] == "sok"
    answer = client.post(
        f"/campaign/runs/{run_id}/moments/clip", json={"moment_ids": [moment["id"]]}
    )
    assert answer.status_code == 202, answer.text
    assert seen["cut"] == [(moment["start_s"], moment["end_s"], True)]
    after = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"][0]
    assert (after["status"], after["clip_id"]) == ("klippt", 7)


def test_s4_the_clip_length_keeps_the_campaign_bounds(settings, monkeypatch) -> None:
    run_id = _done_run(settings)
    monkeypatch.setattr(
        chat,
        "brain",
        lambda settings: FakeBrain(
            _terms("rage"),
            {
                "moments": [
                    {
                        "id": 1,
                        "score": 80,
                        "title": "Long",
                        "reason": "r",
                        "start_s": 100,
                        "end_s": 400,
                    }
                ]
            },
        ),
    )
    row = search.search_run(settings, run_id, "rage")["rows"][0]
    assert 15 <= row["end_s"] - row["start_s"] <= 45  # config.timmy.yaml: 15-45 s


# ---------- S3: textsöket ----------


def test_s3_text_search_finds_transcript_chat_clip_command_emotes_lines_and_reasons() -> None:
    transcript = Transcript.from_json(
        json.dumps({"video_id": VOD, "language": "en", "segments": SEGMENTS})
    )
    windows = search.text_search(
        ["rage", "!clip", "kekw", "story", "clutch"], transcript, CHAT, LINES["lines"], CANDIDATES
    )
    hits = {round(w["start"]): w["hits"] for w in windows}
    assert hits[100] == {"rage": 2}  # två rader inom 20 s blir ett fönster
    assert hits[302] == {"rage": 2, "!clip": 1}  # chatten, och "average" är inte "rage"
    assert hits[600] == {"story": 2}  # transkriptet och repliken
    assert hits[700] == {"clutch": 1}  # kandidatens skäl
    assert hits[900] == {"kekw": 2}  # emotes i chatten
    assert windows[0]["score"] >= windows[-1]["score"]


# ---------- S6: fel från AI ----------


def test_s6_interpret_failure_uses_the_query_words_and_rank_failure_the_text_order(
    settings, monkeypatch
) -> None:
    run_id = _done_run(settings)
    fake = FakeBrain(RuntimeError("nej"), RuntimeError("nej"))
    monkeypatch.setattr(chat, "brain", lambda settings: fake)
    found = search.search_run(settings, run_id, "Rage story")
    assert found["terms"] == ["rage", "story"]
    assert found["ranked"] is False
    assert len(found["rows"]) == 3  # 100 s, 302 s och 600 s
    assert all(row["source"] == "sok" for row in found["rows"])


def test_s6_budget_exceeded_is_not_tried_again(settings, monkeypatch) -> None:
    run_id = _done_run(settings)
    fake = FakeBrain(BudgetExceeded("taket"))
    monkeypatch.setattr(chat, "brain", lambda settings: fake)
    found = search.search_run(settings, run_id, "rage")
    assert len(fake.calls) == 1  # ingen rankning efter taket
    assert found["ranked"] is False and found["rows"]


# ---------- S7, S8, E2: sökvägen på en körning ----------


def test_s7_e2_search_in_a_run_adds_new_hits_without_duplicates(
    client, settings, monkeypatch
) -> None:
    run_id = _done_run(settings, mode="ogonblick", query=None)
    Moments(settings.data_dir / "klipp.db").add(run_id, VOD, [_pick(100, 125, "Old one")], None)
    monkeypatch.setattr(
        chat,
        "brain",
        lambda settings: FakeBrain(
            _terms("rage", "story"),
            {
                "moments": [
                    {
                        "id": 1,
                        "score": 90,
                        "title": "Dup",
                        "reason": "r",
                        "start_s": 100,
                        "end_s": 125,
                    },
                    {
                        "id": 2,
                        "score": 70,
                        "title": "Chat rage",
                        "reason": "r",
                        "start_s": 295,
                        "end_s": 320,
                    },
                ]
            },
        ),
    )
    answer = client.post(f"/campaign/runs/{run_id}/moments/search", json={"query": "rage"})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["query"], body["ranked"], body["added"]) == ("rage", True, 1)
    assert [m["title"] for m in body["moments"]] == [
        "Old one",
        "Chat rage",
    ]  # det befintliga visas som träff
    assert body["terms"] == ["rage", "story"]
    listed = client.get(f"/campaign/runs/{run_id}/moments").json()["moments"]
    assert len(listed) == 2
    new = next(m for m in listed if m["title"] == "Chat rage")
    assert new["source"] == "sok"
    assert "matches 'rage' ×2" in new["why"] and "!clip ×1" in new["why"]
    assert next(m for m in listed if m["title"] == "Old one")["why"] == []


def test_s7_no_hits_gives_the_alternatives(client, settings, monkeypatch) -> None:
    run_id = _done_run(settings)
    monkeypatch.setattr(
        chat, "brain", lambda settings: FakeBrain(_terms("zzz", alternatives=["rage", "funny"]))
    )
    body = client.post(f"/campaign/runs/{run_id}/moments/search", json={"query": "zzz"}).json()
    assert (body["moments"], body["added"], body["alternatives"]) == ([], 0, ["rage", "funny"])


def test_s8_errors_by_the_contract(client, settings, monkeypatch) -> None:
    monkeypatch.setattr(chat, "brain", lambda settings: FakeBrain())
    assert (
        client.post("/campaign/runs/999/moments/search", json={"query": "rage"}).status_code == 404
    )
    run_id = _done_run(settings)
    for query in ("", "   ", "x" * 201):
        assert (
            client.post(
                f"/campaign/runs/{run_id}/moments/search", json={"query": query}
            ).status_code
            == 422
        )
    (settings.work_dir / VOD / "transcript.json").unlink()
    assert (
        client.post(f"/campaign/runs/{run_id}/moments/search", json={"query": "rage"}).status_code
        == 409
    )


def test_e2_moments_mode_saves_why(settings, monkeypatch) -> None:
    calls = _pipeline_setup(settings, monkeypatch, CANDIDATES)
    pick = _pick(98, 125, "Rage", sources=("audio_energy", "existing_clip"))
    pick.candidate.reasons = ["Twitch clip 'x' (1200 views): 'big'"]
    monkeypatch.setattr(pipeline, "get_provider", lambda *a, **k: object())
    monkeypatch.setattr(pipeline, "select_clips", lambda *a, **k: [pick])
    init_db(settings.root / "clipsmith.db")  # samma fil som client, så att testet också går ensamt
    run_id = _run("pending", VOD)
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(run_id, VOD, "skiimasktimmy", None, mode="ogonblick")
    pipeline.run_campaign_vod(run_id, VOD, "skiimasktimmy", None, settings, mode="ogonblick")
    assert "cut_picks" not in calls
    row = Moments(log.db_path).of_run(run_id)[0]
    assert json.loads(row["why"]) == ["Twitch clip with 1,200 views", "loud audio"]


# ---------- I1: förslag på sökningar ----------


def test_i1_search_ideas_from_titles_hashtags_genre_and_general(
    client, settings, monkeypatch
) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    log.add_run(1, VOD, "skiimasktimmy", "Bodycam")
    for title, status in (
        ("Insane sniper clutch", "godkand"),
        ("Sniper clutch again", "postad"),
        ("Boring talk", "nekad"),
    ):
        log.add(
            vod_id=VOD,
            profile="skiimasktimmy",
            file=f"/x/{title}.mp4",
            title=title,
            caption="",
            status=status,
        )
    viral = settings.data_dir / "viral"
    viral.mkdir(parents=True)
    (viral / "skiimasktimmy.json").write_text(
        json.dumps([{"title": "crazy moment #bodycam #fps", "hashtags": ["Clutch"]}]),
        encoding="utf-8",
    )
    profile = search.load_profile("skiimasktimmy", settings.profiles_dir)
    monkeypatch.setattr(search, "load_profile", lambda *a: profile)
    profile.genre = "fps"  # type: ignore[attr-defined]  # fältet läggs till av arbetare G
    monkeypatch.setattr(chat, "brain", lambda settings: pytest.fail("inget AI-anrop"))

    ideas = client.get(
        "/campaign/profiles/skiimasktimmy/search-ideas", params={"game": "Bodycam"}
    ).json()["ideas"]
    assert ideas[:3] == ["sniper", "clutch", "insane"]
    assert "boring" not in ideas
    assert ideas.index("bodycam") < ideas.index("ace") < ideas.index("rage")
    assert len(ideas) <= 8 and len(set(ideas)) == len(ideas)
    assert client.get("/campaign/profiles/finnsinte/search-ideas").status_code in (400, 404)


# ---------- G8: grunden i urvalets prompt ----------


def test_g8_the_base_comes_before_the_taste_and_the_memory(settings, monkeypatch) -> None:
    from campaign import grund
    from campaign.profile import load_profile

    monkeypatch.setattr(grund, "prompt_text", lambda profile, data_dir=None: "VIRAL BASE")
    monkeypatch.setattr(pipeline, "selection_memory", lambda *a: "MEMORY")
    monkeypatch.setattr("campaign.taste.taste_text", lambda *a: "TASTE")
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    text = pipeline._with_memory("jump scares", profile, settings)
    assert text.index("jump scares") < text.index("VIRAL BASE") < text.index(pipeline.WINS)
    assert text.index(pipeline.WINS) < text.index("TASTE") < text.index("MEMORY")
    monkeypatch.setattr(grund, "prompt_text", lambda profile, data_dir=None: "")  # KLIPP_GRUND=0
    assert (
        pipeline._with_memory("jump scares", profile, settings) == "jump scares\n\nTASTE\n\nMEMORY"
    )
