"""Seed (or reset) a sandbox for the markdown decision loop.

    python -m backend.pipelines.seed_decision_sandbox

Creates two stores in the unassigned demo workspace (``organization_id`` NULL,
which is what demo logins see), named "Sandbox · …" so nobody mistakes them for
real data:

* ``SANDBOX-HSR`` uses the inventory-aware plan (``dp``);
* ``SANDBOX-IND`` uses the freshness rule (``sigmoid``), with the plan as shadow.

History is simulated the way a store's WMS would report it: hourly demand
following the time-of-day profile, a restock to a par level at 06:00 local
time, sales reported every 6 hours, and leftover stock written off when the
current batch arrives. Par levels below a day's demand make some products sell
out in the evening, so the demand estimate has censored intervals to correct
for. The catalog is chosen so the demo shows every behaviour: discounts, a
batch the plan holds at full price, a product new to one store that borrows
the other store's history, and a product nobody has sold that falls back to
the rule. Re-running resets those stores' batches, decisions and history; it
touches nothing else.

Both stores explore (``exploration_rate`` 0.2, see
``backend/services/exploration.py``), and each gets ``LOGGED_DECISIONS``
simulated past markdowns: earlier batches whose discount came from the
store's logging policy, with its propensity, and whose outcome was drawn from
the same demand model with an elasticity the plan does not know. That is what
``GET /decision-loop/policy-evaluation`` evaluates in the sandbox. All of it
is simulated, like the rest of the sandbox.
"""

from __future__ import annotations

import asyncio
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select

from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, MarkdownDecision, OutboxEvent, ProductBatch, StockLedger
from backend.services import exploration, markdown_policy, outbox
from backend.services.demand import HOUR_PROFILE, LOCAL_UTC_OFFSET, DemandEstimate

CITY = "Bangalore"  # the spelling the app uses for its city list and default
HISTORY_DAYS = 14
RESTOCK_HOUR = 6        # local time
SYNC_EVERY_HOURS = 6
BATCH_AGE_HOURS = 24    # the current batch arrived this long ago
EXPLORATION_RATE = 0.2
LOGGED_DECISIONS = 60   # simulated past markdowns per store, over the last 30 days


@dataclass(frozen=True)
class Item:
    product: str
    category: str
    price: float            # ₹
    quantity: int           # units of the current batch on hand now
    hours_to_expiry: float
    freshness: float
    rate: float | None      # full-price units per average hour; None = never sold here
    par: float = 1.2        # daily restock level as a share of a day's expected demand
    history_days: int = HISTORY_DAYS


