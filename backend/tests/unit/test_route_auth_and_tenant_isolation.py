"""Security regression contracts for authentication and tenant isolation.

The route-table tests walk FastAPI's live dependency graph, so a new write
endpoint that forgets authentication fails CI without anyone remembering to
add a test for it. The integration tests replay two exploits that worked
before this suite existed:

* an anonymous (or garbage-token) request could list every organization's
  stores, because "no token" meant "no tenant filter";
* an anonymous request could reprice any organization's inventory batch.
"""

import re
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select
from httpx import ASGITransport, AsyncClient

from backend.app import app
from backend.core.security import create_access_token, create_refresh_token, verify_token
from backend.core.tenant import (
    UNASSIGNED_TENANT,
    clear_current_tenant_id,
    resolve_request_tenant,
    set_current_tenant_id,
)
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, Organization, ProductBatch

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Write routes that are intentionally reachable without a bearer token. Adding
# an entry here is a security decision: say why next to it.
PUBLIC_WRITE_ROUTES = {
    ("POST", "/api/v1/auth/register"),          # creates the first identity
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),           # authenticated by the refresh token in the body
    ("POST", "/api/v1/auth/forgot-password"),
    ("POST", "/api/v1/auth/reset-password"),    # authenticated by the reset token
    ("POST", "/api/v1/auth/verify-email"),      # authenticated by the verification token
    ("POST", "/api/v1/auth/demo-login"),        # refuses outside development/testing
    ("POST", "/api/v1/ingestion/storefront/webhook/receive"),  # HMAC-SHA256 signed
}


def _dependency_calls(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from _dependency_calls(sub)


def _write_routes():
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in sorted(route.methods & WRITE_METHODS):
                yield method, route


def _protected_write_routes():
    return [
        (method, route.path)
        for method, route in _write_routes()
        if (method, route.path) not in PUBLIC_WRITE_ROUTES
    ]


def _concrete(path: str) -> str:
    """Fill path parameters so the request reaches the auth dependency."""
    return re.sub(r"\{[^}]+\}", "1", path)


# ── Route-table contracts ────────────────────────────────────────────────────


def test_every_write_route_requires_a_verified_token():
    unprotected = [
        f"{method} {route.path}"
        for method, route in _write_routes()
        if (method, route.path) not in PUBLIC_WRITE_ROUTES
        and verify_token not in set(_dependency_calls(route.dependant))
    ]
    assert not unprotected, (
        "Write routes reachable without a verified access token (use "
        "Depends(verify_token) or require_roles(...), or justify an entry in "
        f"PUBLIC_WRITE_ROUTES): {unprotected}"
    )


def test_public_write_allowlist_has_no_stale_entries():
    live = {(method, route.path) for method, route in _write_routes()}
    assert PUBLIC_WRITE_ROUTES <= live, PUBLIC_WRITE_ROUTES - live


@pytest.fixture
def no_auth_overrides():
    """Make sure no other test's dependency override disables real auth."""
    saved = app.dependency_overrides.pop(verify_token, None)
    yield
    if saved is not None:
        app.dependency_overrides[verify_token] = saved


@pytest.mark.parametrize("method,path", _protected_write_routes(), ids=lambda v: str(v))
async def test_anonymous_write_is_rejected(method, path, no_auth_overrides):
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, _concrete(path), json={})
    assert response.status_code in (401, 403), (method, path, response.status_code, response.text[:200])


async def test_refresh_token_is_not_an_api_credential(no_auth_overrides):
    await init_db()
    refresh, _jti = create_refresh_token({"sub": "someone", "user_id": 1, "org_id": 1})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh}"})
    assert response.status_code == 401


# ── Tenant resolution (pure) ─────────────────────────────────────────────────


def _fake_decode(token: str) -> dict:
    claims = {
        "org7": {"org_id": 7},
        "legacy-claim": {"organization_id": "9"},
        "no-org": {"sub": "x"},
        "refresh-org7": {"org_id": 7, "type": "refresh"},
    }
    if token not in claims:
        raise ValueError("bad signature")
    return claims[token]


