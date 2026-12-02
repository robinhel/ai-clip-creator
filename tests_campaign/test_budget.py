"""Budgeten: Apify räknas mot samma månad och dygn som Claude."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from campaign.budget import Budget, BudgetExceeded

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
