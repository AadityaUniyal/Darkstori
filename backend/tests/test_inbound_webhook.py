"""Inbound storefront webhook: per-organization signatures, replay window, tenant binding, idempotency.

Runs against the real (in-memory) test database: the route looks the signing
secret and the store up inside the organization named in
``X-Darkstori-Organization``, so a dummy session cannot exercise it.
"""

import hashlib
import hmac
import json
import time
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text

from backend.api.routes import ingestion
from backend.app import app
from backend.core.config import settings
from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import AuditLog, DarkStore, OrderEvent, Organization
from backend.services import inbound_webhook
from backend.tests.unit.test_decision_loop_outbox_realtime import _bearer

URL = "/api/v1/ingestion/storefront/webhook/receive"
LEGACY_SECRET = "inbound-legacy-secret-" + "x" * 24


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LEGACY_INBOUND_SIGNATURE", False)
    monkeypatch.setattr(settings, "INBOUND_WEBHOOK_SECRET", LEGACY_SECRET)
    ingestion._PROCESSED_WEBHOOK_EVENTS.clear()
    clear_current_tenant_id()
    yield
    clear_current_tenant_id()


async def _org_with_store(with_secret: bool = True):
    await init_db()
    clear_current_tenant_id()
    tag = uuid.uuid4().hex[:8]
    secret = inbound_webhook.new_secret() if with_secret else None
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Webhook-{tag}", inbound_webhook_secret=secret)
        db.add(org)
        await db.flush()
        store = DarkStore(platform="own", store_name=f"W-{tag}", city="Bengaluru", latitude=12.9, longitude=77.6,
                          organization_id=org.id)
        db.add(store)
        await db.commit()
        return org.id, store.id, secret


