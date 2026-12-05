"""Off-policy evaluation: how would another markdown policy have done on the batches we logged?

Each applied markdown is one round of a contextual bandit: context ``x`` (the
batch, its stock, hours left and demand estimate), action ``a`` (the discount
applied and held until the outcome was recorded), reward ``r`` (net revenue
recovered, as a share of the batch's value at full price) and the propensity
``μ(a | x)`` with which the logging policy chose ``a``
(``backend/services/exploration.py``). For a deterministic target policy ``π``
with action ``π(x)``, and ``w = 1[a = π(x)] / μ(a | x)``:

* DM (direct method): ``mean q̂(x, π(x))``, where ``q̂`` is the pricing model's
  expected reward for holding each discount (``constant_discount_net`` from
  ``markdown_policy.dp_plan``). Low variance, biased if the model is wrong.
* IPS (inverse propensity scoring): ``mean w · r``. Unbiased when every action
  ``π`` takes has ``μ > 0``; high variance when propensities are small.
* SNIPS (self-normalised IPS): ``Σ w · r / Σ w``. Slightly biased, usually much
  lower variance.
* DR (doubly robust): ``mean q̂(x, π(x)) + w · (r − q̂(x, a))``. Unbiased if
  either the propensities or the model are right; uses the model to reduce
  the variance of IPS.

Intervals are normal approximations from the per-decision terms (SNIPS by the
delta method). ``backend/ml/ope_sim.py`` checks their bias and coverage in a
simulator where the true value of each policy is known; see
``docs/evaluation/off_policy_evaluation.md``.
"""

from __future__ import annotations

import math

import numpy as np

Z_95 = 1.959964
ESTIMATORS = ("dm", "ips", "snips", "dr")


def interpolate(constant_net: dict, discount: float) -> float:
    """Model reward for holding ``discount``, interpolated between grid discounts."""
    grid = sorted((float(k), float(v)) for k, v in constant_net.items())
    xs, ys = [g for g, _ in grid], [v for _, v in grid]
    return float(np.interp(float(discount), xs, ys))


def _interval(terms: np.ndarray, estimate: float) -> dict:
    """Estimate with a normal 95 % interval; no interval from a single decision."""
    n = len(terms)
    if n < 2:
        return {"estimate": estimate, "se": None, "ci95": None}
    se = float(terms.std(ddof=1) / math.sqrt(n))
    return {"estimate": estimate, "se": se, "ci95": [estimate - Z_95 * se, estimate + Z_95 * se]}


def evaluate(
    rewards,
    propensities,
    logged_actions,
    target_actions,
    q_logged=None,
    q_target=None,
) -> dict:
    """DM, IPS, SNIPS and DR estimates of a deterministic target policy's mean reward.

    All arguments are per logged decision. ``q_logged`` / ``q_target`` are the
    model's expected reward for the logged and the target action; without
    them DM and DR are not computed. Also returns ``n``, ``matches`` (decisions
    where the logged action is the target's), ``ess`` (effective sample size of
    the importance weights, ``(Σw)² / Σw²``) and ``max_weight``.
    """
    r = np.asarray(rewards, dtype=float)
    p = np.asarray(propensities, dtype=float)
    a = np.asarray(logged_actions, dtype=float)
    t = np.asarray(target_actions, dtype=float)
    n = len(r)
    if n == 0:
        return {"n": 0, "matches": 0, "ess": 0.0, "max_weight": 0.0, **{k: None for k in ESTIMATORS}}
    if np.any(p <= 0):
        raise ValueError("Every logged decision needs a positive propensity")
    w = (np.abs(a - t) < 1e-4) / p
    out = {
        "n": n,
        "matches": int((w > 0).sum()),
        "ess": float(w.sum() ** 2 / (w ** 2).sum()) if w.any() else 0.0,
        "max_weight": float(w.max()),
    }
    ips_terms = w * r
    out["ips"] = _interval(ips_terms, float(ips_terms.mean()))
    if w.sum() > 0:
        snips = float(ips_terms.sum() / w.sum())
        out["snips"] = _interval(w * (r - snips) / w.mean() + snips, snips)
    else:
        out["snips"] = None
    if q_logged is not None and q_target is not None:
        ql = np.asarray(q_logged, dtype=float)
        qt = np.asarray(q_target, dtype=float)
        out["dm"] = _interval(qt, float(qt.mean()))
        dr_terms = qt + w * (r - ql)
        out["dr"] = _interval(dr_terms, float(dr_terms.mean()))
    else:
        out["dm"] = out["dr"] = None
    return out
