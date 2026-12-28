"""Budgeten: Apify räknas mot samma månad och dygn som Claude."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from campaign.budget import Budget, BudgetExceeded, session_scope

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def budget(settings) -> Budget:
    return Budget(
        settings.data_dir / "budget.db", settings.prices_path, 200.0, 10.0, now=lambda: NOW
    )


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


def test_a_session_without_a_frame_cannot_pay(budget) -> None:
    with session_scope(1, 0), pytest.raises(BudgetExceeded, match="no approved cost frame"):
        budget.check()
    budget.check()  # utanför sessionen gäller bara taken


def test_a_spent_frame_stops_the_session_but_not_the_others(budget) -> None:
    with session_scope(1, 0.5):
        budget.check()
        budget.record_apify(0.3, "apify")
        assert budget.left() == pytest.approx(0.2)
        budget.record_apify(0.2, "apify")
        with pytest.raises(BudgetExceeded, match="0.50 of 0.50"):
            budget.check()
    with session_scope(2, 0.5):
        budget.check()
        assert budget.left() == pytest.approx(0.5)
    budget.check()
    assert budget.left() == pytest.approx(9.5)
    assert budget.session_cost(1) == pytest.approx(0.5) and budget.session_cost(2) == 0


def test_the_daily_cap_still_stops_a_session_with_a_frame(budget) -> None:
    budget.record_apify(10.0, "apify")
    with session_scope(1, 50), pytest.raises(BudgetExceeded, match="daily"):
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
    with session_scope(3, 5):
        budget.record_apify(0.1, "apify")
    assert budget.spent_today() == pytest.approx(0.6)
    assert budget.session_cost(3) == pytest.approx(0.1)
