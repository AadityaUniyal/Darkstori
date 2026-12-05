"""Guarded exploration (backend/services/exploration.py) and off-policy evaluation (backend/services/ope.py)."""

import numpy as np
import pytest
from sqlalchemy import select

from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal
from backend.database.models.models import DarkStore, MarkdownDecision
from backend.services import exploration, ope
from backend.tests.unit.test_decision_loop_outbox_realtime import (  # noqa: F401  (fixture)
    _bearer, _client, _seed, real_auth_and_clean_tenant,
)
from backend.tests.unit.test_markdown_policy import _product, _set_policy_and_history


# ── Exploration ──────────────────────────────────────────────────────────────

def test_without_exploration_the_policy_discount_is_returned_with_propensity_one():
    choice = exploration.choose("batch-1-0", 0.35, 0.0, 0.0)
    assert choice["discount"] == 0.35 and choice["propensity"] == 1.0 and not choice["explored"]


def test_the_draw_is_deterministic_per_recommendation():
    assert exploration.choose("batch-7-123", 0.3, 0.0, 0.2) == exploration.choose("batch-7-123", 0.3, 0.0, 0.2)


def test_exploration_never_marks_down_a_batch_the_policy_holds():
    for key in range(200):
        choice = exploration.choose(f"k{key}", 0.2, 0.2, 0.3)   # already at the policy's discount
        assert choice["discount"] == 0.2 and choice["propensity"] == 1.0
        assert exploration.choose(f"k{key}", None, 0.0, 0.3)["discount"] is None


def test_actions_stay_inside_the_guard_and_the_rate_is_capped():
    choice = exploration.choose("x", 0.34, 0.25, 0.9)
    assert choice["rate"] == exploration.MAX_EXPLORATION_RATE
    assert all(0.25 < a <= exploration.MAX_EXPLORE_DISCOUNT for a in choice["actions"])
    assert 0.34 in choice["actions"]


def test_logged_propensities_are_a_probability_distribution_that_matches_the_draws():
    rate, default, current = 0.2, 0.34, 0.0
    actions = exploration.action_set(default, current)
    probs = {a: exploration.propensity(a, default, actions, rate) for a in actions}
    assert sum(probs.values()) == pytest.approx(1.0)
    draws = [exploration.choose(f"batch-{i}", default, current, rate)["discount"] for i in range(20000)]
    for a, p in probs.items():
        assert np.mean([exploration.same_action(d, a) for d in draws]) == pytest.approx(p, abs=0.01)


# ── Estimators ───────────────────────────────────────────────────────────────

def _bandit(n, seed=0, model_bias=0.0):
    """Two-action bandit with known values; the logging policy picks action 1 w.p. 0.2."""
    rng = np.random.default_rng(seed)
    x = rng.uniform(0, 1, n)
    value = np.stack([0.3 + 0.2 * x, 0.5 - 0.1 * x], axis=1)
    logged = (rng.random(n) < 0.2).astype(float)
    propensity = np.where(logged == 1, 0.2, 0.8)
    reward = value[np.arange(n), logged.astype(int)] + rng.normal(0, 0.1, n)
    model = value + model_bias
    return logged, propensity, reward, model, value


def test_ips_snips_and_dr_recover_a_policy_the_logs_rarely_took():
    logged, p, r, model, value = _bandit(40000, model_bias=0.1)  # the model is off by 0.1 everywhere
    target = np.ones_like(logged)
    truth = value[:, 1].mean()
    out = ope.evaluate(r, p, logged, target, model[np.arange(len(r)), logged.astype(int)], model[:, 1])
    for k in ("ips", "snips", "dr"):
        assert out[k]["estimate"] == pytest.approx(truth, abs=0.01)
        assert out[k]["ci95"][0] <= truth <= out[k]["ci95"][1]
    assert out["dm"]["estimate"] == pytest.approx(truth + 0.1, abs=0.005)   # DM inherits the model's bias
    assert out["dr"]["se"] < out["ips"]["se"]
    assert out["ess"] <= out["matches"]


def test_with_a_perfect_model_dr_equals_dm_up_to_noise():
    logged, p, r, _, value = _bandit(20000, seed=1)
    out = ope.evaluate(r, p, logged, np.zeros_like(logged), value[np.arange(len(r)), logged.astype(int)],
                       value[:, 0])
    assert out["dr"]["estimate"] == pytest.approx(out["dm"]["estimate"], abs=0.005)


def test_zero_propensities_are_rejected_and_empty_logs_report_nothing():
    with pytest.raises(ValueError):
        ope.evaluate([1.0], [0.0], [0.1], [0.1])
    assert ope.evaluate([], [], [], [])["ips"] is None


def test_interpolate_between_grid_discounts():
    assert ope.interpolate({"0": 10.0, "0.1": 20.0}, 0.05) == pytest.approx(15.0)


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_applied_markdowns_log_propensity_and_feed_policy_evaluation():
    org_id, store_id, city, batch_id = await _seed(freshness=0.4, hours_to_expiry=6.0)
    await _set_policy_and_history(store_id, await _product(batch_id), "dp", units_per_event=4)
    url = f"/api/v1/decision-loop/stores/{store_id}/markdown-policy"
    async with _client() as client:
        changed = await client.put(url, json={"policy": "dp", "exploration_rate": 0.3},
                                   headers=_bearer(org_id, "admin"))
        too_high = await client.put(url, json={"policy": "dp", "exploration_rate": 0.5},
                                    headers=_bearer(org_id, "admin"))
        queue = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
        item = next(r for r in queue.json()["recommendations"] if r["batch_id"] == batch_id)
        applied = await client.post(f"/api/v1/decision-loop/{item['id']}/apply",
                                    json={"batch_version": item["batch_version"]}, headers=_bearer(org_id))
        after = applied.json()["after"]
        outcome = await client.post(f"/api/v1/decision-loop/{item['id']}/outcome", headers=_bearer(org_id), json={
            "sold_units": after["quantity"] - 2, "wasted_units": 2, "remaining_units": 0,
            "realized_avg_price": after["current_price"]})
        evaluation = await client.get("/api/v1/decision-loop/policy-evaluation", headers=_bearer(org_id))

    assert changed.status_code == 200 and changed.json()["exploration_rate"] == 0.3
    assert too_high.status_code == 422
    assert applied.status_code == 200, applied.text
    # The queue and the apply request agree on the drawn discount.
    assert after["discount_rate"] * 100 == pytest.approx(item["suggested_discount_pct"])
    assert applied.json()["explored"] == item["explored"]
    assert outcome.status_code == 200, outcome.text

    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        decision = await db.scalar(select(MarkdownDecision).where(MarkdownDecision.batch_id == batch_id))
        store = await db.get(DarkStore, store_id)
    assert store.exploration_rate == 0.3
    snap = decision.policy_snapshot
    assert 0 < decision.propensity <= 1
    assert decision.propensity == pytest.approx(exploration.propensity(
        decision.discount_rate, snap["exploration"]["default_discount"], snap["exploration"]["actions"], 0.3))
    assert snap["targets"]["dp"] == snap["exploration"]["default_discount"]
    assert snap["action_values"] and snap["base_price"] > 0

    body = evaluation.json()
    assert evaluation.status_code == 200
    assert body["completed_with_propensity"] == 1 and body["decisions"] == {"completed": 1}
    assert body["enough_data"] is False
    assert body["logging_policy"]["estimate"] > 0
    assert set(body["targets"]) == {"sigmoid", "dp"}
    assert body["targets"]["dp"]["evaluable_decisions"] == 1
