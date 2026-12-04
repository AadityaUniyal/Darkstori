"""The vectorised markdown DP agrees with a direct, loop-by-loop Bellman recursion."""

import numpy as np
import pytest
from scipy.stats import poisson

from backend.services import markdown_dp as dp


def _reference_solve(base, elasticity, price, quantity, disposal, grid):
    horizon = len(base)
    value = np.zeros((horizon + 1, quantity + 1))
    value[horizon] = -disposal * np.arange(quantity + 1)
    action = np.zeros((horizon, quantity + 1))
    for t in range(horizon - 1, -1, -1):
        for x in range(quantity + 1):
            best, best_d = -np.inf, 0.0
            for d in grid:
                lam = base[t] * (1 - d) ** (-elasticity)
                total = 0.0
                for k in range(x):
                    total += poisson.pmf(k, lam) * (price * (1 - d) * k + value[t + 1, x - k])
                total += poisson.sf(x - 1, lam) * (price * (1 - d) * x + value[t + 1, 0])
                if total > best + 1e-9:
                    best, best_d = total, d
            value[t, x], action[t, x] = best, best_d
    return action, value


@pytest.mark.parametrize("elasticity,load", [(0.5, 1.0), (1.5, 0.6), (2.5, 1.4)])
def test_vectorised_solver_matches_reference(elasticity, load):
    quantity, horizon, price = 12, 8, 50.0
    base = np.linspace(1.0, 0.6, horizon) * load * quantity / horizon
    action, value = dp.solve(base, elasticity=elasticity, base_price=price, quantity=quantity, disposal_cost=2.5)
    ref_action, ref_value = _reference_solve(base, elasticity, price, quantity, 2.5, dp.DISCOUNT_GRID)
    np.testing.assert_allclose(value, ref_value, rtol=1e-9, atol=1e-9)
    np.testing.assert_array_equal(action, ref_action)


def test_evaluating_the_optimal_policy_reproduces_its_value():
    base = np.full(10, 1.5)
    action, value = dp.solve(base, elasticity=1.5, base_price=40.0, quantity=20, disposal_cost=2.0)
    result = dp.evaluate(base, action, elasticity=1.5, base_price=40.0, quantity=20, disposal_cost=2.0)
    assert result["net"] == pytest.approx(value[0, 20], rel=1e-9)
    assert result["revenue"] - result["disposal_cost"] == pytest.approx(result["net"])


def test_no_policy_beats_the_optimum_and_leftover_is_consistent():
    base = np.full(10, 1.0)
    kwargs = dict(elasticity=2.0, base_price=40.0, quantity=20, disposal_cost=2.0)
    action, value = dp.solve(base, **kwargs)
    for constant in (0.0, 0.3, 0.6):
        result = dp.evaluate(base, np.full_like(action, constant), **kwargs)
        assert result["net"] <= value[0, 20] + 1e-9
        assert 0.0 <= result["leftover_units"] <= 20
    hold = dp.evaluate(base, np.zeros_like(action), **kwargs)
    deep = dp.evaluate(base, np.full_like(action, 0.6), **kwargs)
    assert deep["leftover_units"] < hold["leftover_units"]  # discounts clear stock


def test_ample_demand_means_no_discount():
    base = np.full(6, 50.0)  # far more demand than the 10 units on hand
    action, _ = dp.solve(base, elasticity=1.5, base_price=40.0, quantity=10, disposal_cost=2.0)
    assert action[0, 10] == 0.0
