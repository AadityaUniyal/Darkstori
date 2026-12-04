"""
Extended Empirical Verification Tests for M2 Iteration 2 (Backend R1 & R2).
Written by Challenger 1.
"""
import asyncio
import pytest
import httpx

from fastapi import FastAPI
from backend.core.idempotency import IdempotencyMiddleware

# Dummy FastAPI app for empirical testing
ext_app = FastAPI()
ext_app.add_middleware(IdempotencyMiddleware)

slow_route_counter = {"count": 0}

@ext_app.post("/api/v1/slow-mutation")
async def slow_mutation_route(payload: dict):
    slow_route_counter["count"] += 1
    # Sleep to simulate in-flight request processing
    await asyncio.sleep(0.3)
    return {"status": "done", "counter": slow_route_counter["count"], "payload": payload}

@ext_app.post("/api/v1/unicode-mutation")
async def unicode_mutation_route(payload: dict):
    return {"result": "success", "echo": payload}


@pytest.mark.asyncio
async def test_idempotency_unicode_special_char_key_hashing():
    """Verify IdempotencyMiddleware handles special characters in key hash safely."""
    transport = httpx.ASGITransport(app=ext_app)
    special_key = "key-special-!@#$%^&*()_+~`-123-darkstore-pune"
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1st request
        r1 = await client.post("/api/v1/unicode-mutation", json={"city": "Pune"}, headers={"Idempotency-Key": special_key})
        assert r1.status_code == 200
        assert r1.headers.get("X-Cache") != "HIT-IDEMPOTENT"

        # 2nd request with identical special key
        r2 = await client.post("/api/v1/unicode-mutation", json={"city": "Pune"}, headers={"Idempotency-Key": special_key})
        assert r2.status_code == 200
        assert r2.headers.get("X-Cache") == "HIT-IDEMPOTENT"
        assert r2.json() == r1.json()


@pytest.mark.asyncio
async def test_idempotency_concurrent_request_locking():
    """Verify concurrent requests with same key wait on lock and receive cached response."""
    slow_route_counter["count"] = 0
    transport = httpx.ASGITransport(app=ext_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        key = "concurrent-lock-key-777"
        payload = {"data": "concurrency_test"}

        # Launch two requests concurrently
        t1 = asyncio.create_task(client.post("/api/v1/slow-mutation", json=payload, headers={"Idempotency-Key": key}))
        await asyncio.sleep(0.05) # slight offset so request 1 sets the lock
        t2 = asyncio.create_task(client.post("/api/v1/slow-mutation", json=payload, headers={"Idempotency-Key": key}))

        res1, res2 = await asyncio.gather(t1, t2)

        assert res1.status_code == 200
        assert res2.status_code == 200

        # One of them is the primary run (call_count=1), the other gets HIT-IDEMPOTENT
        hit_headers = [res1.headers.get("X-Cache"), res2.headers.get("X-Cache")]
        assert "HIT-IDEMPOTENT" in hit_headers
        assert slow_route_counter["count"] == 1
