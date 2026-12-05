"""Fas 0: kostnad per körning i budget.db."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from campaign.budget import Budget, BudgetExceeded, current_run_id, run_scope

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


@pytest.fixture
def budget(settings) -> Budget:
    return Budget(
        settings.data_dir / "budget.db", settings.prices_path, 200.0, 1.0, now=lambda: NOW
    )


def _rows(budget: Budget) -> list[tuple]:
    with sqlite3.connect(budget.db_path) as db:
        return db.execute("SELECT purpose, run_id, engine FROM usage ORDER BY rowid").fetchall()


def test_an_old_database_gets_the_new_columns(settings) -> None:
    path = settings.data_dir / "budget.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE usage (ts TEXT, model TEXT, purpose TEXT, input_tokens INTEGER,"
            " output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER, usd REAL)"
        )
        db.execute(
            "INSERT INTO usage VALUES (?,?,?,?,?,?,?,?)",
            (NOW.isoformat(), "m", "old", 1, 1, 0, 0, 0.5),
        )
    budget = Budget(path, settings.prices_path, 200.0, 10.0, now=lambda: NOW)
    assert _rows(budget) == [("old", None, "api")]
    assert budget.spent_today() == pytest.approx(0.5)


def test_run_id_is_saved_inside_run_scope_and_empty_outside(budget) -> None:
    budget.record("claude-haiku-4-5", "outside", 10, 10)
    with run_scope(7):
        assert current_run_id.get() == 7
        budget.record("claude-haiku-4-5", "inside", 10, 10)
        budget.record_audio("whisper", 1.0)
        budget.record_apify(0.1, "apify")
    assert current_run_id.get() is None
    assert _rows(budget) == [
        ("outside", None, "api"),
        ("inside", 7, "api"),
        ("transkribering", 7, "api"),
        ("apify", 7, "api"),
    ]


def test_the_cap_ignores_subscription_rows(budget) -> None:
    with sqlite3.connect(budget.db_path) as db:
        db.execute(
            "INSERT INTO usage (ts, model, purpose, usd, engine) VALUES (?,?,?,?,?)",
            (NOW.isoformat(), "m", "abo", 5.0, "abonnemang"),
        )
    assert budget.record("claude-haiku-4-5", "x", 10, 10, engine="abonnemang") == 0
    assert budget.spent_today() == 0
    budget.check()
    budget.record_apify(1.0, "apify")
    with pytest.raises(BudgetExceeded):
        budget.check()


def test_run_cost_sums_one_run(budget) -> None:
    with run_scope(3):
        budget.record_apify(0.25, "a")
        budget.record_audio("whisper", 1.0)
        budget.record("claude-haiku-4-5", "c", 100, 100, engine="abonnemang")
        claude_usd = budget.record("claude-haiku-4-5", "d", 100, 100)
    with run_scope(4):
        budget.record_apify(9.0, "other")
    budget.record_apify(1.0, "none")
    cost = budget.run_cost(3)
    assert cost["usd"] == pytest.approx(0.25 + claude_usd)  # abonnemanget kostar 0 dollar
    # transkribering och Apify kostar men är inga Claude-anrop
    assert cost["calls"] == {"api": 1, "abonnemang": 1}
    assert budget.run_cost(99) == {"usd": 0.0, "calls": {"api": 0, "abonnemang": 0}}


def test_run_scope_inside_run_scope_restores_the_outer_id() -> None:
    with run_scope(1):
        with run_scope(2):
            assert current_run_id.get() == 2
        assert current_run_id.get() == 1
    assert current_run_id.get() is None


def test_an_error_inside_run_scope_restores_the_id() -> None:
    with pytest.raises(RuntimeError), run_scope(5):
        raise RuntimeError("fel")
    assert current_run_id.get() is None


def test_two_threads_can_migrate_an_old_database_at_once(settings) -> None:
    import threading

    path = settings.data_dir / "budget.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE usage (ts TEXT, model TEXT, purpose TEXT, input_tokens INTEGER,"
            " output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER, usd REAL)"
        )
    errors: list[BaseException] = []
    start = threading.Barrier(8)

    def open_budget() -> None:
        start.wait()
        try:
            Budget(path, settings.prices_path, 200.0, 10.0, now=lambda: NOW)
        except BaseException as error:  # noqa: BLE001 — testet samlar alla fel
            errors.append(error)

    threads = [threading.Thread(target=open_budget) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    with sqlite3.connect(path) as db:
        names = [row[1] for row in db.execute("PRAGMA table_info(usage)")]
    assert names.count("run_id") == 1 and names.count("engine") == 1
