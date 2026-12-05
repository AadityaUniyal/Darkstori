"""Outcomes reach the stock ledger, the sandbox never runs dry, and the sandbox
catalog verifies outbox deliveries like a real receiver."""

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from backend.api.routes import auth as auth_routes
from backend.api.routes import catalog_sandbox, decision_loop
from backend.core.config import settings
from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal
from backend.database.models.models import DarkStore, MarkdownDecision, ProductBatch, StockLedger
from backend.pipelines.seed_decision_sandbox import seed
from backend.tests.unit.test_decision_loop_outbox_realtime import _bearer, _client, _queue_item, _seed

pytestmark = pytest.mark.asyncio
OUTCOME = {"sold_units": 12, "wasted_units": 3, "remaining_units": 5, "realized_avg_price": 55.0}


async def _ledger(batch_id: int):
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(select(StockLedger).where(StockLedger.batch_id == batch_id)
                                 .order_by(StockLedger.id))).all()
        batch = await db.get(ProductBatch, batch_id)
        return [(r.event_type, r.quantity_changed, r.unit_price, r.source) for r in rows], batch.quantity


async def _apply(client, city, org_id, batch_id):
    item = await _queue_item(client, city, org_id, batch_id)
    url = f"/api/v1/decision-loop/{item['id']}"
    assert (await client.post(f"{url}/apply", headers=_bearer(org_id))).status_code == 200
    return url


async def test_outcome_books_sales_and_write_offs_and_updates_stock():
    org_id, store_id, city, batch_id = await _seed()
    async with _client() as client:
        url = await _apply(client, city, org_id, batch_id)
        res = await client.post(f"{url}/outcome", json=OUTCOME, headers=_bearer(org_id))
    assert res.status_code == 200, res.text
    assert res.json()["stock_after"] == 5
    rows, quantity = await _ledger(batch_id)
    assert quantity == 5
    assert rows == [("WRITTEN_OFF", -3, pytest.approx(rows[0][2]), "markdown_outcome"),
                    ("SOLD", -12, 55.0, "markdown_outcome")]

    # Discounted sales must not raise the full-price demand estimate.
    async with AsyncSessionLocal() as db:
        product = (await db.get(ProductBatch, batch_id)).product_name
        estimates = await decision_loop._demand_estimates(db, {(store_id, product)})
    estimate = estimates.get((store_id, product))
    assert estimate is None or (estimate.depletion_events == 0 and not estimate.usable)


async def test_outcome_only_books_units_upstream_has_not_already_reported():
    org_id, _, city, batch_id = await _seed()
    async with _client() as client:
        url = await _apply(client, city, org_id, batch_id)
        clear_current_tenant_id()
        async with AsyncSessionLocal() as db:  # the WMS already reported 6 sales during the window
            await db.execute(update(ProductBatch).where(ProductBatch.id == batch_id).values(quantity=14))
            await db.commit()
        res = await client.post(f"{url}/outcome", json=OUTCOME, headers=_bearer(org_id))
    assert res.status_code == 200, res.text
    rows, quantity = await _ledger(batch_id)
    assert quantity == 5
    assert [(t, q) for t, q, _, _ in rows] == [("WRITTEN_OFF", -3), ("SOLD", -6)]


async def test_sandbox_reseeds_when_no_batch_is_left_to_act_on():
    await seed()
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        store_ids = select(DarkStore.id).where(DarkStore.organization_id.is_(None),
                                               DarkStore.source == "sandbox_seed")
        await db.execute(update(ProductBatch).where(ProductBatch.store_id.in_(store_ids))
                         .values(expiry_time=datetime.utcnow() + timedelta(minutes=20)))
        await db.commit()
        await auth_routes._refresh_public_sandbox(db)
    async with AsyncSessionLocal() as db:
        runway = await db.scalar(
            select(ProductBatch.id).join(DarkStore, ProductBatch.store_id == DarkStore.id)
            .where(DarkStore.source == "sandbox_seed", DarkStore.organization_id.is_(None),
                   ProductBatch.quantity > 0,
                   ProductBatch.expiry_time > datetime.utcnow() + timedelta(hours=1)).limit(1))
    assert runway is not None


async def test_sandbox_reseeds_when_earlier_visitors_used_up_its_batches():
    await seed()
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        batches = (await db.execute(
            select(ProductBatch.id, ProductBatch.store_id).join(DarkStore, ProductBatch.store_id == DarkStore.id)
            .where(DarkStore.organization_id.is_(None), DarkStore.source == "sandbox_seed"))).all()
        for batch_id, store_id in batches[:-2]:  # leave two untouched: below the minimum
            db.add(MarkdownDecision(store_id=store_id, batch_id=batch_id,
                                    recommendation_key=f"batch-{batch_id}-x", state="completed"))
        await db.commit()
        await auth_routes._refresh_public_sandbox(db)
    async with AsyncSessionLocal() as db:
        remaining = await db.scalar(select(MarkdownDecision.id).where(
            MarkdownDecision.batch_id.in_([b for b, _ in batches])).limit(1))
    assert remaining is None  # the reseed replaced the used-up batches and their decisions


# ── Sandbox catalog receiver ─────────────────────────────────────────────────

SECRET = "s" * 40


def _signed(body: bytes, event_id: str, timestamp: int | None = None, secret: str = SECRET) -> dict:
    t = str(timestamp or int(time.time()))
    v1 = hmac.new(secret.encode(), t.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-Darkstori-Event-Id": event_id, "X-Darkstori-Signature": f"t={t},v1={v1}",
            "Content-Type": "application/json"}


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(settings, "CATALOG_WEBHOOK_SECRET", SECRET)
    receiver = FastAPI()
    receiver.include_router(catalog_sandbox.router, prefix="/c")
    return AsyncClient(transport=ASGITransport(app=receiver), base_url="http://test")


async def test_sandbox_catalog_accepts_signed_events_once(catalog):
    body = json.dumps({"product_name": "Curd", "pricing": {"new_price": 40.0}}).encode()
    async with catalog as client:
        first = await client.post("/c/receive", content=body, headers=_signed(body, "evt-ok-1"))
        again = await client.post("/c/receive", content=body, headers=_signed(body, "evt-ok-1"))
    assert first.status_code == 200 and first.json()["status"] == "accepted"
    assert first.json()["new_price"] == 40.0
    assert again.json()["status"] == "duplicate"


@pytest.mark.parametrize("headers_for", [
    lambda body: _signed(body, "evt-bad-1", secret="x" * 40),                  # wrong secret
    lambda body: _signed(body, "evt-bad-2", timestamp=int(time.time()) - 900),  # replayed
    lambda body: {**_signed(body, "evt-bad-3"), "X-Darkstori-Signature": "v1=abc"},  # malformed
])
async def test_sandbox_catalog_rejects_unverified_deliveries(catalog, headers_for):
    body = b'{"product_name":"Curd"}'
    async with catalog as client:
        res = await client.post("/c/receive", content=body, headers=headers_for(body))
    assert res.status_code == 401
