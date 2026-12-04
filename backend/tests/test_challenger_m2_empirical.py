"""
Empirical verification test suite by Challenger 1 for M2 (R1 & R2).
Tests idempotency middleware headers,
cache hits, non-2xx bypass, and Redis error degradation.
"""
import pytest
import httpx
from unittest.mock import patch

from fastapi import FastAPI, Response
from backend.core.cache import cache
from backend.core.idempotency import IdempotencyMiddleware

# Create an isolated FastAPI app for idempotency testing without DB dependencies
dummy_app = FastAPI()
dummy_app.add_middleware(IdempotencyMiddleware)

call_counter = {"count": 0}

@dummy_app.post("/api/v1/sample-mutation")
async def sample_mutation_route(payload: dict):
    call_counter["count"] += 1
    return {"message": "success", "call_count": call_counter["count"], "data": payload}

@dummy_app.post("/api/v1/sample-error")
async def sample_error_route(response: Response):
    call_counter["count"] += 1
    response.status_code = 400
    return {"error": "bad request", "call_count": call_counter["count"]}

@dummy_app.get("/api/v1/sample-get")
async def sample_get_route():
    call_counter["count"] += 1
    return {"message": "get success", "call_count": call_counter["count"]}


@pytest.mark.asyncio
async def test_idempotency_isolated_mutation_caching_and_headers():
    """Verify duplicate POST request with Idempotency-Key returns cached response with X-Cache header."""
    call_counter["count"] = 0
    transport = httpx.ASGITransport(app=dummy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Idempotency-Key": "isolated-key-1001"}
        payload = {"item": "darkstore_pune_1"}

        # Request 1: Should execute handler (call_count = 1)
        resp1 = await client.post("/api/v1/sample-mutation", json=payload, headers=headers)
        assert resp1.status_code == 200
        assert resp1.json()["call_count"] == 1
        assert resp1.headers.get("X-Cache") != "HIT-IDEMPOTENT"

        # Request 2: Duplicate key -> Should return cached response without executing handler (call_count stays 1)
        resp2 = await client.post("/api/v1/sample-mutation", json=payload, headers=headers)
        assert resp2.status_code == 200
        assert resp2.headers.get("X-Cache") == "HIT-IDEMPOTENT"
        assert resp2.json()["call_count"] == 1


@pytest.mark.asyncio
async def test_idempotency_isolated_lowercase_header_support():
    """Verify idempotency-key header in lowercase works identically."""
    call_counter["count"] = 0
    transport = httpx.ASGITransport(app=dummy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        payload = {"item": "darkstore_mumbai_1"}

        # First request with lowercase header
        resp1 = await client.post(
            "/api/v1/sample-mutation",
            json=payload,
            headers={"idempotency-key": "isolated-lowercase-2002"}
        )
        assert resp1.status_code == 200
        assert resp1.json()["call_count"] == 1

        # Second request with titlecase header
        resp2 = await client.post(
            "/api/v1/sample-mutation",
            json=payload,
            headers={"Idempotency-Key": "isolated-lowercase-2002"}
        )
        assert resp2.status_code == 200
        assert resp2.headers.get("X-Cache") == "HIT-IDEMPOTENT"
        assert resp2.json()["call_count"] == 1


@pytest.mark.asyncio
async def test_idempotency_isolated_non_2xx_not_cached():
    """Verify non-2xx responses (e.g. 400 Bad Request) are NOT cached in Redis."""
    call_counter["count"] = 0
    transport = httpx.ASGITransport(app=dummy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Idempotency-Key": "isolated-error-3003"}
        
        # Request 1: 400 Bad Request
        resp1 = await client.post("/api/v1/sample-error", headers=headers)
        assert resp1.status_code == 400
        assert resp1.json()["call_count"] == 1
        assert resp1.headers.get("X-Cache") != "HIT-IDEMPOTENT"

        # Request 2: Should NOT hit cache, handler executes again (call_count = 2)
        resp2 = await client.post("/api/v1/sample-error", headers=headers)
        assert resp2.status_code == 400
        assert resp2.json()["call_count"] == 2
        assert resp2.headers.get("X-Cache") != "HIT-IDEMPOTENT"


@pytest.mark.asyncio
async def test_idempotency_isolated_redis_failure_degradation():
    """Verify middleware degrades gracefully when Redis cache operation fails."""
    call_counter["count"] = 0
    transport = httpx.ASGITransport(app=dummy_app)
    
    with patch.object(cache, "get", side_effect=RuntimeError("Redis down")):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            headers = {"Idempotency-Key": "isolated-redis-fail-4004"}
            resp = await client.post("/api/v1/sample-mutation", json={"data": "test"}, headers=headers)
            # Request should proceed normally without 500 error
            assert resp.status_code == 200
            assert resp.json()["call_count"] == 1


@pytest.mark.asyncio
async def test_idempotency_isolated_get_method_bypassed():
    """Verify GET requests ignore Idempotency-Key and are not cached by IdempotencyMiddleware."""
    call_counter["count"] = 0
    transport = httpx.ASGITransport(app=dummy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/api/v1/sample-get", headers={"Idempotency-Key": "isolated-get-5005"})
        assert resp.status_code == 200
        assert resp.headers.get("X-Cache") != "HIT-IDEMPOTENT"