@pytest.mark.parametrize(
    "path,header,expected",
    [
        ("/api/v1/stores", None, UNASSIGNED_TENANT),
        ("/api/v1/stores", "Bearer garbage", UNASSIGNED_TENANT),
        ("/api/v1/stores", "Basic abc", UNASSIGNED_TENANT),
        ("/api/v1/stores", "Bearer org7", 7),
        ("/api/v1/stores", "Bearer legacy-claim", 9),
        ("/api/v1/stores", "Bearer no-org", UNASSIGNED_TENANT),
        ("/api/v1/stores", "Bearer refresh-org7", UNASSIGNED_TENANT),
        ("/api/v1/auth/login", None, None),
        ("/api/v1/auth/login", "Bearer garbage", None),
        ("/api/v1/auth/me", "Bearer org7", 7),
        ("/api/v1/ingestion/storefront/webhook/receive", None, None),
        ("/api/v1/decision-loop/?city=Pune", None, UNASSIGNED_TENANT),
        ("/api/v1/authx", None, UNASSIGNED_TENANT),
    ],
)
def test_request_tenant_resolution_fails_closed(path, header, expected):
    assert resolve_request_tenant(path, header, _fake_decode) == expected


# ── Cross-tenant integration ─────────────────────────────────────────────────


async def _seed_two_tenants():
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        victim, attacker = Organization(name=f"Victim-{tag}"), Organization(name=f"Attacker-{tag}")
        db.add_all([victim, attacker])
        await db.flush()
        store = DarkStore(
            platform="own", store_name=f"VICTIM-STORE-{tag}", city="Pune",
            latitude=18.52, longitude=73.85, organization_id=victim.id,
        )
        db.add(store)
        await db.flush()
        batch = ProductBatch(
            organization_id=victim.id, store_id=store.id, product_name=f"Milk-{tag}",
            category="Dairy", base_price=100.0, current_price=100.0, quantity=10,
            freshness_score=0.3, expiry_time=datetime.utcnow() + timedelta(hours=5),
        )
        db.add(batch)
        await db.commit()
        return victim.id, attacker.id, store.store_name, batch.id


def _bearer(org_id: int, role: str = "store-gm") -> dict:
    token = create_access_token({"sub": f"user-{org_id}", "role": role, "org_id": org_id})
    return {"Authorization": f"Bearer {token}"}


async def _batch_price(batch_id: int) -> float:
    async with AsyncSessionLocal() as db:
        return (await db.get(ProductBatch, batch_id)).current_price


async def test_anonymous_and_invalid_tokens_cannot_list_other_tenants_stores(no_auth_overrides):
    await init_db()
    victim_id, attacker_id, store_name, _ = await _seed_two_tenants()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = "/api/v1/stores"
        for headers in ({}, {"Authorization": "Bearer garbage"}, _bearer(attacker_id)):
            response = await client.get(url, headers=headers)
            assert response.status_code == 200
            assert store_name not in response.text, headers
        owner_view = await client.get(url, headers=_bearer(victim_id))
    assert store_name in owner_view.text


async def _recommendation_id(batch_id: int) -> str:
    async with AsyncSessionLocal() as db:
        expiry = (await db.get(ProductBatch, batch_id)).expiry_time
    return f"batch-{batch_id}-{int((expiry - datetime(1970, 1, 1)).total_seconds())}"


async def test_markdown_apply_is_authenticated_and_tenant_scoped(no_auth_overrides):
    await init_db()
    victim_id, attacker_id, _, batch_id = await _seed_two_tenants()
    url = f"/api/v1/decision-loop/{await _recommendation_id(batch_id)}/apply"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        anonymous = await client.post(url)
        foreign = await client.post(url, headers=_bearer(attacker_id))
        wrong_role = await client.post(url, headers=_bearer(victim_id, role="user"))
        bad_target = await client.post("/api/v1/decision-loop/not-a-batch/apply", headers=_bearer(victim_id))
        assert anonymous.status_code in (401, 403)
        assert foreign.status_code == 404
        assert wrong_role.status_code == 403
        assert bad_target.status_code == 400
        assert await _batch_price(batch_id) == 100.0

        owner = await client.post(url, headers=_bearer(victim_id))
    assert owner.status_code == 200, owner.text
    assert owner.json()["catalog_sync"]["status"] == "pending"
    assert await _batch_price(batch_id) < 100.0


# ── Write-side ownership (runs on commit, not only explicit flush) ───────────


async def test_rows_created_outside_a_request_inherit_their_store_org():
    """Seeds and jobs have no tenant; a batch must still be owned, via commit()."""
    await init_db()
    victim_id, _, _, _ = await _seed_two_tenants()
    async with AsyncSessionLocal() as db:
        store_id = (await db.execute(
            select(DarkStore.id).where(DarkStore.organization_id == victim_id)
        )).scalar_one()
        batch = ProductBatch(
            store_id=store_id, product_name="Curd", category="Dairy", base_price=40.0,
            current_price=40.0, expiry_time=datetime.utcnow() + timedelta(hours=10),
        )
        db.add(batch)
        await db.commit()
        assert batch.organization_id == victim_id


