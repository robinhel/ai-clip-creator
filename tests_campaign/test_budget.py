"""Budgeten: Apify räknas mot samma månad och dygn som Claude."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from campaign.budget import Budget, BudgetExceeded, SessionFrameExceeded, session_scope
from campaign.kampanjsession import Sessions

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def budget(settings) -> Budget:
    return Budget(
        settings.data_dir / "budget.db", settings.prices_path, 200.0, 10.0, now=lambda: NOW
    )


def framed(settings, usd: float) -> int:
    """En öppen kampanjsession med en godkänd ram."""
    sessions = Sessions(settings)
    ref = f"kampanj/{usd}-{len(sessions.list()['sessions'])}"
    one = sessions.open(ref, "K", "K", "a")["id"]
    if usd:
        sessions.update(one, "a", {"budget_usd": usd})
        sessions.approve_budget(one, usd)
    return one


def test_an_apify_cost_counts_for_the_month_and_the_day(budget) -> None:
    assert budget.record_apify(0.42, "apify general") == 0.42
    assert budget.spent_month() == pytest.approx(0.42) and budget.spent_today() == pytest.approx(
        0.42
    )
    assert budget.summary()["by_purpose"]["apify general"] == {"calls": 1, "usd": 0.42}


def test_left_is_the_smallest_of_the_month_and_the_day(budget) -> None:
    assert budget.left() == pytest.approx(10.0)
    budget.record_apify(9.5, "apify")
    assert budget.left() == pytest.approx(0.5)


def test_apify_can_reach_the_daily_cap(budget) -> None:
    budget.record_apify(10.0, "apify")
    with pytest.raises(BudgetExceeded):
        budget.check()


def test_a_session_without_a_frame_cannot_pay(settings, budget) -> None:
    with (
        session_scope(framed(settings, 0)),
        pytest.raises(BudgetExceeded, match="no approved cost frame"),
    ):
        budget.check()
    budget.check()  # utanför sessionen gäller bara taken


def test_a_spent_frame_stops_the_session_but_not_the_others(settings, budget) -> None:
    one, two = framed(settings, 0.5), framed(settings, 0.5)
    with session_scope(one):
        budget.check()
        budget.record_apify(0.3, "apify")
        assert budget.left() == pytest.approx(0.2)
        budget.record_apify(0.2, "apify")
        with pytest.raises(BudgetExceeded, match="0.50 of 0.50"):
            budget.check()
    with session_scope(two):
        budget.check()
        assert budget.left() == pytest.approx(0.5)
    budget.check()
    assert budget.left() == pytest.approx(9.5)
    assert budget.session_cost(one) == pytest.approx(0.5) and budget.session_cost(two) == 0


def test_a_locked_database_stops_the_call_and_says_try_again(
    settings, budget, monkeypatch, caplog
) -> None:
    one, connect, waits = framed(settings, 5), sqlite3.connect, []

    def locked(path, timeout=5.0, **more):
        if path.name != "klipp.db":
            return connect(path, timeout=timeout, **more)
        waits.append(timeout)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", locked)
    with session_scope(one), pytest.raises(SessionFrameExceeded, match="cannot be read") as stop:
        budget.check()
    assert waits == [30]
    assert "Try again" in stop.value.advice and "approve" not in stop.value.advice.lower()
    assert "database is locked" in caplog.text


def test_the_daily_cap_still_stops_a_session_with_a_frame(settings, budget) -> None:
    budget.record_apify(10.0, "apify")
    with session_scope(framed(settings, 50)), pytest.raises(BudgetExceeded, match="daily"):
        budget.check()


def test_an_old_database_gets_the_session_column(settings) -> None:
    path = settings.data_dir / "budget.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE usage (ts TEXT, model TEXT, purpose TEXT, input_tokens INTEGER,"
            " output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER, usd REAL,"
            " run_id INTEGER, engine TEXT NOT NULL DEFAULT 'api')"
        )
        db.execute("INSERT INTO usage (ts, usd) VALUES (?, 0.5)", (NOW.isoformat(),))
    budget = Budget(path, settings.prices_path, 200.0, 10.0, now=lambda: NOW)
    with session_scope(3):
        budget.record_apify(0.1, "apify")
    assert budget.spent_today() == pytest.approx(0.6)
    assert budget.session_cost(3) == pytest.approx(0.1)
