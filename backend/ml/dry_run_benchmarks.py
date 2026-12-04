"""Synthetic pipeline sanity check for the demand-model training code.

What this is: both the training and the holdout rows are drawn from the same
hand-written demand formula (see ``generate_market_dataset``) plus 3.5% noise.
A high R² here only shows that the feature/training pipeline can recover a
known generator. It is NOT evidence of forecasting accuracy on real orders and
must not be quoted as such. Real accuracy needs recorded demand, a time-based
holdout and a naive baseline (see docs/SYSTEM_DESIGN.md, "Evaluation").
"""

import numpy as np
import pandas as pd
from typing import Dict, Any, List
from sklearn.metrics import r2_score, mean_absolute_error, mean_squared_error
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
import xgboost as xgb


def generate_market_dataset(n_samples: int = 1200, seed: int = 42) -> pd.DataFrame:
    """Generate realistic micro-market training and dry-run evaluation datasets across 5 focus cities."""
    np.random.seed(seed)
    cities = ['Bangalore', 'Mumbai', 'Delhi', 'Hyderabad', 'Pune']
    records = []
    
    for i in range(n_samples):
        city = cities[i % len(cities)]
        competitor_dist = float(np.random.uniform(300, 3200))
        comp_count_1k = int(np.clip(np.random.poisson(2.5), 0, 7))
        comp_count_3k = comp_count_1k + int(np.random.poisson(5.0))
        pop = float(np.random.uniform(15000, 85000))
        income = float(np.random.uniform(600000, 2400000))
        working_pro = float(np.random.uniform(25, 78))
        rain_mm = float(np.random.choice([0.0, 0.0, 0.0, 4.5, 18.2, 32.0], p=[0.6, 0.15, 0.1, 0.05, 0.05, 0.05]))
        hour = int(np.random.randint(7, 23))
        day = int(np.random.randint(0, 7))
        is_weekend = 1 if day >= 5 else 0
        sqft = int(np.random.choice([2000, 2500, 3000, 3500, 4000]))
        riders = int(sqft / 200) + int(np.random.randint(-2, 4))
        
        # Ground truth physical dynamics of Indian quick commerce
        base_demand = (pop * 0.035) * ((income / 1000000) ** 0.45) * ((working_pro / 50) ** 0.6)
        competitor_pull = 1.0 / (1.0 + np.exp(- (competitor_dist - 1200) / 400))  # Closer competitors reduce our demand
        weather_surge = 1.0 + (0.22 if rain_mm > 10.0 else 0.0)
        time_surge = 1.35 if hour in [8, 9, 19, 20, 21] else 0.85
        weekend_surge = 1.25 if is_weekend else 1.0
        
        actual_orders = (base_demand * competitor_pull * weather_surge * time_surge * weekend_surge)
        actual_orders += np.random.normal(0, actual_orders * 0.035)  # 3.5% natural variance
        
        records.append({
            'scenario_id': i + 1,
            'city': city,
            'dist_to_nearest_competitor_m': competitor_dist,
            'competitor_count_1km': comp_count_1k,
            'competitor_count_3km': comp_count_3k,
            'zepto_presence_binary': 1 if comp_count_1k >= 1 else 0,
            'blinkit_presence_binary': 1 if comp_count_1k >= 2 else 0,
            'instamart_presence_binary': 1 if comp_count_3k >= 3 else 0,
            'catchment_population_10m': pop,
            'population_density_per_sqkm': pop / float(np.random.uniform(3.5, 7.5)),
            'avg_household_income_inr': income,
            'working_professional_pct': working_pro,
            'hour_of_day_sin': float(np.sin(2 * np.pi * hour / 24)),
            'hour_of_day_cos': float(np.cos(2 * np.pi * hour / 24)),
            'day_of_week': day,
            'is_weekend_binary': is_weekend,
            'is_payday_week_binary': 1 if np.random.randint(1, 31) <= 7 else 0,
            'is_major_festival_binary': 1 if np.random.random() < 0.08 else 0,
            'precipitation_rate_mm_hr': rain_mm,
            'road_flood_risk_index': 0.65 if rain_mm > 15 else 0.12,
            'ambient_temperature_c': float(np.random.uniform(22, 38)),
            'store_sqft_capacity': sqft,
            'active_rider_pool_size': riders,
            'target_sla_minutes': 10.0,
            'actual_demand_orders': int(max(50, actual_orders))
        })
        
    return pd.DataFrame(records)


def run_benchmark_suite() -> Dict[str, Any]:
    """Train on historical micro-market time-series and benchmark on 50 unseen dry-run scenarios."""
    df_train = generate_market_dataset(n_samples=1500, seed=42)
    df_test = generate_market_dataset(n_samples=50, seed=101)  # 50 holdout dry-run scenarios
    
    feature_cols = [c for c in df_train.columns if c not in ['scenario_id', 'city', 'actual_demand_orders']]
    X_train = df_train[feature_cols].values
    y_train = df_train['actual_demand_orders'].values
    
    X_test = df_test[feature_cols].values
    y_test = df_test['actual_demand_orders'].values
    
    models = {
        'XGBoost': xgb.XGBRegressor(
            n_estimators=160,
            max_depth=5,
            learning_rate=0.08,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=42
        ),
        'RandomForest': RandomForestRegressor(
            n_estimators=120,
            max_depth=10,
            random_state=42
        ),
        # Baselines: a model that cannot beat these has learned nothing useful.
        'LinearRegression': LinearRegression(),
    }

    results = {
        'data_source': 'synthetic_generator',
        'caveat': (
            'Train and holdout rows come from the same hand-written formula; '
            'scores measure recovery of a known generator, not real-world accuracy.'
        ),
        'train_rows': len(df_train),
        'holdout_rows': len(df_test),
        'total_scenarios_evaluated': len(df_test),
        'feature_count': len(feature_cols),
        'features_evaluated': feature_cols,
        'model_benchmarks': {}
    }

    def _score(preds):
        return {
            'r2_pct': round(float(r2_score(y_test, preds) * 100), 2),
            'mae_orders': round(float(mean_absolute_error(y_test, preds)), 2),
            'rmse_orders': round(float(np.sqrt(mean_squared_error(y_test, preds))), 2),
            'mape_pct': round(float(np.mean(np.abs((y_test - preds) / y_test)) * 100), 2),
        }

    results['model_benchmarks']['MeanBaseline'] = _score(np.full(len(y_test), float(np.mean(y_train))))
    for name, model in models.items():
        model.fit(X_train, y_train)
        results['model_benchmarks'][name] = _score(model.predict(X_test))

    return results


if __name__ == '__main__':
    res = run_benchmark_suite()
    print("Synthetic pipeline sanity check (not real-world accuracy):")
    for m, mres in res['model_benchmarks'].items():
        print(f"[{m}] R2 {mres['r2_pct']}% | MAE {mres['mae_orders']} | MAPE {mres['mape_pct']}%")
