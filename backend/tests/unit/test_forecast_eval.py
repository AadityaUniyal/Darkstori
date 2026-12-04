"""Protocol checks for the forecast evaluation harness, on a synthetic fixture.

The real dataset is not committed, so these tests pin the properties the
published numbers depend on: no leakage from the holdout, correct baselines,
correct metrics, and an elasticity estimator that recovers a known value.
"""

import numpy as np
import pandas as pd
import pytest

from backend.ml import forecast_eval as fe


def _fixture(series: int = 12, days: int = 97, holdout_days: int = 7, elasticity: float = 2.0, seed: int = 0):
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2024-03-28")
    rows = []
    for s in range(series):
        level = rng.uniform(0.5, 3.0)
        for d in range(days):
            date = start + pd.Timedelta(days=d)
            discount = rng.choice([1.0, 1.0, 0.9, 0.8, 0.7])
            weekly = 1.0 + 0.3 * (date.dayofweek >= 5)
            mean = level * weekly * discount ** (-elasticity)
            rows.append({
                "city_id": 0, "store_id": s, "management_group_id": 0, "first_category_id": s % 3,
                "second_category_id": s % 4, "third_category_id": s % 5, "product_id": 100 + s,
                "dt": date.strftime("%Y-%m-%d"),
                "sale_amount": float(mean * rng.lognormal(0, 0.1)),
                "stock_hour6_22_cnt": int(rng.random() < 0.2) * 3,
                "discount": float(discount), "holiday_flag": 0, "activity_flag": 0,
                "is_holdout": d >= days - holdout_days,
            })
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["dt"])
    df = df.sort_values(fe.KEY + ["dt"]).reset_index(drop=True)
    df["day"] = (df["dt"] - df["dt"].min()).dt.days.astype(np.int16)
    df["in_stock"] = df["stock_hour6_22_cnt"] == 0
    return df


def test_features_for_the_holdout_do_not_read_holdout_values():
    df = _fixture()
    tampered = df.copy()
    tampered.loc[tampered["is_holdout"], "sale_amount"] = 1e6  # change the future
    learned = [c for c in fe.FEATURES if c not in fe.CATEGORICAL]
    a = fe.add_features(df).loc[df["is_holdout"], learned]
    b = fe.add_features(tampered).loc[df["is_holdout"], learned]
    pd.testing.assert_frame_equal(a, b)


def test_baselines_use_only_training_data():
    df = _fixture()
    tampered = df.copy()
    tampered.loc[tampered["is_holdout"], "sale_amount"] = 1e6
    cols = ["naive", "seasonal_naive_7", "moving_avg_7", "moving_avg_28"]
    a = fe.baseline_forecasts(df)[cols]
    b = fe.baseline_forecasts(tampered)[cols]
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))


def test_seasonal_naive_copies_the_same_weekday_last_week():
    df = _fixture()
    holdout = fe.baseline_forecasts(df)
    row = holdout.iloc[3]
    week_before = df[(df["store_id"] == row["store_id"]) & (df["dt"] == row["dt"] - pd.Timedelta(days=7))]
    assert row["seasonal_naive_7"] == pytest.approx(week_before["sale_amount"].item())


def test_metrics():
    m = fe.metrics(np.array([10.0, 0.0, 10.0]), np.array([8.0, 1.0, 13.0]))
    assert m["wape"] == pytest.approx(6 / 20)
    assert m["mae"] == pytest.approx(2.0)
    assert m["bias"] == pytest.approx(2 / 20)


def test_elasticity_estimator_recovers_a_known_value():
    df = _fixture(series=60, elasticity=2.0, seed=4)
    estimate = fe.estimate_elasticity(df, n_boot=50)
    assert estimate["ci95_low"] <= 2.0 <= estimate["ci95_high"]
    assert estimate["elasticity"] == pytest.approx(2.0, abs=0.15)
