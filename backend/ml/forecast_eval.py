"""Demand-forecast evaluation on real fresh-retail data (FreshRetailNet-50K).

Dataset: Dingdong-Inc/FreshRetailNet-50K (CC BY 4.0) — 50,000 store × SKU
series of perishable products from 898 stores, 90 training days followed by
7 evaluation days, with daily sales, discount, holiday/activity flags and
hourly stockout status. Sales are globally rescaled by the publisher, so
absolute units are not interpretable; WAPE and bias are scale-free.

Protocol

* **Time-based holdout.** Everything is fit on the 90 training days; metrics
  are computed on the following 7 days (horizons 1–7 from one forecast
  origin). Early stopping uses the last 7 training days, never the holdout.
* **No leakage by construction.** Every learned feature is a lag of at least 7
  days, so a 1–7-day-ahead forecast only reads values at or before the origin.
  Calendar fields, the planned discount and holiday/activity flags are treated
  as known in advance (a store knows its promotion plan). Weather is excluded
  because only realised weather, not a forecast, is available.
* **Censoring.** Sales on stockout days understate demand. Metrics are reported
  on all holdout days and on fully in-stock days (no stockout hours 06:00–22:00).
* **Baselines first.** Naive (last value), seasonal naive (same weekday last
  week), and 7/28-day moving averages. A model is only interesting if it beats
  these.

Metrics: WAPE = Σ|y − ŷ| / Σy, MAE, and bias = Σ(ŷ − y) / Σy.

Also estimated: the price elasticity implied by the discount field, using
within-series variation on in-stock days (see ``estimate_elasticity``).

Run: ``python -m backend.ml.forecast_eval --data data/external/freshretailnet``
→ ``docs/evaluation/demand_forecast.md`` (+ ``.json``).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

KEY = ["store_id", "product_id"]
COLUMNS = [
    "city_id", "store_id", "management_group_id", "first_category_id", "second_category_id",
    "third_category_id", "product_id", "dt", "sale_amount", "stock_hour6_22_cnt", "discount",
    "holiday_flag", "activity_flag",
]
LAGS = (7, 14, 21, 28)
CATEGORICAL = ["city_id", "store_id", "first_category_id", "second_category_id", "third_category_id", "product_id"]


# ── Data ─────────────────────────────────────────────────────────────────────


def load(data_dir: str | Path) -> pd.DataFrame:
    """Train + eval in one frame with an ``is_holdout`` flag and a day index."""
    data_dir = Path(data_dir)
    train = pd.read_parquet(data_dir / "train.parquet", columns=COLUMNS)
    holdout = pd.read_parquet(data_dir / "eval.parquet", columns=COLUMNS)
    train["is_holdout"] = False
    holdout["is_holdout"] = True
    df = pd.concat([train, holdout], ignore_index=True)
    df["dt"] = pd.to_datetime(df["dt"])
    df = df.sort_values(KEY + ["dt"]).reset_index(drop=True)
    df["day"] = (df["dt"] - df["dt"].min()).dt.days.astype(np.int16)
    df["in_stock"] = df["stock_hour6_22_cnt"] == 0
    return df


# ── Features (all learned features lag ≥ 7 days) ─────────────────────────────


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    grouped = df.groupby(KEY, sort=False)["sale_amount"]
    for lag in LAGS:
        df[f"lag_{lag}"] = grouped.shift(lag)
    shifted = grouped.shift(7)
    by_series = shifted.groupby([df["store_id"], df["product_id"]], sort=False)
    df["mean_7_lag7"] = by_series.transform(lambda s: s.rolling(7, min_periods=1).mean())
    df["mean_28_lag7"] = by_series.transform(lambda s: s.rolling(28, min_periods=7).mean())
    df["std_28_lag7"] = by_series.transform(lambda s: s.rolling(28, min_periods=7).std())
    stock_shift = df.groupby(KEY, sort=False)["stock_hour6_22_cnt"].shift(7)
    df["stockout_hours_7_lag7"] = stock_shift.groupby([df["store_id"], df["product_id"]], sort=False).transform(
        lambda s: s.rolling(7, min_periods=1).mean()
    )
    df["dow"] = df["dt"].dt.dayofweek.astype(np.int8)
    df["discount_depth"] = 1.0 - df["discount"].clip(upper=1.0)
    return df


FEATURES = [f"lag_{lag}" for lag in LAGS] + [
    "mean_7_lag7", "mean_28_lag7", "std_28_lag7", "stockout_hours_7_lag7",
    "dow", "discount_depth", "holiday_flag", "activity_flag",
] + CATEGORICAL


# ── Baselines (forecast origin = last training day) ──────────────────────────


def baseline_forecasts(df: pd.DataFrame) -> pd.DataFrame:
    """Return the holdout rows with one prediction column per baseline."""
    train = df[~df["is_holdout"]]
    holdout = df[df["is_holdout"]].copy()
    last_day = train["day"].max()
    by_key = train.groupby(KEY, sort=False)
    last_value = by_key["sale_amount"].last().rename("naive")
    ma7 = train[train["day"] > last_day - 7].groupby(KEY)["sale_amount"].mean().rename("moving_avg_7")
    ma28 = train[train["day"] > last_day - 28].groupby(KEY)["sale_amount"].mean().rename("moving_avg_28")
    holdout = holdout.join(last_value, on=KEY).join(ma7, on=KEY).join(ma28, on=KEY)
    # Seasonal naive: the same weekday in the last training week.
    last_week = (
        train[train["day"] > last_day - 7]
        .assign(dow_key=lambda x: x["dt"].dt.dayofweek)[KEY + ["dow_key", "sale_amount"]]
        .rename(columns={"sale_amount": "seasonal_naive_7"})
    )
    holdout["dow_key"] = holdout["dt"].dt.dayofweek
    holdout = holdout.merge(last_week, on=KEY + ["dow_key"], how="left").drop(columns="dow_key")
    return holdout


# ── LightGBM global model ────────────────────────────────────────────────────


def train_lightgbm(df: pd.DataFrame, objective: str = "tweedie", seed: int = 0):
    import lightgbm as lgb

    data = add_features(df)
    for col in CATEGORICAL:
        data[col] = data[col].astype("category")
    train = data[~data["is_holdout"] & data["lag_28"].notna()]
    last_day = train["day"].max()
    fit = train[train["day"] <= last_day - 7]
    valid = train[train["day"] > last_day - 7]  # early stopping inside the training window
    params = {
        "objective": objective, "learning_rate": 0.05, "num_leaves": 127, "min_data_in_leaf": 200,
        "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 1.0,
        "seed": seed, "verbose": -1, "num_threads": 0,
    }
    if objective == "tweedie":
        params["tweedie_variance_power"] = 1.2
    dfit = lgb.Dataset(fit[FEATURES], fit["sale_amount"], categorical_feature=CATEGORICAL)
    dval = lgb.Dataset(valid[FEATURES], valid["sale_amount"], reference=dfit)
    booster = lgb.train(params, dfit, num_boost_round=2000, valid_sets=[dval],
                        callbacks=[lgb.early_stopping(50, verbose=False)])
    best = booster.best_iteration
    # Refit on all training days with the chosen number of rounds.
    dall = lgb.Dataset(train[FEATURES], train["sale_amount"], categorical_feature=CATEGORICAL)
    final = lgb.train(params, dall, num_boost_round=best)
    holdout = data[data["is_holdout"]]
    prediction = pd.Series(np.clip(final.predict(holdout[FEATURES]), 0, None), index=holdout.index)
    importance = sorted(zip(FEATURES, final.feature_importance("gain")), key=lambda kv: -kv[1])
    return holdout[KEY + ["dt"]].assign(prediction=prediction.values), {"best_iteration": best, "importance": importance[:10]}


# ── Metrics ──────────────────────────────────────────────────────────────────


def metrics(actual: np.ndarray, forecast: np.ndarray) -> Dict[str, float]:
    actual = np.asarray(actual, dtype=float)
    forecast = np.asarray(forecast, dtype=float)
    total = actual.sum()
    error = forecast - actual
    return {
        "wape": float(np.abs(error).sum() / total) if total else float("nan"),
        "mae": float(np.abs(error).mean()),
        "bias": float(error.sum() / total) if total else float("nan"),
        "n": int(len(actual)),
    }


def score(holdout: pd.DataFrame, methods: List[str]) -> Dict[str, dict]:
    result = {}
    for method in methods:
        rows = holdout[holdout[method].notna()]
        in_stock = rows[rows["in_stock"]]
        per_category = {
            str(cat): metrics(group["sale_amount"], group[method])["wape"]
            for cat, group in rows.groupby("first_category_id")
        }
        result[method] = {
            "all_days": metrics(rows["sale_amount"], rows[method]),
            "in_stock_days": metrics(in_stock["sale_amount"], in_stock[method]),
            "wape_by_first_category": per_category,
            "wape_by_horizon": {
                int(h): metrics(g["sale_amount"], g[method])["wape"]
                for h, g in rows.groupby(rows["day"] - rows["day"].min() + 1)
            },
        }
    return result


# ── Price elasticity from the discount field ─────────────────────────────────


def estimate_elasticity(df: pd.DataFrame, n_boot: int = 200, seed: int = 0) -> Dict[str, float]:
    """Within-series log-log slope of sales on price, on in-stock days.

    ``log q_it = α_i + γ_dow + δ·activity_it + β·log(price ratio_it) + ε``, fitted by
    demeaning within each series (fixed effects). Elasticity = −β. Only
    training days that were fully in stock and had positive sales are used,
    so stockouts do not masquerade as low demand. Confidence interval: cluster
    bootstrap over series. Caveat: discounts are not randomised, so this is an
    association that may absorb promotion effects beyond price.
    """
    rows = df[(~df["is_holdout"]) & df["in_stock"] & (df["sale_amount"] > 0)
              & (df["discount"] > 0.3) & (df["discount"] <= 1.0)].copy()
    rows["log_q"] = np.log(rows["sale_amount"])
    rows["log_p"] = np.log(rows["discount"])
    rows["dow"] = rows["dt"].dt.dayofweek
    dummies = pd.get_dummies(rows["dow"], prefix="dow", drop_first=True, dtype=float)
    X = pd.concat([rows[["log_p", "activity_flag"]].astype(float), dummies], axis=1)
    series = rows.groupby(KEY, sort=False).ngroup().to_numpy()
    # Keep series whose price actually varied; others carry no information on β.
    varies = rows.groupby(series)["log_p"].transform("std").fillna(0).to_numpy() > 1e-6
    X, y, series = X[varies], rows["log_q"][varies], series[varies]

    def demean(frame, groups):
        return frame - frame.groupby(groups).transform("mean")

    Xd = demean(X, series).to_numpy()
    yd = demean(y.to_frame(), series).to_numpy().ravel()

    def slope(index):
        coef, *_ = np.linalg.lstsq(Xd[index], yd[index], rcond=None)
        return -coef[0]

    point = slope(np.arange(len(yd)))
    rng = np.random.default_rng(seed)
    unique = np.unique(series)
    positions = pd.Series(np.arange(len(series))).groupby(series).apply(np.array)
    draws = []
    for _ in range(n_boot):
        chosen = rng.choice(unique, size=len(unique), replace=True)
        draws.append(slope(np.concatenate(positions.loc[chosen].to_numpy())))
    return {
        "elasticity": float(point),
        "ci95_low": float(np.percentile(draws, 2.5)),
        "ci95_high": float(np.percentile(draws, 97.5)),
        "observations": int(len(yd)),
        "series_with_price_variation": int(len(unique)),
    }


# ── Report ───────────────────────────────────────────────────────────────────

LABELS = {
    "naive": "Naive (last value)",
    "seasonal_naive_7": "Seasonal naive (same weekday last week)",
    "moving_avg_7": "Moving average, 7 days",
    "moving_avg_28": "Moving average, 28 days",
    "lightgbm_tweedie": "LightGBM (Tweedie), lag ≥ 7 features",
    "lightgbm_l2": "LightGBM (squared error), lag ≥ 7 features",
}


def render(scores: Dict[str, dict], extra: dict) -> str:
    best_baseline = min((m for m in scores if not m.startswith("lightgbm")),
                        key=lambda m: scores[m]["all_days"]["wape"])
    best_model = min((m for m in scores if m.startswith("lightgbm")), key=lambda m: scores[m]["all_days"]["wape"])
    b, m = scores[best_baseline]["all_days"]["wape"], scores[best_model]["all_days"]["wape"]
    lines = [
        "# Demand forecast evaluation — FreshRetailNet-50K",
        "",
        "Generated by `python -m backend.ml.forecast_eval`. Data: "
        "[Dingdong-Inc/FreshRetailNet-50K](https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K) "
        "(CC BY 4.0; Wang et al., 2025, arXiv:2505.16319). Protocol and leakage rules: module docstring of "
        "`backend/ml/forecast_eval.py`.",
        "",
        f"* {extra['series']:,} store × SKU series, {extra['train_days']} training days, "
        f"{extra['holdout_days']}-day holdout ({extra['holdout_start']} – {extra['holdout_end']}), "
        f"{extra['holdout_rows']:,} holdout rows, {100 * extra['holdout_in_stock_share']:.0f} % of them fully in stock.",
        f"* Best baseline: **{LABELS[best_baseline]}**, WAPE {100 * b:.1f} %. Best model: **{LABELS[best_model]}**, "
        f"WAPE {100 * m:.1f} % — a **{100 * (b - m) / b:.1f} % relative reduction** in absolute error.",
        f"* Runtime on this machine: {extra['runtime_s']:.0f} s end to end; LightGBM stopped at "
        f"{extra['lightgbm_tweedie']['best_iteration']} rounds (early stopping on the last training week).",
        "",
        "## Holdout accuracy",
        "",
        "| Method | WAPE all days | Bias all days | MAE | WAPE in-stock days | Bias in-stock days |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for method in LABELS:
        if method not in scores:
            continue
        a, s = scores[method]["all_days"], scores[method]["in_stock_days"]
        lines.append(f"| {LABELS[method]} | {100 * a['wape']:.1f} % | {100 * a['bias']:+.1f} % | {a['mae']:.3f} "
                     f"| {100 * s['wape']:.1f} % | {100 * s['bias']:+.1f} % |")
    lines += ["", "MAE is in the dataset's rescaled sales units.", "",
              "## WAPE by horizon (days after the forecast origin)", "",
              "| Method | " + " | ".join(f"h={h}" for h in range(1, extra["holdout_days"] + 1)) + " |",
              "| --- |" + " ---: |" * extra["holdout_days"]]
    for method in (best_baseline, best_model):
        cells = [f"{100 * scores[method]['wape_by_horizon'][h]:.1f}" for h in range(1, extra["holdout_days"] + 1)]
        lines.append(f"| {LABELS[method]} | " + " | ".join(cells) + " |")
    lines += ["", "## WAPE by first-level category", "",
              "| Category id | " + LABELS[best_baseline] + " | " + LABELS[best_model] + " |", "| --- | ---: | ---: |"]
    for cat in sorted(scores[best_model]["wape_by_first_category"], key=int):
        lines.append(f"| {cat} | {100 * scores[best_baseline]['wape_by_first_category'][cat]:.1f} % "
                     f"| {100 * scores[best_model]['wape_by_first_category'][cat]:.1f} % |")
    lines += ["", "## Most important features (LightGBM Tweedie, gain)", ""]
    for name, gain in extra["lightgbm_tweedie"]["importance"]:
        lines.append(f"* `{name}` — {gain:,.0f}")
    e = extra["elasticity"]
    lines += [
        "",
        "## Price elasticity implied by the discount field",
        "",
        f"Within-series log-log fit on {e['observations']:,} in-stock training days with positive sales across "
        f"{e['series_with_price_variation']:,} series whose price varied: **elasticity ≈ {e['elasticity']:.2f}** "
        f"(95 % cluster-bootstrap CI {e['ci95_low']:.2f} – {e['ci95_high']:.2f}).",
        "",
        "Discounts in this data were not randomised, so this is an association, not a causal estimate; it can",
        "absorb promotion effects (placement, app banners) beyond price. It is used only to locate realistic",
        "rows of the markdown-policy sensitivity grid (`docs/evaluation/markdown_policy.md`).",
        "",
        "## Limitations",
        "",
        "* One headline origin and a 7-day horizon. Five rolling origins inside the training period",
        "  are in `docs/evaluation/demand_forecast_rolling.md`.",
        "* Sales, not demand: stockout days are censored. The in-stock columns limit, but do not remove, this.",
        "  The pricing path uses a stockout-aware estimate instead: `docs/evaluation/demand_estimate.md`.",
        "* Planned discounts and activity flags are assumed known in advance.",
        "",
    ]
    return "\n".join(lines)


# ── Rolling-origin backtest ──────────────────────────────────────────────────

ROLLING_CUTOFFS = (62, 69, 76, 83, 90)  # first holdout day of each 7-day fold; 90 is the published holdout


def rolling_backtest(df: pd.DataFrame, cutoffs=ROLLING_CUTOFFS, n_boot: int = 1000, seed: int = 0) -> dict:
    """Refit at several weekly origins; paired bootstrap over series for the WAPE reduction.

    Each fold trains on the days before its cutoff and forecasts the next 7
    days, with the same features, early stopping and baselines as the single-
    origin report. The best baseline is chosen on the pooled folds.
    """
    per_series = {}
    fold_scores = {}
    for cutoff in cutoffs:
        fold = df[df["day"] < cutoff + 7].copy()
        fold["is_holdout"] = fold["day"] >= cutoff
        holdout = baseline_forecasts(fold)
        preds, _ = train_lightgbm(fold, objective="tweedie")
        holdout = holdout.merge(preds.rename(columns={"prediction": "lightgbm_tweedie"}), on=KEY + ["dt"], how="left")
        methods = ["naive", "seasonal_naive_7", "moving_avg_7", "moving_avg_28", "lightgbm_tweedie"]
        fold_scores[str(cutoff)] = {m: metrics(holdout["sale_amount"], holdout[m].fillna(0))["wape"] for m in methods}
        grouped = holdout.assign(**{f"err_{m}": (holdout[m].fillna(0) - holdout["sale_amount"]).abs() for m in methods})
        sums = grouped.groupby(KEY)[[f"err_{m}" for m in methods] + ["sale_amount"]].sum()
        for key, row in sums.iterrows():
            acc = per_series.setdefault(key, np.zeros(len(methods) + 1))
            acc += row.to_numpy()
    table = np.vstack(list(per_series.values()))
    actual = table[:, -1]
    methods = ["naive", "seasonal_naive_7", "moving_avg_7", "moving_avg_28", "lightgbm_tweedie"]
    pooled = {m: float(table[:, i].sum() / actual.sum()) for i, m in enumerate(methods)}
    best = min(methods[:-1], key=pooled.get)
    b, m = methods.index(best), methods.index("lightgbm_tweedie")

    def reduction(idx):
        base = table[idx, b].sum()
        return (base - table[idx, m].sum()) / base

    rng = np.random.default_rng(seed)
    n = len(table)
    draws = [reduction(rng.integers(0, n, n)) for _ in range(n_boot)]
    return {
        "cutoffs": list(cutoffs),
        "pooled_wape": pooled,
        "best_baseline": best,
        "reduction": {"point": float(reduction(np.arange(n))), "ci95_low": float(np.percentile(draws, 2.5)),
                      "ci95_high": float(np.percentile(draws, 97.5))},
        "wape_by_fold": fold_scores,
        "folds_where_model_beats_best_baseline": int(sum(
            s["lightgbm_tweedie"] < s[best] for s in fold_scores.values())),
        "series": int(n),
    }


def render_rolling(result: dict, dates: list[str]) -> str:
    r, best = result["reduction"], result["best_baseline"]
    lines = [
        "# Demand forecast — rolling-origin backtest",
        "",
        "Generated by `python -m backend.ml.forecast_eval --rolling`. Same data, features and model as",
        "[demand_forecast.md](demand_forecast.md), refitted at "
        f"{len(result['cutoffs'])} weekly origins instead of one; each fold forecasts the 7 days after its origin.",
        "",
        f"* Pooled over all folds, LightGBM (Tweedie) reaches WAPE **{100 * result['pooled_wape']['lightgbm_tweedie']:.1f} %** "
        f"against {100 * result['pooled_wape'][best]:.1f} % for the best baseline ({LABELS[best]}): a "
        f"**{100 * r['point']:.1f} % relative reduction (95 % CI {100 * r['ci95_low']:.1f} – {100 * r['ci95_high']:.1f} %)**, "
        f"paired bootstrap over {result['series']:,} series.",
        f"* The model beats that baseline in {result['folds_where_model_beats_best_baseline']} of "
        f"{len(result['cutoffs'])} folds.",
        "",
        "| Fold (first forecast day) | " + " | ".join(LABELS[m] for m in result["pooled_wape"]) + " |",
        "| --- |" + " ---: |" * len(result["pooled_wape"]),
    ]
    for cutoff, date in zip(result["cutoffs"], dates):
        row = result["wape_by_fold"][str(cutoff)]
        lines.append(f"| {date} | " + " | ".join(f"{100 * row[m]:.1f} %" for m in result["pooled_wape"]) + " |")
    lines += ["", "Earlier folds train on fewer days (the dataset starts on its first day), so they are a",
              "slightly harder test than the last one.", ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate demand forecasts on FreshRetailNet-50K")
    parser.add_argument("--data", default="data/external/freshretailnet")
    parser.add_argument("--out", default="docs/evaluation/demand_forecast.md")
    parser.add_argument("--skip-l2", action="store_true")
    parser.add_argument("--rolling", action="store_true", help="rolling-origin backtest instead of the single holdout")
    args = parser.parse_args(argv)

    if args.rolling:
        df = load(args.data)
        result = rolling_backtest(df)
        dates = [str((df["dt"].min() + pd.Timedelta(days=c)).date()) for c in result["cutoffs"]]
        out = Path(args.out).with_name("demand_forecast_rolling.md")
        out.write_text(render_rolling(result, dates), encoding="utf-8")
        out.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"wrote {out}")
        return

    started = time.time()
    df = load(args.data)
    holdout = baseline_forecasts(df)
    extra = {}
    for objective in ("tweedie",) + (() if args.skip_l2 else ("l2",)):
        preds, info = train_lightgbm(df, objective=objective)
        name = f"lightgbm_{objective}"
        holdout = holdout.merge(preds.rename(columns={"prediction": name}), on=KEY + ["dt"], how="left")
        extra[name] = info
    methods = [m for m in LABELS if m in holdout]
    scores = score(holdout, methods)
    extra["elasticity"] = estimate_elasticity(df)
    extra.update({
        "series": int(df.groupby(KEY).ngroups),
        "train_days": int(df.loc[~df["is_holdout"], "day"].nunique()),
        "holdout_days": int(holdout["day"].nunique()),
        "holdout_start": str(holdout["dt"].min().date()),
        "holdout_end": str(holdout["dt"].max().date()),
        "holdout_rows": int(len(holdout)),
        "holdout_in_stock_share": float(holdout["in_stock"].mean()),
        "runtime_s": time.time() - started,
    })
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(scores, extra), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps({"scores": scores, "extra": extra}, indent=2, default=str),
                                        encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
