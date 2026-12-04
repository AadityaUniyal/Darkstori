"""Stock on hand per batch, and the ledger of movements behind it.

``quantity`` is the projection kept on ``product_batches``; ``ledger_quantity``
is the same figure recomputed from ``stock_ledger``. They are written in one
transaction, so ``in_sync`` is false only for batches whose history predates
the ledger or that were edited outside the ingestion path, and the page shows
that rather than hiding it.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.routes.decision_loop import _org_filter
from backend.core.security import verify_token
from backend.database.connection import get_db
from backend.database.models.models import DarkStore, ProductBatch, StockLedger
from backend.services import stock_ledger
from backend.services.outbox import utcnow

router = APIRouter()

MAX_BATCHES = 2000


def _batch_view(batch: ProductBatch, store: DarkStore, ledger: int | None, last_moved, now: datetime) -> dict:
    hours = (batch.expiry_time - now).total_seconds() / 3600 if batch.expiry_time else None
    return {
        "id": batch.id,
        "store_id": store.id,
        "store_name": store.store_name,
        "city": store.city,
        "product_name": batch.product_name,
        "category": batch.category,
        "batch_code": batch.qr_code_hash,
        "quantity": int(batch.quantity or 0),
        "ledger_quantity": ledger,
        "in_sync": ledger is not None and ledger == int(batch.quantity or 0),
        "base_price": float(batch.base_price),
        "current_price": float(batch.current_price),
        "expiry_time": batch.expiry_time.isoformat() if batch.expiry_time else None,
        "hours_to_expiry": None if hours is None else round(hours, 1),
        "freshness_score": batch.freshness_score,
        "last_movement_at": last_moved.isoformat() if isinstance(last_moved, datetime) else last_moved,
    }


async def _ledger_stats(db: AsyncSession, batch_ids: list[int]) -> dict[int, tuple[int, object]]:
    if not batch_ids:
        return {}
    moved_at = func.coalesce(StockLedger.occurred_at, StockLedger.created_at)
    rows = await db.execute(
        select(StockLedger.batch_id, func.sum(StockLedger.quantity_changed), func.max(moved_at))
        .where(StockLedger.batch_id.in_(batch_ids))
        .group_by(StockLedger.batch_id)
    )
    return {batch_id: (int(total), last) for batch_id, total, last in rows.all()}


@router.get("")
async def list_stock(
    city: str | None = None,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Batches with stock on hand in this workspace, soonest expiry first."""
    query = (
        select(ProductBatch, DarkStore)
        .join(DarkStore, ProductBatch.store_id == DarkStore.id)
        .where(_org_filter(payload), ProductBatch.quantity > 0)
        .order_by(ProductBatch.expiry_time.asc())
        .limit(MAX_BATCHES)
    )
    if city:
        query = query.where(func.lower(DarkStore.city) == func.lower(city))
    rows = (await db.execute(query)).all()
    stats = await _ledger_stats(db, [batch.id for batch, _ in rows])
    now = utcnow()  # batch times are naive UTC
    batches = [
        _batch_view(batch, store, *stats.get(batch.id, (None, None)), now) for batch, store in rows
    ]
    return {
        "batches": batches,
        "summary": {
            "batches": len(batches),
            "units": sum(b["quantity"] for b in batches),
            "value": round(sum(b["quantity"] * b["current_price"] for b in batches), 2),
            "expiring_24h": sum(1 for b in batches if b["hours_to_expiry"] is not None and b["hours_to_expiry"] <= 24),
            "out_of_sync": sum(1 for b in batches if not b["in_sync"]),
        },
    }


@router.get("/{batch_id}/movements")
async def batch_movements(
    batch_id: int,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Every recorded movement for one batch, newest first, with the running balance."""
    row = (await db.execute(
        select(ProductBatch, DarkStore)
        .join(DarkStore, ProductBatch.store_id == DarkStore.id)
        .where(ProductBatch.id == batch_id, _org_filter(payload))
    )).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Batch not found in this workspace")
    batch, store = row
    moved_at = func.coalesce(StockLedger.occurred_at, StockLedger.created_at)
    entries = (await db.scalars(
        select(StockLedger).where(StockLedger.batch_id == batch_id).order_by(moved_at.asc(), StockLedger.id.asc())
    )).all()
    balance = 0
    movements = []
    for entry in entries:
        balance += entry.quantity_changed
        movements.append({
            "id": entry.id,
            "type": entry.event_type or stock_ledger.ADJUSTED,
            "quantity": entry.quantity_changed,
            "unit_price": entry.unit_price,
            "source": entry.source,
            "occurred_at": (entry.occurred_at or entry.created_at).isoformat() if (entry.occurred_at or entry.created_at) else None,
            "recorded_at": entry.created_at.isoformat() if entry.created_at else None,
            "balance_after": balance,
        })
    movements.reverse()
    last = movements[0]["occurred_at"] if movements else None
    return {
        "batch": _batch_view(batch, store, balance if entries else None, last, utcnow()),
        "movements": movements,
    }
