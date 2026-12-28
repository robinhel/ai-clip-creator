"""Kampanjsessionen: minnet, låset per kampanj, profil och konto, och kostnadsramen. Inga nätverksanrop."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from campaign import api
from campaign.budget import budget_from_settings
from campaign.cliplog import ClipLog
from campaign.kampanjsession import Sessions, SessionMissing, SessionTaken
from clipsmith.api.app import app

from .test_kanalpaket import connect_accounts

P = "skiimasktimmy"
NOW = datetime(2026, 12, 28, 20, 0, tzinfo=UTC)
REF = "kazlic/clipping"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def sessions(settings, clock) -> Sessions:
    connect_accounts(settings)
    return Sessions(settings, now=clock)


def start(sessions: Sessions, ref: str = REF, owner: str = "a", **more) -> dict:
    return sessions.open(ref, ref.split("/")[0].title(), f"Session {owner}", owner, **more)


def race(calls: list) -> list:
    """Kör anropen samtidigt i var sin tråd. Ger svaren och felen."""
    ready, out = threading.Barrier(len(calls)), []

    def work(call) -> None:
        ready.wait()
        try:
            out.append(call())
        except Exception as error:  # testet räknar felen
            out.append(error)

    threads = [threading.Thread(target=work, args=(call,)) for call in calls]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return out


# ---------- låset per kampanj ----------


def test_a_new_session_starts_at_choose_with_no_cost_frame(sessions):
    session = start(sessions)
    assert session["ref"] == REF and session["title"] == "Kazlic" and session["owner"] == "a"
    assert session["step"] == "choose" and session["budget_usd"] == 0
    assert session["closed_at"] is None and session["notes"] == []


def test_another_owner_cannot_open_a_taken_campaign(sessions):
    start(sessions)
    with pytest.raises(SessionTaken, match="Session a.*2026-12-28 21:00"):  # svensk tid
        start(sessions, owner="b")
    with pytest.raises(SessionTaken):
        start(sessions, " KAZLIC/clipping ", owner="b")


def test_simultaneous_opens_give_one_winner(settings, sessions):
    out = race([lambda n=n: start(Sessions(settings), owner=f"o{n}") for n in range(8)])
    assert [type(x) for x in out].count(dict) == 1
    assert [type(x) for x in out].count(SessionTaken) == 7
    assert len(sessions.list()["sessions"]) == 1


def test_simultaneous_takeovers_of_a_silent_session_give_one_winner(settings, sessions, clock):
    start(sessions)
    clock.now += timedelta(hours=13)
    out = race([lambda n=n: start(Sessions(settings, now=clock), owner=f"o{n}") for n in range(8)])
    assert [type(x) for x in out].count(dict) == 1


def test_the_same_owner_gets_the_session_back(sessions):
    first = start(sessions)
    assert start(sessions)["id"] == first["id"]


def test_a_session_is_free_after_twelve_silent_hours(sessions, clock):
    first = start(sessions)
    clock.now += timedelta(hours=12, seconds=-1)
    assert sessions.list()["sessions"][0]["free"] is False
    with pytest.raises(SessionTaken):
        start(sessions, owner="b")
    clock.now += timedelta(seconds=1)
    assert sessions.list()["sessions"][0]["free"] is True
    taken = start(sessions, owner="b")
    assert (taken["id"], taken["owner"], taken["name"]) == (first["id"], "b", "Session b")
    assert sessions.list()["sessions"][0]["free"] is False


def test_an_update_keeps_the_session_alive(sessions, clock):
    session = start(sessions)
    clock.now += timedelta(hours=11)
    sessions.update(session["id"], "a", {"next_step": "Read the rules"})
    clock.now += timedelta(hours=11)
    with pytest.raises(SessionTaken):
        start(sessions, owner="b")


def test_the_old_owner_cannot_write_after_a_takeover(sessions):
    session = start(sessions)
    start(sessions, owner="b", take_over=True)
    with pytest.raises(SessionTaken, match="Session b"):
        sessions.update(session["id"], "a", {"next_step": "x"})
    with pytest.raises(SessionTaken):
        sessions.enter(session["id"], "a")
    assert sessions.update(session["id"], "b", {"next_step": "y"})["next_step"] == "y"


def test_a_closed_session_frees_the_campaign_and_cannot_be_written(sessions):
    session = start(sessions)
    done = sessions.update(
        session["id"], "a", {"closed": True, "note": {"kind": "result", "text": "Paid 40 USD"}}
    )
    assert done["closed_at"] and done["notes"][0]["text"] == "Paid 40 USD"
    with pytest.raises(SessionTaken, match="closed"):
        sessions.update(session["id"], "a", {"next_step": "x"})
    assert sessions.list()["sessions"][0]["free"] is True
    again = start(sessions, owner="b")
    assert again["id"] != session["id"]
    assert [s["free"] for s in sessions.list()["sessions"]] == [False, False]


# ---------- låset per profil och konto ----------


@pytest.mark.parametrize(
    ("field", "mine", "theirs"),
    [
        ("tiktok", "tt1", "tt1"),
        ("tiktok", "tt1", "@TimmyTok "),  # id mot namn
        ("tiktok", "timmytok", "TT1"),
        ("tiktok", "clipvault.hq26", "@ClipVault.HQ26"),  # inte kopplat än
        ("youtube", "UC1", "@TimmyClips"),
        ("youtube", "Timmy Clips", "uc1"),
        ("instagram", "ig1", "@timmyig"),
        ("instagram", "Ny.Profil", "@ny.profil"),
        ("profile", P, P),
    ],
)
def test_two_open_sessions_cannot_share_a_profile_or_an_account(sessions, field, mine, theirs):
    one, two = start(sessions), start(sessions, "xqc/clips", "b")
    sessions.update(one["id"], "a", {field: mine})
    with pytest.raises(SessionTaken, match="Session a"):
        sessions.update(two["id"], "b", {field: theirs})
    assert sessions.get(two["id"])[field] is None
    sessions.update(one["id"], "a", {"closed": True})
    assert sessions.update(two["id"], "b", {field: theirs})[field]


def test_the_account_is_saved_as_its_id_or_as_it_was_written(sessions):
    session = start(sessions)
    saved = sessions.update(
        session["id"], "a", {"tiktok": "@TimmyTok", "instagram": " @Ny.Profil "}
    )
    assert (saved["tiktok"], saved["instagram"]) == ("tt1", "Ny.Profil")
    assert sessions.update(session["id"], "a", {"tiktok": None})["tiktok"] is None


def test_a_name_saved_before_the_account_was_connected_still_locks(settings, clock):
    sessions = Sessions(settings, now=clock)
    one, two = start(sessions), start(sessions, "xqc/clips", "b")
    assert sessions.update(one["id"], "a", {"tiktok": "timmytok"})["tiktok"] == "timmytok"
    connect_accounts(settings)
    with pytest.raises(SessionTaken):
        sessions.update(two["id"], "b", {"tiktok": "tt1"})


def test_simultaneous_claims_of_an_account_give_one_winner(settings, sessions):
    ids = [start(sessions, f"c{n}/x", f"o{n}")["id"] for n in range(6)]
    out = race(
        [
            lambda n=n, i=i: Sessions(settings).update(
                i, f"o{n}", {"tiktok": "tt1" if n % 2 else "@timmytok"}
            )
            for n, i in enumerate(ids)
        ]
    )
    assert [type(x) for x in out].count(dict) == 1
    assert [type(x) for x in out].count(SessionTaken) == 5


@pytest.mark.parametrize("field", ["ref", "profile", "tiktok", "youtube", "instagram"])
def test_the_database_itself_holds_the_lock(settings, sessions, field):
    row = {"ref": "r1", "title": "t", "name": "n", "owner": "o", "step": "choose"}
    row |= {"created": "x", "seen_at": "x"}
    sql = "INSERT INTO campaign_sessions ({}) VALUES ({})"
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        for other in ({field: "Same"}, {"ref": "r2", field: "sAME"}):
            data = row | other
            insert = sql.format(", ".join(data), ", ".join("?" * len(data)))
            if other.get(field) == "Same":
                db.execute(insert, tuple(data.values()))
                continue
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(insert, tuple(data.values()))


# ---------- fälten ----------


@pytest.mark.parametrize(
    "bad",
    [
        {"profile": "no-such"},
        {"profile": "../x"},
        {"step": "dance"},
        {"step": None},
        {"budget_usd": -1},
        {"budget_usd": 50.01},
        {"budget_usd": float("nan")},
        {"budget_usd": None},
        {"note": {"kind": "gossip", "text": "x"}},
        {"note": {"kind": "rule", "text": "  "}},
        {"next_step": "x" * 10_000},
        {"note": {"kind": "rule", "text": "x" * 10_000}},
    ],
)
def test_bad_values_are_refused_and_nothing_is_saved(sessions, bad):
    session = start(sessions)
    with pytest.raises(ValueError):
        sessions.update(session["id"], "a", {"waiting": "Join", **bad})
    assert sessions.get(session["id"])["waiting"] is None


@pytest.mark.parametrize("field", ["ref", "title", "name", "owner"])
def test_open_needs_all_texts(sessions, field):
    data = {"ref": REF, "title": "T", "name": "N", "owner": "a", field: " "}
    with pytest.raises(ValueError, match=field):
        sessions.open(**data)


def test_a_missing_session(sessions):
    with pytest.raises(SessionMissing):
        sessions.get(99)
    with pytest.raises(SessionMissing):
        sessions.update(99, "a", {})


def test_a_new_session_reads_all_it_needs_to_continue(settings, sessions):
    session = start(sessions)
    log = ClipLog(settings.data_dir / "klipp.db")
    clip = log.add(vod_id="1", profile=P, file="a.mp4", title="A", caption="", status="postad")
    log.add(vod_id="1", profile=P, file="b.mp4", title="B", caption="")
    other = log.add(vod_id="1", profile="other", file="c.mp4", title="C", caption="")
    post = log.add_post(clip, "tiktok", "https://www.tiktok.com/@timmytok/video/1", account="tt1")
    log.update_post(post, views=2500, likes=30)
    log.add_post(other, "tiktok", "https://www.tiktok.com/@x/video/2")
    for kind, text in (("rule", "Tag the creator"), ("lesson", "Short hooks win")):
        sessions.update(session["id"], "a", {"note": {"kind": kind, "text": text}})
    sessions.update(
        session["id"],
        "a",
        {
            "profile": P,
            "step": "measure",
            "next_step": "Measure",
            "waiting": "Submit",
            "budget_usd": 5,
        },
    )
    seen = sessions.get(session["id"])
    assert [(n["kind"], n["text"]) for n in seen["notes"]] == [
        ("rule", "Tag the creator"),
        ("lesson", "Short hooks win"),
    ]
    assert (seen["step"], seen["next_step"], seen["waiting"]) == ("measure", "Measure", "Submit")
    assert seen["cost"] == {"usd": 0, "budget_usd": 5, "left_usd": 5}
    assert sum(seen["clips"].values()) == 2 and seen["clips"]["renderad"] == 1
    assert len(seen["posts"]) == 1
    assert set(seen["posts"][0]) == {
        "clip_id", "platform", "account", "url", "status", "views", "likes", "created",
    }  # fmt: skip
    assert (seen["posts"][0]["clip_id"], seen["posts"][0]["views"]) == (clip, 2500)


def test_the_thirty_latest_lessons_come_from_all_sessions(sessions):
    one, two = start(sessions), start(sessions, "xqc/clips", "b")
    sessions.update(one["id"], "a", {"note": {"kind": "rule", "text": "not a lesson"}})
    for n in range(31):
        sessions.update(one["id"], "a", {"note": {"kind": "lesson", "text": f"L{n}"}})
    sessions.update(one["id"], "a", {"closed": True})
    sessions.update(two["id"], "b", {"note": {"kind": "lesson", "text": "last"}})
    lessons = sessions.list()["lessons"]
    assert len(lessons) == 30
    assert (lessons[0]["text"], lessons[0]["title"]) == ("last", "Xqc")
    assert (lessons[1]["text"], lessons[1]["title"]) == ("L30", "Kazlic")


# ---------- vägarna och märkningen, i den riktiga appen ----------


@pytest.fixture
def client(settings, monkeypatch):
    """Den riktiga appen med _local_guard, och en påhittad betald väg som kostar 0,40 dollar."""
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    connect_accounts(settings)

    def pay(purpose: str) -> None:
        budget = budget_from_settings(settings)
        budget.check()
        budget.record_apify(0.4, purpose)

    def paid(tasks: BackgroundTasks) -> dict:
        budget_from_settings(settings).check()
        tasks.add_task(pay, "job")
        return {"left": budget_from_settings(settings).left()}

    app.dependency_overrides[api.get_settings] = lambda: settings
    routes = list(app.router.routes)
    app.add_api_route("/campaign/test-paid", paid, methods=["GET", "POST"])
    try:
        yield TestClient(app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    finally:
        app.router.routes[:] = routes
        app.dependency_overrides.clear()


def headers(owner: str = "a", session: object = None) -> dict:
    return {"X-Kampanj-Owner": owner} | (
        {} if session is None else {"X-Kampanj-Session": str(session)}
    )


def opened(client, owner: str = "a", ref: str = REF, **more) -> int:
    body = {"ref": ref, "title": ref, "name": f"Session {owner}", **more}
    answer = client.post("/campaign/sessions", json=body, headers=headers(owner))
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def usage(settings) -> list[tuple]:
    budget = budget_from_settings(settings)
    with sqlite3.connect(budget.db_path) as db:
        return db.execute("SELECT purpose, session_id FROM usage ORDER BY rowid").fetchall()


def test_the_routes(client):
    one = opened(client)
    body = {"ref": REF, "title": "K", "name": "Session b"}
    taken = client.post("/campaign/sessions", json=body, headers=headers("b"))
    assert taken.status_code == 409 and "Session a" in taken.json()["detail"]
    assert client.post("/campaign/sessions", json=body).status_code == 400  # ingen ägare
    path = f"/campaign/sessions/{one}"
    assert client.patch(path, json={"step": "join"}).status_code == 400
    assert client.patch(path, json={"step": "join"}, headers=headers("b")).status_code == 409
    assert client.patch(path, json={"step": "dance"}, headers=headers()).status_code == 400
    assert client.patch(path, json={"profile": "nope"}, headers=headers()).status_code == 400
    changed = client.patch(
        path,
        json={"step": "join", "note": {"kind": "choice", "text": "Good pay"}},
        headers=headers(),
    )
    assert changed.status_code == 200 and changed.json()["notes"][0]["text"] == "Good pay"
    assert client.get(path).json() == changed.json()
    listed = client.get("/campaign/sessions").json()
    assert listed["lessons"] == [] and [s["id"] for s in listed["sessions"]] == [one]
    assert client.get("/campaign/sessions/99").status_code == 404
    assert client.patch("/campaign/sessions/99", json={}, headers=headers()).status_code == 404


def test_writes_need_the_api_key(client, monkeypatch):
    one = opened(client)
    monkeypatch.setenv("CLIPSMITH_API_KEY", "test-key")
    body = {"ref": "x/y", "title": "K", "name": "N"}
    assert client.post("/campaign/sessions", json=body, headers=headers()).status_code == 401
    assert client.patch(f"/campaign/sessions/{one}", json={}, headers=headers()).status_code == 401


def test_the_cost_of_a_background_job_lands_on_the_session(client, settings):
    one, two = opened(client), opened(client, "b", "xqc/clips")
    client.patch(f"/campaign/sessions/{one}", json={"budget_usd": 1}, headers=headers())
    client.patch(f"/campaign/sessions/{two}", json={"budget_usd": 1}, headers=headers("b"))
    answer = client.post("/campaign/test-paid", headers=headers("a", one))
    assert answer.status_code == 200 and answer.json()["left"] == pytest.approx(1.0)
    assert client.post("/campaign/test-paid").json()["left"] == pytest.approx(
        9.6
    )  # webben: dygnstaket
    assert usage(settings) == [("job", one), ("job", None)]
    cost = client.get(f"/campaign/sessions/{one}").json()["cost"]
    assert cost == {"usd": 0.4, "budget_usd": 1, "left_usd": 0.6}
    assert client.get(f"/campaign/sessions/{two}").json()["cost"]["usd"] == 0


def test_no_frame_and_a_spent_frame_stop_only_that_session(client, settings):
    one, two = opened(client), opened(client, "b", "xqc/clips")
    assert client.post("/campaign/test-paid", headers=headers("a", one)).status_code == 500
    assert usage(settings) == []
    client.patch(f"/campaign/sessions/{one}", json={"budget_usd": 0.4}, headers=headers())
    client.patch(f"/campaign/sessions/{two}", json={"budget_usd": 5}, headers=headers("b"))
    assert client.post("/campaign/test-paid", headers=headers("a", one)).status_code == 200
    assert client.post("/campaign/test-paid", headers=headers("a", one)).status_code == 500
    assert client.post("/campaign/test-paid", headers=headers("b", two)).status_code == 200
    assert client.post("/campaign/test-paid").status_code == 200
    assert usage(settings) == [("job", one), ("job", two), ("job", None)]


def test_a_lost_closed_or_unknown_session_cannot_write_anywhere(client, settings):
    one = opened(client)
    opened(client, "b", take_over=True)
    for owner, session in (("a", one), ("b", 99), ("b", "x"), ("b", 10**30), ("", one)):
        answer = client.post("/campaign/test-paid", headers=headers(owner, session))
        assert answer.status_code == 409 and answer.json()["detail"], (owner, session)
    client.patch(f"/campaign/sessions/{one}", json={"closed": True}, headers=headers("b"))
    assert client.post("/campaign/test-paid", headers=headers("b", one)).status_code == 409
    assert usage(settings) == []
    # läsa går alltid, och en ny session går alltid att öppna
    assert client.get("/campaign/sessions", headers=headers("a", one)).status_code == 200
    body = {"ref": REF, "title": "K", "name": "N"}
    again = client.post("/campaign/sessions", json=body, headers=headers("b", one))
    assert again.status_code == 201 and again.json()["id"] != one


def test_a_marked_write_keeps_the_session_alive(client, settings):
    one = opened(client)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute("UPDATE campaign_sessions SET seen_at = '2026-01-01T00:00:00+00:00'")
    client.post("/campaign/test-paid", headers=headers("a", one))
    assert client.get("/campaign/sessions").json()["sessions"][0]["free"] is False


def test_the_local_guard_runs_before_the_session_guard(client):
    one = opened(client)
    bad = headers("b", one) | {"origin": "https://evil.example"}
    assert client.post("/campaign/test-paid", headers=bad).status_code == 403
    bad = headers("b", one) | {"host": "evil.example"}
    assert client.post("/campaign/test-paid", headers=bad).status_code == 403
