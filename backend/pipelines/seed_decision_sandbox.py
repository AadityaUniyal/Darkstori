"""Seed (or reset) a sandbox for the markdown decision loop.

    python -m backend.pipelines.seed_decision_sandbox

Creates two stores in the unassigned demo workspace (``organization_id`` NULL,
which is what demo logins see), named "Sandbox · …" so nobody mistakes them for
real data:

* ``SANDBOX-HSR`` uses the inventory-aware plan (``dp``);
* ``SANDBOX-IND`` uses the freshness rule (``sigmoid``), with the plan as shadow.

Each gets near-expiry batches timed relative to *now* and 14 days of WMS stock
depletion history, chosen so the demo shows every behaviour: discounts, a batch
the plan holds at full price, and a product with no history that falls back to
the rule. Re-running resets those stores' batches, decisions and history; it
touches nothing else.
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta

from sqlalchemy import delete, select

from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, MarkdownDecision, OutboxEvent, ProductBatch, StockLedger
from backend.services import outbox

CITY = "Bangalore"  # the spelling the app uses for its city list and default
HISTORY_DAYS = 14

# (product, category, base price ₹, units on hand, hours to expiry, freshness, units/hour or None)
CATALOG = {
    "SANDBOX-HSR": ("Sandbox · HSR Layout", "dp", 12.9116, 77.6389, [
        ("Fresh Paneer 200g", "Dairy", 90.0, 18, 6, 0.35, 0.5),
        ("Spinach (Palak) 250g", "Produce", 30.0, 25, 5, 0.30, 0.8),
        ("Britannia Brown Bread 400g", "Bakery", 50.0, 30, 14, 0.55, 0.6),
        ("Masala Dosa Batter 1kg", "Ready to cook", 95.0, 20, 8, 0.40, 1.2),
        ("Amul Taaza Toned Milk 500ml", "Dairy", 28.0, 48, 9, 0.45, 2.0),
        ("Alphonso Mango 1kg", "Fruit", 450.0, 12, 20, 0.60, 3.0),   # sells out anyway: plan holds price
        ("Greek Yogurt 400g", "Dairy", 120.0, 15, 11, 0.50, None),   # no history: falls back to the rule
    ]),
    "SANDBOX-IND": ("Sandbox · Indiranagar", "sigmoid", 12.9719, 77.6412, [
        ("Fresh Paneer 200g", "Dairy", 90.0, 22, 7, 0.38, 0.7),
        ("Whole Wheat Pav 6pc", "Bakery", 40.0, 26, 10, 0.48, 0.9),
        ("Coriander Bunch", "Produce", 15.0, 40, 4, 0.25, 1.5),
        ("Mishti Doi 400g", "Dairy", 80.0, 16, 12, 0.52, 0.4),
        ("Amul Taaza Toned Milk 500ml", "Dairy", 28.0, 60, 9, 0.45, 4.0),
    ]),
}


async def _reset_store(db, store: DarkStore) -> None:
    batch_ids = (await db.execute(select(ProductBatch.id).where(ProductBatch.store_id == store.id))).scalars().all()
    if batch_ids:
        decision_rows = (await db.execute(
            select(MarkdownDecision.id, MarkdownDecision.outbox_event_id).where(MarkdownDecision.batch_id.in_(batch_ids))
        )).all()
        await db.execute(delete(MarkdownDecision).where(MarkdownDecision.batch_id.in_(batch_ids)))
        event_ids = [event_id for _, event_id in decision_rows if event_id]
        if event_ids:
            await db.execute(delete(OutboxEvent).where(OutboxEvent.id.in_(event_ids)))
        await db.execute(delete(ProductBatch).where(ProductBatch.id.in_(batch_ids)))
    await db.execute(delete(StockLedger).where(StockLedger.store_id == store.id))


def _depletion_history(rng: random.Random, units_per_hour: float, now_utc: datetime):
    """WMS sync decreases every 6 hours over the window: (created_at, -units)."""
    events = []
    for step in range(HISTORY_DAYS * 4):
        when = now_utc - timedelta(hours=HISTORY_DAYS * 24 - 6 * step)
        # Poisson draw via inverse transform keeps this dependency-free and reproducible.
        lam, k, p, u = units_per_hour * 6, 0, None, rng.random()
        p = cumulative = pow(2.718281828459045, -lam)
        while u > cumulative:
            k += 1
            p *= lam / k
            cumulative += p
        if k:
            events.append((when, -k))
    return events


async def seed(seed_value: int = 7) -> dict:
    await init_db()
    clear_current_tenant_id()
    rng = random.Random(seed_value)
    now_utc = outbox.utcnow()  # every stored time is naive UTC
    summary = {}
    async with AsyncSessionLocal() as db:
        for code, (name, policy, lat, lon, items) in CATALOG.items():
            store = await db.scalar(select(DarkStore).where(DarkStore.store_code == code,
                                                            DarkStore.organization_id.is_(None)))
            if store is None:
                store = DarkStore(platform="sandbox", store_name=name, store_code=code, city=CITY,
                                  latitude=lat, longitude=lon, organization_id=None, source="sandbox_seed")
                db.add(store)
                await db.flush()
            else:
                await _reset_store(db, store)
            store.markdown_policy = policy
            for product, category, price, quantity, hours, freshness, rate in items:
                # Sales history: SOLD movements every 6 hours. Those before this
                # batch arrived belong to earlier batches of the product
                # (batch_id NULL); those after it come out of this batch, so its
                # ledger is RECEIVED (on hand + sold since arrival) minus sales.
                arrived = now_utc - timedelta(hours=24)
                history = _depletion_history(rng, rate, now_utc) if rate is not None else []
                sold_since = -sum(units for when, units in history if when >= arrived)
                batch = ProductBatch(
                    store_id=store.id, organization_id=None, product_name=product, category=category,
                    quantity=quantity, base_price=price, current_price=price, discount_rate=0.0,
                    freshness_score=freshness, arrival_time=now_utc - timedelta(hours=24),
                    expiry_time=now_utc + timedelta(hours=hours), qr_code_hash=f"{code}-{product}"[:100],
                    source_updated_at=now_utc,
                )
                db.add(batch)
                await db.flush()
                db.add(StockLedger(store_id=store.id, organization_id=None, batch_id=batch.id, sku_name=product,
                                   quantity_changed=quantity + sold_since, reason="WMS_INITIAL_RESTOCK",
                                   event_type="RECEIVED", unit_price=price, source="sandbox",
                                   occurred_at=arrived, created_at=arrived))
                for created_at, units in history:
                    db.add(StockLedger(store_id=store.id, organization_id=None,
                                       batch_id=batch.id if created_at >= arrived else None, sku_name=product,
                                       quantity_changed=units, reason="WMS_SYNC_ADJUSTMENT", event_type="SOLD",
                                       unit_price=price, source="sandbox", occurred_at=created_at,
                                       created_at=created_at))
            summary[code] = {"store_id": store.id, "policy": policy, "batches": len(items)}
        await db.commit()
    return summary


if __name__ == "__main__":
    print(asyncio.run(seed()))
