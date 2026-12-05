"""The API's public contract: probes, error shape, auth failures and CORS."""

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import app
from backend.core.realtime import authenticate_socket
from backend.core.security import create_refresh_token, decode_token
from backend.database.connection import init_db

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def client():
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_liveness_probe(client):
    res = await client.get("/health/live")
    assert res.status_code == 200 and res.json() == {"status": "alive"}


async def test_readiness_probe_reports_each_component(client):
    body = (await client.get("/health/ready")).json()
    assert body["status"] in {"ready", "degraded"}
    assert body["components"]["database"] == "healthy"
    assert set(body["components"]) == {"database", "redis"}


async def test_errors_share_one_shape(client):
    missing = await client.get("/api/v1/does-not-exist")
    unauthorized = await client.get("/api/v1/stock")
    assert missing.status_code == 404 and missing.json()["status_code"] == 404
    assert unauthorized.status_code in {401, 403}
    for res in (missing, unauthorized):
        assert set(res.json()) == {"error", "status_code"}


async def test_login_failures(client):
    wrong = await client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "not-it-123"})
    malformed = await client.post("/api/v1/auth/login", json={})
    injected = await client.post("/api/v1/auth/login", json={"email": "' OR 1=1 --", "password": "x"})
    assert wrong.status_code == 401
    assert malformed.status_code == 422
    assert injected.status_code in {401, 422}
    assert "Traceback" not in wrong.text + malformed.text + injected.text


async def test_cors_allows_only_configured_origins(client):
    preflight = {"Access-Control-Request-Method": "POST"}
    allowed = await client.options("/api/v1/auth/login", headers={"Origin": "http://localhost:5173", **preflight})
    foreign = await client.options("/api/v1/auth/login", headers={"Origin": "https://evil.example", **preflight})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in foreign.headers


async def test_openapi_lists_the_product_routes(client):
    paths = (await client.get("/openapi.json")).json()["paths"]
    for route in ("/api/v1/decision-loop/", "/api/v1/stock", "/api/v1/ingestion/inventory/batches",
                  "/api/v1/decision-loop/{recommendation_id}/apply"):
        assert route in paths


def test_realtime_connections_need_an_access_token():
    assert authenticate_socket({}, None, decode_token) is None
    assert authenticate_socket({}, {"token": "garbage"}, decode_token) is None
    refresh, _ = create_refresh_token({"sub": "1"})
    assert authenticate_socket({}, {"token": refresh}, decode_token) is None
