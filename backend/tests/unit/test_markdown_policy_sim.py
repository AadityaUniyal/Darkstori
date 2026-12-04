"""Correctness checks for the markdown policy simulator.

The simulator backs claims in docs/evaluation/markdown_policy.md, so these
tests pin the properties those claims rely on rather than specific numbers.
"""

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import app
from backend.core.security import create_access_token, verify_token
from backend.ml import markdown_policy_sim as sim
from backend.services.markdown_rule import calculate_sigmoid_discount

SMALL = sim.Batch(quantity=15, base_price=50.0, shelf_life_hours=24, load_factor=0.8)
MARKET = sim.Market(elasticity=2.0)


def test_dp_value_matches_monte_carlo_of_its_own_policy():
    """The DP's expected profit and a simulation of the DP policy must agree."""
    result = sim.evaluate(SMALL, MARKET, runs=6000, seed=3)
    simulated = result["dp_optimal"]["profit"]
    assert abs(simulated["mean"] - result["_meta"]["dp_expected_profit"]) <= 1.5 * simulated["ci95"]


@pytest.mark.parametrize("elasticity,load", [(0.5, 1.0), (1.5, 0.5), (3.0, 1.5)])
def test_oracle_is_never_beaten(elasticity, load):
    result = sim.evaluate(sim.Batch(quantity=20, shelf_life_hours=24, load_factor=load),
                          sim.Market(elasticity=elasticity), runs=1500, seed=11)
    for name in sim.POLICY_ORDER:
        regret = result[name]["regret_pct_of_value"]
        assert regret["mean"] >= -regret["ci95"], name


def test_simulator_uses_the_production_rule():
    policy = sim.heuristic_policies(SMALL)["sigmoid_rule"]
    inventory = np.array([5, 10])
    for t in range(SMALL.shelf_life_hours):
        expected = calculate_sigmoid_discount(sim.freshness(SMALL, t))
        assert np.allclose(policy(t, inventory), expected)


def test_inelastic_demand_is_never_discounted_by_the_oracle():
    """With |ε| < 1 a discount lowers revenue and creates no extra sales worth it."""
    action, _ = sim.solve_dp(SMALL, sim.Market(elasticity=0.5, disposal_cost_ratio=0.0))
    assert np.all(action == 0.0)


def test_policies_see_identical_demand_shocks():
    """Common random numbers: with no discount, two policies sell identically."""
    uniforms = np.random.default_rng(0).random((200, SMALL.shelf_life_hours))
    nothing = sim.heuristic_policies(SMALL)["no_markdown"]
    a = sim.simulate(SMALL, MARKET, nothing, uniforms)
    b = sim.simulate(SMALL, MARKET, nothing, uniforms)
    assert np.array_equal(a["profit"], b["profit"])


async def test_policy_simulation_endpoint_is_labelled_as_simulation():
    saved = app.dependency_overrides.pop(verify_token, None)
    try:
        token = create_access_token({"sub": "analyst", "role": "analyst"})
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/v1/decision-loop/policy-simulation",
                                   params={"elasticity": 2.0, "load_factor": 0.8, "runs": 100,
                                           "quantity": 15, "shelf_life_hours": 24},
                                   headers={"Authorization": f"Bearer {token}"})
    finally:
        if saved is not None:
            app.dependency_overrides[verify_token] = saved
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["data_source"] == "simulation"
    assert "not a measurement" in body["caveat"]
    assert set(body["policies"]) == set(sim.POLICY_ORDER)
    assert body["assumptions"]["market"]["elasticity"] == 2.0
