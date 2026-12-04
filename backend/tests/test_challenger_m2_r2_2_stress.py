"""
Empirical Stress Test Suite for Milestone M2 Iteration 2 (Backend R1 & R2).
Written by Challenger 2 (challenger_m2_r2_2).

Validates:
1. IdempotencyMiddleware concurrency locking, SHA-256 hashing, header injection, GET passthrough, non-2xx bypass, and Redis error degradation.
"""
import asyncio
import pytest
import httpx
from unittest.mock import patch

from fastapi import FastAPI, Response
from backend.core.cache import cache
from backend.core.idempotency import IdempotencyMiddleware

# ---------------------------------------------------------------------------
# Setup Isolated FastAPI Application for Middleware Testing
# ---------------------------------------------------------------------------
stress_app = FastAPI()
stress_app.add_middleware(IdempotencyMiddleware)

state_counter = {
    "mutation_calls": 0,
    "slow_calls": 0,
    "error_calls": 0,
    "get_calls": 0
}

@stress_app.post("/api/v1/stress-mutation")
async def stress_mutation_endpoint(payload: dict):
    state_counter["mutation_calls"] += 1
    return {
        "status": "success",
        "call_count": state_counter["mutation_calls"],
        "received": payload
    }

@stress_app.post("/api/v1/stress-slow")
async def stress_slow_endpoint(payload: dict):
    state_counter["slow_calls"] += 1
    # Sleep to keep lock active for concurrent callers
    await asyncio.sleep(0.2)
    return {
        "status": "slow_done",
        "call_count": state_counter["slow_calls"],
        "received": payload
    }

@stress_app.post("/api/v1/stress-error")
async def stress_error_endpoint(response: Response):
    state_counter["error_calls"] += 1
    response.status_code = 422
    return {"error": "unprocessable_entity", "call_count": state_counter["error_calls"]}

@stress_app.get("/api/v1/stress-get")
async def stress_get_endpoint():
    state_counter["get_calls"] += 1
    return {"status": "get_ok", "call_count": state_counter["get_calls"]}

@stress_app.head("/api/v1/stress-head")
async def stress_head_endpoint(response: Response):
    response.headers["X-Custom-Head"] = "test-value"
    return {"status": "head_ok"}


# ===========================================================================
# IdempotencyMiddleware Verification & Stress Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_idempotency_concurrency_lock_stress():
    """Stress test in-flight concurrency lock with 10 concurrent requests using the same Idempotency-Key."""
    state_counter["slow_calls"] = 0
    transport = httpx.ASGITransport(app=stress_app)
    
    key = "stress-lock-key-9999"
    payload = {"order_id": "ORD-STRESS-101", "qty": 5}

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Launch 10 requests concurrently
        tasks = [
            client.post("/api/v1/stress-slow", json=payload, headers={"Idempotency-Key": key})
            for _ in range(10)
        ]
        responses = await asyncio.gather(*tasks)

    # 1. All 10 requests must succeed with HTTP 200
    for resp in responses:
        assert resp.status_code == 200
        assert resp.json()["status"] == "slow_done"
        assert resp.json()["received"] == payload

    # 2. Handler must have executed exactly ONCE
    assert state_counter["slow_calls"] == 1

    # 3. 9 out of 10 responses must have header X-Cache: HIT-IDEMPOTENT
    hit_count = sum(1 for r in responses if r.headers.get("X-Cache") == "HIT-IDEMPOTENT")
    assert hit_count == 9