def _signed(payload: dict, org_id: int, secret: str, at: float | None = None, signed_org: int | None = None):
    body = json.dumps(payload).encode()
    signature = inbound_webhook.sign(secret, int(at or time.time()), signed_org or org_id, body)
    return body, {"Content-Type": "application/json", "X-Darkstori-Signature": signature,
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


def _detail(response):
    return response.json().get("error") or response.json().get("detail")


@pytest.mark.asyncio
async def test_valid_signature_is_ingested_and_audited():
    org_id, store_id, secret = await _org_with_store()
    event_id = f"SP-{uuid.uuid4().hex[:8]}"
    body, headers = _signed(_order(store_id, event_id), org_id, secret)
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
    org_id, store_id, _ = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-FORGED"), org_id, inbound_webhook.new_secret())
    async with _client() as client:
        response = await client.post(URL, content=body, headers=headers)
    assert response.status_code == 401 and "Invalid webhook signature" in _detail(response)
    assert await _count(OrderEvent, organization_id=org_id) == 0


@pytest.mark.asyncio
async def test_one_organizations_secret_cannot_post_into_another():
    org_a, store_a, secret_a = await _org_with_store()
    org_b, store_b, _ = await _org_with_store()
    async with _client() as client:
        # Signed by A but addressed to B: the header is covered by the signature.
        body, headers = _signed(_order(store_b, "SP-CROSS-1"), org_b, secret_a, signed_org=org_a)
        retargeted = await client.post(URL, content=body, headers=headers)
        # Signed by A for B: B's secret is different.
        body, headers = _signed(_order(store_b, "SP-CROSS-2"), org_b, secret_a)
        wrong_secret = await client.post(URL, content=body, headers=headers)
    assert retargeted.status_code == wrong_secret.status_code == 401
    assert await _count(OrderEvent, organization_id=org_b) == 0


@pytest.mark.asyncio
async def test_signatures_expire_after_the_replay_window():
    org_id, store_id, secret = await _org_with_store()
    stale = time.time() - inbound_webhook.TOLERANCE_SECONDS - 5
    body, headers = _signed(_order(store_id, "SP-STALE"), org_id, secret, at=stale)
    async with _client() as client:
        response = await client.post(URL, content=body, headers=headers)
    assert response.status_code == 401 and "5-minute window" in _detail(response)


@pytest.mark.asyncio
async def test_the_old_body_only_signature_is_refused_unless_the_legacy_flag_is_on(monkeypatch):
    org_id, store_id, _ = await _org_with_store()
    body = json.dumps(_order(store_id, "SP-LEGACY")).encode()
    legacy = hmac.new(LEGACY_SECRET.encode(), body, hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json", "X-Darkstori-Signature": f"sha256={legacy}",
               "X-Darkstori-Organization": str(org_id)}
    async with _client() as client:
        refused = await client.post(URL, content=body, headers=headers)
        monkeypatch.setattr(settings, "ALLOW_LEGACY_INBOUND_SIGNATURE", True)
        accepted = await client.post(URL, content=body, headers=headers)
    assert refused.status_code == 401
    assert accepted.status_code == 200 and accepted.json()["status"] == "success"


@pytest.mark.asyncio
async def test_an_organization_without_a_secret_fails_closed():
    org_id, store_id, _ = await _org_with_store(with_secret=False)
    body, headers = _signed(_order(store_id, "SP-NOSECRET"), org_id, inbound_webhook.new_secret())
    async with _client() as client:
        response = await client.post(URL, content=body, headers=headers)
    assert response.status_code == 401
    assert await _count(OrderEvent, organization_id=org_id) == 0


@pytest.mark.asyncio
async def test_redelivery_within_the_window_is_ignored():
    org_id, store_id, secret = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-IDEM-01"), org_id, secret)
    async with _client() as client:
        first = await client.post(URL, content=body, headers=headers)
        ingestion._PROCESSED_WEBHOOK_EVENTS.clear()  # force the database check, not the in-process cache
        second = await client.post(URL, content=body, headers=headers)
    assert first.json()["status"] == "success"
    assert second.status_code == 200 and second.json()["status"] == "duplicate_ignored"
    assert await _count(OrderEvent, organization_id=org_id, source_event_id="SP-IDEM-01") == 1


@pytest.mark.asyncio
async def test_organization_header_is_required_and_scopes_the_store():
    org_id, store_id, secret = await _org_with_store()
    other_org, _, other_secret = await _org_with_store()
    body, headers = _signed(_order(store_id, "SP-SCOPE"), org_id, secret)
    async with _client() as client:
        missing = await client.post(URL, content=body,
                                    headers={k: v for k, v in headers.items() if k != "X-Darkstori-Organization"})
        body_other, headers_other = _signed(_order(store_id, "SP-SCOPE"), other_org, other_secret)
        wrong_org = await client.post(URL, content=body_other, headers=headers_other)
    assert missing.status_code == 400
    assert wrong_org.status_code == 404  # a valid signature does not reach another organization's store
    assert await _count(OrderEvent, source_event_id="SP-SCOPE") == 0


@pytest.mark.asyncio
async def test_admins_rotate_the_secret_and_the_old_one_stops_working():
    org_id, store_id, old = await _org_with_store()
    async with _client() as client:
        as_gm = await client.post("/api/v1/ingestion/storefront/webhook/secret/rotate",
                                  headers=_bearer(org_id, "store-gm"))
        rotated = await client.post("/api/v1/ingestion/storefront/webhook/secret/rotate",
                                    headers=_bearer(org_id, "admin"))
        status_ = await client.get("/api/v1/ingestion/storefront/webhook/secret", headers=_bearer(org_id, "admin"))
        new = rotated.json()["secret"]
        body, headers = _signed(_order(store_id, "SP-ROT-OLD"), org_id, old)
        with_old = await client.post(URL, content=body, headers=headers)
        body, headers = _signed(_order(store_id, "SP-ROT-NEW"), org_id, new)
        with_new = await client.post(URL, content=body, headers=headers)
    assert as_gm.status_code == 403
    assert rotated.status_code == 200 and new.startswith("whsec_") and new != old
    assert status_.json()["configured"] is True and "secret" not in status_.json()
    assert with_old.status_code == 401 and with_new.status_code == 200
    assert await _count(AuditLog, organization_id=org_id, action="INBOUND_WEBHOOK_SECRET_ROTATED") == 1

    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        raw = (await db.execute(text("SELECT inbound_webhook_secret FROM organizations WHERE id = :id"),
                                {"id": org_id})).scalar()
    assert raw != new and raw.startswith("gAAAAA")  # encrypted at rest
