"""Guarded price exploration, so recorded outcomes can evaluate other policies.

A store's policy recommends one discount per batch. If every applied discount
came from that policy, recorded outcomes could only ever say how that policy
did: there would be no data on what a deeper or shallower markdown would have
done. With ``exploration_rate`` ε > 0 a share ε of recommendations instead
draws its discount uniformly from a guarded action set, and every applied
decision records the probability that the logging policy chose its discount
(the propensity). ``backend/services/ope.py`` uses those propensities to
estimate how other policies would have done from the same outcomes.

Guards:

* exploration only changes how deep a markdown goes; it never marks down a
  batch the policy would hold at its current price;
* candidate discounts are the plan's grid values above the current discount
  and at most ``MAX_EXPLORE_DISCOUNT``, plus the policy's own discount;
* ε is capped at ``MAX_EXPLORATION_RATE``;
* the operator still approves every markdown.

The draw is a deterministic function of the recommendation id, so the queue
and the apply request agree on the discount without storing anything, and a
reload does not re-roll it. Logging policy::

    μ(a | x) = (1 − ε) · 1[a = a0] + ε / |A(x)|

where ``a0`` is the policy's discount and ``A(x)`` the action set.
"""

from __future__ import annotations

import hashlib

from backend.services.markdown_dp import DISCOUNT_GRID

MAX_EXPLORATION_RATE = 0.3
MAX_EXPLORE_DISCOUNT = 0.7
_TOLERANCE = 1e-6


def _uniform(key: str, salt: str) -> float:
    digest = hashlib.sha256(f"{salt}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2.0 ** 64


def action_set(default_discount: float, current_discount: float) -> list[float]:
    """Discounts the logging policy may recommend: grid values deeper than now, plus its own."""
    actions = {round(float(default_discount), 4)}
    for d in DISCOUNT_GRID:
        if current_discount + _TOLERANCE < d <= MAX_EXPLORE_DISCOUNT + _TOLERANCE:
            actions.add(round(float(d), 4))
    return sorted(actions)


def same_action(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) < 1e-4


def propensity(action: float, default_discount: float, actions: list[float], rate: float) -> float:
    """μ(action | x) under the logging policy."""
    if not any(same_action(action, a) for a in actions):
        return 0.0
    return (1.0 - rate) * same_action(action, default_discount) + rate / len(actions)


def choose(key: str, default_discount: float | None, current_discount: float, rate: float) -> dict:
    """The discount to recommend for one batch, and the logging policy behind it.

    ``default_discount`` is what the store's policy recommends (``None`` when it
    cannot recommend one). Returns ``discount``, ``default_discount``,
    ``explored``, ``rate``, ``actions`` and ``propensity``. Without a
    markdown to perturb, or with ε = 0, the policy's own discount is returned
    with propensity 1.
    """
    rate = min(MAX_EXPLORATION_RATE, max(0.0, float(rate or 0.0)))
    if default_discount is None or default_discount <= current_discount + _TOLERANCE:
        return {"discount": default_discount, "default_discount": default_discount, "explored": False,
                "rate": 0.0, "actions": None, "propensity": 1.0}
    actions = action_set(default_discount, current_discount)
    if rate == 0.0 or len(actions) == 1:
        return {"discount": default_discount, "default_discount": default_discount, "explored": False,
                "rate": rate, "actions": actions, "propensity": 1.0}
    explored = _uniform(key, "explore") < rate
    discount = actions[min(len(actions) - 1, int(_uniform(key, "action") * len(actions)))] if explored \
        else default_discount
    return {
        "discount": discount,
        "default_discount": default_discount,
        "explored": explored,
        "rate": rate,
        "actions": actions,
        "propensity": propensity(discount, default_discount, actions, rate),
    }
