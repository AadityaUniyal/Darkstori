"""Validate the off-policy estimators in a simulator where every policy's true value is known.

    python -m backend.ml.ope_sim            # writes docs/evaluation/off_policy_evaluation.md

Question: with the guarded exploration the API can switch on
(``backend/services/exploration.py``), how many completed markdowns does it
take before DM, IPS, SNIPS and DR estimate another policy's value within a
useful margin, are their 95 % intervals honest, and what does exploring cost?

Simulator:

* A pool of batches with random size, hours left, freshness, local start hour,
  demand level and **true** price elasticity (0.8 to 2.5). Demand follows the
  same Poisson model as the pricing plan (time-of-day profile, freshness
  penalty), so the true expected reward of holding any discount is computed
  exactly with ``markdown_dp.evaluate``.
* The pricing model the estimators may use (``q̂``) is deliberately wrong in
  the ways the live one can be: it assumes elasticity 1.5 for every product
  and sees the demand rate with log-normal estimation error (σ = 0.3, about
  the error of the censored estimate on FreshRetailNet).
* Logging policy: the freshness rule (the production default) with ε
  exploration over the guarded action set. Reward: net revenue (revenue minus
  disposal cost) over the batch's value at full price, realised by simulating
  hourly Poisson sales until expiry.
* Targets: the inventory-aware plan (``dp``, solved with the wrong model),
  and holding 30 % off.

Each cell of the grid (sample size × ε) repeats the experiment 300 times by
resampling batches from the pool; the truth is the pool mean of the target's
true expected reward.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from backend.services import exploration, markdown_dp, markdown_policy, ope
from backend.services.markdown_rule import calculate_sigmoid_discount

OUT = Path("docs/evaluation")
POOL = 1500
SAMPLE_SIZES = (100, 250, 500, 1000, 2000)
RATES = (0.1, 0.2, 0.3)
REPS = 300
BASE_PRICE = 100.0
MODEL_RATE_ERROR = 0.3
TARGETS = ("dp", "hold_30")


@dataclass
class Pool:
    quantity: np.ndarray        # (N,)
    base: list                  # true hourly full-price rate per batch, list of (H,)
    elasticity: np.ndarray      # true
    default: np.ndarray         # logging policy's discount (freshness rule)
    actions: list               # action set per batch
    true: list                  # dict discount -> true expected reward
    model: list                 # dict discount -> model reward (q̂)
    target: dict                # name -> (N,) target discount
    base_total: np.ndarray = None   # Σ_t true hourly rate
    action_matrix: np.ndarray = None
    action_count: np.ndarray = None


def _true_reward(base, discount, elasticity, quantity) -> float:
    common = dict(elasticity=elasticity, base_price=BASE_PRICE, quantity=quantity,
                  disposal_cost=markdown_policy.DISPOSAL_COST_RATIO * BASE_PRICE)
    plan = np.full((len(base), quantity + 1), discount)
    return markdown_dp.evaluate(base, plan, **common)["net"] / (quantity * BASE_PRICE)


def build_pool(n: int, seed: int) -> Pool:
    rng = np.random.default_rng(seed)
    quantity = rng.integers(10, 61, n)
    hours = rng.integers(8, 37, n)
    freshness = np.round(rng.uniform(0.25, 0.7, n), 2)
    start = rng.integers(0, 24, n)
    load = rng.lognormal(np.log(0.8), 0.5, n)       # full-price fresh demand over the shelf life / units
    elasticity = rng.uniform(0.8, 2.5, n)
    estimate_error = rng.lognormal(0.0, MODEL_RATE_ERROR, n)
    bases, actions, true, model = [], [], [], []
    target = {name: np.zeros(n) for name in TARGETS}
    default = np.zeros(n)
    for i in range(n):
        q, h = int(quantity[i]), int(hours[i])
        rate = load[i] * q / h
        base = markdown_policy.hourly_base_rate(rate, freshness[i], h, int(start[i]))
        plan = markdown_policy.dp_plan(q, BASE_PRICE, freshness[i], h, rate * estimate_error[i], int(start[i]))
        default[i] = calculate_sigmoid_discount(float(freshness[i]))
        acts = exploration.action_set(default[i], 0.0)
        target["dp"][i] = plan["discount_now"]
        target["hold_30"][i] = 0.3
        needed = set(acts) | {round(plan["discount_now"], 4), 0.3}
        bases.append(base)
        actions.append(acts)
        true.append({d: _true_reward(base, d, elasticity[i], q) for d in needed})
        model.append({d: ope.interpolate(plan["constant_discount_net"], d) / (q * BASE_PRICE) for d in needed})
    width = max(len(a) for a in actions)
    matrix = np.array([a + [a[-1]] * (width - len(a)) for a in actions])
    return Pool(quantity, bases, elasticity, default, actions, true, model, target,
                base_total=np.array([b.sum() for b in bases]), action_matrix=matrix,
                action_count=np.array([len(a) for a in actions]))


def realise(rng, pool: Pool, idx: np.ndarray, discount: np.ndarray) -> np.ndarray:
    """Simulated net revenue share of holding ``discount`` until expiry, one draw per row.

    With one price held to expiry, units sold are ``min(D, Q)`` with total
    demand ``D ~ Poisson(Σ_t λ_t)``, so one draw per batch is exact.
    """
    mean = pool.base_total[idx] * (1.0 - discount) ** (-pool.elasticity[idx])
    q = pool.quantity[idx]
    sold = np.minimum(rng.poisson(mean), q)
    net = sold * BASE_PRICE * (1.0 - discount) - markdown_policy.DISPOSAL_COST_RATIO * BASE_PRICE * (q - sold)
    return net / (q * BASE_PRICE)


def _log(rng, pool: Pool, idx: np.ndarray, rate: float):
    default = pool.default[idx]
    count = pool.action_count[idx]
    pick = pool.action_matrix[idx, (rng.random(len(idx)) * count).astype(int)]
    explore = rng.random(len(idx)) < rate
    actions = np.where(explore, pick, default)
    props = rate / count + (1.0 - rate) * (np.abs(actions - default) < 1e-4)
    return actions, props


def supported(pool: Pool, name: str) -> np.ndarray:
    """Batches where the target's discount is one the logging policy can take.

    Exploration never marks down a batch the logging policy would hold and
    never goes past 70 %, so a target that holds (or goes deeper) cannot be
    evaluated there. The estimand is the target's value on supported batches;
    the report states their share.
    """
    return np.array([any(exploration.same_action(pool.target[name][i], a) for a in pool.actions[i])
                     for i in range(len(pool.quantity))])


def truth(pool: Pool, name: str) -> float:
    mask = supported(pool, name)
    return float(np.mean([pool.true[i][round(pool.target[name][i], 4)] for i in np.flatnonzero(mask)]))


def exploration_cost(pool: Pool, rate: float) -> dict:
    default = np.array([pool.true[i][round(pool.default[i], 4)] for i in range(len(pool.quantity))])
    uniform = np.array([np.mean([pool.true[i][a] for a in pool.actions[i]]) for i in range(len(pool.quantity))])
    logging = (1 - rate) * default + rate * uniform
    return {"default": float(default.mean()), "logging": float(logging.mean()),
            "change_points": float((logging - default).mean() * 100)}


def run(seed: int = 0, reps: int = REPS, pool_size: int = POOL, sizes=SAMPLE_SIZES, rates=RATES) -> dict:
    pool = build_pool(pool_size, seed)
    rng = np.random.default_rng(seed + 1)
    truths = {name: truth(pool, name) for name in TARGETS}
    support = {name: supported(pool, name) for name in TARGETS}
    cells = []
    for rate in rates:
        for n in sizes:
            errors = {name: {k: [] for k in ope.ESTIMATORS} for name in TARGETS}
            covered = {name: {k: [] for k in ope.ESTIMATORS} for name in TARGETS}
            ess = {name: [] for name in TARGETS}
            for _ in range(reps):
                idx = rng.integers(0, pool_size, n)
                actions, props = _log(rng, pool, idx, rate)
                rewards = realise(rng, pool, idx, actions)
                q_logged = np.array([pool.model[i][round(a, 4)] for i, a in zip(idx, actions)])
                for name in TARGETS:
                    keep = support[name][idx]
                    sub = idx[keep]
                    t = pool.target[name][sub]
                    q_target = np.array([pool.model[i][round(d, 4)] for i, d in zip(sub, t)])
                    result = ope.evaluate(rewards[keep], props[keep], actions[keep], t, q_logged[keep], q_target)
                    ess[name].append(result["ess"] / max(1, len(sub)))
                    for k in ope.ESTIMATORS:
                        est = result[k]
                        if est is None or est["se"] is None:
                            continue
                        errors[name][k].append(est["estimate"] - truths[name])
                        lo, hi = est["ci95"]
                        covered[name][k].append(lo <= truths[name] <= hi)
            for name in TARGETS:
                row = {"rate": rate, "n": n, "target": name, "truth": truths[name],
                       "ess_share": float(np.mean(ess[name]))}
                for k in ope.ESTIMATORS:
                    e = np.array(errors[name][k])
                    row[k] = {
                        "bias": float(e.mean()) if len(e) else None,
                        "rmse": float(np.sqrt((e ** 2).mean())) if len(e) else None,
                        "coverage": float(np.mean(covered[name][k])) if covered[name][k] else None,
                        "runs": int(len(e)),
                    }
                cells.append(row)
    return {
        "pool": pool_size, "reps": reps, "seed": seed,
        "truth": truths,
        "supported_share": {name: float(support[name].mean()) for name in TARGETS},
        "default_policy_value": exploration_cost(pool, 0.0)["default"],
        "exploration_cost": {str(rate): exploration_cost(pool, rate) for rate in rates},
        "cells": cells,
    }


def _pts(x):
    return "–" if x is None else f"{x * 100:+.2f}"


def render(result: dict) -> str:
    lines = [
        "# Off-policy evaluation: simulator validation",
        "",
        "Generated by `python -m backend.ml.ope_sim`. Estimators: `backend/services/ope.py`; "
        "exploration: `backend/services/exploration.py`.",
        "",
        "All figures are from a simulator, not from stores. Rewards are net revenue (revenue minus disposal "
        "cost) as a share of the batch's value at full price, so an error of 1 point means 1 % of the batch's "
        "retail value. The estimators' pricing model is deliberately wrong (elasticity fixed at 1.5 while the "
        "true elasticity is 0.8 to 2.5; demand rate seen with 30 % log-normal error).",
        "",
        f"Pool of {result['pool']} simulated batches; {result['reps']} repetitions per cell. "
        f"True value of the logging default (freshness rule): {result['default_policy_value'] * 100:.1f} points. "
        f"True value of the targets: "
        + ", ".join(f"`{k}` {v * 100:.1f} (on the {result['supported_share'][k]:.0%} of batches where the logging "
                    f"policy can take its action)" for k, v in result["truth"].items()) + ".",
        "",
        "## What exploring costs",
        "",
        "| ε | Expected reward, logging policy | Change vs never exploring |",
        "|---|---|---|",
    ]
    for rate, cost in result["exploration_cost"].items():
        lines.append(f"| {rate} | {cost['logging'] * 100:.2f} | {cost['change_points']:+.2f} points |")
    for target in TARGETS:
        lines += [
            "",
            f"## Target `{target}`",
            "",
            "Bias and RMSE in points of batch value; coverage of the nominal 95 % interval.",
            "",
            "| ε | n | ESS / n supported | DM bias | DM coverage | IPS RMSE | IPS coverage | SNIPS RMSE | SNIPS coverage "
            "| DR bias | DR RMSE | DR coverage |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for c in result["cells"]:
            if c["target"] != target:
                continue
            def cov(k):
                v = c[k]["coverage"]
                return "–" if v is None else f"{v:.0%}"
            lines.append(
                f"| {c['rate']} | {c['n']} | {c['ess_share']:.2f} | {_pts(c['dm']['bias'])} | {cov('dm')} "
                f"| {c['ips']['rmse'] * 100:.2f} | {cov('ips')} | {c['snips']['rmse'] * 100:.2f} | {cov('snips')} "
                f"| {_pts(c['dr']['bias'])} | {c['dr']['rmse'] * 100:.2f} | {cov('dr')} |")
    lines += [
        "",
        "## Reading this",
        "",
        "* DM is precise but carries the pricing model's bias, and its interval only reflects sampling "
        "noise, so its coverage falls as n grows: more data makes it confidently wrong.",
        "* IPS and SNIPS are close to unbiased; their error shrinks like 1/√n and is set by how often the "
        "logging policy happens to take the target's action (ESS).",
        "* DR keeps IPS's lack of bias and uses the model to cut variance where the model is roughly right.",
        "* Limits: the simulator shares the plan's demand family (Poisson, constant elasticity, linear "
        "freshness), so it tests the estimators, not the demand model. Live decisions add operator "
        "dismissals (reported separately, never imputed) and outcomes reported by people.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reps", type=int, default=REPS)
    parser.add_argument("--pool", type=int, default=POOL)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    result = run(seed=args.seed, reps=args.reps, pool_size=args.pool)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "off_policy_evaluation.json").write_text(json.dumps(result, indent=2))
    (OUT / "off_policy_evaluation.md").write_text(render(result), encoding="utf-8")
    print(json.dumps(result["truth"]))


if __name__ == "__main__":
    main()
