"""Arrangörens erfarenhet (organizer.py) och vägarna för rättelser i scouten (scout_api.py)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, organizer, scout, scout_api

KEY = {"X-Api-Key": "nyckel"}


def _profile(settings, name: str, scout_ref: str | None) -> None:
    ref = f"scout_ref: {scout_ref}\n" if scout_ref else ""
    (settings.profiles_dir / f"{name}.yaml").write_text(
        f"name: {name}\nstreamer: {name}\n{ref}", encoding="utf-8"
    )


def _posts(settings, rows: list[tuple[str, str, str]]) -> None:
    """rows: (profil, status, updated). Ett klipp per inlägg."""
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS clips (id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER,"
            " status TEXT, created TEXT, updated TEXT)"
        )
        for profile, status, updated in rows:
            clip_id = db.execute("INSERT INTO clips (profile) VALUES (?)", (profile,)).lastrowid
            db.execute(
                "INSERT INTO posts (clip_id, status, created, updated) VALUES (?, ?, ?, ?)",
                (clip_id, status, updated, updated),
            )


def _ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")


@pytest.fixture
def settings(settings):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings


# ---------- erfarenheten ----------


def test_empty_database_gives_no_experience(settings) -> None:
    assert organizer.experience(settings) == {}
    assert organizer.own_brands(settings) == set()


def test_experience_counts_paid_unpaid_and_saved_rejected(settings) -> None:
    _profile(settings, "timmy", "acme/timmy-streams")
    _profile(settings, "other", "acme/other")
    _profile(settings, "nobrand", None)
    _posts(
        settings,
        [
            ("timmy", "betald", _ago(1)),
            ("other", "betald", _ago(50)),
            ("timmy", "inskickad", _ago(40)),  # obetald: äldre än 30 dagar
            ("timmy", "analytics_inskickad", _ago(31)),  # obetald
            ("timmy", "inskickad", _ago(5)),  # väntar fortfarande
            ("timmy", "postad", _ago(90)),  # inte inskickad
            ("nobrand", "betald", _ago(1)),
        ],
    )
    organizer.save(settings, "acme", rejected=2)
    assert organizer.experience(settings) == {
        "acme": {"paid": 2, "rejected": 2, "unpaid": 2, "banned": False}
    }


def test_an_old_post_with_new_views_is_still_unpaid(settings) -> None:
    _profile(settings, "timmy", "acme/timmy-streams")
    _posts(settings, [("timmy", "inskickad", _ago(40))])
    with sqlite3.connect(settings.data_dir / "klipp.db") as db:  # Robin sparar visningar i dag
        db.execute("UPDATE posts SET updated = ?", (_ago(0),))
    assert organizer.experience(settings)["acme"]["unpaid"] == 1


def test_only_organizers_with_something(settings) -> None:
    _profile(settings, "timmy", "acme/timmy")
    _posts(settings, [("timmy", "postad", _ago(1))])
    organizer.save(settings, "quiet", rejected=0)
    organizer.save(settings, "mean", banned=True)
    assert organizer.experience(settings) == {
        "mean": {"paid": 0, "rejected": 0, "unpaid": 0, "banned": True}
    }


def test_own_brands_reads_scout_ref(settings) -> None:
    _profile(settings, "a", "acme/timmy")
    _profile(settings, "b", "zeta/x")
    _profile(settings, "c", None)
    (settings.profiles_dir / "_base.yaml").write_text("scout_ref: hidden/x\n", encoding="utf-8")
    assert organizer.own_brands(settings) == {"acme", "zeta"}


def test_save_keeps_what_is_none_and_returns_experience(settings) -> None:
    assert organizer.save(settings, "acme", banned=True) == {
        "paid": 0,
        "rejected": 0,
        "unpaid": 0,
        "banned": True,
    }
    assert organizer.save(settings, "acme", rejected=3) == {
        "paid": 0,
        "rejected": 3,
        "unpaid": 0,
        "banned": True,
    }
    assert organizer.save(settings, "acme", banned=False) == {
        "paid": 0,
        "rejected": 3,
        "unpaid": 0,
        "banned": False,
    }


@pytest.mark.parametrize(
    "brand, rejected", [("Acme", None), ("-acme", None), ("a/b", None), ("", None), ("acme", -1)]
)
def test_save_refuses_bad_values(settings, brand, rejected) -> None:
    with pytest.raises(ValueError):
        organizer.save(settings, brand, rejected=rejected)


# ---------- vägarna ----------


class FakeCreator:
    def __init__(self):
        self.calls: list[tuple[str, int | None]] = []

    def set_override(self, settings, login, points):
        if points is not None and not 0 <= points <= 20:
            raise ValueError("Points must be 0 to 20.")
        self.calls.append((login, points))


@pytest.fixture
def client(settings, monkeypatch):
    monkeypatch.setenv("CLIPSMITH_API_KEY", "nyckel")
    rescored: list[bool] = []
    monkeypatch.setattr(scout.Scout, "rescore", lambda self: rescored.append(True))
    fake = FakeCreator()
    monkeypatch.setattr(scout_api, "creator", fake)
    app = FastAPI()
    app.include_router(scout_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    test_client = TestClient(app)
    test_client.rescored, test_client.creator = rescored, fake
    return test_client


def test_put_creator_sets_and_removes_override(client) -> None:
    assert client.put("/campaign/scout/creator/timmy", json={"points": 12}).status_code == 401
    answer = client.put("/campaign/scout/creator/timmy", json={"points": 12}, headers=KEY)
    assert (answer.status_code, answer.json()) == (200, {"login": "timmy", "points": 12})
    answer = client.put("/campaign/scout/creator/timmy", json={"points": None}, headers=KEY)
    assert answer.json() == {"login": "timmy", "points": None}
    assert client.creator.calls == [("timmy", 12), ("timmy", None)]
    assert client.rescored == [True, True]


@pytest.mark.parametrize("body", [{"points": 21}, {"points": 5, "extra": 1}, {}])
def test_put_creator_422(client, body) -> None:
    assert client.put("/campaign/scout/creator/timmy", json=body, headers=KEY).status_code == 422
    assert client.rescored == []


def test_put_organizer_saves_and_rescores(client, settings) -> None:
    assert client.put("/campaign/scout/organizer/acme", json={"banned": True}).status_code == 401
    answer = client.put(
        "/campaign/scout/organizer/acme", json={"banned": True, "rejected": 2}, headers=KEY
    )
    assert (answer.status_code, answer.json()) == (
        200,
        {"paid": 0, "rejected": 2, "unpaid": 0, "banned": True},
    )
    answer = client.put("/campaign/scout/organizer/acme", json={"rejected": 1}, headers=KEY)
    assert answer.json() == {"paid": 0, "rejected": 1, "unpaid": 0, "banned": True}
    assert client.rescored == [True, True]


@pytest.mark.parametrize(
    "brand, body",
    [
        ("Bad_Brand", {"banned": True}),
        ("acme", {"rejected": -1}),
        ("acme", {"banned": True, "x": 1}),
        ("acme", {"rejected": 10**400}),  # gav OverflowError och 500
        ("acme", {"rejected": 10_001}),
    ],
)
def test_put_organizer_422(client, brand, body) -> None:
    assert (
        client.put(f"/campaign/scout/organizer/{brand}", json=body, headers=KEY).status_code == 422
    )
    assert client.rescored == []
