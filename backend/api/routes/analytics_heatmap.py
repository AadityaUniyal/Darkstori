"""Heatmap and Coverage Analytics API Routes.

Provides endpoints for geospatial order distribution (heatmap),
coverage gap identification, and platform order comparison.
"""

from datetime import datetime, timedelta, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.logger import logger
from backend.core.security import verify_token
from backend.database.connection import get_db
from backend.database.models.models import PincodeCoverage, DarkStore, OrderEvent

router = APIRouter()


def _organization_id(payload: dict) -> int | None:
    value = payload.get("org_id") or payload.get("organization_id")
    return int(value) if str(value or "").isdigit() and int(value) > 0 else None


def _event_scope(query, payload: dict):
    organization_id = _organization_id(payload)
    if organization_id is None:
        # An unassigned legacy account must never receive another workspace's
        # operational events.
        return query.where(False)
    return query.where(OrderEvent.organization_id == organization_id)


@router.get("/order-heatmap")
async def get_order_heatmap(
    city: Optional[str] = None,
    days: int = Query(90, ge=1, le=365),
    limit: int = Query(5000, le=10000),
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Return geocoded, recorded OMS/dispatch events for this workspace."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    query = (
        select(
            OrderEvent.delivery_latitude.label("lat"),
            OrderEvent.delivery_longitude.label("lng"),
            OrderEvent.order_value.label("value"),
            OrderEvent.source.label("source"),
            OrderEvent.occurred_at.label("occurred_at"),
        )
        .join(DarkStore, OrderEvent.store_id == DarkStore.id)
        .where(OrderEvent.occurred_at >= since)
        .where(OrderEvent.delivery_latitude.isnot(None))
        .where(OrderEvent.delivery_longitude.isnot(None))
    )
    query = _event_scope(query, payload)

    if city:
        query = query.where(
            DarkStore.city == city
        )

    query = query.limit(limit)
    result = await db.execute(query)
    rows = result.all()

    if not rows:
        return []

    return [
        {
            "lat": r.lat,
            "lng": r.lng,
            "value": r.value,
            "source": r.source,
            "occurred_at": r.occurred_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/coverage-gaps")
async def get_coverage_gaps(
    city: Optional[str] = None,
    threshold: float = Query(50.0, ge=0, le=100),
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Find under-served pincodes (coverage score below threshold)."""
    query = (
        select(PincodeCoverage)
        .where(PincodeCoverage.coverage_score < threshold)
        .order_by(PincodeCoverage.coverage_score.asc())
    )
    if city:
        query = query.where(PincodeCoverage.city == city)

    result = await db.execute(query)
    gaps = result.scalars().all()

    return [
        {
            "id": g.id,
            "pincode": g.pincode,
            "city": g.city,
            "coverage_score": g.coverage_score,
            "unserved_population": g.unserved_population,
            "nearest_store_distance_km": g.nearest_store_distance_km,
            "competitor_count": g.competitor_count,
        }
        for g in gaps
    ]


@router.get("/platform-comparison")
async def get_platform_comparison(
    city: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Compare recorded order-event sources for the authenticated workspace."""
    query = select(
        OrderEvent.source,
        func.count(OrderEvent.id).label("total_events"),
        func.avg(OrderEvent.delivery_mins).label("avg_delivery_mins"),
        func.avg(OrderEvent.order_value).label("avg_order_value"),
        func.sum(OrderEvent.order_value).label("total_value"),
    ).join(DarkStore, OrderEvent.store_id == DarkStore.id).where(OrderEvent.event_type == "created").group_by(OrderEvent.source)
    query = _event_scope(query, payload)

    if city:
        query = query.where(
            DarkStore.city == city
        )

    result = await db.execute(query)
    rows = result.all()

    return [
        {
            "source": r.source,
            "total_orders": r.total_events,
            "avg_delivery_mins": round(r.avg_delivery_mins, 1) if r.avg_delivery_mins else 0,
            "avg_order_value": round(r.avg_order_value, 2) if r.avg_order_value else 0,
            "total_revenue": round(r.total_value, 2) if r.total_value else 0,
        }
        for r in rows
    ]


@router.get("/order-trends")
async def get_order_trends(
    city: Optional[str] = None,
    days: int = Query(30, ge=0, le=365),
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Aggregate recorded order-created events without using benchmark rows."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    query = (
        select(
            func.date(OrderEvent.occurred_at).label("date"),
            func.count(OrderEvent.id).label("total_orders"),
            func.sum(OrderEvent.order_value).label("total_revenue"),
            func.avg(OrderEvent.delivery_mins).label("avg_delivery_mins"),
        )
        .join(DarkStore, OrderEvent.store_id == DarkStore.id)
        .where(OrderEvent.occurred_at >= since, OrderEvent.event_type == "created")
        .group_by(func.date(OrderEvent.occurred_at))
        .order_by(func.date(OrderEvent.occurred_at).asc())
    )
    query = _event_scope(query, payload)

    if city:
        query = query.where(
            DarkStore.city == city
        )

    result = await db.execute(query)
    rows = result.all()

    if not rows:
        return {"trends": [], "days": days, "city": city, "data_mode": "recorded_events", "source_freshness": None}

    trends = [
        {
            "date": str(r.date),
            "total_orders": r.total_orders,
            "total_revenue": round(r.total_revenue, 2) if r.total_revenue else 0.0,
            "avg_delivery_mins": round(r.avg_delivery_mins, 1) if r.avg_delivery_mins else 0.0,
        }
        for r in rows
    ]
    return {
        "trends": trends,
        "days": days,
        "city": city,
        "data_mode": "recorded_events",
        "source_freshness": max((item["date"] for item in trends), default=None),
    }

