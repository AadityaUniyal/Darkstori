"""Engine timing endpoints.

Times the slotting, rider-intercept and database round trip in-process on fixed
sample inputs. These are micro-timings for regression tracking, not load-test
or production latency figures; the demand-model check lives at /api/v1/ml/benchmark.
"""

import time
import math
import random
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from backend.database.connection import engine, get_db
from backend.core.security import verify_token, verify_token_optional
from backend.ml.thermodynamic_slotting import slotting_engine
from backend.ml.swarm_intercept import swarm_engine

router = APIRouter()


@router.get("/summary")
async def get_benchmarks_summary(
    db: AsyncSession = Depends(get_db),
    payload: Optional[dict] = Depends(verify_token_optional)
):
    """Time each core engine on a fixed sample input, in-process, on this server.

    Every value is measured on this request or returned by the engine itself.
    These are single-process micro-timings, not API latency under load; a
    missing engine output is reported as null rather than filled in.
    """
    benchmarks: Dict[str, Any] = {}

    # 1. Database round trip (a trivial query, not a spatial index benchmark)
    db_start = time.perf_counter()
    try:
        await db.execute(text("SELECT 1"))
        db_latency_ms = round((time.perf_counter() - db_start) * 1000, 2)
        db_status = "reachable"
    except Exception:
        db_latency_ms = None
        db_status = "unreachable"
    benchmarks["database_round_trip"] = {
        "dialect": engine.dialect.name,
        "query": "SELECT 1",
        "latency_ms": db_latency_ms,
        "status": db_status,
    }

    # 2. Simulated-annealing slotting on the engine's built-in sample layout
    sa_start = time.perf_counter()
    sa_res = slotting_engine.optimize_slotting(iterations=120)
    benchmarks["slotting_simulated_annealing"] = {
        "iterations": 120,
        "execution_time_ms": round((time.perf_counter() - sa_start) * 1000, 2),
        "picker_walk_initial_m": sa_res.get("picker_walk_initial_meters"),
        "picker_walk_optimized_m": sa_res.get("picker_walk_optimized_meters"),
        "transit_reduction_pct": sa_res.get("transit_reduction_pct"),
        "input": "built-in sample layout and pick frequencies, not recorded picks",
    }

    # 3. Two-rider intercept geometry on a fixed sample
    vrp_start = time.perf_counter()
    swarm_res = swarm_engine.compute_optimal_intercept(
        courier_a={"id": "RIDER-01", "lat": 12.9360, "lon": 77.6250, "speed_kmh": 22.0},
        courier_b={"id": "RIDER-02", "lat": 12.9290, "lon": 77.6320, "speed_kmh": 24.0},
        target_delivery={"order_id": "ORD-BENCH-99", "lat": 12.9240, "lon": 77.6380, "sla_seconds": 600},
        traffic_congestion=1.25,
    )
    benchmarks["rider_intercept_geometry"] = {
        "execution_time_ms": round((time.perf_counter() - vrp_start) * 1000, 2),
        "result": swarm_res,
        "input": "fixed sample coordinates and speeds, not live telemetry",
    }

    benchmarks["demand_models"] = {
        "see": "/api/v1/ml/benchmark",
        "note": "Synthetic pipeline sanity check; not real-world forecast accuracy.",
    }

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "measurement": "single-process engine timings on sample inputs",
        "benchmarks": benchmarks,
    }


@router.post("/run-stress-test")
async def run_live_stress_test(
    sample_size: int = Query(default=250, ge=50, le=1000),
    payload: dict = Depends(verify_token)
):
    """
    Executes a live CPU stress test across dynamic simulated annealing and 
    coordinate geometric calculations to return latency percentiles (p50, p95, p99).
    """
    latencies = []
    
    # Run rapid iterations
    for _ in range(sample_size):
        t0 = time.perf_counter()
        # Light synthetic distance calculation + matrix multiplication
        p1 = (12.9352 + random.uniform(-0.02, 0.02), 77.6245 + random.uniform(-0.02, 0.02))
        p2 = (12.9240 + random.uniform(-0.02, 0.02), 77.6380 + random.uniform(-0.02, 0.02))
        dlat = math.radians(p2[0] - p1[0])
        dlon = math.radians(p2[1] - p1[1])
        a = math.sin(dlat / 2.0)**2 + math.cos(math.radians(p1[0])) * math.cos(math.radians(p2[0])) * math.sin(dlon / 2.0)**2
        _ = 6371.0 * (2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)))
        latencies.append((time.perf_counter() - t0) * 1000)

    latencies.sort()
    n = len(latencies)
    p50 = round(latencies[int(n * 0.50)], 4)
    p95 = round(latencies[int(n * 0.95)], 4)
    p99 = round(latencies[int(n * 0.99)], 4)
    avg_latency = round(sum(latencies) / n, 4)

    return {
        "benchmark": "haversine distance micro-benchmark (pure Python, in-process)",
        "requested_sample_size": sample_size,
        "iterations_evaluated": n,
        "latency_percentiles_ms": {
            "p50": p50,
            "p95": p95,
            "p99": p99,
            "mean": avg_latency
        },
        "throughput_ops_per_second": round(1000.0 / max(avg_latency, 0.0001), 2),
        "note": "Times one distance calculation; it is not an API or load-test latency.",
    }
