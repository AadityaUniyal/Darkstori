"""Transactional outbox: write side effects with the data, deliver them later.

Why: the decision loop used to call the catalog webhook *before* committing
the price change. A failed commit then left the external catalog showing a
price the database never recorded, and a failed webhook was only logged.

How:

1. ``enqueue`` adds an ``outbox_events`` row in the caller's transaction, so the
   event exists if and only if the state change committed.
2. ``deliver_due_events`` claims due rows (``FOR UPDATE SKIP LOCKED`` on
   PostgreSQL, so several workers never send the same row concurrently),
   sends each one and records the result.
3. Failures retry with capped exponential backoff; permanent rejections and
   events that exhaust ``MAX_ATTEMPTS`` become ``dead`` and stay visible for an
   operator to retry.

Delivery is at-least-once (a crash after sending but before the commit sends
again), so receivers must de-duplicate on ``event_id``.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.core.logger import logger
from backend.core.tenant import clear_current_tenant_id
from backend.database.models.models import OutboxEvent

MAX_ATTEMPTS = 8
BASE_BACKOFF_SECONDS = 30
MAX_BACKOFF_SECONDS = 3600


def utcnow() -> datetime:
    """Naive UTC, matching the naive DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def backoff_seconds(attempts: int) -> int:
    """30 s, 60 s, 120 s ... capped at one hour."""
    return min(MAX_BACKOFF_SECONDS, BASE_BACKOFF_SECONDS * 2 ** max(0, attempts - 1))


def enqueue(db, *, event_type: str, aggregate_type: str, aggregate_id: int,
            payload: dict, organization_id=None) -> OutboxEvent:
    """Stage an event in the caller's transaction. The caller commits."""
    now = utcnow()
    event_id = str(uuid.uuid4())
    event = OutboxEvent(
        organization_id=organization_id,
        event_id=event_id,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload={**payload, "event_id": event_id, "occurred_at": now.isoformat() + "Z"},
        status="pending",
        attempts=0,
        next_attempt_at=now,
    )
    db.add(event)
    return event


async def deliver_due_events(session_factory, send, *, now=None, limit: int = 50) -> dict:
    """Send up to ``limit`` due events once. Returns counts by result."""
    # The worker acts for every tenant; it must never inherit a request's scope.
    clear_current_tenant_id()
    now = now or utcnow()
    counts = {"delivered": 0, "retrying": 0, "dead": 0}
    async with session_factory() as db:
        query = (
            select(OutboxEvent)
            .where(OutboxEvent.status == "pending", OutboxEvent.next_attempt_at <= now)
            .order_by(OutboxEvent.id)
            .limit(limit)
        )
        if db.bind.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        events = (await db.execute(query)).scalars().all()

        for event in events:
            ok, http_status, error, retryable = await send(event)
            event.attempts += 1
            event.last_http_status = http_status
            if ok:
                event.status = "delivered"
                event.delivered_at = now
                event.last_error = None
                counts["delivered"] += 1
            elif not retryable or event.attempts >= MAX_ATTEMPTS:
                event.status = "dead"
                event.last_error = error
                counts["dead"] += 1
                logger.warning(f"[outbox] event {event.event_id} is dead after {event.attempts} attempt(s): {error}")
            else:
                event.last_error = error
                event.next_attempt_at = now + timedelta(seconds=backoff_seconds(event.attempts))
                counts["retrying"] += 1
        await db.commit()
    return counts


async def run_outbox_worker(session_factory, send, interval_seconds: float = 5.0) -> None:
    """Poll for due events until cancelled."""
    logger.info("[outbox] delivery worker started")
    while True:
        try:
            counts = await deliver_due_events(session_factory, send)
            if any(counts.values()):
                logger.info(f"[outbox] {counts}")
        except asyncio.CancelledError:
            break
        except Exception as exc:  # keep the worker alive; the rows stay pending
            logger.error(f"[outbox] delivery pass failed: {exc}")
        await asyncio.sleep(interval_seconds)