async def test_tenant_cannot_commit_a_row_against_another_orgs_store():
    await init_db()
    victim_id, attacker_id, _, _ = await _seed_two_tenants()
    async with AsyncSessionLocal() as db:
        store_id = (await db.execute(
            select(DarkStore.id).where(DarkStore.organization_id == victim_id)
        )).scalar_one()
    set_current_tenant_id(attacker_id)
    try:
        async with AsyncSessionLocal() as db:
            db.add(ProductBatch(
                store_id=store_id, product_name="Planted", category="Dairy", base_price=1.0,
                current_price=1.0, expiry_time=datetime.utcnow() + timedelta(hours=10),
            ))
            with pytest.raises(PermissionError):
                await db.commit()
    finally:
        clear_current_tenant_id()


# ── Signed webhook: tenant binding and idempotency ───────────────────────────


async def test_signed_webhook_is_tenant_bound_and_idempotent():
    import json
    import time

    from backend.api.routes import ingestion
    from backend.database.models.models import OrderEvent, Organization
    from backend.services import inbound_webhook

    ingestion._PROCESSED_WEBHOOK_EVENTS.clear()
    await init_db()
    victim_id, attacker_id, _, _ = await _seed_two_tenants()
    secret = inbound_webhook.new_secret()
    async with AsyncSessionLocal() as db:
        (await db.get(Organization, victim_id)).inbound_webhook_secret = secret
        await db.commit()
        store_id = (await db.execute(
            select(DarkStore.id).where(DarkStore.organization_id == victim_id)
        )).scalar_one()

    event_id = f"ORD-{uuid.uuid4().hex[:10]}"
    raw = json.dumps({"event": "order.created", "source": "unit", "id": event_id,
                      "data": {"store_id": store_id, "total_amount": 250.0}}).encode()
    signed = {"Content-Type": "application/json",
              "X-Darkstori-Signature": inbound_webhook.sign(secret, int(time.time()), victim_id, raw)}
    url = "/api/v1/ingestion/storefront/webhook/receive"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(url, content=raw, headers={**signed, "X-Darkstori-Organization": str(victim_id)})
        replay = await client.post(url, content=raw, headers={**signed, "X-Darkstori-Organization": str(victim_id)})
        # The organization is part of the signed string: re-addressing the request fails verification.
        cross_org = await client.post(url, content=raw, headers={**signed, "X-Darkstori-Organization": str(attacker_id)})
        forged = await client.post(url, content=raw, headers={
            "Content-Type": "application/json", "X-Darkstori-Organization": str(victim_id),
            "X-Darkstori-Signature": f"t={int(time.time())},v1=" + "0" * 64})

    assert first.status_code == 200 and first.json()["status"] == "success", first.text
    assert replay.json()["status"] == "duplicate_ignored"
    assert cross_org.status_code == 401
    assert forged.status_code == 401
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(OrderEvent).where(OrderEvent.source_event_id == event_id))).scalars().all()
    assert [(row.organization_id, row.store_id) for row in rows] == [(victim_id, store_id)]


def test_idempotency_keys_are_scoped_to_tenant_and_route():
    """The same client key from another tenant or route must not hit the same cache entry."""
    from starlette.requests import Request as StarletteRequest

    from backend.core.idempotency import scoped_key_hash

    def _req(method, path):
        return StarletteRequest({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})

    hashes = set()
    for tenant in (1, 2):
        set_current_tenant_id(tenant)
        try:
            hashes.add(scoped_key_hash(_req("POST", "/api/v1/a"), "same-key"))
            hashes.add(scoped_key_hash(_req("POST", "/api/v1/b"), "same-key"))
        finally:
            clear_current_tenant_id()
    assert len(hashes) == 4


async def test_rate_limited_requests_get_429_not_500(monkeypatch):
    """Errors raised in @app.middleware skip exception handlers; this used to be a 500."""
    from fastapi import HTTPException

    import backend.app as app_module

    async def deny(request):
        raise HTTPException(status_code=429, detail="Rate limit exceeded", headers={"Retry-After": "60"})

    monkeypatch.setattr(app_module, "rate_limit_dependency", deny)
    monkeypatch.setattr(app_module.settings, "ENVIRONMENT", "development")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/stores")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"
