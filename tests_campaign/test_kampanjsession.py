"""Kampanjsessionen: minnet, låset per kampanj, profil och konto, och kostnadsramen. Inga nätverksanrop."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from campaign import api, larande, locate, pipeline, taste
from campaign.budget import (
    BudgetExceeded,
    SessionFrameExceeded,
    budget_from_settings,
    run_scope,
    session_scope,
)
from campaign.cliplog import ClipLog
from campaign.config import Settings
from campaign.kampanjsession import Sessions, SessionMissing, SessionTaken
from campaign.profile import load_profile
from clipsmith.api.app import app

from .test_kanalpaket import connect_accounts

START_REFRESH = pipeline.start_taste_refresh  # conftest stänger av den i alla tester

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


@pytest.mark.parametrize("ref", [f"{REF}/", f"/{REF}", f" /{REF}// "])
def test_slashes_around_the_ref_do_not_give_a_second_session(sessions, ref):
    one = sessions.open(ref, "K", "Session a", "a")
    assert one["ref"] == REF
    with pytest.raises(SessionTaken):
        start(sessions, REF, owner="b")
    assert start(sessions, f"{REF}/")["id"] == one["id"]
    with pytest.raises(ValueError, match="ref is missing"):
        sessions.open(" / ", "K", "K", "a")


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
    sessions.approve_budget(session["id"], 5)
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


# ---------- Robin godkänner ramen ----------


def frame(session: dict) -> tuple:
    return session["budget_usd"], session["budget_wanted_usd"]


def test_a_higher_frame_is_only_a_proposal(sessions):
    one = start(sessions)["id"]
    assert frame(sessions.get(one)) == (0, None)
    assert frame(sessions.update(one, "a", {"budget_usd": 5})) == (0, 5)
    assert sessions.get(one)["cost"]["budget_usd"] == 0
    assert frame(sessions.list()["sessions"][0]) == (0, 5)
    assert frame(sessions.approve_budget(one, 5)) == (5, None)
    assert frame(sessions.update(one, "a", {"budget_usd": 8})) == (5, 8)
    assert frame(sessions.update(one, "a", {"next_step": "x"})) == (5, 8)  # rör inte förslaget


@pytest.mark.parametrize("usd", [5, 2, 0])
def test_the_same_or_a_lower_frame_applies_at_once(sessions, usd):
    one = start(sessions)["id"]
    sessions.update(one, "a", {"budget_usd": 5})
    sessions.approve_budget(one, 5)
    sessions.update(one, "a", {"budget_usd": 9})
    assert frame(sessions.update(one, "a", {"budget_usd": usd})) == (usd, None)
    with pytest.raises(SessionTaken):
        sessions.approve_budget(one, 9)


def test_the_proposal_is_in_whole_cents_as_the_card_shows_it(sessions):
    one = start(sessions)["id"]
    assert frame(sessions.update(one, "a", {"budget_usd": 4.996})) == (0, 5)


def test_only_the_proposed_sum_of_an_open_session_can_be_approved(sessions):
    one = start(sessions)["id"]
    with pytest.raises(SessionTaken, match="no cost frame"):
        sessions.approve_budget(one, 5)
    sessions.update(one, "a", {"budget_usd": 5})
    sessions.update(one, "a", {"budget_usd": 10})  # ändrat efter att kortet lästes
    for usd in (5, 11, float("nan")):
        with pytest.raises(SessionTaken, match="10.00"):
            sessions.approve_budget(one, usd)
    assert frame(sessions.get(one)) == (0, 10)
    sessions.update(one, "a", {"closed": True})
    with pytest.raises(SessionTaken, match="closed"):
        sessions.approve_budget(one, 10)
    with pytest.raises(SessionMissing):
        sessions.approve_budget(99, 10)


def test_the_proposal_cannot_change_during_the_approval(settings, sessions):
    """Mellan att approve_budget läser förslaget och sparar det kan ingen annan skriva."""
    one = start(sessions)["id"]
    sessions.update(one, "a", {"budget_usd": 1})

    class Approving(Sessions):
        def _check_open(self, row) -> None:  # förslaget är läst men inte sparat
            with contextlib.closing(sqlite3.connect(self.db_path, timeout=0)) as other:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    other.execute("UPDATE campaign_sessions SET budget_wanted_usd = 2")

    assert frame(Approving(settings).approve_budget(one, 1)) == (1, None)


def test_a_takeover_keeps_the_approved_frame(sessions):
    one = start(sessions)["id"]
    sessions.update(one, "a", {"budget_usd": 5})
    sessions.approve_budget(one, 5)
    assert frame(start(sessions, owner="b", take_over=True)) == (5, None)


def framed(sessions: Sessions, usd: float) -> int:
    """En öppen session med en godkänd ram."""
    one = start(sessions)["id"]
    if usd:
        sessions.update(one, "a", {"budget_usd": usd})
        sessions.approve_budget(one, usd)
    return one


def test_a_running_job_follows_the_frame_as_it_is_now(settings, sessions):
    one, budget = framed(sessions, 0), budget_from_settings(settings)
    with session_scope(one):  # jobbet startade utan ram
        with pytest.raises(SessionFrameExceeded, match="no approved cost frame"):
            budget.check()
        sessions.update(one, "a", {"budget_usd": 5})
        with pytest.raises(SessionFrameExceeded):  # bara ett förslag
            budget.check()
        sessions.approve_budget(one, 5)
        budget.check()
        assert budget.left() == pytest.approx(5)
        budget.record_apify(1, "job")
        sessions.update(one, "a", {"budget_usd": 1})
        with pytest.raises(SessionFrameExceeded, match="1.00 of 1.00"):
            budget.check()
        assert budget.left() == pytest.approx(0)


def test_a_running_job_keeps_the_approved_frame_when_the_session_is_closed(settings, sessions):
    one, budget = framed(sessions, 5), budget_from_settings(settings)
    with session_scope(one):
        sessions.update(one, "a", {"closed": True})
        budget.check()
        assert budget.left() == pytest.approx(5)


@pytest.mark.parametrize(
    "broken", ["DROP TABLE campaign_sessions", "DELETE FROM campaign_sessions"]
)
def test_a_frame_that_cannot_be_read_stops_the_paid_call(settings, sessions, broken):
    one, budget = framed(sessions, 5), budget_from_settings(settings)
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(broken)
    with session_scope(one):
        for paid in (budget.check, budget.left):
            with pytest.raises(SessionFrameExceeded, match="cannot be read"):
                paid()
    budget.check()  # webben påverkas inte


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


def approved(client, session: int, usd: float, owner: str = "a") -> None:
    """Sessionen föreslår ramen och Robin trycker på Approve i webben."""
    path = f"/campaign/sessions/{session}"
    assert client.patch(path, json={"budget_usd": usd}, headers=headers(owner)).status_code == 200
    assert client.post(f"{path}/budget", json={"usd": usd}).status_code == 200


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
    assert client.get(path, headers=headers()).json() == changed.json()
    listed = client.get("/campaign/sessions").json()
    assert listed["lessons"] == [] and [s["id"] for s in listed["sessions"]] == [one]
    assert client.get("/campaign/sessions/99").status_code == 404
    assert client.patch("/campaign/sessions/99", json={}, headers=headers()).status_code == 404


def test_the_owners_id_is_never_shown_only_whether_the_session_is_yours(client):
    """Med ägarens id kan vem som helst skriva som den sessionen."""
    secret = "hemligt-agar-id"
    one = opened(client, secret, name="Anna")
    path, body = f"/campaign/sessions/{one}", {"ref": REF, "title": "K", "name": "N"}
    for marked, mine in ((headers(secret), True), (headers("b"), False), ({}, False)):
        for answer in (
            client.get(path, headers=marked),
            client.get("/campaign/sessions", headers=marked),
        ):
            assert answer.status_code == 200 and secret not in answer.text
            session = answer.json().get("sessions", [answer.json()])[0]
            assert session["mine"] is mine and "owner" not in session
    for answer in (
        client.post("/campaign/sessions", json=body, headers=headers(secret)),
        client.patch(path, json={"budget_usd": 1}, headers=headers(secret)),
        client.post(f"{path}/budget", json={"usd": 1}),
        client.patch(path, json={}, headers=headers("b")),  # 409
        client.post("/campaign/sessions", json=body, headers=headers("b")),  # 409
    ):
        assert secret not in answer.text and "owner" not in answer.json()


def test_writes_need_the_api_key(client, monkeypatch):
    one = opened(client)
    monkeypatch.setenv("CLIPSMITH_API_KEY", "test-key")
    body = {"ref": "x/y", "title": "K", "name": "N"}
    assert client.post("/campaign/sessions", json=body, headers=headers()).status_code == 401
    assert client.patch(f"/campaign/sessions/{one}", json={}, headers=headers()).status_code == 401


def test_only_the_web_can_approve_the_frame(client, monkeypatch):
    one = opened(client)
    path = f"/campaign/sessions/{one}"
    asked = client.patch(path, json={"budget_usd": 5}, headers=headers())
    assert asked.status_code == 200 and frame(asked.json()) == (0, 5)
    for marked in (headers(), headers(session=one), headers("")):
        assert client.post(f"{path}/budget", json={"usd": 5}, headers=marked).status_code == 403
    alone = {"X-Kampanj-Session": str(one)}  # utan ägare nekar SessionGuard redan före vägen
    assert client.post(f"{path}/budget", json={"usd": 5}, headers=alone).status_code == 409
    assert client.post(f"{path}/budget", json={"usd": 6}).status_code == 409
    assert client.post("/campaign/sessions/99/budget", json={"usd": 5}).status_code == 404
    monkeypatch.setenv("CLIPSMITH_API_KEY", "test-key")
    assert client.post(f"{path}/budget", json={"usd": 5}).status_code == 401
    monkeypatch.delenv("CLIPSMITH_API_KEY")
    assert frame(client.get(path).json()) == (0, 5)
    done = client.post(f"{path}/budget", json={"usd": 5})
    assert done.status_code == 200 and frame(done.json()) == (5, None)
    assert client.post(f"{path}/budget", json={"usd": 5}).status_code == 409  # inget är föreslaget


def test_a_proposed_frame_does_not_open_paid_calls(client, settings):
    one = opened(client)
    client.patch(f"/campaign/sessions/{one}", json={"budget_usd": 5}, headers=headers())
    assert client.post("/campaign/test-paid", headers=headers("a", one)).status_code == 500
    assert usage(settings) == []


def test_the_cost_of_a_background_job_lands_on_the_session(client, settings):
    one, two = opened(client), opened(client, "b", "xqc/clips")
    approved(client, one, 1)
    approved(client, two, 1, "b")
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
    approved(client, one, 0.4)
    approved(client, two, 5, "b")
    assert client.post("/campaign/test-paid", headers=headers("a", one)).status_code == 200
    assert client.post("/campaign/test-paid", headers=headers("a", one)).status_code == 500
    assert client.post("/campaign/test-paid", headers=headers("b", two)).status_code == 200
    assert client.post("/campaign/test-paid").status_code == 200
    assert usage(settings) == [("job", one), ("job", two), ("job", None)]


def test_a_call_without_the_number_counts_on_the_owners_open_session(client, settings):
    """MCP-servern glömmer numret när Claude Code startar om. Ägaren är kvar."""
    one = opened(client)
    assert client.post("/campaign/test-paid", headers=headers()).status_code == 500  # ingen ram
    approved(client, one, 0.4)
    assert client.post("/campaign/test-paid", headers=headers()).status_code == 200
    assert client.post("/campaign/test-paid", headers=headers()).status_code == 500  # ramen är slut
    assert usage(settings) == [("job", one)]


def test_an_owner_who_never_had_a_session_works_as_the_web(client, settings):
    opened(client)
    for owner in ("never", ""):
        assert client.post("/campaign/test-paid", headers=headers(owner)).status_code == 200, owner
    assert usage(settings) == [("job", None)] * 2


def test_an_owner_who_lost_the_session_must_open_it_again(client, settings):
    """Numret är borta efter en omstart, och ingen öppen session finns. Utan spärren gick anropet utan ram."""
    opened(client)
    opened(client, "b", take_over=True)
    two = opened(client, "c", "xqc/clips")
    client.patch(f"/campaign/sessions/{two}", json={"closed": True}, headers=headers("c"))
    for owner in ("a", "c"):
        refused = client.post("/campaign/test-paid", headers=headers(owner))
        assert refused.status_code == 409, owner
        assert "open_campaign_session" in refused.json()["detail"]
        assert client.get("/campaign/test-paid", headers=headers(owner)).status_code == 200  # läsa
    assert usage(settings) == [("job", None)] * 2
    again = opened(client, "c", "xqc/clips")
    approved(client, again, 5, "c")
    assert client.post("/campaign/test-paid", headers=headers("c")).status_code == 200
    assert usage(settings)[2:] == [("job", again)]


def test_an_owner_with_several_open_sessions_must_open_one_first(client, settings):
    one, two = opened(client), opened(client, "a", "xqc/clips")
    frame_of_5 = {"budget_usd": 5}
    refused = client.post("/campaign/test-paid", headers=headers())
    assert refused.status_code == 409 and "open_campaign_session" in refused.json()["detail"]
    assert (
        client.patch(f"/campaign/sessions/{two}", json=frame_of_5, headers=headers()).status_code
        == 409
    )
    assert usage(settings) == []
    assert client.get("/campaign/sessions", headers=headers()).status_code == 200
    assert opened(client) == one  # öppna går alltid, och ger numret tillbaka
    marked = headers("a", two)
    assert (
        client.patch(f"/campaign/sessions/{two}", json=frame_of_5, headers=marked).status_code
        == 200
    )
    assert client.post(f"/campaign/sessions/{two}/budget", json={"usd": 5}).status_code == 200
    assert client.post("/campaign/test-paid", headers=marked).status_code == 200
    assert usage(settings) == [("job", two)]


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


# ---------- betalda anrop utanför vägarna ----------


def test_the_taste_refresh_counts_on_the_session_but_not_on_the_run(settings, monkeypatch):
    def pay(purpose: str) -> None:
        budget_from_settings(settings).record_apify(0.4, purpose)

    monkeypatch.setattr(taste, "refresh", lambda profile, brain: pay("taste"))
    monkeypatch.setattr(larande, "run_round", lambda profile, s: pay("round"))
    monkeypatch.setattr(larande, "refresh_base", lambda profile, s: pay("base"))
    with session_scope(7), run_scope(3):
        thread = START_REFRESH(load_profile(P, settings.profiles_dir), settings)
    assert thread is not None
    thread.join(5)
    with sqlite3.connect(budget_from_settings(settings).db_path) as db:
        rows = db.execute("SELECT purpose, session_id, run_id FROM usage ORDER BY rowid").fetchall()
    assert rows == [("taste", 7, None), ("round", 7, None), ("base", 7, None)]


def test_opper_for_a_clip_stops_without_a_frame(tmp_path, settings, monkeypatch):
    mine = Settings(root=settings.root, transcribe_engine="opper", opper_api_key="key")
    calls: list = []
    monkeypatch.setattr(locate, "load_settings", lambda: mine)
    monkeypatch.setattr(locate, "transcribe_vod", lambda *a, **k: calls.append(a))
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"")
    clip = {"id": "x", "path": str(video)}
    with session_scope(framed(Sessions(settings), 0)):
        for listen in (locate.locate, locate.try_words, locate.try_locate):
            with pytest.raises(
                BudgetExceeded
            ):  # inte tomt: anroparen ska veta att klippet inte är hört
                listen(clip)
    assert calls == []
