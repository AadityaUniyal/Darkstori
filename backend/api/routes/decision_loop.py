"""Operator decision loop for near-expiry inventory.

Recommendations are computed on read from ``product_batches``. Operator
decisions live in ``markdown_decisions`` (an explicit state machine, see
``backend.services.decisions``); ``audit_logs`` is the append-only trail and is
never read back for workflow state. Outbound catalog updates are written to
the transactional outbox in the same commit as the price change.

Which discount to recommend is decided per store by
``backend.services.markdown_policy``: the freshness rule (``sigmoid``) or the
inventory-aware plan (``dp``), with the other computed as a shadow.

Concurrency:

* the ``(batch_id, recommendation_key)`` unique constraint makes concurrent
  decisions on one recommendation safe: one wins, the other gets 409;
* ``product_batches.version_id`` / ``markdown_decisions.version_id`` are
  optimistic locks, and clients may also send the ``batch_version`` they saw.
"""

import asyncio
from datetime import datetime, timedelta

import numpy as np
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import StaleDataError

from backend.core.security import require_roles, verify_token
from backend.database.connection import get_db
from backend.database.models.models import (
    AuditLog, DarkStore, MarkdownDecision, OutboxEvent, ProductBatch, StockLedger, User,
)
from backend.ml.markdown_policy_sim import Batch, Market, evaluate as evaluate_policies
from backend.services import demand, exploration, markdown_policy, ope, outbox
from backend.services.catalog_webhook import (
    PRICE_MARKDOWN_EVENT, build_price_markdown_payload, delivery_configured,
)
from backend.services.decisions import STATES, InvalidTransition, next_state

router = APIRouter()
ACTION_NAME = "DECISION_LOOP_FEEDBACK"
APPLY_ACTION_NAME = "DECISION_LOOP_APPLY"
OUTCOME_ACTION_NAME = "DECISION_LOOP_OUTCOME"
MARKDOWN_OUTCOME_SOURCE = "markdown_outcome"
MAX_ACTION_WINDOW_HOURS = 24
STORE_ROLES = ("admin", "store-gm", "store_gm", "gm")
CONCURRENT_CHANGE = "Someone else changed this batch or decision at the same time; refresh the queue"


class FeedbackRequest(BaseModel):
    outcome: Literal["dismissed", "deferred"]
    reason: str | None = Field(default=None, max_length=500)


class ApplyRecommendationRequest(BaseModel):
    physical_count: int | None = Field(default=None, ge=0)
    shrinkage_reason: str | None = Field(default=None, max_length=255)
    # The batch version the operator was looking at; a mismatch means the
    # batch changed since the queue was loaded.
    batch_version: int | None = Field(default=None, ge=1)


class PolicyChangeRequest(BaseModel):
    policy: Literal["sigmoid", "dp"]
    # Share of recommendations drawn from the guarded action set; None leaves it unchanged.
    exploration_rate: float | None = Field(default=None, ge=0.0, le=exploration.MAX_EXPLORATION_RATE)


class OutcomeRequest(BaseModel):
    sold_units: int = Field(ge=0)
    wasted_units: int = Field(ge=0)
    remaining_units: int = Field(ge=0)
    realized_avg_price: float = Field(ge=0)


def _recommendation_id(batch: ProductBatch) -> str:
    expiry = int((batch.expiry_time - datetime(1970, 1, 1)).total_seconds()) if batch.expiry_time else 0
    return f"batch-{batch.id}-{expiry}"


