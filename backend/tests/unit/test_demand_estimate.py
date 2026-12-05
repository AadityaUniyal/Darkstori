"""The demand estimate behind the pricing plan (backend/services/demand.py).

Statistical claims are checked on synthetic data where the true rate is known;
ledger handling is checked on small hand-built histories.
"""

from datetime import datetime, timedelta

import numpy as np
import pytest

from backend.services import demand
from backend.services.demand import DISCOUNTED_SALE, OTHER, SALE, Movement

FLAT = np.ones(24)


def _restocked_store(true_rate, days=14, par_share=0.8, seed=0):
    """6-hour intervals, restocked daily below a day's demand so evenings sell out."""
    rng = np.random.default_rng(seed)
    n, steps = len(true_rate), days * 4
    units = np.zeros((n, steps))
    weights = np.full((n, steps), 6.0)
    censored = np.zeros((n, steps), dtype=bool)
    for i, rate in enumerate(true_rate):
        stock = 0
        for t in range(steps):
            if t % 4 == 0:
                stock = int(rate * 24 * par_share) + 1
            sold = min(rng.poisson(rate * 6), stock)
            stock -= sold
            units[i, t] = sold
            censored[i, t] = stock == 0 and sold > 0
            if stock == 0 and sold == 0:
                weights[i, t] = 0.0  # nothing on the shelf: no exposure
    return units, weights, censored


def test_censoring_correction_recovers_the_true_rate_where_naive_estimates_run_low():
    true_rate = np.random.default_rng(1).gamma(2.0, 0.5, 1500)
    units, weights, censored = _restocked_store(true_rate)
    naive = units.sum(axis=1) / (units.shape[1] * 6.0)
    in_stock_only = demand.fit_rates(units, weights, np.zeros_like(censored))
    corrected = demand.fit_rates(units, weights, censored)
    assert censored.mean() > 0.1
    assert np.median(naive / true_rate) < 0.85
    assert np.median(in_stock_only / true_rate) < 0.93
    assert np.median(corrected / true_rate) == pytest.approx(1.0, abs=0.03)


def test_without_censoring_the_estimate_is_the_closed_form():
    units = np.array([[3.0, 0.0, 5.0]])
    weights = np.array([[2.0, 1.0, 3.0]])
    none = np.zeros_like(units, dtype=bool)
    assert demand.fit_rates(units, weights, none)[0] == pytest.approx(8 / 6)
    with_prior = demand.fit_rates(units, weights, none, prior_rate=np.array([0.5]), prior_strength=4.0)
    assert with_prior[0] == pytest.approx((8 + 4 * 0.5) / (6 + 4))


def test_bisection_agrees_with_the_closed_form_when_censoring_carries_no_information():
    # A censored interval with zero sales says nothing (P(D >= 0) = 1).
    units = np.array([[3.0, 0.0, 5.0, 0.0]])
    weights = np.array([[2.0, 1.0, 3.0, 4.0]])
    censored = np.array([[False, False, False, True]])
    open_only = demand.fit_rates(units[:, :3], weights[:, :3], censored[:, :3])
    assert demand.fit_rates(units, weights, censored)[0] == pytest.approx(open_only[0], rel=1e-6)


def test_a_sell_out_raises_the_estimate_above_the_units_it_saw():
    units = np.array([[4.0, 4.0, 4.0]])
    weights = np.array([[6.0, 6.0, 6.0]])
    observed = demand.fit_rates(units, weights, np.zeros((1, 3), dtype=bool))[0]
    sold_out = demand.fit_rates(units, weights, np.array([[False, False, True]]))[0]
    assert sold_out > observed


def test_a_weak_prior_keeps_an_all_sell_out_history_finite():
    units = np.array([[2.0, 3.0]])
    weights = np.array([[0.05, 0.05]])  # sold out within minutes, twice
    censored = np.ones((1, 2), dtype=bool)
    unbounded = demand.fit_rates(units, weights, censored)[0]
    bounded = demand.fit_rates(units, weights, censored, prior_rate=np.array([50.0]), prior_strength=24.0)[0]
    assert unbounded > 1e3
    assert 50.0 <= bounded < 60.0


