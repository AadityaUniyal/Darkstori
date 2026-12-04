"""Stock ledger: append-only movements with a batch-quantity projection.

Upstream systems (WMS, POS, a CSV export) send *snapshots*: "batch X has 18
units". The ledger turns each snapshot into a *movement* (the difference from
the current projection) and writes both in one transaction, so

    product_batches.quantity == SUM(stock_ledger.quantity_changed WHERE batch_id = X)

holds for every batch created through ingestion.

Three things make that safe to run against real feeds:

* Retries. A request or source event carries an idempotency key; a repeat with
  the same payload returns the stored response and writes nothing.
* Late or replayed snapshots. A snapshot whose ``occurred_at`` is not newer
  than the last applied one is ignored, so an old file cannot wind stock back.
* What a decrease means. A stock decrease is assumed to be a sale unless the
  source says it was a write-off or a count correction. Only sales feed the
  demand estimate, so write-offs do not inflate the forecast.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database.models.models import IngestReceipt, ProductBatch, StockLedger

RECEIVED = "RECEIVED"
SOLD = "SOLD"
WRITTEN_OFF = "WRITTEN_OFF"
ADJUSTED = "ADJUSTED"
EVENT_TYPES = (RECEIVED, SOLD, WRITTEN_OFF, ADJUSTED)

# Which movement types a source may declare for a decrease or an increase.
_ALLOWED = {
    -1: {SOLD, WRITTEN_OFF, ADJUSTED},
    1: {RECEIVED, ADJUSTED},
}


class LedgerConflict(Exception):
    """The same idempotency key arrived with a different payload."""


class MovementMismatch(ValueError):
    """The declared movement type contradicts the direction of the change."""


def naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def payload_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def find_receipt(db: AsyncSession, organization_id: int, source: str, key: str) -> IngestReceipt | None:
    return await db.scalar(
        select(IngestReceipt).where(
            IngestReceipt.organization_id == organization_id,
            IngestReceipt.source == source,
            IngestReceipt.idempotency_key == key,
        )
    )


def replay(receipt: IngestReceipt, digest: str) -> dict:
    if receipt.payload_hash != digest:
        raise LedgerConflict(receipt.idempotency_key)
    return {**receipt.response, "replayed": True}


def record_receipt(db: AsyncSession, organization_id: int, source: str, key: str, digest: str, response: dict) -> IngestReceipt:
    receipt = IngestReceipt(
        organization_id=organization_id, source=source, idempotency_key=key,
        payload_hash=digest, response=response,
    )
    db.add(receipt)
    return receipt


def classify(delta: int, declared: str | None, *, created: bool) -> str:
    """Movement type for a quantity change, given what the source declared."""
    if created:
        return RECEIVED
    direction = -1 if delta < 0 else 1
    if declared is None:
        return SOLD if direction < 0 else RECEIVED
    declared = declared.upper()
    if declared not in _ALLOWED[direction]:
        raise MovementMismatch(f"{declared} cannot {'decrease' if direction < 0 else 'increase'} stock")
    return declared


def movement(
    *, batch: ProductBatch, organization_id: int, delta: int, event_type: str,
    source: str, occurred_at: datetime, reason: str,
) -> StockLedger:
    return StockLedger(
        organization_id=organization_id,
        store_id=batch.store_id,
        batch_id=batch.id,
        sku_name=batch.product_name,
        quantity_changed=delta,
        event_type=event_type,
        reason=reason,
        unit_price=batch.current_price,
        source=source,
        occurred_at=occurred_at,
    )


async def ledger_on_hand(db: AsyncSession, batch_ids: list[int]) -> dict[int, int]:
    """On-hand units per batch recomputed from the ledger alone."""
    if not batch_ids:
        return {}
    rows = await db.execute(
        select(StockLedger.batch_id, func.coalesce(func.sum(StockLedger.quantity_changed), 0))
        .where(StockLedger.batch_id.in_(batch_ids))
        .group_by(StockLedger.batch_id)
    )
    return {batch_id: int(total) for batch_id, total in rows.all()}