CATALOG = {
    "SANDBOX-HSR": ("Sandbox · HSR Layout", "dp", 12.9116, 77.6389, [
        Item("Fresh Paneer 200g", "Dairy", 90.0, 18, 6, 0.35, 0.5),
        Item("Spinach (Palak) 250g", "Produce", 30.0, 25, 5, 0.30, 0.8, par=0.75),   # sells out most evenings
        Item("Britannia Brown Bread 400g", "Bakery", 50.0, 30, 14, 0.55, 0.6),
        Item("Masala Dosa Batter 1kg", "Ready to cook", 95.0, 20, 8, 0.40, 1.2, par=0.85),
        Item("Amul Taaza Toned Milk 500ml", "Dairy", 28.0, 48, 9, 0.45, 2.0),
        Item("Alphonso Mango 1kg", "Fruit", 450.0, 12, 20, 0.60, 3.0),               # sells out anyway: plan holds price
        Item("Greek Yogurt 400g", "Dairy", 120.0, 15, 11, 0.50, None),               # nobody sells it: falls back to the rule
    ]),
    "SANDBOX-IND": ("Sandbox · Indiranagar", "sigmoid", 12.9719, 77.6412, [
        Item("Fresh Paneer 200g", "Dairy", 90.0, 22, 7, 0.38, 0.7),
        Item("Whole Wheat Pav 6pc", "Bakery", 40.0, 26, 10, 0.48, 0.9),
        Item("Coriander Bunch", "Produce", 15.0, 40, 4, 0.25, 1.5, par=0.8),
        Item("Mishti Doi 400g", "Dairy", 80.0, 16, 12, 0.52, 0.4),
        Item("Amul Taaza Toned Milk 500ml", "Dairy", 28.0, 60, 9, 0.45, 4.0, par=0.9),
        Item("Britannia Brown Bread 400g", "Bakery", 50.0, 20, 13, 0.50, 0.5, history_days=1),  # new here: pooled with HSR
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


_POISSON_CHUNK = 30.0  # exp(-30) is far from underflow, so inversion always terminates


def _poisson(rng: random.Random, lam: float) -> int:
    """Inverse-transform Poisson draw; dependency-free and reproducible.

    A large mean is drawn as a sum of independent Poisson(≤ 30) draws (the sum of
    Poissons is Poisson). Inverting Poisson(λ) directly hangs for large λ:
    ``exp(-λ)`` underflows to 0 above about 745, the cumulative probability then
    never grows, and the loop never ends.
    """
    total = 0
    while True:  # one pass for lam <= 30, which keeps the random stream as before
        part = min(lam, _POISSON_CHUNK)
        lam -= part
        k, p = 0, math.exp(-part)
        cumulative, u = p, rng.random()
        while u > cumulative and p > 0:
            k += 1
            p *= part / k
            cumulative += p
        total += k
        if lam <= 0:
            return total


def simulate_history(rng: random.Random, item: Item, now: datetime):
    """Ledger movements before the current batch arrived: (time, delta, event_type, reason).

    Hour by hour: restock to par at 06:00 local, sell min(demand, stock),
    report accumulated sales every 6 hours. When the current batch arrives,
    any sales since the last report are reported and the old stock written off.
    """
    arrived = now - timedelta(hours=BATCH_AGE_HOURS)
    start = (arrived - timedelta(days=item.history_days)).replace(minute=0, second=0, microsecond=0)
    par = max(1, round(item.par * item.rate * 24))
    rows, level, unreported = [], 0, 0
    clock = start
    while clock < arrived:
        local_hour = (clock + LOCAL_UTC_OFFSET).hour
        if local_hour == RESTOCK_HOUR or clock == start:
            if unreported:
                rows.append((clock, -unreported, "SOLD", "WMS_SYNC_ADJUSTMENT"))
                unreported = 0
            if par > level:
                rows.append((clock, par - level, "RECEIVED", "WMS_RESTOCK"))
                level = par
        elif unreported and local_hour % SYNC_EVERY_HOURS == RESTOCK_HOUR % SYNC_EVERY_HOURS:
            rows.append((clock, -unreported, "SOLD", "WMS_SYNC_ADJUSTMENT"))
            unreported = 0
        sold = min(level, _poisson(rng, item.rate * HOUR_PROFILE[local_hour]))
        level -= sold
        unreported += sold
        clock += timedelta(hours=1)
    if unreported:
        rows.append((arrived, -unreported, "SOLD", "WMS_SYNC_ADJUSTMENT"))
    if level:
        rows.append((arrived, -level, "WRITTEN_OFF", "BATCH_ROTATION"))
    return rows


def sales_since_arrival(rng: random.Random, item: Item, now: datetime):
    """6-hourly sales reports out of the current batch, as (time, -units)."""
    arrived = now - timedelta(hours=BATCH_AGE_HOURS)
    rows, unreported = [], 0
    clock = arrived
    while clock + timedelta(hours=1) <= now:
        local_hour = (clock + LOCAL_UTC_OFFSET).hour
        unreported += _poisson(rng, item.rate * HOUR_PROFILE[local_hour])
        clock += timedelta(hours=1)
        if (clock - arrived).total_seconds() % (SYNC_EVERY_HOURS * 3600) == 0 and unreported:
            rows.append((clock, -unreported))
            unreported = 0
    return rows


def simulate_logged_decisions(rng: random.Random, store: DarkStore, items, now: datetime):
    """Past markdowns chosen by the store's logging policy, with simulated outcomes.

    Yields ``(batch, decision)`` pairs. Each past batch gets random stock,
    hours left and freshness; the store's policy (with exploration) picks the
    discount exactly as the API would, and the outcome is drawn as Poisson
    demand over the hours left at that discount, with a true elasticity drawn
    between 1.0 and 2.2 (the plan assumes 1.5).
    """
    sold_items = [item for item in items if item.rate is not None]
    for k in range(LOGGED_DECISIONS):
        item = rng.choice(sold_items)
        decided = now - timedelta(hours=rng.uniform(48, 30 * 24))
        quantity = rng.randint(8, 40)
        hours_left = rng.uniform(4, 22)
        freshness = round(rng.uniform(0.25, 0.6), 2)
        start_hour = (decided + LOCAL_UTC_OFFSET).hour
        estimate = DemandEstimate(units_per_hour=item.rate * rng.lognormvariate(0, 0.25), source="censored_poisson",
                                  depletion_events=40, history_hours=336.0, in_stock_hours=300.0)
        plan = markdown_policy.recommend(policy_setting=store.markdown_policy, quantity=quantity,
                                         base_price=item.price, freshness=freshness, hours_left=hours_left,
                                         demand=estimate, start_hour=start_hour)
        key = f"sandbox-log-{store.store_code}-{k}"
        choice = exploration.choose(key, plan["discount"], 0.0, store.exploration_rate)
        discount = choice["discount"]
        if not discount:
            continue
        horizon = markdown_policy.horizon_hours(hours_left)
        base = markdown_policy.hourly_base_rate(item.rate, freshness, horizon, start_hour)
        elasticity = rng.uniform(1.0, 2.2)
        mean_demand = float(base.sum()) * (1.0 - discount) ** (-elasticity)
        sold = min(quantity, _poisson(rng, mean_demand))
        price = round(item.price * (1.0 - discount), 2)
        expiry = decided + timedelta(hours=hours_left)
        batch = ProductBatch(
            store_id=store.id, organization_id=None, product_name=item.product, category=item.category,
            quantity=0, base_price=item.price, current_price=price, discount_rate=discount,
            freshness_score=freshness, arrival_time=decided - timedelta(hours=24), expiry_time=expiry,
            qr_code_hash=key[:100], source_updated_at=expiry,
        )
        decision = MarkdownDecision(
            organization_id=None, store_id=store.id, recommendation_key=key, state="completed",
            price_before=item.price, price_after=price, discount_rate=discount, applied_quantity=quantity,
            physical_variance=0, policy=plan["policy"], propensity=choice["propensity"],
            policy_snapshot={
                "policy_setting": plan["policy_setting"], "discount": discount,
                "fallback_reason": plan["fallback_reason"], "shadow": plan["shadow"], "model": plan["model"],
                "exploration": choice, "targets": plan["targets"], "action_values": plan["action_values"],
                "base_price": item.price, "quantity": quantity, "simulated": True,
            },
            sold_units=sold, wasted_units=quantity - sold, remaining_units=0, realized_avg_price=price,
            sold_revenue_inr=round(sold * price, 2), created_at=decided, updated_at=expiry,
            applied_at=decided, completed_at=expiry,
        )
        yield batch, decision


async def seed(seed_value: int = 7) -> dict:
    await init_db()
    clear_current_tenant_id()
    rng = random.Random(seed_value)
    now_utc = outbox.utcnow().replace(microsecond=0)  # every stored time is naive UTC
    arrived = now_utc - timedelta(hours=BATCH_AGE_HOURS)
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
            store.exploration_rate = EXPLORATION_RATE

            def ledger(batch_id, when, delta, event_type, reason, price):
                return StockLedger(store_id=store.id, organization_id=None, batch_id=batch_id, sku_name=item.product,
                                   quantity_changed=delta, reason=reason, event_type=event_type, unit_price=price,
                                   source="sandbox", occurred_at=when, created_at=when)

            for item in items:
                history = simulate_history(rng, item, now_utc) if item.rate is not None else []
                recent = sales_since_arrival(rng, item, now_utc) if item.rate is not None else []
                # The current batch received what is on hand now plus what it has sold since arriving.
                received = item.quantity - sum(units for _, units in recent)
                batch = ProductBatch(
                    store_id=store.id, organization_id=None, product_name=item.product, category=item.category,
                    quantity=item.quantity, base_price=item.price, current_price=item.price, discount_rate=0.0,
                    freshness_score=item.freshness, arrival_time=arrived,
                    expiry_time=now_utc + timedelta(hours=item.hours_to_expiry),
                    qr_code_hash=f"{code}-{item.product}"[:100], source_updated_at=now_utc,
                )
                db.add(batch)
                await db.flush()
                for when, delta, event_type, reason in history:  # earlier batches: not linked
                    db.add(ledger(None, when, delta, event_type, reason, item.price))
                db.add(ledger(batch.id, arrived, received, "RECEIVED", "WMS_INITIAL_RESTOCK", item.price))
                for when, delta in recent:
                    db.add(ledger(batch.id, when, delta, "SOLD", "WMS_SYNC_ADJUSTMENT", item.price))
            logged = 0
            for past_batch, decision in simulate_logged_decisions(rng, store, items, now_utc):
                db.add(past_batch)
                await db.flush()
                decision.batch_id = past_batch.id
                db.add(decision)
                logged += 1
            summary[code] = {"store_id": store.id, "policy": policy, "batches": len(items),
                             "logged_decisions": logged}
        await db.commit()
    return summary


if __name__ == "__main__":
    print(asyncio.run(seed()))