@pytest.mark.asyncio
async def test_idempotency_sha256_extreme_and_unicode_keys():
    """Verify SHA-256 hashing supports percent-encoded unicode, special characters, and long keys safely."""
    state_counter["mutation_calls"] = 0
    transport = httpx.ASGITransport(app=stress_app)

    encoded_unicode_key = "key-%F0%9F%95%91-%E2%9A%A1-darkstore-utf8-12345"
    long_key = "K" * 5000  # 5000 character string
    special_key = "key-!@#$%^&*()_+-=[]{}|;':,./<>?~"

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Encoded unicode key test
        r1 = await client.post("/api/v1/stress-mutation", json={"type": "unicode"}, headers={"Idempotency-Key": encoded_unicode_key})
        assert r1.status_code == 200
        r1_dup = await client.post("/api/v1/stress-mutation", json={"type": "unicode"}, headers={"Idempotency-Key": encoded_unicode_key})
        assert r1_dup.status_code == 200
        assert r1_dup.headers.get("X-Cache") == "HIT-IDEMPOTENT"

        # 2. Long key test
        r2 = await client.post("/api/v1/stress-mutation", json={"type": "long"}, headers={"Idempotency-Key": long_key})
        assert r2.status_code == 200
        r2_dup = await client.post("/api/v1/stress-mutation", json={"type": "long"}, headers={"Idempotency-Key": long_key})
        assert r2_dup.status_code == 200
        assert r2_dup.headers.get("X-Cache") == "HIT-IDEMPOTENT"

        # 3. Special characters key test
        r3 = await client.post("/api/v1/stress-mutation", json={"type": "special"}, headers={"Idempotency-Key": special_key})
        assert r3.status_code == 200
        r3_dup = await client.post("/api/v1/stress-mutation", json={"type": "special"}, headers={"Idempotency-Key": special_key})
        assert r3_dup.status_code == 200
        assert r3_dup.headers.get("X-Cache") == "HIT-IDEMPOTENT"

    # Only 3 distinct executions took place
    assert state_counter["mutation_calls"] == 3


@pytest.mark.asyncio
async def test_idempotency_get_head_methods_passthrough():
    """Verify GET and HEAD requests bypass idempotency middleware without modifying cache or headers."""
    state_counter["get_calls"] = 0
    transport = httpx.ASGITransport(app=stress_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # GET request with Idempotency-Key header
        g1 = await client.get("/api/v1/stress-get", headers={"Idempotency-Key": "get-key-101"})
        assert g1.status_code == 200
        assert g1.headers.get("X-Cache") != "HIT-IDEMPOTENT"
        assert state_counter["get_calls"] == 1

        # Second GET request with same key
        g2 = await client.get("/api/v1/stress-get", headers={"Idempotency-Key": "get-key-101"})
        assert g2.status_code == 200
        assert g2.headers.get("X-Cache") != "HIT-IDEMPOTENT"
        assert state_counter["get_calls"] == 2

        # HEAD request
        h1 = await client.head("/api/v1/stress-head", headers={"Idempotency-Key": "head-key-202"})
        assert h1.status_code == 200
        assert h1.headers.get("X-Cache") != "HIT-IDEMPOTENT"
        assert h1.headers.get("X-Custom-Head") == "test-value"



@pytest.mark.asyncio
async def test_idempotency_non_2xx_bypass():
    """Verify 4xx/5xx error responses are not stored in cache and subsequent requests re-execute endpoint."""
    state_counter["error_calls"] = 0
    transport = httpx.ASGITransport(app=stress_app)

    key = "error-key-422"
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1st request -> returns 422
        e1 = await client.post("/api/v1/stress-error", headers={"Idempotency-Key": key})
        assert e1.status_code == 422
        assert e1.headers.get("X-Cache") != "HIT-IDEMPOTENT"
        assert state_counter["error_calls"] == 1

        # 2nd request with same key -> does NOT hit cache, handler runs again
        e2 = await client.post("/api/v1/stress-error", headers={"Idempotency-Key": key})
        assert e2.status_code == 422
        assert e2.headers.get("X-Cache") != "HIT-IDEMPOTENT"
        assert state_counter["error_calls"] == 2


@pytest.mark.asyncio
async def test_idempotency_redis_error_graceful_degradation():
    """Verify middleware degrades gracefully when Redis operations raise exceptions."""
    state_counter["mutation_calls"] = 0
    transport = httpx.ASGITransport(app=stress_app)

    # Patch cache.get to throw Redis connection error
    with patch.object(cache, "get", side_effect=ConnectionError("Redis connection lost")):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.post(
                "/api/v1/stress-mutation",
                json={"item": "failover"},
                headers={"Idempotency-Key": "redis-down-key-505"}
            )
            # Request completes normally with 200 OK
            assert res.status_code == 200
            assert res.json()["status"] == "success"
            assert state_counter["mutation_calls"] == 1
