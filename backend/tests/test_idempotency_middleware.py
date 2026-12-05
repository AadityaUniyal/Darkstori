"""IdempotencyMiddleware: retried writes with the same Idempotency-Key run once.

The middleware is mounted on a small standalone app so these tests exercise
only its behaviour, not any route's database work.
"""

import asyncio
from collections import Counter
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI, Response

from backend.core.cache import cache
from backend.core.idempotency import IdempotencyMiddleware

HIT = "HIT-IDEMPOTENT"
calls: Counter = Counter()

app = FastAPI()
app.add_middleware(IdempotencyMiddleware)


@app.post("/write")
async def write(payload: dict):
    calls["write"] += 1
    return {"run": calls["write"], "echo": payload}


@app.post("/slow-write")
async def slow_write(payload: dict):
    calls["slow"] += 1
    await asyncio.sleep(0.3)  # long enough for duplicates to arrive while it runs
    return {"run": calls["slow"]}


@app.post("/rejected")
async def rejected(response: Response):
    calls["rejected"] += 1
    response.status_code = 400
    return {"run": calls["rejected"]}


@app.get("/read")
async def read():
    calls["read"] += 1
    return {"run": calls["read"]}


@pytest.fixture
def client():
    calls.clear()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


pytestmark = pytest.mark.asyncio


async def test_a_retry_returns_the_stored_response_without_running_the_handler_again(client):
    async with client:
        first = await client.post("/write", json={"sku": "curd"}, headers={"Idempotency-Key": "k-1"})
        retry = await client.post("/write", json={"sku": "curd"}, headers={"idempotency-key": "k-1"})
    assert first.status_code == retry.status_code == 200
    assert first.headers.get("X-Cache") != HIT
    assert retry.headers.get("X-Cache") == HIT  # header name is case-insensitive
    assert retry.json() == first.json() and calls["write"] == 1


@pytest.mark.parametrize("key", [
    "key-%F0%9F%95%91-%E2%9A%A1-utf8",      # percent-encoded unicode
    "K" * 5000,                               # very long
    "key-!@#$%^&*()_+-=[]{}|;':,./<>?~",      # punctuation
])
async def test_unusual_keys_are_hashed_safely(client, key):
    async with client:
        await client.post("/write", json={}, headers={"Idempotency-Key": key})
        retry = await client.post("/write", json={}, headers={"Idempotency-Key": key})
    assert retry.headers.get("X-Cache") == HIT and calls["write"] == 1


async def test_rejected_requests_are_not_stored(client):
    async with client:
        for _ in range(2):
            res = await client.post("/rejected", headers={"Idempotency-Key": "k-400"})
            assert res.status_code == 400 and res.headers.get("X-Cache") != HIT
    assert calls["rejected"] == 2  # a client may fix the request and retry with the same key


async def test_reads_ignore_the_key(client):
    async with client:
        for _ in range(2):
            res = await client.get("/read", headers={"Idempotency-Key": "k-get"})
            assert res.headers.get("X-Cache") != HIT
    assert calls["read"] == 2


async def test_a_cache_outage_lets_requests_through(client):
    with patch.object(cache, "get", side_effect=RuntimeError("cache down")):
        async with client:
            res = await client.post("/write", json={}, headers={"Idempotency-Key": "k-down"})
    assert res.status_code == 200 and calls["write"] == 1


async def test_concurrent_duplicates_wait_for_the_first_and_share_its_response(client):
    async with client:
        responses = await asyncio.gather(*[
            client.post("/slow-write", json={}, headers={"Idempotency-Key": "k-burst"}) for _ in range(10)
        ])
    assert all(r.status_code == 200 for r in responses)
    assert calls["slow"] == 1
    assert sum(r.headers.get("X-Cache") == HIT for r in responses) == 9
