"""Which markdown to recommend for a near-expiry batch, and why.

Two policies, chosen per store (``dark_stores.markdown_policy``):

* ``sigmoid`` – the original rule: discount from recorded freshness alone
  (``backend.services.markdown_rule``). Needs no sales history.
* ``dp`` – an inventory-aware plan: the finite-horizon dynamic programme in
  ``backend.services.markdown_dp`` over the hours left and the units on hand,
  with demand from the store's own stock depletion for that product. It is the
  "DP with a fixed prior" policy in ``docs/evaluation/markdown_policy.md``,
  except that the demand level is measured rather than assumed (elasticity and
  freshness penalty are still the prior's).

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
* The full-price demand rate is the product's recent stock depletion rate at
  this store (WMS stock decreases per hour). Depletion includes write-offs and
  is censored by stockouts, so it is a proxy for demand, not demand itself.
* The batch is the only stock of the product on sale (pickers sell it first).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import numpy as np

from backend.services import markdown_dp
from backend.services.markdown_rule import calculate_sigmoid_discount

PolicyName = Literal["sigmoid", "dp"]
POLICIES: tuple[str, ...] = ("sigmoid", "dp")
DEFAULT_POLICY: PolicyName = "sigmoid"

ELASTICITY = 1.5
QUALITY_SENSITIVITY = 0.5
DISPOSAL_COST_RATIO = 0.05      # cost to dispose of one unit, as a share of its base price
MAX_PLAN_UNITS = 500            # above this the plan takes > ~0.1 s; fall back instead
MAX_HORIZON_HOURS = 72

VELOCITY_WINDOW_DAYS = 14
MIN_DEPLETION_EVENTS = 3        # separate stock decreases needed before trusting the rate
MIN_HISTORY_HOURS = 24.0


@dataclass(frozen=True)
class DemandEstimate:
    """Full-price units per hour for one product at one store, with its evidence."""

    units_per_hour: float | None
    source: str = "none"
    depletion_events: int = 0
    history_hours: float = 0.0

    @property
    def usable(self) -> bool:
        return (
            self.units_per_hour is not None
            and self.units_per_hour > 0
            and self.depletion_events >= MIN_DEPLETION_EVENTS
            and self.history_hours >= MIN_HISTORY_HOURS
        )

    def why_not_usable(self) -> str | None:
        if self.usable:
            return None
        if not self.depletion_events:
            return "No recorded stock depletion for this product at this store"
        return (
            f"Too little sales history ({self.depletion_events} stock decreases over "
            f"{self.history_hours:.0f} h; need {MIN_DEPLETION_EVENTS} over {MIN_HISTORY_HOURS:.0f} h)"
        )


def depletion_estimate(units_depleted: float, depletion_events: int, history_hours: float) -> DemandEstimate:
    history_hours = max(0.0, float(history_hours))
    rate = float(units_depleted) / history_hours if history_hours > 0 else None
    return DemandEstimate(
        units_per_hour=rate,
        source="wms_stock_depletion",
        depletion_events=int(depletion_events),
        history_hours=history_hours,
    )


def horizon_hours(hours_left: float) -> int:
    return int(min(MAX_HORIZON_HOURS, max(1, math.ceil(hours_left))))


def hourly_base_rate(units_per_hour: float, freshness: float, horizon: int) -> np.ndarray:
    """Full-price demand per hour, falling with freshness from ``freshness`` now to 0 at expiry."""
    remaining = 1.0 - np.arange(horizon) / horizon
    fresh = freshness * remaining
    return units_per_hour * (1.0 - QUALITY_SENSITIVITY * (1.0 - fresh))


def sigmoid_schedule(freshness: float, horizon: int, quantity: int) -> np.ndarray:
    """The sigmoid rule as an (hour, stock) policy: it depends on freshness only."""
    remaining = 1.0 - np.arange(horizon) / horizon
    per_hour = np.array([calculate_sigmoid_discount(float(freshness * r)) for r in remaining])
    return np.repeat(per_hour[:, None], quantity + 1, axis=1)


@lru_cache(maxsize=2048)
def _plan_cached(quantity: int, base_price: float, freshness: float, horizon: int, units_per_hour: float) -> dict:
    base = hourly_base_rate(units_per_hour, freshness, horizon)
    common = dict(elasticity=ELASTICITY, base_price=base_price, quantity=quantity,
                  disposal_cost=DISPOSAL_COST_RATIO * base_price)
    discounts, _value = markdown_dp.solve(base, **common)
    outcomes = {
        "dp": markdown_dp.evaluate(base, discounts, **common),
        "sigmoid": markdown_dp.evaluate(base, sigmoid_schedule(freshness, horizon, quantity), **common),
        "no_markdown": markdown_dp.evaluate(base, np.zeros_like(discounts), **common),
    }
    return {"discount_now": float(discounts[0, quantity]), "outcomes": outcomes}


def dp_plan(quantity: int, base_price: float, freshness: float, hours_left: float, units_per_hour: float) -> dict:
    """Discount to set now and expected outcomes of each policy under the model."""
    # Round the continuous inputs so repeated queue loads hit the cache.
    return _plan_cached(int(quantity), round(float(base_price), 2), round(float(freshness), 2),
                        horizon_hours(hours_left), float(f"{units_per_hour:.3g}"))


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
                "fallback_reason": "No recorded freshness measurement", "shadow": None, "model": None}

    sigmoid_discount = calculate_sigmoid_discount(freshness)
    blocker = demand.why_not_usable()
    if blocker is None and quantity > MAX_PLAN_UNITS:
        blocker = f"Batch has {quantity} units; hourly plans are limited to {MAX_PLAN_UNITS}"
    if blocker is None and quantity <= 0:
        blocker = "Batch has no units"

    plan = None
    if blocker is None:
        plan = dp_plan(quantity, base_price, freshness, hours_left, demand.units_per_hour)

    model = None
    if plan is not None:
        model = {
            "assumptions": {
                "demand_units_per_hour_full_price": round(demand.units_per_hour, 3),
                "demand_source": demand.source,
                "depletion_events": demand.depletion_events,
                "history_hours": round(demand.history_hours, 1),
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
    }


def describe(policy: str) -> str:
    return {
        "dp": "Inventory-aware plan (dynamic programme over hours left and units on hand); operator approval required",
        "sigmoid": "Freshness rule (sigmoid of recorded freshness); operator approval required",
    }.get(policy, policy)
