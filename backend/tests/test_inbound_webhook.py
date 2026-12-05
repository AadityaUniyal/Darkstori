"""Inbound storefront webhook: HMAC verification, tenant binding and idempotency.

Runs against the real (in-memory) test database: the route looks the store up
inside the organization named in ``X-Darkstori-Organization``, so a dummy
session cannot exercise it.
"""

import hashlib
import hmac
import json
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from backend.api.routes import ingestion
from backend.app import app
from backend.core.config import settings
from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import AuditLog, DarkStore, OrderEvent, Organization

SECRET = "inbound-test-secret-" + "x" * 24  # >= 32 characters, as the route requires
URL = "/api/v1/ingestion/storefront/webhook/receive"


@pytest.fixture(autouse=True)
def configured_secret(monkeypatch):
    monkeypatch.setattr(settings, "INBOUND_WEBHOOK_SECRET", SECRET)
    ingestion._PROCESSED_WEBHOOK_EVENTS.clear()
    clear_current_tenant_id()
    yield
    clear_current_tenant_id()


async def _org_with_store():
    await init_db()
    clear_current_tenant_id()
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Webhook-{tag}")
        db.add(org)
        await db.flush()
        store = DarkStore(platform="own", store_name=f"W-{tag}", city="Bengaluru", latitude=12.9, longitude=77.6,
                          organization_id=org.id)
        db.add(store)
        await db.commit()
        return org.id, store.id


def _signed(payload: dict, org_id: int, secret: str = SECRET):
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"Content-Type": "application/json", "X-Darkstori-Signature": f"sha256={signature}",
                  "X-Darkstori-Organization": str(org_id)}


def _order(store_id: int, event_id: str) -> dict:
    return {"event": "order.created", "source": "shopify", "id": event_id,
            "data": {"store_id": store_id, "pincode": "560038", "total_amount": 789.5}}


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _count(model, **filters):
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        query = select(func.count(model.id))
        for key, value in filters.items():
            query = query.where(getattr(model, key) == value)
        return await db.scalar(query)


@pytest.mark.asyncio
async def test_valid_signature_is_ingested_and_audited():
    org_id, store_id = await _org_with_store()
    event_id = f"SP-{uuid.uuid4().hex[:8]}"
    body, headers = _signed(_order(store_id, event_id), org_id)
    async with _client() as client:
        response = await client.post(URL, content=body, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "success" and data["source_event_id"] == event_id
    assert data["verified_hmac"] is True and data["audit_logged"] is True
    assert await _count(OrderEvent, organization_id=org_id, source_event_id=event_id) == 1
    assert await _count(AuditLog, organization_id=org_id, action="INBOUND_WEBHOOK_INGESTED") == 1


@pytest.mark.asyncio
async def test_forged_signature_is_rejected():
    org_id, store_id = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-FORGED"), org_id, secret="not-the-real-secret-" + "y" * 20)
    async with _client() as client:
        response = await client.post(URL, content=body, headers=headers)
    assert response.status_code == 401
    assert "Invalid webhook signature" in (response.json().get("error") or response.json().get("detail"))
    assert await _count(OrderEvent, organization_id=org_id) == 0


@pytest.mark.asyncio
async def test_redelivery_is_ignored():
    org_id, store_id = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-IDEM-01"), org_id)
    async with _client() as client:
        first = await client.post(URL, content=body, headers=headers)
        ingestion._PROCESSED_WEBHOOK_EVENTS.clear()  # force the database check, not the in-process cache
        second = await client.post(URL, content=body, headers=headers)
    assert first.json()["status"] == "success"
    assert second.status_code == 200 and second.json()["status"] == "duplicate_ignored"
    assert await _count(OrderEvent, organization_id=org_id, source_event_id="SP-IDEM-01") == 1


@pytest.mark.asyncio
async def test_organization_header_is_required_and_scopes_the_store():
    org_id, store_id = await _org_with_store()
    other_org, _ = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-SCOPE"), org_id)
    async with _client() as client:
        missing = await client.post(URL, content=body,
                                    headers={k: v for k, v in headers.items() if k != "X-Darkstori-Organization"})
        body_other, headers_other = _signed(_order(store_id, "SP-SCOPE"), other_org)
        wrong_org = await client.post(URL, content=body_other, headers=headers_other)
    assert missing.status_code == 400
    assert wrong_org.status_code == 404  # a valid signature does not reach another organization's store
    assert await _count(OrderEvent, source_event_id="SP-SCOPE") == 0


@pytest.mark.asyncio
async def test_unconfigured_secret_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "INBOUND_WEBHOOK_SECRET", "short")
    org_id, store_id = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-NOCONF"), org_id, secret="short")
    async with _client() as client:
        response = await client.post(URL, content=body, headers=headers)
    assert response.status_code == 503
