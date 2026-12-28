"""Statistiken: ranger, Spearman, slumptestet och justeringen för flera prov. Bara räkning, inget I/O."""

from __future__ import annotations

import random

import pytest

from campaign import statistik


def test_ranks_give_ties_the_mean_rank() -> None:
    assert statistik.ranks([10, 30, 20, 20]) == [1, 4, 2.5, 2.5]
    assert statistik.ranks([]) == []


def test_spearman_with_known_values() -> None:
    # rangerna 1,2,3,4 mot 2,1,4,3: d² = 4, rho = 1 - 6*4/(4*15) = 0.6
    assert statistik.spearman([50, 60, 70, 80], [200, 100, 4000, 3000]) == pytest.approx(0.6)
    assert statistik.spearman([1], [1]) is None
    assert statistik.spearman([5, 5, 5], [1, 2, 3]) is None


def test_p_value_counts_draws_at_least_as_far_from_zero() -> None:
    draws = iter([0.5, -0.5, 0.1, 0.0])
    assert statistik.p_value(0.5, lambda rng: next(draws), rounds=4) == pytest.approx(3 / 5)
    assert statistik.p_value(9.0, lambda rng: rng.random(), rounds=99) == pytest.approx(0.01)


def test_spearman_p_tells_a_link_from_noise_and_repeats_itself() -> None:
    xs = list(range(20))
    rho, p = statistik.spearman_p(xs, [x * x for x in xs])
    assert rho == pytest.approx(1.0) and p < 0.01
    noise = xs[:]
    random.Random(1).shuffle(noise)
    first = statistik.spearman_p(xs, noise)
    assert first[1] > statistik.ALPHA
    assert statistik.spearman_p(xs, noise) == first  # fast frö: samma svar varje gång
    assert first[0] == pytest.approx(statistik.spearman(xs, noise))
    assert statistik.spearman_p([5, 5, 5], [1, 2, 3]) is None


def test_spearman_p_removes_the_control() -> None:
    """x och y följer båda datumet men inte varandra: sambandet försvinner när datumet räknas bort."""
    rng = random.Random(4)
    day = list(range(40))
    xs = [d + rng.gauss(0, 6) for d in day]
    ys = [d + rng.gauss(0, 6) for d in day]
    assert statistik.spearman_p(xs, ys)[1] < 0.01
    rho, p = statistik.spearman_p(xs, ys, day)
    rxy, rxz, ryz = (statistik.spearman(*pair) for pair in ((xs, ys), (xs, day), (ys, day)))
    assert rho == pytest.approx((rxy - rxz * ryz) / ((1 - rxz**2) * (1 - ryz**2)) ** 0.5)
    assert p > statistik.ALPHA
    # x är datumet: det går inte att skilja dem åt, och då finns inget samband att visa
    assert statistik.spearman_p(day, ys, day) == (0.0, 1.0)


def test_adjust_is_benjamini_hochberg_in_the_same_order() -> None:
    assert statistik.adjust([0.04, 0.01, 0.03]) == pytest.approx([0.04, 0.03, 0.04])
    assert statistik.adjust([0.9, 0.8]) == pytest.approx([0.9, 0.9])
    assert statistik.adjust([]) == []


def test_percent_never_says_zero() -> None:
    assert [statistik.percent(p) for p in (0.0005, 0.01, 0.034)] == ["under 1%", "1%", "3%"]
