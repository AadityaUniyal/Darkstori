"""Idempotency across instances: two apps that share nothing but Redis.

Each app has its own ``FeatureCache`` connected to the same Redis, standing in
for two API instances behind a load balancer. A burst of retries with one
Idempotency-Key, spread over both, must run the handler exactly once.

Runs when ``TEST_REDIS_URL`` points at a Redis (CI starts one); skipped
otherwise.
"""

import asyncio
import os
import uuid
from collections import Counter

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from backend.core.cache import FeatureCache
from backend.core.config import settings
from backend.core.idempotency import IdempotencyMiddleware

REDIS_URL = os.getenv("TEST_REDIS_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not REDIS_URL, reason="TEST_REDIS_URL not set"),
]

executions: Counter = Counter()


def _instance(store: FeatureCache) -> FastAPI:
    app = FastAPI()
    app.add_middleware(IdempotencyMiddleware, store=store)

    @app.post("/apply")
    async def apply(payload: dict):
        executions[payload["order"]] += 1
        await asyncio.sleep(0.2)  # duplicates arrive on the other instance meanwhile
        return {"order": payload["order"], "run": executions[payload["order"]]}

    return app


@pytest_asyncio.fixture
async def stores(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", REDIS_URL)
    a, b = FeatureCache(), FeatureCache()
    await a.init()
    await b.init()
    assert a.shared and b.shared, "could not connect to TEST_REDIS_URL"
    yield a, b
    await a.close()
    await b.close()


async def test_a_retry_storm_across_two_instances_runs_once(stores):
    order = uuid.uuid4().hex
    clients = [httpx.AsyncClient(transport=httpx.ASGITransport(app=_instance(s)), base_url="http://api")
               for s in stores]
    try:
        responses = await asyncio.gather(*[
            clients[i % 2].post("/apply", json={"order": order}, headers={"Idempotency-Key": f"key-{order}"})
            for i in range(20)
        ])
    finally:
        for c in clients:
            await c.aclose()
    assert executions[order] == 1
    assert all(r.status_code == 200 for r in responses)
    assert {r.json()["run"] for r in responses} == {1}
    assert sum(r.headers.get("X-Cache") == "HIT-IDEMPOTENT" for r in responses) == 19


async def test_the_lock_is_one_atomic_set_nx_in_redis(stores):
    a, b = stores
    key = f"lock:{uuid.uuid4().hex}"
    results = await asyncio.gather(*[(a if i % 2 else b).set_nx(key, f"owner-{i}", 30) for i in range(40)])
    assert sum(results) == 1
    assert await a.redis.ttl(key) > 0
    await a.delete(key)