def _parse_recommendation_id(recommendation_id: str) -> int:
    try:
        prefix, raw_batch_id, _expiry = recommendation_id.split("-", 2)
        batch_id = int(raw_batch_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid recommendation id")
    if prefix != "batch":
        raise HTTPException(status_code=400, detail="Unsupported recommendation type")
    return batch_id


def _org_filter(payload: dict):
    """Defence in depth on top of the session-level tenant filter."""
    organization_id = payload.get("org_id") or payload.get("organization_id")
    if str(organization_id or "").isdigit() and int(organization_id) > 0:
        return DarkStore.organization_id == int(organization_id)
    return DarkStore.organization_id.is_(None)


def _hours_left(batch: ProductBatch, now: datetime) -> float:
    return (batch.expiry_time - now).total_seconds() / 3600


def _recorded_freshness(batch: ProductBatch) -> float | None:
    if batch.freshness_score is None:
        return None
    return min(1.0, max(0.0, float(batch.freshness_score)))


def _plan_inputs(batch: ProductBatch, store: DarkStore, now: datetime, estimate) -> dict:
    """Plain values for ``markdown_policy.recommend`` (safe to use off the event loop)."""
    return {
        "policy_setting": store.markdown_policy or markdown_policy.DEFAULT_POLICY,
        "quantity": int(batch.quantity or 0),
        "base_price": float(batch.base_price),
        "freshness": _recorded_freshness(batch),
        "hours_left": max(0.0, _hours_left(batch, now)),
        "demand": estimate or markdown_policy.DemandEstimate(units_per_hour=None),
        "start_hour": (now + demand.LOCAL_UTC_OFFSET).hour,
    }


def _with_exploration(plan: dict, batch: ProductBatch, store: DarkStore, recommendation_id: str) -> dict:
    """The plan with its discount replaced by the logging policy's draw (``backend.services.exploration``)."""
    choice = exploration.choose(recommendation_id, plan["discount"],
                                min(1.0, max(0.0, float(batch.discount_rate or 0.0))),
                                store.exploration_rate or 0.0)
    return {**plan, "discount": choice["discount"], "exploration": choice}


async def _demand_estimates(db: AsyncSession, pairs: set[tuple[int, str]]) -> dict:
    """Full-price demand per (store, product) from the stock ledger (``backend.services.demand``).

    Reads every store of the organization that sells the product (the session's
    tenant filter keeps it to the caller's organization), so a store with
    little history is pooled toward the others. Only SOLD rows count as sales;
    write-offs and corrections change stock but are not demand, markdown
    outcomes and sales below the product's full price are discounted sales.
    """
    if not pairs:
        return {}
    now = outbox.utcnow()  # ledger times are naive UTC
    since = now - timedelta(days=markdown_policy.VELOCITY_WINDOW_DAYS)
    skus = {name for _, name in pairs}
    moved_at = func.coalesce(StockLedger.occurred_at, StockLedger.created_at)
    summary = (await db.execute(
        select(
            StockLedger.store_id, StockLedger.sku_name, func.min(moved_at),
            func.sum(case((moved_at < since, StockLedger.quantity_changed), else_=0)),
        )
        .where(StockLedger.sku_name.in_(skus))
        .group_by(StockLedger.store_id, StockLedger.sku_name)
    )).all()
    rows = (await db.execute(
        select(StockLedger.store_id, StockLedger.sku_name, moved_at, StockLedger.quantity_changed,
               StockLedger.event_type, StockLedger.source, StockLedger.unit_price)
        .where(StockLedger.sku_name.in_(skus), moved_at >= since)
        .order_by(moved_at, StockLedger.id)
    )).all()

    def as_time(value):
        return datetime.fromisoformat(value) if isinstance(value, str) else value

    full_price: dict[str, float] = {}
    for _, sku, _, _, event_type, _, unit_price in rows:
        if event_type == "SOLD" and unit_price:
            full_price[sku] = max(full_price.get(sku, 0.0), float(unit_price))
    movements: dict[tuple[int, str], list] = {}
    for store_id, sku, at, delta, event_type, source, unit_price in rows:
        kind = demand.OTHER
        if event_type == "SOLD" and delta < 0:
            discounted = (source or "") == MARKDOWN_OUTCOME_SOURCE or (
                unit_price is not None and float(unit_price) < 0.98 * full_price.get(sku, 0.0))
            kind = demand.DISCOUNTED_SALE if discounted else demand.SALE
        movements.setdefault((store_id, sku), []).append(demand.Movement(as_time(at), int(delta), kind))

    intervals = {}
    for store_id, sku, first_seen, opening in summary:
        start = max(since, as_time(first_seen) or since)
        intervals[(store_id, sku)] = demand.ledger_intervals(
            movements.get((store_id, sku), []), int(opening or 0) if start == since else 0, start, now,
        )
    estimates = {}
    for store_id, sku in pairs:
        own = intervals.get((store_id, sku))
        others = [iv for (other, name), iv in intervals.items() if name == sku and other != store_id]
        if own is None and not others:
            continue
        own = own or demand.Intervals(np.zeros(0), np.zeros(0), np.zeros(0, dtype=bool), 0.0, 0.0, True)
        estimates[(store_id, sku)] = demand.estimate(own, others)
    return estimates


def _recommendation(batch: ProductBatch, store: DarkStore, now: datetime, plan: dict) -> dict:
    hours_left = _hours_left(batch, now)
    freshness = _recorded_freshness(batch)
    target_discount = plan["discount"]
    current_discount = min(1.0, max(0.0, float(batch.discount_rate or 0.0)))
    suggested_price = round(float(batch.base_price) * (1.0 - target_discount), 2) if target_discount is not None else None
    current_price = round(float(batch.current_price), 2)

    if hours_left <= 6:
        priority = "critical"
    elif hours_left <= 12:
        priority = "high"
    else:
        priority = "watch"

    can_apply = hours_left > 0 and suggested_price is not None and suggested_price < current_price - 0.009
    shadow = plan["shadow"]
    return {
        "id": _recommendation_id(batch),
        "type": "short_dated_inventory",
        "priority": priority,
        "title": f"Review {batch.product_name} markdown",
        "store_id": store.id,
        "store_name": store.store_name or store.name or f"Store {store.id}",
        "city": store.city,
        "batch_id": batch.id,
        "batch_version": batch.version_id,
        "product_name": batch.product_name,
        "category": batch.category,
        "hours_to_expiry": max(0, round(hours_left, 1)),
        "quantity": int(batch.quantity or 0),
        "freshness_score": round(freshness, 3) if freshness is not None else None,
        "requires_freshness_measurement": freshness is None,
        "current_price": current_price,
        "base_price": round(float(batch.base_price), 2),
        "current_discount_pct": round(current_discount * 100, 1),
        "suggested_discount_pct": round(target_discount * 100, 1) if target_discount is not None else None,
        "suggested_price": suggested_price,
        "inventory_value_inr": round(int(batch.quantity or 0) * current_price, 2),
        "can_apply": can_apply,
        "policy": plan["policy"],
        "policy_setting": plan["policy_setting"],
        "fallback_reason": plan["fallback_reason"],
        "shadow": {"policy": shadow["policy"], "discount_pct": round(shadow["discount"] * 100, 1)} if shadow else None,
        "model": plan["model"],
        # True when this discount was drawn at random for policy evaluation.
        "explored": bool((plan.get("exploration") or {}).get("explored")),
        "method": markdown_policy.describe(plan["policy"]),
        "evidence_source": "product_batches + stock_ledger" if plan["model"] else "product_batches",
        "evidence_timestamp": now.isoformat(),
        "disclaimer": "Recommendation from recorded batch data and stated model assumptions; "
                      "no sales or waste outcome is inferred.",
    }


def _sync_status(decision: MarkdownDecision | None) -> dict | None:
    event = decision.outbox_event if decision is not None else None
    if event is None:
        return None
    return {
        "event_id": event.event_id,
        "status": event.status,
        "attempts": event.attempts,
        "last_error": event.last_error,
    }


async def _user_id_if_present(db: AsyncSession, payload: dict) -> int | None:
    raw_user_id = payload.get("user_id")
    if not str(raw_user_id or "").isdigit():
        return None
    user_id = int(raw_user_id)
    exists = await db.scalar(select(User.id).where(User.id == user_id))
    return user_id if exists is not None else None


async def _load_batch(db: AsyncSession, recommendation_id: str, payload: dict):
    batch_id = _parse_recommendation_id(recommendation_id)
    record = (await db.execute(
        select(ProductBatch, DarkStore)
        .join(DarkStore, ProductBatch.store_id == DarkStore.id)
        .where(ProductBatch.id == batch_id, _org_filter(payload))
    )).first()
    if not record:
        raise HTTPException(status_code=404, detail="Inventory batch not found")
    return record


async def _load_decision(db: AsyncSession, batch_id: int, recommendation_id: str) -> MarkdownDecision | None:
    return await db.scalar(
        select(MarkdownDecision).where(
            MarkdownDecision.batch_id == batch_id,
            MarkdownDecision.recommendation_key == recommendation_id,
        )
    )


def _transition(decision: MarkdownDecision | None, action: str) -> str:
    current = decision.state if decision else None
    try:
        return next_state(current, action)
    except InvalidTransition:
        # Built from known values, never from the exception text.
        readable = current if current in STATES else "undecided"
        raise HTTPException(
            status_code=409,
            detail=f"Cannot {action.replace('_', ' ')} a recommendation that is {readable}",
        ) from None


async def _commit_or_conflict(db: AsyncSession, *, flush_only: bool = False) -> None:
    """Commit (or flush); a lost race on a unique key or version column is a 409."""
    try:
        await (db.flush() if flush_only else db.commit())
    except (IntegrityError, StaleDataError):
        await db.rollback()
        raise HTTPException(status_code=409, detail=CONCURRENT_CHANGE)


@router.get("", include_in_schema=False)
@router.get("/")
async def get_decision_queue(
    city: str,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """List near-expiry batches and batches awaiting an outcome, with their decision state."""
    now = outbox.utcnow()  # batch times are naive UTC
    awaiting_outcome = select(MarkdownDecision.batch_id).where(MarkdownDecision.state == "applied")
    rows = (await db.execute(
        select(ProductBatch, DarkStore)
        .join(DarkStore, ProductBatch.store_id == DarkStore.id)
        .where(
            func.lower(DarkStore.city) == func.lower(city),
            _org_filter(payload),
            ProductBatch.expiry_time.is_not(None),
            or_(
                and_(
                    ProductBatch.quantity > 0,
                    ProductBatch.expiry_time <= now + timedelta(hours=MAX_ACTION_WINDOW_HOURS),
                ),
                ProductBatch.id.in_(awaiting_outcome),
            ),
        )
    )).all()

    batch_ids = [batch.id for batch, _ in rows]
    decisions_by_batch: dict[int, list[MarkdownDecision]] = {}
    if batch_ids:
        decisions = (await db.execute(
            select(MarkdownDecision)
            .where(MarkdownDecision.batch_id.in_(batch_ids))
            .options(selectinload(MarkdownDecision.outbox_event))
        )).scalars().all()
        for decision in decisions:
            decisions_by_batch.setdefault(decision.batch_id, []).append(decision)

    estimates = await _demand_estimates(db, {(store.id, batch.product_name) for batch, store in rows})
    inputs = [_plan_inputs(batch, store, now, estimates.get((store.id, batch.product_name))) for batch, store in rows]
    plans = await asyncio.to_thread(lambda: [markdown_policy.recommend(**item) for item in inputs])

    active = []
    held = 0
    for (batch, store), plan in zip(rows, plans):
        plan = _with_exploration(plan, batch, store, _recommendation_id(batch))
        recommendation = _recommendation(batch, store, now, plan)
        batch_decisions = decisions_by_batch.get(batch.id, [])
        # An applied decision awaiting its outcome wins even if the batch's
        # expiry was edited afterwards (which changes the recommendation key).
        decision = next((d for d in batch_decisions if d.state == "applied"), None) or next(
            (d for d in batch_decisions if d.recommendation_key == recommendation["id"]), None
        )
        if decision is not None and decision.state in ("dismissed", "completed"):
            continue
        if decision is not None:
            recommendation["id"] = decision.recommendation_key
        state = decision.state if decision else None
        recommendation.update({
            "decision_id": decision.id if decision else None,
            "decision_state": state,
            "is_applied": state == "applied",
            "applied_quantity": decision.applied_quantity if decision else None,
            "needs_outcome": state == "applied",
            "outcome_recorded": False,
            "feedback": state if state in ("deferred", "dismissed") else None,
            "catalog_sync": _sync_status(decision),
        })
        if state == "applied":
            recommendation["can_apply"] = False
        if recommendation["can_apply"] or recommendation["needs_outcome"] or recommendation["requires_freshness_measurement"]:
            active.append(recommendation)
        else:
            held += 1

    active.sort(key=lambda item: (item["hours_to_expiry"], -item["inventory_value_inr"]))
    return {
        "city": city,
        "generated_at": now.isoformat(),
        "data_mode": "live_database",
        "method": "Per-store markdown policy (freshness rule or inventory-aware plan); operator approval required",
        "recommendations": active[:50],
        "total_near_expiry_batches": len(active),
        # Near-expiry batches whose policy says to keep the current price.
        "held_at_current_price": held,
    }


@router.get("/impact")
async def get_recorded_markdown_impact(
    days: int = Query(90, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Summarize only completed, operator-reported batch dispositions."""
    since = outbox.utcnow() - timedelta(days=days)
    row = (await db.execute(
        select(
            func.count(MarkdownDecision.id),
            func.coalesce(func.sum(MarkdownDecision.sold_units), 0),
            func.coalesce(func.sum(MarkdownDecision.wasted_units), 0),
            func.coalesce(func.sum(MarkdownDecision.remaining_units), 0),
            func.coalesce(func.sum(MarkdownDecision.sold_revenue_inr), 0.0),
        ).where(MarkdownDecision.state == "completed", MarkdownDecision.completed_at >= since)
    )).one()
    completed, sold, wasted, remaining, revenue = row
    total = int(sold) + int(wasted) + int(remaining)
    return {
        "window_days": days,
        "completed_batches": int(completed),
        "reported_units": total,
        "sold_units": int(sold),
        "wasted_units": int(wasted),
        "remaining_units": int(remaining),
        "reported_waste_pct": round(int(wasted) / total * 100, 1) if total else None,
        "sold_revenue_inr": round(float(revenue), 2),
        "source": "operator-reported final dispositions after an applied markdown",
        "comparison": None,
        "note": "This is observed performance for completed markdown batches. It does not estimate avoided waste or causal improvement.",
    }


@router.get("/outbox")
async def get_outbox_status(
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Outbound catalog events for the caller's organization, newest first."""
    counts = dict((await db.execute(
        select(OutboxEvent.status, func.count(OutboxEvent.id)).group_by(OutboxEvent.status)
    )).all())
    events = (await db.execute(
        select(OutboxEvent).order_by(OutboxEvent.id.desc()).limit(limit)
    )).scalars().all()
    return {
        "delivery_configured": delivery_configured(),
        "counts": {status: counts.get(status, 0) for status in ("pending", "delivered", "dead")},
        "events": [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "aggregate_id": e.aggregate_id,
                "status": e.status,
                "attempts": e.attempts,
                "last_http_status": e.last_http_status,
                "last_error": e.last_error,
                "next_attempt_at": e.next_attempt_at.isoformat() if e.next_attempt_at else None,
                "delivered_at": e.delivered_at.isoformat() if e.delivered_at else None,
            }
            for e in events
        ],
    }


@router.post("/outbox/{event_id}/retry")
async def retry_dead_outbox_event(
    event_id: str,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles("admin")),
):
    """Put a dead event back in the delivery queue."""
    event = await db.scalar(select(OutboxEvent).where(OutboxEvent.event_id == event_id))
    if event is None:
        raise HTTPException(status_code=404, detail="Outbox event not found")
    if event.status != "dead":
        raise HTTPException(status_code=409, detail=f"Only dead events can be retried (this one is {event.status})")
    event.status = "pending"
    event.attempts = 0
    event.next_attempt_at = outbox.utcnow()
    await _commit_or_conflict(db)
    return {"event_id": event_id, "status": "pending"}


@router.post("/{recommendation_id}/apply")
async def apply_recommendation(
    recommendation_id: str,
    body: ApplyRecommendationRequest | None = None,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles(*STORE_ROLES)),
):
    """Apply one suggested markdown after explicit operator approval.

    The price change, stock adjustment, decision row, audit entry and outbound
    catalog event commit together or not at all.
    """
    batch, store = await _load_batch(db, recommendation_id, payload)
    if _recommendation_id(batch) != recommendation_id:
        raise HTTPException(status_code=409, detail="This recommendation has changed; refresh the queue")
    if body and body.batch_version is not None and body.batch_version != batch.version_id:
        raise HTTPException(status_code=409, detail=CONCURRENT_CHANGE)
    decision = await _load_decision(db, batch.id, recommendation_id)
    new_state = _transition(decision, "apply")

    now = outbox.utcnow()
    if batch.expiry_time <= now or batch.quantity <= 0:
        raise HTTPException(status_code=409, detail="Batch is expired or has no remaining quantity")
    if (batch.expiry_time - now).total_seconds() > MAX_ACTION_WINDOW_HOURS * 3600:
        raise HTTPException(status_code=409, detail="This batch is outside the near-expiry action window")
    if batch.freshness_score is None:
        raise HTTPException(status_code=409, detail="A recorded freshness measurement is required before applying a markdown")

    before = {
        "current_price": float(batch.current_price),
        "discount_rate": float(batch.discount_rate or 0.0),
        "freshness_score": float(batch.freshness_score),
        "quantity": int(batch.quantity or 0),
    }
    variance = 0
    if body and body.physical_count is not None:
        variance = int(body.physical_count) - int(batch.quantity or 0)
        if variance != 0:
            db.add(StockLedger(
                organization_id=store.organization_id,
                store_id=store.id,
                batch_id=batch.id,
                sku_name=batch.product_name,
                quantity_changed=variance,
                event_type="ADJUSTED",
                unit_price=batch.current_price,
                source="floor_count",
                occurred_at=outbox.utcnow(),
                # stock_ledger.reason is VARCHAR(50); PostgreSQL rejects longer values.
                reason=f"SHRINKAGE_DAMAGE_ADJUSTMENT: {body.shrinkage_reason or 'Floor count discrepancy'}"[:50],
            ))
            batch.quantity = body.physical_count
    if batch.quantity <= 0:
        raise HTTPException(status_code=409, detail="Batch has zero remaining units after physical count adjustment")

    estimates = await _demand_estimates(db, {(store.id, batch.product_name)})
    plan = await asyncio.to_thread(
        lambda: markdown_policy.recommend(**_plan_inputs(batch, store, now, estimates.get((store.id, batch.product_name))))
    )
    plan = _with_exploration(plan, batch, store, recommendation_id)
    discount = plan["discount"]
    next_price = round(float(batch.base_price) * (1.0 - discount), 2)
    if next_price >= float(batch.current_price) - 0.009:
        raise HTTPException(status_code=409, detail="No additional markdown is recommended for this batch")

    batch.discount_rate = discount
    batch.current_price = next_price
    user_id = await _user_id_if_present(db, payload)
    applied_at = outbox.utcnow()
    if decision is None:
        decision = MarkdownDecision(
            organization_id=store.organization_id,
            store_id=store.id,
            batch_id=batch.id,
            recommendation_key=recommendation_id,
        )
        db.add(decision)
    decision.state = new_state
    decision.decided_by_user_id = user_id
    decision.price_before = before["current_price"]
    decision.price_after = next_price
    decision.discount_rate = discount
    decision.applied_quantity = int(batch.quantity)
    decision.physical_variance = variance
    decision.policy = plan["policy"]
    decision.propensity = plan["exploration"]["propensity"]
    decision.policy_snapshot = {
        "policy_setting": plan["policy_setting"],
        "discount": discount,
        "fallback_reason": plan["fallback_reason"],
        "shadow": plan["shadow"],
        "model": plan["model"],
        # Everything off-policy evaluation needs about this decision.
        "exploration": plan["exploration"],
        "targets": plan["targets"],
        "action_values": plan["action_values"],
        "base_price": float(batch.base_price),
        "quantity": int(batch.quantity),
    }
    decision.applied_at = applied_at
    decision.updated_at = applied_at
    await _commit_or_conflict(db, flush_only=True)  # assigns decision.id for the event payload

    event = outbox.enqueue(
        db,
        event_type=PRICE_MARKDOWN_EVENT,
        aggregate_type="markdown_decision",
        aggregate_id=decision.id,
        organization_id=store.organization_id,
        payload=build_price_markdown_payload(
            store=store, batch=batch, decision_id=decision.id,
            old_price=before["current_price"], new_price=next_price, discount_rate=discount,
        ),
    )
    decision.outbox_event = event
    after = {
        "current_price": next_price,
        "discount_rate": discount,
        "quantity": int(batch.quantity),
        "physical_variance": variance,
    }
    db.add(AuditLog(
        user_id=user_id,
        action=APPLY_ACTION_NAME,
        target_table="product_batches",
        target_id=batch.id,
        previous_state=before,
        new_state={
            "recommendation_id": recommendation_id,
            "decision_id": decision.id,
            "outbox_event_id": event.event_id,
            "policy": plan["policy"],
            "explored": plan["exploration"]["explored"],
            "propensity": plan["exploration"]["propensity"],
            "method": markdown_policy.describe(plan["policy"]),
            "applied_at": applied_at.isoformat(),
            "shrinkage_reason": body.shrinkage_reason if body else None,
            **after,
        },
    ))
    await _commit_or_conflict(db)
    return {
        "recommendation_id": recommendation_id,
        "decision_id": decision.id,
        "status": "applied",
        "policy": plan["policy"],
        "explored": plan["exploration"]["explored"],
        "propensity": plan["exploration"]["propensity"],
        "before": before,
        "after": after,
        "batch_version": batch.version_id,
        "catalog_sync": {
            "event_id": event.event_id,
            "status": "pending",
            "delivery": "queued in the outbox; delivered asynchronously"
            if delivery_configured() else "queued in the outbox; no catalog endpoint is configured",
        },
    }


def _store_policy(store: DarkStore) -> dict:
    return {
        "store_id": store.id,
        "store_name": store.store_name or store.name or f"Store {store.id}",
        "city": store.city,
        "markdown_policy": store.markdown_policy or markdown_policy.DEFAULT_POLICY,
        "exploration_rate": float(store.exploration_rate or 0.0),
    }


@router.get("/policies")
async def list_store_policies(
    city: str | None = None,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Markdown policy per store in the caller's organization."""
    query = select(DarkStore).where(_org_filter(payload)).order_by(DarkStore.id)
    if city:
        query = query.where(func.lower(DarkStore.city) == func.lower(city))
    stores = (await db.execute(query)).scalars().all()
    return {
        "policies": list(markdown_policy.POLICIES),
        "default": markdown_policy.DEFAULT_POLICY,
        "max_exploration_rate": exploration.MAX_EXPLORATION_RATE,
        "stores": [_store_policy(store) for store in stores],
    }


@router.put("/stores/{store_id}/markdown-policy")
async def set_store_policy(
    store_id: int,
    request: PolicyChangeRequest,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles("admin")),
):
    """Switch a store between the freshness rule and the inventory-aware plan."""
    store = await db.scalar(select(DarkStore).where(DarkStore.id == store_id, _org_filter(payload)))
    if store is None:
        raise HTTPException(status_code=404, detail="Store not found")
    previous = {"markdown_policy": store.markdown_policy or markdown_policy.DEFAULT_POLICY,
                "exploration_rate": float(store.exploration_rate or 0.0)}
    store.markdown_policy = request.policy
    if request.exploration_rate is not None:
        store.exploration_rate = request.exploration_rate
    db.add(AuditLog(
        organization_id=store.organization_id,
        user_id=await _user_id_if_present(db, payload),
        action="MARKDOWN_POLICY_CHANGE",
        target_table="dark_stores",
        target_id=store.id,
        previous_state=previous,
        new_state={"markdown_policy": request.policy, "exploration_rate": float(store.exploration_rate or 0.0),
                   "changed_at": outbox.utcnow().isoformat()},
    ))
    await _commit_or_conflict(db)
    return _store_policy(store)


@router.get("/policy-simulation")
async def run_policy_simulation(
    elasticity: float = Query(1.5, ge=0.2, le=5.0),
    load_factor: float = Query(1.0, ge=0.2, le=3.0),
    quantity: int = Query(40, ge=5, le=120),
    shelf_life_hours: int = Query(48, ge=6, le=96),
    runs: int = Query(400, ge=50, le=2000),
    payload: dict = Depends(verify_token),
):
    """Simulate the markdown policies for one batch under stated demand assumptions.

    Every figure is a simulation result for the parameters given, not a
    measurement; see docs/evaluation/markdown_policy.md.
    """
    batch = Batch(quantity=quantity, base_price=60.0, shelf_life_hours=shelf_life_hours, load_factor=load_factor)
    result = await asyncio.to_thread(evaluate_policies, batch, Market(elasticity=elasticity), runs)
    meta = result.pop("_meta")
    return {
        "data_source": "simulation",
        "caveat": "Simulated with assumed demand parameters; not a measurement of real stores.",
        "assumptions": meta,
        "policies": result,
    }


MIN_EVALUATION_DECISIONS = 30


def _logged_round(decision: MarkdownDecision) -> dict | None:
    """One completed decision as a bandit round, or None if it lacks what evaluation needs."""
    snap = decision.policy_snapshot or {}
    base, quantity = snap.get("base_price"), decision.applied_quantity or snap.get("quantity")
    if decision.propensity is None or not snap.get("targets") or not base or not quantity:
        return None
    value = float(base) * int(quantity)
    net = float(decision.sold_revenue_inr or 0.0) \
        - markdown_policy.DISPOSAL_COST_RATIO * float(base) * int(decision.wasted_units or 0)
    explored = snap.get("exploration") or {}
    return {
        "reward": net / value,
        "propensity": float(decision.propensity),
        "action": float(decision.discount_rate),
        "default": explored.get("default_discount", decision.discount_rate),
        "actions": explored.get("actions"),
        "explored": bool(explored.get("explored")),
        "targets": snap["targets"],
        "action_values": snap.get("action_values"),
        "value": value,
    }


def _rounded(estimate: dict | None) -> dict | None:
    if estimate is None:
        return None
    return {"estimate": round(estimate["estimate"], 4),
            "se": None if estimate["se"] is None else round(estimate["se"], 4),
            "ci95": None if estimate["ci95"] is None else [round(x, 4) for x in estimate["ci95"]]}


@router.get("/policy-evaluation")
async def evaluate_policies_off_policy(
    days: int = Query(90, ge=7, le=365),
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Estimate how each markdown policy would have done on the completed decisions logged here.

    Uses the propensity recorded with every applied markdown
    (``backend.services.ope``: DM, IPS, SNIPS, DR). The reward is net revenue
    (sold revenue minus disposal cost of wasted units) as a share of the
    batch's value at full price. Dismissed recommendations have no outcome and
    are counted, not imputed.
    """
    since = outbox.utcnow() - timedelta(days=days)
    decisions = (await db.execute(
        select(MarkdownDecision)
        .join(DarkStore, MarkdownDecision.store_id == DarkStore.id)
        .where(_org_filter(payload), MarkdownDecision.created_at >= since)
    )).scalars().all()
    states: dict[str, int] = {}
    for d in decisions:
        states[d.state] = states.get(d.state, 0) + 1
    rounds = [r for r in (_logged_round(d) for d in decisions if d.state == "completed") if r is not None]

    logged = None
    if rounds:
        rewards = np.array([r["reward"] for r in rounds])
        logged = {"estimate": round(float(rewards.mean()), 4),
                  "se": round(float(rewards.std(ddof=1) / np.sqrt(len(rewards))), 4) if len(rewards) > 1 else None}

    targets = {}
    for name in markdown_policy.POLICIES:
        # A target is evaluable on a decision only if the logging policy could have taken its action.
        usable = [r for r in rounds if r["targets"].get(name) is not None and any(
            exploration.same_action(r["targets"][name], a) for a in (r["actions"] or [r["default"]]))]
        with_model = bool(usable) and all(r["action_values"] for r in usable)
        result = ope.evaluate(
            [r["reward"] for r in usable], [r["propensity"] for r in usable],
            [r["action"] for r in usable], [r["targets"][name] for r in usable],
            [ope.interpolate(r["action_values"], r["action"]) / r["value"] for r in usable] if with_model else None,
            [ope.interpolate(r["action_values"], r["targets"][name]) / r["value"] for r in usable]
            if with_model else None,
        )
        targets[name] = {
            "evaluable_decisions": result["n"],
            "matching_decisions": result["matches"],
            "effective_sample_size": round(result["ess"], 1),
            "max_weight": round(result["max_weight"], 1),
            **{k: _rounded(result[k]) for k in ope.ESTIMATORS},
        }

    return {
        "window_days": days,
        "reward": "net revenue (sold revenue minus disposal cost of wasted units) / batch value at full price",
        "decisions": states,
        "completed_with_propensity": len(rounds),
        "explored_share": round(sum(r["explored"] for r in rounds) / len(rounds), 3) if rounds else None,
        "logging_policy": logged,
        "targets": targets,
        "enough_data": len(rounds) >= MIN_EVALUATION_DECISIONS,
        "method": "Off-policy evaluation from logged propensities (backend/services/ope.py); "
                  "estimator behaviour checked in docs/evaluation/off_policy_evaluation.md",
        "caveat": "Estimates from recorded outcomes of applied markdowns only. Dismissed recommendations have "
                  "no outcome and are not imputed. With few decisions the intervals are wide; DM and DR rely "
                  "on the pricing model.",
    }


@router.post("/{recommendation_id}/feedback")
async def record_recommendation_feedback(
    recommendation_id: str,
    request: FeedbackRequest,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Dismiss or defer a recommendation so the operator's queue stays relevant."""
    batch, store = await _load_batch(db, recommendation_id, payload)
    if _recommendation_id(batch) != recommendation_id:
        raise HTTPException(status_code=409, detail="This recommendation has changed; refresh the queue")
    decision = await _load_decision(db, batch.id, recommendation_id)
    action = "dismiss" if request.outcome == "dismissed" else "defer"
    new_state = _transition(decision, action)

    user_id = await _user_id_if_present(db, payload)
    now = outbox.utcnow()
    if decision is None:
        decision = MarkdownDecision(
            organization_id=store.organization_id,
            store_id=store.id,
            batch_id=batch.id,
            recommendation_key=recommendation_id,
        )
        db.add(decision)
    decision.state = new_state
    decision.reason = request.reason
    decision.decided_by_user_id = user_id
    decision.updated_at = now
    db.add(AuditLog(
        user_id=user_id,
        action=ACTION_NAME,
        target_table="product_batches",
        target_id=batch.id,
        new_state={
            "recommendation_id": recommendation_id,
            "outcome": request.outcome,
            "reason": request.reason,
            "recorded_at": now.isoformat(),
        },
    ))
    await _commit_or_conflict(db)
    return {"recommendation_id": recommendation_id, "decision_id": decision.id, "outcome": request.outcome}


@router.post("/{recommendation_id}/outcome")
async def record_batch_outcome(
    recommendation_id: str,
    request: OutcomeRequest,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles(*STORE_ROLES)),
):
    """Record the operator-reported final disposition of an applied markdown."""
    batch, store = await _load_batch(db, recommendation_id, payload)
    decision = await _load_decision(db, batch.id, recommendation_id)
    if decision is None:
        raise HTTPException(status_code=409, detail="Apply the markdown before recording its final outcome")
    new_state = _transition(decision, "record_outcome")

    applied_quantity = int(decision.applied_quantity or 0)
    reported_quantity = request.sold_units + request.wasted_units + request.remaining_units
    if reported_quantity != applied_quantity:
        raise HTTPException(
            status_code=422,
            detail=f"Sold, wasted, and remaining units must total {applied_quantity}",
        )

    now = outbox.utcnow()
    sold_revenue = round(request.sold_units * request.realized_avg_price, 2)
    decision.state = new_state
    decision.sold_units = request.sold_units
    decision.wasted_units = request.wasted_units
    decision.remaining_units = request.remaining_units
    decision.realized_avg_price = request.realized_avg_price
    decision.sold_revenue_inr = sold_revenue
    decision.completed_at = now
    decision.updated_at = now
    ledger_rows = _outcome_movements(batch, store, request, now)
    for row in ledger_rows:
        db.add(row)
    batch.quantity = request.remaining_units
    db.add(AuditLog(
        user_id=await _user_id_if_present(db, payload),
        action=OUTCOME_ACTION_NAME,
        target_table="product_batches",
        target_id=batch.id,
        new_state={
            "recommendation_id": recommendation_id,
            "decision_id": decision.id,
            "source": "operator_reported_final_disposition",
            "recorded_at": now.isoformat(),
            "applied_quantity": applied_quantity,
            "sold_units": request.sold_units,
            "wasted_units": request.wasted_units,
            "remaining_units": request.remaining_units,
            "realized_avg_price": request.realized_avg_price,
            "sold_revenue_inr": sold_revenue,
        },
    ))
    await _commit_or_conflict(db)
    return {
        "recommendation_id": recommendation_id,
        "decision_id": decision.id,
        "status": "recorded",
        "sold_revenue_inr": sold_revenue,
        "waste_units": request.wasted_units,
        "source": "operator_reported_final_disposition",
        "stock_after": request.remaining_units,
        "ledger": [
            {"type": row.event_type, "quantity": row.quantity_changed, "unit_price": row.unit_price}
            for row in ledger_rows
        ],
    }


def _outcome_movements(batch: ProductBatch, store: DarkStore, request: OutcomeRequest,
                       now: datetime) -> list[StockLedger]:
    """Ledger rows that bring the batch from its current stock to the reported remainder.

    Upstream snapshots may already have recorded some of the markdown-window
    sales, so only the units still unaccounted for are written, and write-offs
    are attributed first. Sales are booked at the realized markdown price with
    source ``markdown_outcome``; the demand estimate excludes them because it
    measures the full-price sales rate.
    """
    current = int(batch.quantity or 0)
    leaving = current - request.remaining_units

    def row(delta: int, event_type: str, unit_price: float | None, reason: str) -> StockLedger:
        return StockLedger(
            organization_id=store.organization_id, store_id=store.id, batch_id=batch.id,
            sku_name=batch.product_name, quantity_changed=delta, event_type=event_type,
            unit_price=unit_price, source=MARKDOWN_OUTCOME_SOURCE, occurred_at=now, reason=reason,
        )

    if leaving < 0:  # more on the shelf than the system knew: a count correction
        return [row(-leaving, "ADJUSTED", batch.current_price, "OUTCOME_COUNT_CORRECTION")]
    rows = []
    written_off = min(request.wasted_units, leaving)
    sold = min(request.sold_units, leaving - written_off)
    if written_off:
        rows.append(row(-written_off, "WRITTEN_OFF", batch.current_price, "MARKDOWN_OUTCOME_WASTE"))
    if sold:
        rows.append(row(-sold, "SOLD", request.realized_avg_price, "MARKDOWN_OUTCOME_SALE"))
    unexplained = leaving - written_off - sold
    if unexplained:
        rows.append(row(-unexplained, "ADJUSTED", batch.current_price, "OUTCOME_COUNT_CORRECTION"))
    return rows
