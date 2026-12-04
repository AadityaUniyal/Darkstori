"""Contract tests for the engine timing endpoints.

These endpoints must report only values measured on the request (or returned
by the engine), never typed-in figures, and must label what they measure.
"""

from fastapi.testclient import TestClient


def test_benchmarks_summary_reports_measured_values_only(test_client: TestClient):
    response = test_client.get("/api/v1/benchmarks/summary")
    assert response.status_code == 200
    data = response.json()
    assert data["measurement"] == "single-process engine timings on sample inputs"

    b = data["benchmarks"]
    assert set(b) == {
        "database_round_trip", "slotting_simulated_annealing",
        "rider_intercept_geometry", "demand_models",
    }
    slot = b["slotting_simulated_annealing"]
    assert slot["iterations"] == 120
    assert slot["execution_time_ms"] >= 0
    # Values come from the engine's real keys (a wrong key used to fall back
    # to a typed-in "34%" reduction on every call).
    assert slot["picker_walk_initial_m"] >= slot["picker_walk_optimized_m"] > 0
    assert b["demand_models"]["see"] == "/api/v1/ml/benchmark"
    assert "r2_score_pct" not in str(data)


def test_haversine_micro_benchmark_runs_the_requested_iterations(test_client: TestClient):
    response = test_client.post("/api/v1/benchmarks/run-stress-test?sample_size=500")
    assert response.status_code == 200
    data = response.json()
    assert data["iterations_evaluated"] == 500  # previously capped at 100 silently
    pct = data["latency_percentiles_ms"]
    assert pct["p50"] <= pct["p95"] <= pct["p99"]
    assert "not an API or load-test latency" in data["note"]
