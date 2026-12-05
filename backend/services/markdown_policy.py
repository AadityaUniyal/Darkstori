"""Which markdown to recommend for a near-expiry batch, and why.

Two policies, chosen per store (``dark_stores.markdown_policy``):

* ``sigmoid`` – the original rule: discount from recorded freshness alone
  (``backend.services.markdown_rule``). Needs no sales history.
* ``dp`` – an inventory-aware plan: the finite-horizon dynamic programme in
  ``backend.services.markdown_dp`` over the hours left and the units on hand,
  with demand from ``backend.services.demand`` (the store's own full-price
  sales, corrected for sell-outs, shaped by time of day and pooled with the
  organization's other stores). It is the "DP with a fixed prior" policy in
  ``docs/evaluation/markdown_policy.md``, except that the demand level is
  measured rather than assumed (elasticity and freshness penalty are still the
  prior's).

Whichever policy is active, the other one is computed as a shadow so operators
can compare them before switching. When the DP cannot be trusted (no sales
history, no freshness reading, batch too large to plan quickly) the store
falls back to the sigmoid rule and the response says why.

Model assumptions (stated in every response that uses them):

* Demand is Poisson with a constant price elasticity. The default 1.5 comes
  from the within-series estimate on FreshRetailNet-50K (1.54, see
  ``docs/evaluation/demand_forecast.md``). That estimate is associational and
  from another market, so it is a prior, not a measurement for this store.
* Freshness falls linearly from the recorded score to 0 at expiry, and demand
  at zero freshness is ``1 - QUALITY_SENSITIVITY`` of fresh demand.
* The full-price demand rate comes from recorded sales only (write-offs and
  discounted sales excluded); intervals that sold out count as lower bounds.
  Demand within the day follows a local hour-of-day profile.
* The batch is the only stock of the product on sale (pickers sell it first).
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Literal

import numpy as np
from scipy.stats import poisson

from backend.services import markdown_dp
from backend.services.demand import HOUR_PROFILE, MIN_HISTORY_HOURS, MIN_SALE_INTERVALS, DemandEstimate
from backend.services.markdown_rule import calculate_sigmoid_discount

__all__ = ["DemandEstimate", "MIN_HISTORY_HOURS", "MIN_SALE_INTERVALS", "recommend", "dp_plan"]

PolicyName = Literal["sigmoid", "dp"]
POLICIES: tuple[str, ...] = ("sigmoid", "dp")
DEFAULT_POLICY: PolicyName = "sigmoid"

ELASTICITY = 1.5
QUALITY_SENSITIVITY = 0.5
DISPOSAL_COST_RATIO = 0.05      # cost to dispose of one unit, as a share of its base price
MAX_PLAN_UNITS = 500            # above this the plan takes > ~0.1 s; fall back instead
MAX_HORIZON_HOURS = 72

VELOCITY_WINDOW_DAYS = 14


def horizon_hours(hours_left: float) -> int:
    return int(min(MAX_HORIZON_HOURS, max(1, math.ceil(hours_left))))


def hourly_base_rate(units_per_hour: float, freshness: float, horizon: int,
                     start_hour: int | None = None) -> np.ndarray:
    """Full-price demand per hour, falling with freshness from ``freshness`` now to 0 at expiry.

    With ``start_hour`` (the store-local hour now) demand also follows the
    hour-of-day profile, so a plan that runs through the night expects little
    of it; without it demand is flat across the day.
    """
    remaining = 1.0 - np.arange(horizon) / horizon
    fresh = freshness * remaining
    shape = 1.0 if start_hour is None else HOUR_PROFILE[(start_hour + np.arange(horizon)) % 24]
    return units_per_hour * shape * (1.0 - QUALITY_SENSITIVITY * (1.0 - fresh))


def sigmoid_schedule(freshness: float, horizon: int, quantity: int) -> np.ndarray:
    """The sigmoid rule as an (hour, stock) policy: it depends on freshness only."""
    remaining = 1.0 - np.arange(horizon) / horizon
    per_hour = np.array([calculate_sigmoid_discount(float(freshness * r)) for r in remaining])
    return np.repeat(per_hour[:, None], quantity + 1, axis=1)


@lru_cache(maxsize=2048)
def _plan_cached(quantity: int, base_price: float, freshness: float, horizon: int, units_per_hour: float,
                 start_hour: int | None) -> dict:
    base = hourly_base_rate(units_per_hour, freshness, horizon, start_hour)
    common = dict(elasticity=ELASTICITY, base_price=base_price, quantity=quantity,
                  disposal_cost=DISPOSAL_COST_RATIO * base_price)
    discounts, _value = markdown_dp.solve(base, **common)
    outcomes = {
        "dp": markdown_dp.evaluate(base, discounts, **common),
        "sigmoid": markdown_dp.evaluate(base, sigmoid_schedule(freshness, horizon, quantity), **common),
        "no_markdown": markdown_dp.evaluate(base, np.zeros_like(discounts), **common),
    }
    # Expected net of holding each grid discount until expiry: the model's value
    # of every action, which off-policy evaluation uses as its reward model.
    # With one price held, units sold are min(D, Q) with D ~ Poisson(Σ λ_t), so
    # E[sold] = Σ_{k<Q} P(D > k); this equals markdown_dp.evaluate exactly.
    grid = np.asarray(markdown_dp.DISCOUNT_GRID, dtype=float)
    mean_demand = base.sum() * (1.0 - grid) ** (-ELASTICITY)
    sold = poisson.sf(np.arange(quantity)[None, :], mean_demand[:, None]).sum(axis=1)
    net = base_price * (1.0 - grid) * sold - DISPOSAL_COST_RATIO * base_price * (quantity - sold)
    constant = {f"{d:g}": float(v) for d, v in zip(grid, net)}
    return {"discount_now": float(discounts[0, quantity]), "outcomes": outcomes, "constant_discount_net": constant}


def dp_plan(quantity: int, base_price: float, freshness: float, hours_left: float, units_per_hour: float,
            start_hour: int | None = None) -> dict:
    """Discount to set now and expected outcomes of each policy under the model."""
    # Round the continuous inputs so repeated queue loads hit the cache.
    return _plan_cached(int(quantity), round(float(base_price), 2), round(float(freshness), 2),
                        horizon_hours(hours_left), float(f"{units_per_hour:.3g}"), start_hour)


def _round_outcome(outcome: dict) -> dict:
    return {
        "expected_revenue_inr": round(outcome["revenue"], 2),
        "expected_net_inr": round(outcome["net"], 2),
        "expected_leftover_units": round(outcome["leftover_units"], 1),
    }


def recommend(
    *,
    policy_setting: str,
    quantity: int,
    base_price: float,
    freshness: float | None,
    hours_left: float,
    demand: DemandEstimate,
    start_hour: int | None = None,
) -> dict:
    """The recommendation the API shows and applies, plus the shadow policy's.

    Returns ``policy`` (the policy that produced ``discount``), ``discount``
    (``None`` when freshness is not recorded), ``fallback_reason``,
    ``shadow`` and ``model`` (expected outcomes under the stated assumptions,
    or ``None`` when the DP could not run).
    """
    setting = policy_setting if policy_setting in POLICIES else DEFAULT_POLICY
    if freshness is None:
        return {"policy": setting, "policy_setting": setting, "discount": None,
                "fallback_reason": "No recorded freshness measurement", "shadow": None, "model": None,
                "targets": None, "action_values": None}

    sigmoid_discount = calculate_sigmoid_discount(freshness)
    blocker = demand.why_not_usable()
    if blocker is None and quantity > MAX_PLAN_UNITS:
        blocker = f"Batch has {quantity} units; hourly plans are limited to {MAX_PLAN_UNITS}"
    if blocker is None and quantity <= 0:
        blocker = "Batch has no units"

    plan = None
    if blocker is None:
        plan = dp_plan(quantity, base_price, freshness, hours_left, demand.units_per_hour, start_hour)

    model = None
    if plan is not None:
        model = {
            "assumptions": {
                "demand_units_per_hour_full_price": round(demand.units_per_hour, 3),
                "demand_source": demand.source,
                "sale_intervals": demand.depletion_events,
                "censored_intervals": demand.censored_intervals,
                "pooled_stores": demand.pooled_stores,
                "history_hours": round(demand.history_hours, 1),
                "time_of_day_profile": start_hour is not None,
                "elasticity": ELASTICITY,
                "quality_sensitivity": QUALITY_SENSITIVITY,
                "disposal_cost_ratio": DISPOSAL_COST_RATIO,
                "horizon_hours": horizon_hours(hours_left),
            },
            "expected": {name: _round_outcome(outcome) for name, outcome in plan["outcomes"].items()},
            "caveat": "Model estimate under the stated assumptions, not a forecast of this batch's result.",
        }

    if setting == "dp" and plan is not None:
        active, discount, fallback = "dp", plan["discount_now"], None
        shadow = {"policy": "sigmoid", "discount": sigmoid_discount}
    else:
        active, discount = "sigmoid", sigmoid_discount
        fallback = blocker if setting == "dp" else None
        shadow = {"policy": "dp", "discount": plan["discount_now"]} if plan is not None else None
    return {
        "policy": active,
        "policy_setting": setting,
        "discount": discount,
        "fallback_reason": fallback,
        "shadow": shadow,
        "model": model,
        # What each policy would do now, and the model's expected net (₹) of
        # holding each grid discount: logged with every decision for
        # off-policy evaluation (backend/services/ope.py).
        "targets": {"sigmoid": sigmoid_discount, "dp": plan["discount_now"] if plan is not None else None},
        "action_values": plan["constant_discount_net"] if plan is not None else None,
    }


def describe(policy: str) -> str:
    return {
        "dp": "Inventory-aware plan (dynamic programme over hours left and units on hand); operator approval required",
        "sigmoid": "Freshness rule (sigmoid of recorded freshness); operator approval required",
    }.get(policy, policy)