def test_pooling_pulls_a_short_history_toward_other_stores():
    short = demand.Intervals(np.array([1.0]), np.array([10.0]), np.array([False]), 10.0, 10.0, True)
    other = demand.Intervals(np.array([30.0]), np.array([30.0]), np.array([False]), 30.0, 336.0, True)
    alone = demand.estimate(short, [])
    pooled = demand.estimate(short, [other])
    assert alone.units_per_hour == pytest.approx(0.1)
    assert pooled.units_per_hour == pytest.approx((1 + 24 * 1.0) / (10 + 24))
    assert pooled.usable and not alone.usable
    assert pooled.source == "pooled_other_stores" and pooled.pooled_stores == 1


def test_profile_weight_integrates_partial_hours():
    profile = np.arange(24, dtype=float)
    start = datetime(2026, 1, 1, 9, 30)
    assert demand.profile_weight(start, start + timedelta(hours=2), profile) == pytest.approx(
        0.5 * 9 + 10 + 0.5 * 11)
    assert demand.profile_weight(start, start, profile) == 0.0
    assert demand.HOUR_PROFILE.mean() == pytest.approx(1.0)


# ── Ledger intervals ─────────────────────────────────────────────────────────

T0 = datetime(2026, 1, 1, 0, 0) - demand.LOCAL_UTC_OFFSET  # local midnight


def _at(hours):
    return T0 + timedelta(hours=hours)


def test_intervals_skip_empty_shelves_and_flag_sell_outs():
    moves = [
        Movement(_at(0), 10, OTHER),        # restock
        Movement(_at(6), -4, SALE),         # 6 h in stock, 4 sold
        Movement(_at(12), -6, SALE),        # sold out by the sync: censored
        Movement(_at(20), 10, OTHER),       # empty from 12 to 20: no exposure
        Movement(_at(24), -3, SALE),
    ]
    iv = demand.ledger_intervals(moves, 0, _at(0), _at(30), FLAT)
    assert iv.units.tolist() == [4, 6, 3]
    assert iv.weights.tolist() == pytest.approx([6, 6, 4])
    assert iv.censored.tolist() == [False, True, False]
    assert iv.in_stock_hours == pytest.approx(16) and iv.ledger_consistent


def test_discounted_sales_close_an_interval_without_counting_it():
    moves = [Movement(_at(0), 20, OTHER), Movement(_at(6), -4, SALE),
             Movement(_at(12), -9, DISCOUNTED_SALE), Movement(_at(18), -2, SALE)]
    iv = demand.ledger_intervals(moves, 0, _at(0), _at(24), FLAT)
    assert iv.units.tolist() == [4, 2] and iv.weights.tolist() == pytest.approx([6, 6])


def test_time_after_the_last_report_is_not_counted_as_zero_sales():
    moves = [Movement(_at(0), 20, OTHER), Movement(_at(6), -4, SALE)]
    iv = demand.ledger_intervals(moves, 0, _at(0), _at(40), FLAT)
    assert iv.weights.tolist() == pytest.approx([6])


def test_a_ledger_missing_receipts_is_treated_as_always_in_stock():
    moves = [Movement(_at(6), -4, SALE), Movement(_at(12), -5, SALE)]
    iv = demand.ledger_intervals(moves, 0, _at(0), _at(24), FLAT)
    assert not iv.ledger_consistent
    assert iv.units.tolist() == [4, 5] and not iv.censored.any()


def test_estimate_reports_its_evidence():
    moves = [Movement(_at(0), 10, OTHER)] + [Movement(_at(6 * k), -2, SALE) for k in range(1, 6)]  # last one empties it
    est = demand.estimate(demand.ledger_intervals(moves, 0, _at(0), _at(36), FLAT), [])
    assert est.source == "censored_poisson" and est.depletion_events == 5 and est.censored_intervals == 1
    assert est.usable and est.units_per_hour > 10 / 30  # the sell-out lifts it above units/hours
