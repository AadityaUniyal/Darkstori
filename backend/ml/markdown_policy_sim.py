"""Offline evaluation of perishable markdown policies.

Question: under stated demand assumptions, how much profit does the production
markdown rule leave on the table, and how much waste does it avoid, compared
with simple baselines and with the best achievable policy?

Model (all assumptions are explicit parameters, none are estimated from data):

* A batch of ``Q`` units arrives with ``H`` hours of shelf life and is reviewed
  hourly. Freshness falls linearly, ``f_t = (H - t) / H``.
* Hourly demand is Poisson with rate
  ``λ_t = λ0 · (1 - d)^(-ε) · (1 - s · (1 - f_t))``: constant price elasticity
  ``ε`` and a quality penalty ``s`` as the product ages. Sales are
  ``min(inventory, demand)``; unsold units at expiry are wasted and cost a
  disposal fee.
* Profit = revenue − disposal cost − unit cost × Q. The purchase cost is sunk
  and identical across policies, so policy rankings equal revenue − disposal.

Policies:

* ``no_markdown`` – full price until expiry (the true do-nothing baseline);
* ``late_clearance`` – 30 % off in the last 4 hours (common store practice);
* ``fixed_step`` – 15 / 30 / 50 % off at 24 / 12 / 6 hours left;
* ``sigmoid_rule`` – ``backend.services.markdown_rule.calculate_sigmoid_discount``,
  exactly what the API recommends;
* ``dp_prior`` – the same dynamic programme solved with a fixed *prior*
  demand model (elasticity 1.5, load factor 1.0, quality sensitivity 0.5)
  and then run in the true market. This is what could actually be deployed
  before demand is estimated per SKU, so it measures robustness to a wrong
  model;
* ``dp_optimal`` – finite-horizon dynamic programme over (hour, inventory)
  maximising expected profit on the same discount grid. It knows the true
  demand model, so it is an upper bound, not a deployable policy.

Simulation uses common random numbers: replicate ``r`` draws the same uniform
``U[r, t]`` for every policy and converts it to demand by inverse-CDF at that
policy's rate, so policy differences are paired and their confidence
intervals are tight.

Run ``python -m backend.ml.markdown_policy_sim`` to regenerate
``docs/evaluation/markdown_policy.md``.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, List, Sequence

import numpy as np
from scipy.stats import poisson

from backend.services import markdown_dp
from backend.services.markdown_dp import DISCOUNT_GRID
from backend.services.markdown_rule import calculate_sigmoid_discount

POLICY_ORDER = ("no_markdown", "late_clearance", "fixed_step", "sigmoid_rule", "dp_prior", "dp_optimal")
PRIOR_LOAD_FACTOR = 1.0
PRIOR_MARKET = {"elasticity": 1.5, "quality_sensitivity": 0.5}
# Below this optimal uplift (share of the batch's retail value) markdowns
# cannot add much, so "share of optimal uplift" is not reported.
MIN_MEANINGFUL_UPLIFT = 0.02


@dataclass(frozen=True)
class Market:
    elasticity: float = 1.5            # |ε|, constant price elasticity of demand
    quality_sensitivity: float = 0.5   # demand at expiry is (1 - s) of fresh demand
    unit_cost_ratio: float = 0.65      # purchase cost / base price (sunk)
    disposal_cost_ratio: float = 0.05  # cost to dispose of one wasted unit / base price


@dataclass(frozen=True)
class Batch:
    quantity: int = 40
    base_price: float = 60.0
    shelf_life_hours: int = 48
    load_factor: float = 1.0  # expected full-price, fresh demand over the shelf life / quantity

    @property
    def base_rate(self) -> float:
        return self.load_factor * self.quantity / self.shelf_life_hours


def freshness(batch: Batch, t: int) -> float:
    return (batch.shelf_life_hours - t) / batch.shelf_life_hours


def demand_rate(batch: Batch, market: Market, t: int, discount):
    quality = 1.0 - market.quality_sensitivity * (1.0 - freshness(batch, t))
    return batch.base_rate * np.power(1.0 - np.asarray(discount, dtype=float), -market.elasticity) * quality


# ── Policies: (t, inventory array) -> discount array ─────────────────────────

Policy = Callable[[int, np.ndarray], np.ndarray]


def _constant(value: float, inventory: np.ndarray) -> np.ndarray:
    return np.full(inventory.shape, value, dtype=float)


def heuristic_policies(batch: Batch) -> Dict[str, Policy]:
    H = batch.shelf_life_hours

    def no_markdown(t, inv):
        return _constant(0.0, inv)

    def late_clearance(t, inv):
        return _constant(0.30 if H - t <= 4 else 0.0, inv)

    def fixed_step(t, inv):
        left = H - t
        return _constant(0.50 if left <= 6 else 0.30 if left <= 12 else 0.15 if left <= 24 else 0.0, inv)

    def sigmoid_rule(t, inv):
        return _constant(calculate_sigmoid_discount(freshness(batch, t)), inv)

    return {
        "no_markdown": no_markdown,
        "late_clearance": late_clearance,
        "fixed_step": fixed_step,
        "sigmoid_rule": sigmoid_rule,
    }


def hourly_base_rate(batch: Batch, market: Market) -> np.ndarray:
    """Full-price demand rate for each hour, including the freshness penalty."""
    return np.array([float(demand_rate(batch, market, t, 0.0)) for t in range(batch.shelf_life_hours)])


def solve_dp(batch: Batch, market: Market, grid: Sequence[float] = DISCOUNT_GRID):
    """Optimal discount for every (hour, inventory) and the expected profit-to-go.

    Delegates to ``backend.services.markdown_dp.solve``, the solver the API uses.
    """
    return markdown_dp.solve(
        hourly_base_rate(batch, market),
        elasticity=market.elasticity,
        base_price=batch.base_price,
        quantity=batch.quantity,
        disposal_cost=market.disposal_cost_ratio * batch.base_price,
        grid=grid,
    )


def dp_policy(action: np.ndarray) -> Policy:
    def policy(t, inv):
        return action[t, inv]
    return policy


# ── Simulation ───────────────────────────────────────────────────────────────


def simulate(batch: Batch, market: Market, policy: Policy, uniforms: np.ndarray) -> Dict[str, np.ndarray]:
    """Run every replicate of one policy. ``uniforms`` has shape (runs, H)."""
    runs = uniforms.shape[0]
    inventory = np.full(runs, batch.quantity, dtype=int)
    revenue = np.zeros(runs)
    discount_weighted = np.zeros(runs)
    for t in range(batch.shelf_life_hours):
        discount = policy(t, inventory)
        lam = demand_rate(batch, market, t, discount)
        demand = np.maximum(poisson.ppf(uniforms[:, t], lam), 0).astype(int)
        sold = np.minimum(demand, inventory)
        revenue += sold * batch.base_price * (1.0 - discount)
        discount_weighted += sold * discount
        inventory -= sold
    wasted = inventory
    sold_total = batch.quantity - wasted
    disposal = wasted * market.disposal_cost_ratio * batch.base_price
    profit = revenue - disposal - market.unit_cost_ratio * batch.base_price * batch.quantity
    return {
        "profit": profit,
        "revenue": revenue,
        "waste_units": wasted.astype(float),
        "sell_through": sold_total / batch.quantity,
        "avg_discount_sold": np.divide(discount_weighted, sold_total, out=np.zeros(runs), where=sold_total > 0),
    }


def _ci(values: np.ndarray) -> Dict[str, float]:
    mean = float(values.mean())
    half = float(1.96 * values.std(ddof=1) / np.sqrt(len(values))) if len(values) > 1 else 0.0
    return {"mean": mean, "ci95": half}


def evaluate(batch: Batch, market: Market, runs: int = 2000, seed: int = 7) -> Dict[str, dict]:
    """All policies on the same random demand stream; paired deltas vs no markdown."""
    uniforms = np.random.default_rng(seed).random((runs, batch.shelf_life_hours))
    action, value = solve_dp(batch, market)
    prior_batch = Batch(batch.quantity, batch.base_price, batch.shelf_life_hours, PRIOR_LOAD_FACTOR)
    prior_market = Market(**{**asdict(market), **PRIOR_MARKET})
    prior_action, _ = solve_dp(prior_batch, prior_market)
    policies = {
        **heuristic_policies(batch),
        "dp_prior": dp_policy(prior_action),
        "dp_optimal": dp_policy(action),
    }
    raw = {name: simulate(batch, market, policies[name], uniforms) for name in POLICY_ORDER}
    baseline = raw["no_markdown"]
    optimum = raw["dp_optimal"]
    batch_value = batch.quantity * batch.base_price
    sunk = market.unit_cost_ratio * batch.base_price * batch.quantity
    dp_expected_profit = float(value[0, batch.quantity]) - sunk
    report = {}
    for name in POLICY_ORDER:
        result = raw[name]
        report[name] = {
            "profit": _ci(result["profit"]),
            "waste_pct": _ci(100 * result["waste_units"] / batch.quantity),
            "sell_through_pct": _ci(100 * result["sell_through"]),
            "avg_discount_sold_pct": _ci(100 * result["avg_discount_sold"]),
            "profit_delta_vs_no_markdown": _ci(result["profit"] - baseline["profit"]),
            "waste_units_delta_vs_no_markdown": _ci(result["waste_units"] - baseline["waste_units"]),
            # Profit left on the table vs the oracle, as % of the batch's retail value.
            "regret_pct_of_value": _ci(100 * (optimum["profit"] - result["profit"]) / batch_value),
        }
    # Fraction of the achievable improvement over doing nothing that each
    # policy captures (1.0 = as good as the optimum, < 0 = worse than nothing).
    gap = report["dp_optimal"]["profit"]["mean"] - report["no_markdown"]["profit"]["mean"]
    for name in POLICY_ORDER:
        delta = report[name]["profit"]["mean"] - report["no_markdown"]["profit"]["mean"]
        meaningful = gap >= MIN_MEANINGFUL_UPLIFT * batch_value
        report[name]["share_of_optimal_uplift"] = (delta / gap) if meaningful else None
    report["_meta"] = {
        "batch": asdict(batch),
        "market": asdict(market),
        "runs": runs,
        "seed": seed,
        "dp_expected_profit": dp_expected_profit,
    }
    return report


# ── Report ───────────────────────────────────────────────────────────────────

ELASTICITIES = (0.5, 1.0, 1.5, 2.0, 3.0)
LOAD_FACTORS = (0.5, 0.8, 1.0, 1.5)
CATEGORY_SCENARIOS = {
    # name: (batch, market) – illustrative parameters, not measured
    "Milk 1L (48 h, high velocity)": (Batch(quantity=60, base_price=68, shelf_life_hours=48, load_factor=1.0),
                                      Market(elasticity=1.2, quality_sensitivity=0.4)),
    "Bread 400g (48 h)": (Batch(quantity=30, base_price=50, shelf_life_hours=48, load_factor=0.8),
                          Market(elasticity=1.5, quality_sensitivity=0.5)),
    "Spinach 250g (24 h, fragile)": (Batch(quantity=25, base_price=35, shelf_life_hours=24, load_factor=0.7),
                                     Market(elasticity=2.0, quality_sensitivity=0.7)),
    "Mangoes 500g (48 h, premium)": (Batch(quantity=20, base_price=240, shelf_life_hours=48, load_factor=0.6),
                                     Market(elasticity=2.5, quality_sensitivity=0.6)),
}
LABELS = {
    "no_markdown": "No markdown",
    "late_clearance": "30 % off, last 4 h",
    "fixed_step": "Fixed 15/30/50 % steps",
    "sigmoid_rule": "Production sigmoid rule",
    "dp_prior": "DP with a fixed prior (deployable)",
    "dp_optimal": "DP optimum (oracle)",
}


def sensitivity(runs: int = 1000) -> List[dict]:
    rows = []
    for elasticity in ELASTICITIES:
        for load in LOAD_FACTORS:
            result = evaluate(Batch(load_factor=load), Market(elasticity=elasticity), runs=runs)
            rows.append({"elasticity": elasticity, "load_factor": load,
                         **{name: result[name] for name in POLICY_ORDER}})
    return rows


def summarize(grid: List[dict]) -> Dict[str, dict]:
    """Headline numbers computed from the sensitivity grid (never typed in)."""
    summary = {}
    for name in POLICY_ORDER:
        regrets = [row[name]["regret_pct_of_value"]["mean"] for row in grid]
        wastes = [row[name]["waste_pct"]["mean"] for row in grid]
        summary[name] = {
            "regret_min": min(regrets),
            "regret_max": max(regrets),
            "regret_median": float(np.median(regrets)),
            "waste_max": max(wastes),
            "cells_worse_than_no_markdown": sum(
                row[name]["profit"]["mean"] < row["no_markdown"]["profit"]["mean"] - row[name]["profit_delta_vs_no_markdown"]["ci95"]
                for row in grid
            ),
        }
    elastic = [row for row in grid if row["elasticity"] >= 1.0]
    summary["dp_prior"]["regret_max_when_elastic"] = max(row["dp_prior"]["regret_pct_of_value"]["mean"] for row in elastic)
    summary["sigmoid_rule"]["regret_min_when_elastic"] = min(row["sigmoid_rule"]["regret_pct_of_value"]["mean"] for row in elastic)
    summary["cells"] = len(grid)
    return summary


def _fmt_share(value) -> str:
    return "—" if value is None else f"{100 * value:.0f} %"


def render_markdown(categories: Dict[str, dict], grid: List[dict], runs: int, grid_runs: int) -> str:
    lines = [
        "# Markdown policy evaluation (simulation)",
        "",
        "Generated by `python -m backend.ml.markdown_policy_sim`. **Every number here comes from a",
        "simulation with assumed demand parameters.** It shows how the policies behave under those",
        "assumptions; it is not a measurement of real stores. Real evidence comes from the outcomes",
        "operators record through the decision loop.",
        "",
        "Model, policies and method: see the module docstring of `backend/ml/markdown_policy_sim.py`.",
        f"Each scenario runs {runs} paired replicates (common random numbers); ± is a 95 % confidence",
        "interval. Profit is after the sunk purchase cost (unit cost = 65 % of price) and a disposal",
        "fee of 5 % of price per wasted unit.",
        "",
        "## Summary (computed from the sensitivity grid below)",
        "",
        "| Policy | Regret, % of batch value (min / median / max) | Max waste % | Cells significantly worse than no markdown |",
        "| --- | ---: | ---: | ---: |",
    ]
    summary = summarize(grid)
    for name in POLICY_ORDER:
        row = summary[name]
        lines.append(
            f"| {LABELS[name]} | {row['regret_min']:.1f} / {row['regret_median']:.1f} / {row['regret_max']:.1f} "
            f"| {row['waste_max']:.0f} | {row['cells_worse_than_no_markdown']} of {summary['cells']} |"
        )
    lines += [
        "",
        "* The production sigmoid rule discounts by age alone, ignoring stock and demand. It nearly",
        "  eliminates waste but over-discounts: where demand responds to price (elasticity ≥ 1) it still",
        f"  leaves at least {summary['sigmoid_rule']['regret_min_when_elastic']:.1f} % of batch value on the table, and it is worse than",
        f"  no markdown at all in {summary['sigmoid_rule']['cells_worse_than_no_markdown']} of {summary['cells']} cells.",
        "* A DP policy solved once with a fixed, deliberately wrong prior keeps regret at or below",
        f"  {summary['dp_prior']['regret_max_when_elastic']:.1f} % wherever elasticity ≥ 1. Its weak spot is inelastic demand (elasticity",
        "  0.5), where discounts cannot create sales and the prior over-discounts.",
        "* Minimising waste and maximising profit are different objectives: the oracle accepts a little",
        "  waste when the discount needed to clear the last units costs more than the units are worth.",
        "",
        "## Illustrative categories",
        "",
    ]
    for title, result in categories.items():
        meta = result["_meta"]
        b, m = meta["batch"], meta["market"]
        lines += [
            f"### {title}",
            "",
            f"Q = {b['quantity']} units, ₹{b['base_price']:.0f}, {b['shelf_life_hours']} h shelf life, "
            f"load factor {b['load_factor']}, elasticity {m['elasticity']}, quality sensitivity {m['quality_sensitivity']}.",
            "",
            "| Policy | Profit (₹) | Δ profit vs none (₹) | Regret (% of value) | Waste % | Avg discount on sold % |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for name in POLICY_ORDER:
            r = result[name]
            lines.append(
                f"| {LABELS[name]} | {r['profit']['mean']:,.0f} ± {r['profit']['ci95']:,.0f} "
                f"| {r['profit_delta_vs_no_markdown']['mean']:+,.0f} ± {r['profit_delta_vs_no_markdown']['ci95']:,.0f} "
                f"| {r['regret_pct_of_value']['mean']:.1f} | {r['waste_pct']['mean']:.1f} "
                f"| {r['avg_discount_sold_pct']['mean']:.1f} |"
            )
        lines.append("")

    lines += [
        "## Sensitivity: elasticity × load factor",
        "",
        f"Reference batch: 40 units, ₹60, 48 h, quality sensitivity 0.5; {grid_runs} replicates per cell.",
        "Load factor = expected fresh, full-price demand over the shelf life ÷ stock (below 1 means the",
        "batch cannot sell through at full price even when fresh).",
        "",
        "Cells show **regret**: profit the policy leaves on the table versus the oracle optimum,",
        "as % of the batch's retail value (0 = optimal; lower is better), then waste %.",
        "",
    ]
    for name in ("no_markdown", "sigmoid_rule", "fixed_step", "dp_prior"):
        lines += [f"### {LABELS[name]}", "",
                  "| Elasticity \\ load | " + " | ".join(str(lf) for lf in LOAD_FACTORS) + " |",
                  "| --- |" + " ---: |" * len(LOAD_FACTORS)]
        for elasticity in ELASTICITIES:
            cells = []
            for load in LOAD_FACTORS:
                row = next(r for r in grid if r["elasticity"] == elasticity and r["load_factor"] == load)
                cells.append(f"{row[name]['regret_pct_of_value']['mean']:.1f} · {row[name]['waste_pct']['mean']:.0f} % waste")
            lines.append(f"| {elasticity} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["### Waste with no markdown vs DP optimum", "",
              "| Elasticity \\ load | " + " | ".join(str(lf) for lf in LOAD_FACTORS) + " |",
              "| --- |" + " ---: |" * len(LOAD_FACTORS)]
    for elasticity in ELASTICITIES:
        cells = []
        for load in LOAD_FACTORS:
            row = next(r for r in grid if r["elasticity"] == elasticity and r["load_factor"] == load)
            cells.append(f"{row['no_markdown']['waste_pct']['mean']:.0f} % → {row['dp_optimal']['waste_pct']['mean']:.0f} %")
        lines.append(f"| {elasticity} | " + " | ".join(cells) + " |")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--runs", type=int, default=2000)
    parser.add_argument("--grid-runs", type=int, default=1000)
    parser.add_argument("--out", default="docs/evaluation/markdown_policy.md")
    args = parser.parse_args(argv)

    categories = {title: evaluate(batch, market, runs=args.runs) for title, (batch, market) in CATEGORY_SCENARIOS.items()}
    grid = sensitivity(runs=args.grid_runs)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(categories, grid, args.runs, args.grid_runs), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(
        {"summary": summarize(grid), "categories": categories, "sensitivity": grid}, indent=2), encoding="utf-8")
    print(f"wrote {out} and {out.with_suffix('.json')}")


if __name__ == "__main__":
    main()
