"""Backtest of the live demand estimate on FreshRetailNet-50K hourly data.

The pricing plan needs the full-price demand rate of one product at one store
for the next few hours. This script replays that task on public data with the
estimator the API runs (``backend.services.demand``), so the evaluated
estimator is the shipped one.

Task. At a forecast origin, use the last 14 days of hourly sales and stock
status of each store × product series (the API's window) to predict hourly
sales over the next 72 hours (the plan's longest horizon).

Scoring. Only target hours that were fully in stock are scored: there, sales
equal demand. That choice is not neutral. In-stock hours over-represent slow
days (busy days sell out), so scoring on them flatters estimates that run
low. The primary metric is mean Poisson deviance, the plan's own likelihood;
WAPE is reported alongside.

Two controlled experiments isolate what each correction is for:

* **Synthetic stockouts.** On real demand paths of series selling at least
  3 units a day, restock at 06:00 to 70 % of the series' average daily sales,
  so the shelf empties part-way through busy days; the target is untouched. A perfect censoring correction
  would give the same estimate as on the uncapped history.
* **Cold start.** Only 2 days of history instead of 14, where pooling across
  stores should matter.

Methods, each adding one correction to the previous one:

* ``production`` – units sold ÷ hours elapsed (the estimate before this work).
* ``in_stock`` – units sold ÷ in-stock hours.
* ``censored`` – censored-Poisson MLE: an hour that ran out of stock with
  sales says demand was at least that.
* ``censored_profile`` – plus the hour-of-day profile, re-estimated at every
  origin from in-stock hours before it.
* ``shipped`` – plus pooling toward the same product's rate at other stores
  (leave-one-store-out), with the prior strength chosen on the tuning origins.

Protocol. Rolling origins every 7 days. The first two origins choose the
prior strength (by Poisson deviance); the rest are only reported. A paired
bootstrap over series gives 95 % intervals for the relative WAPE reduction.

Units. Sales are rescaled by the publisher; 99.7 % of positive hourly values
are multiples of 0.1, so 0.1 is taken as one unit (the censored likelihood
needs counts).

Run: ``python -m backend.ml.demand_eval`` → ``docs/evaluation/demand_estimate.md``.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from backend.services import demand, markdown_policy

UNIT = 0.1
HISTORY_DAYS = markdown_policy.VELOCITY_WINDOW_DAYS
TARGET_HOURS = markdown_policy.MAX_HORIZON_HOURS
TARGET_DAYS = TARGET_HOURS // 24
TUNING_ORIGINS = (27, 34)
REPORT_ORIGINS = (41, 48, 55, 62, 69, 76, 83, 90)
STRENGTHS = (0.0, 6.0, 24.0, 72.0, 168.0)
CENSORED_HEAVY = 0.20   # share of 06:00-22:00 history hours out of stock (the publisher's definition)
SELLING_HOURS = slice(6, 22)
SYNTHETIC_CAP = 0.7     # synthetic daily stock as a share of the series' average daily sales
COLD_START_DAYS = 2
RESTOCK_HOUR = 6
SYNTHETIC_MIN_DAILY_UNITS = 3.0  # a cap of one or two units is not a meaningful stock level
METHODS = ("production", "in_stock", "censored", "censored_profile", "shipped")
LABELS = {
    "production": "Sold ÷ hours elapsed (before)",
    "in_stock": "Sold ÷ in-stock hours",
    "censored": "Censored-Poisson MLE",
    "censored_profile": "+ hour-of-day profile",
    "shipped": "+ pooling across stores (shipped)",
}


# ── Data ─────────────────────────────────────────────────────────────────────


def load(data_dir: str | Path, max_series: int | None = None, seed: int = 0) -> dict:
    """Hourly units and stockout flags as (series, day, hour) arrays."""
    data_dir = Path(data_dir)
    cols = ["store_id", "product_id", "dt", "hours_sale", "hours_stock_status"]
    tables = [pq.read_table(data_dir / name, columns=cols) for name in ("train.parquet", "eval.parquet")]
    keys = pd.concat([t.select(["store_id", "product_id", "dt"]).to_pandas() for t in tables], ignore_index=True)
    sales = np.concatenate([np.asarray(t["hours_sale"].combine_chunks().flatten(), dtype=np.float32) for t in tables])
    status = np.concatenate([np.asarray(t["hours_stock_status"].combine_chunks().flatten(), dtype=np.int8) for t in tables])
    order = np.lexsort((keys["dt"].to_numpy(), keys["product_id"].to_numpy(), keys["store_id"].to_numpy()))
    keys = keys.iloc[order].reset_index(drop=True)
    days = keys["dt"].nunique()
    n = len(keys) // days
    if n * days != len(keys):
        raise ValueError("series are not all the same length")
    sales = (sales.reshape(-1, 24)[order] / UNIT).reshape(n, days, 24)
    status = status.reshape(-1, 24)[order].reshape(n, days, 24)
    first = keys.iloc[::days]
    store, product = first["store_id"].to_numpy(), first["product_id"].to_numpy()
    if max_series and max_series < n:
        pick = np.sort(np.random.default_rng(seed).choice(n, max_series, replace=False))
        sales, status, store, product = sales[pick], status[pick], store[pick], product[pick]
    return {"units": np.round(sales).astype(np.float32), "out": status.astype(bool),
            "store": store, "product": product, "days": days, "dates": sorted(keys["dt"].unique())}


def fold_profile(units: np.ndarray, out: np.ndarray, origin: int) -> np.ndarray:
    """Hour-of-day profile (mean 1) from in-stock hours before ``origin`` only."""
    u, o = units[:, :origin], out[:, :origin]
    num = np.where(o, 0.0, u).sum(axis=(0, 1))
    den = (~o).sum(axis=(0, 1))
    profile = num / np.maximum(den, 1)
    return profile / profile.mean()


# ── Estimators ───────────────────────────────────────────────────────────────


def history(data: dict, origin: int, days: int = HISTORY_DAYS):
    n = data["units"].shape[0]
    return (data["units"][:, origin - days: origin].reshape(n, -1).astype(float),
            data["out"][:, origin - days: origin].reshape(n, -1))


def impose_stockouts(hist_u: np.ndarray, hist_o: np.ndarray, cap_share: float = SYNTHETIC_CAP):
    """Cap each day's stock so the shelf empties part-way through busy days.

    The hour in which the cap is reached keeps the units that were left and is
    marked out of stock (censored); later hours sell nothing.
    """
    n, hours = hist_u.shape
    days = hours // 24
    # Days run from the 06:00 restock: shift so each block of 24 starts at 06:00.
    u = np.roll(hist_u, -RESTOCK_HOUR, axis=1).reshape(n, days, 24)
    cap = np.maximum(1.0, np.round(cap_share * u.sum(axis=2).mean(axis=1)))[:, None, None]
    before = np.cumsum(u, axis=2) - u
    sold = np.minimum(u, np.clip(cap - before, 0.0, None))
    ran_out = ((before + u >= cap) & (u > 0)) | (before >= cap)
    sold = np.roll(sold.reshape(n, hours), RESTOCK_HOUR, axis=1)
    ran_out = np.roll(ran_out.reshape(n, hours), RESTOCK_HOUR, axis=1)
    return sold, hist_o | ran_out


def predictions(data: dict, origin: int, strengths=(demand.PRIOR_STRENGTH_HOURS,),
                hist=None, days: int = HISTORY_DAYS, self_strength: float = demand.PRIOR_STRENGTH_HOURS) -> dict:
    """Hourly predictions for the 72 target hours, per method."""
    units, out = data["units"], data["out"]
    hist_u, hist_o = hist if hist is not None else history(data, origin, days)
    hour = np.tile(np.arange(24), hist_u.shape[1] // 24)
    target_hour = np.tile(np.arange(24), TARGET_DAYS)
    profile = fold_profile(units, out, origin)

    censored = hist_o & (hist_u > 0)
    exposure = np.where(~hist_o, 1.0, np.where(censored, 1.0, 0.0))
    flat = {
        "production": hist_u.sum(axis=1) / hist_u.shape[1],
        "in_stock": demand.fit_rates(hist_u, np.where(hist_o, 0.0, 1.0), np.zeros_like(censored)),
        "censored": demand.fit_rates(hist_u, exposure, censored),
    }
    weights = exposure * profile[hour]
    keep = (weights > 0) & ~censored
    own_units = np.where(keep, hist_u, 0.0).sum(axis=1)
    own_weight = np.where(keep, weights, 0.0).sum(axis=1)
    # Without other stores, a weak prior on the series' own units per weighted
    # hour (sell-out hours included, so it is positive whenever anything sold)
    # keeps a history of nearly all sell-outs from implying an unbounded rate.
    all_weight = weights.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        own_prior = np.where(all_weight > 0, hist_u.sum(axis=1) / all_weight, np.nan)
    shaped = {"censored_profile": demand.fit_rates(hist_u, weights, censored,
                                                   prior_rate=own_prior, prior_strength=self_strength)}

    # Leave-one-store-out prior: the same product's uncensored units per weighted hour elsewhere.
    _, product_index = np.unique(data["product"], return_inverse=True)
    product_units = np.bincount(product_index, own_units)[product_index]
    product_weight = np.bincount(product_index, own_weight)[product_index]
    other_weight = product_weight - own_weight
    with np.errstate(invalid="ignore", divide="ignore"):
        prior = np.where(other_weight > 0, (product_units - own_units) / other_weight, np.nan)
    prior = np.where(np.isfinite(prior) & (prior > 0), prior, own_prior)
    for strength in strengths:
        shaped[f"pooled_{strength:g}"] = demand.fit_rates(hist_u, weights, censored,
                                                          prior_rate=prior, prior_strength=strength)

    result = {name: np.repeat(np.nan_to_num(rate)[:, None], TARGET_HOURS, axis=1) for name, rate in flat.items()}
    result.update({name: np.nan_to_num(rate)[:, None] * profile[target_hour][None, :] for name, rate in shaped.items()})
    return result


def targets(data: dict, origin: int):
    n = data["units"].shape[0]
    y = data["units"][:, origin: origin + TARGET_DAYS].reshape(n, -1).astype(float)
    scored = ~data["out"][:, origin: origin + TARGET_DAYS].reshape(n, -1)
    selling = data["out"][:, origin - HISTORY_DAYS: origin, SELLING_HOURS]
    heavy = selling.reshape(n, -1).mean(axis=1) >= CENSORED_HEAVY
    return y, scored, heavy


# ── Metrics ──────────────────────────────────────────────────────────────────


def per_series(y: np.ndarray, pred: np.ndarray, scored: np.ndarray) -> dict:
    """Per-series sums over scored hours, so origins and bootstrap samples add up."""
    mu = np.maximum(pred, 1e-3)
    with np.errstate(divide="ignore", invalid="ignore"):
        ylogy = np.where(y > 0, y * np.log(y / mu), 0.0)
    deviance = 2.0 * (ylogy - (y - mu))
    return {
        "abs_error": np.where(scored, np.abs(pred - y), 0.0).sum(axis=1),
        "error": np.where(scored, pred - y, 0.0).sum(axis=1),
        "actual": np.where(scored, y, 0.0).sum(axis=1),
        "deviance": np.where(scored, deviance, 0.0).sum(axis=1),
        "hours": scored.sum(axis=1).astype(float),
        # Total over the scored hours of the 72-hour window: does the plan expect the right volume?
        "total_abs_error": np.abs(np.where(scored, pred - y, 0.0).sum(axis=1)),
        "total_actual": np.where(scored, y, 0.0).sum(axis=1),
    }


def summarize(sums: dict, mask=None) -> dict:
    pick = (lambda a: a[mask]) if mask is not None else (lambda a: a)
    actual = pick(sums["actual"]).sum()
    return {
        "wape": float(pick(sums["abs_error"]).sum() / actual),
        "bias": float(pick(sums["error"]).sum() / actual),
        "mean_poisson_deviance": float(pick(sums["deviance"]).sum() / pick(sums["hours"]).sum()),
        "wape_72h_total": float(pick(sums["total_abs_error"]).sum() / max(pick(sums["total_actual"]).sum(), 1e-9)),
        "scored_hours": int(pick(sums["hours"]).sum()),
    }


def bootstrap_reduction(base: dict, model: dict, n_boot: int = 1000, seed: int = 0, mask=None,
                        metric: str = "abs_error") -> dict:
    """Relative reduction of a summed metric (``abs_error`` gives WAPE), paired bootstrap over series."""
    idx_all = np.flatnonzero(mask) if mask is not None else np.arange(len(base["actual"]))
    rng = np.random.default_rng(seed)

    def reduction(idx):
        b = base[metric][idx].sum()
        m = model[metric][idx].sum()
        return (b - m) / b

    draws = [reduction(rng.choice(idx_all, idx_all.size, replace=True)) for _ in range(n_boot)]
    return {"point": float(reduction(idx_all)), "ci95_low": float(np.percentile(draws, 2.5)),
            "ci95_high": float(np.percentile(draws, 97.5))}


def _add(total: dict | None, part: dict) -> dict:
    return dict(part) if total is None else {k: total[k] + part[k] for k in total}


# ── Run ──────────────────────────────────────────────────────────────────────


def run(data: dict, n_boot: int = 1000) -> dict:
    started = time.time()
    # 1. Choose the prior strength on the tuning origins (Poisson deviance).
    tuning = {s: None for s in STRENGTHS}
    for origin in TUNING_ORIGINS:
        y, scored, _ = targets(data, origin)
        preds = predictions(data, origin, strengths=STRENGTHS)
        for s in STRENGTHS:
            tuning[s] = _add(tuning[s], per_series(y, preds[f"pooled_{s:g}"], scored))
    tuning_scores = {f"{s:g}": summarize(tuning[s]) for s in STRENGTHS}
    chosen = min(STRENGTHS, key=lambda s: tuning_scores[f"{s:g}"]["mean_poisson_deviance"])

    # 2. Report on the remaining origins with the chosen strength.
    totals = {m: None for m in METHODS}
    heavy_any = np.zeros(data["units"].shape[0], dtype=bool)
    heavy_sums = {m: None for m in METHODS}
    per_origin = {}
    censored_share, stockout_share = [], []
    for origin in REPORT_ORIGINS:
        y, scored, heavy = targets(data, origin)
        preds = predictions(data, origin, strengths=(chosen,), self_strength=chosen)
        preds["shipped"] = preds.pop(f"pooled_{chosen:g}")
        hist_o = data["out"][:, origin - HISTORY_DAYS: origin]
        hist_u = data["units"][:, origin - HISTORY_DAYS: origin]
        stockout_share.append(float(hist_o.mean()))
        censored_share.append(float((hist_o & (hist_u > 0)).sum() / max((hist_u > 0).sum(), 1)))
        per_origin[str(origin)] = {}
        for m in METHODS:
            part = per_series(y, preds[m], scored)
            totals[m] = _add(totals[m], part)
            heavy_part = {k: np.where(heavy, v, 0.0) for k, v in part.items()}
            heavy_sums[m] = _add(heavy_sums[m], heavy_part)
            per_origin[str(origin)][m] = summarize(part)["wape"]
        heavy_any |= heavy

    overall = {m: summarize(totals[m]) for m in METHODS}
    heavy_scores = {m: summarize(heavy_sums[m], heavy_any) for m in METHODS}
    reductions = {
        "deviance_shipped_vs_production": bootstrap_reduction(totals["production"], totals["shipped"], n_boot,
                                                              seed=3, metric="deviance"),
        "shipped_vs_production": bootstrap_reduction(totals["production"], totals["shipped"], n_boot),
        "shipped_vs_in_stock": bootstrap_reduction(totals["in_stock"], totals["shipped"], n_boot, seed=1),
        "heavy_shipped_vs_production": bootstrap_reduction(heavy_sums["production"], heavy_sums["shipped"],
                                                           n_boot, seed=2, mask=heavy_any),
    }
    synthetic = synthetic_stockouts(data, chosen)
    cold = cold_start(data, chosen, n_boot)
    return {
        "synthetic_stockouts": synthetic,
        "cold_start": cold,
        "chosen_prior_strength_hours": chosen,
        "shipped_prior_strength_hours": demand.PRIOR_STRENGTH_HOURS,
        "tuning": tuning_scores,
        "overall": overall,
        "heavily_censored": heavy_scores,
        "heavily_censored_series": int(heavy_any.sum()),
        "reductions": reductions,
        "wape_by_origin": per_origin,
        "history_stockout_hour_share": float(np.mean(stockout_share)),
        "sale_hours_censored_share": float(np.mean(censored_share)),
        "profile_full_period": fold_profile(data["units"], data["out"], data["days"] - 7).round(3).tolist(),
        "shipped_profile": demand.HOUR_PROFILE.round(3).tolist(),
        "runtime_s": time.time() - started,
    }


def synthetic_stockouts(data: dict, strength: float) -> dict:
    """Estimate on capped vs uncapped history: how much of the censoring damage each method repairs."""
    ratio_num = {m: 0.0 for m in METHODS}
    ratio_den = {m: 0.0 for m in METHODS}
    ratios = {m: [] for m in METHODS}
    deviance = {m: {"uncapped": 0.0, "capped": 0.0} for m in METHODS}
    hours = 0.0
    added, series = [], []
    for origin in REPORT_ORIGINS:
        y, scored, _ = targets(data, origin)
        clean = history(data, origin)
        eligible = clean[0].reshape(len(clean[0]), -1, 24).sum(axis=2).mean(axis=1) >= SYNTHETIC_MIN_DAILY_UNITS
        capped = impose_stockouts(*clean)
        added.append(float(capped[1][eligible].mean() - clean[1][eligible].mean()))
        series.append(int(eligible.sum()))
        runs = {}
        for name, hist in (("uncapped", clean), ("capped", capped)):
            preds = predictions(data, origin, strengths=(strength,), hist=hist, self_strength=strength)
            preds["shipped"] = preds.pop(f"pooled_{strength:g}")
            runs[name] = preds
        for m in METHODS:
            capped_level = runs["capped"][m][eligible].mean(axis=1)
            clean_level = runs["uncapped"][m][eligible].mean(axis=1)
            ratio_num[m] += capped_level.sum()
            ratio_den[m] += clean_level.sum()
            ok = clean_level > 0
            ratios[m].append(capped_level[ok] / clean_level[ok])
            for name in ("uncapped", "capped"):
                deviance[m][name] += per_series(y[eligible], runs[name][m][eligible], scored[eligible])["deviance"].sum()
        hours += scored[eligible].sum()
    return {
        "min_daily_units": SYNTHETIC_MIN_DAILY_UNITS,
        "series_per_origin": float(np.mean(series)),
        "added_stockout_hour_share": float(np.mean(added)),
        "estimate_ratio_capped_over_uncapped": {m: float(ratio_num[m] / ratio_den[m]) for m in METHODS},
        "median_series_ratio": {m: float(np.median(np.concatenate(ratios[m]))) for m in METHODS},
        "deviance": {m: {k: float(v / hours) for k, v in d.items()} for m, d in deviance.items()},
    }


def cold_start(data: dict, strength: float, n_boot: int) -> dict:
    """Two days of history: profile-only estimate vs the pooled (shipped) one."""
    base, pooled, production = None, None, None
    for origin in REPORT_ORIGINS:
        y, scored, _ = targets(data, origin)
        preds = predictions(data, origin, strengths=(strength,), days=COLD_START_DAYS, self_strength=strength)
        base = _add(base, per_series(y, preds["censored_profile"], scored))
        pooled = _add(pooled, per_series(y, preds[f"pooled_{strength:g}"], scored))
        production = _add(production, per_series(y, preds["production"], scored))
    return {
        "history_days": COLD_START_DAYS,
        "production": summarize(production),
        "without_pooling": summarize(base),
        "with_pooling": summarize(pooled),
        "deviance_reduction": bootstrap_reduction(base, pooled, n_boot, seed=4, metric="deviance"),
        "wape_reduction": bootstrap_reduction(base, pooled, n_boot, seed=5),
    }


def render(result: dict, meta: dict) -> str:
    o, h, r = result["overall"], result["heavily_censored"], result["reductions"]

    def pct(x):
        return f"{100 * x:.1f} %"

    def ci(d):
        return f"{pct(d['point'])} (95 % CI {pct(d['ci95_low'])} – {pct(d['ci95_high'])})"

    lines = [
        "# Demand estimate backtest — FreshRetailNet-50K, hourly",
        "",
        "Generated by `python -m backend.ml.demand_eval`. It replays the live pricing plan's demand input with",
        "the estimator the API runs (`backend/services/demand.py`); protocol in the module docstring of",
        "`backend/ml/demand_eval.py`.",
        "",
        f"* {meta['series']:,} store × product series; 14-day history, 72-hour target, "
        f"{len(REPORT_ORIGINS)} reporting origins (weekly, {meta['report_dates'][0]} – {meta['report_dates'][-1]}), "
        f"prior strength chosen on {len(TUNING_ORIGINS)} earlier origins.",
        f"* In the history windows {pct(result['history_stockout_hour_share'])} of hours were out of stock and "
        f"{pct(result['sale_hours_censored_share'])} of hours with sales ended out of stock (censored).",
        f"* Scored only on fully in-stock target hours ({o['shipped']['scored_hours']:,} hours), where sales equal demand.",
        "",
        f"**Result.** Against the estimate it replaces (units sold ÷ hours elapsed), the shipped estimator cuts mean "
        f"Poisson deviance, the plan's own likelihood and the primary metric, by **{ci(r['deviance_shipped_vs_production'])}** "
        f"and hourly WAPE by {ci(r['shipped_vs_production'])}; against dividing by in-stock hours, WAPE falls by "
        f"{ci(r['shipped_vs_in_stock'])}. On the {result['heavily_censored_series']:,} series out of stock at least "
        f"{int(100 * CENSORED_HEAVY)} % of daytime hours the WAPE reduction is {ci(r['heavy_shipped_vs_production'])}.",
        "",
        "Scoring only in-stock hours favours low demand (hours that sold out are dropped), so it understates what the "
        "censoring correction does. The two controlled experiments below measure it directly.",
        "",
        "## Accuracy on in-stock target hours (all reporting origins)",
        "",
        "| Method | Hourly WAPE | Bias | Mean Poisson deviance | WAPE of 72-h total |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for m in METHODS:
        s = o[m]
        lines.append(f"| {LABELS[m]} | {pct(s['wape'])} | {100 * s['bias']:+.1f} % | {s['mean_poisson_deviance']:.4f} "
                     f"| {pct(s['wape_72h_total'])} |")
    lines += [
        "",
        f"## Heavily censored series (≥ {int(100 * CENSORED_HEAVY)} % of history hours out of stock)",
        "",
        "| Method | Hourly WAPE | Bias | Mean Poisson deviance |",
        "| --- | ---: | ---: | ---: |",
    ]
    for m in METHODS:
        s = h[m]
        lines.append(f"| {LABELS[m]} | {pct(s['wape'])} | {100 * s['bias']:+.1f} % | {s['mean_poisson_deviance']:.4f} |")
    syn, cold = result["synthetic_stockouts"], result["cold_start"]
    lines += [
        "",
        "## Controlled experiment 1: synthetic stockouts",
        "",
        f"Real demand paths of series selling at least {syn['min_daily_units']:g} units a day, re-run with a restock at "
        f"{RESTOCK_HOUR:02d}:00 to {int(100 * SYNTHETIC_CAP)} % of the series' average daily sales, so evenings sell "
        f"out ({pct(syn['added_stockout_hour_share'])} more stockout hours). Demand is unchanged, so a good estimator "
        "should give the same answer with and without the cap (ratio 1) and keep its deviance.",
        "",
        "| Method | Estimate with cap ÷ without | Deviance without cap | Deviance with cap |",
        "| --- | ---: | ---: | ---: |",
    ]
    for m in METHODS:
        dev = syn["deviance"][m]
        lines.append(f"| {LABELS[m]} | {syn['estimate_ratio_capped_over_uncapped'][m]:.2f}× "
                     f"| {dev['uncapped']:.4f} | {dev['capped']:.4f} |")
    lines += [
        "",
        f"## Controlled experiment 2: cold start ({cold['history_days']} days of history)",
        "",
        "| Method | Hourly WAPE | Mean Poisson deviance | WAPE of 72-h total |",
        "| --- | ---: | ---: | ---: |",
    ]
    for key, label in (("production", LABELS["production"]), ("without_pooling", "Censored + profile, own store only"),
                       ("with_pooling", "+ pooling across stores (shipped)")):
        s_ = cold[key]
        lines.append(f"| {label} | {pct(s_['wape'])} | {s_['mean_poisson_deviance']:.4f} | {pct(s_['wape_72h_total'])} |")
    lines += ["", f"Pooling cuts deviance by {ci(cold['deviance_reduction'])} at cold start."]
    lines += ["", "## Hourly WAPE by origin", "",
              "| Origin (first target day) | " + " | ".join(LABELS[m] for m in METHODS) + " |",
              "| --- |" + " ---: |" * len(METHODS)]
    for origin, date in zip(REPORT_ORIGINS, meta["report_dates"]):
        row = result["wape_by_origin"][str(origin)]
        lines.append(f"| {date} | " + " | ".join(pct(row[m]) for m in METHODS) + " |")
    lines += ["", "## Prior strength (tuning origins only)", "",
              "| Strength (weighted hours) | Mean Poisson deviance | Hourly WAPE |", "| ---: | ---: | ---: |"]
    for s, scores in result["tuning"].items():
        mark = " ← chosen" if float(s) == result["chosen_prior_strength_hours"] else ""
        lines.append(f"| {s}{mark} | {scores['mean_poisson_deviance']:.4f} | {pct(scores['wape'])} |")
    lines += [
        "",
        f"The API uses {result['shipped_prior_strength_hours']:g} hours "
        "(`backend.services.demand.PRIOR_STRENGTH_HOURS`).",
        "",
        "## Limitations",
        "",
        "* Chinese fresh-retail data, not Indian quick commerce. The hour-of-day profile shipped with the API is",
        "  this data's; it is a prior until a store's own hours replace it.",
        "* Hourly stock status here; the live ledger sees WMS syncs every few hours, where the censored",
        "  likelihood matters more (an interval that sold out hides when it did). Unit tests cover that case",
        "  on synthetic data with a known rate.",
        "* A sale rate, not a price response: elasticity is still the prior in `markdown_policy.py`.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Backtest the live demand estimate on FreshRetailNet-50K")
    parser.add_argument("--data", default="data/external/freshretailnet")
    parser.add_argument("--out", default="docs/evaluation/demand_estimate.md")
    parser.add_argument("--series", type=int, default=None, help="random subsample of series (for quick runs)")
    parser.add_argument("--boot", type=int, default=1000)
    args = parser.parse_args(argv)
    started = time.time()
    data = load(args.data, args.series)
    result = run(data, args.boot)
    meta = {"series": int(data["units"].shape[0]),
            "report_dates": [str(data["dates"][o])[:10] for o in REPORT_ORIGINS],
            "runtime_s": time.time() - started}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(result, meta), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps({"result": result, "meta": meta}, indent=2), encoding="utf-8")
    print(f"wrote {out} in {meta['runtime_s']:.0f} s")


if __name__ == "__main__":
    main()
