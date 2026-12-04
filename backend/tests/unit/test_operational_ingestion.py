"""Contract tests for tenant-owned operational order ingestion."""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select

from backend.api.routes.analytics_heatmap import get_order_trends
from backend.api.routes.ingestion import OrderEventIn, ingest_order_event
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, OrderEvent, Organization


@pytest.mark.asyncio
async def test_order_event_ingestion_is_idempotent_and_tenant_scoped():
    await init_db()
    async with AsyncSessionLocal() as db:
        organization = Organization(name="ingestion-test-workspace")
        db.add(organization)
        await db.flush()
        store = DarkStore(
            store_name="Ingestion test store",
            platform="Darkstori",
            city="Pune",
            latitude=18.5204,
            longitude=73.8567,
            organization_id=organization.id,
        )
        db.add(store)
        await db.commit()
        await db.refresh(store)

        event = OrderEventIn(
            source="operator-oms",
            source_event_id="order-123-created",
            store_id=store.id,
            event_type="created",
            occurred_at=datetime.now(timezone.utc),
            order_value=399.0,
            pincode="411001",
        )
        payload = {"role": "admin", "organization_id": organization.id}
        first_response, duplicate_response = Response(status_code=201), Response(status_code=201)
        first = await ingest_order_event(event, first_response, db, payload)
        duplicate = await ingest_order_event(event, duplicate_response, db, payload)

        assert first["status"] == "accepted" and first_response.status_code == 201
        assert duplicate["status"] == "duplicate" and duplicate_response.status_code == 200
        rows = (await db.execute(select(OrderEvent).where(OrderEvent.store_id == store.id))).scalars().all()
        assert len(rows) == 1
        assert rows[0].organization_id == organization.id

        trends = await get_order_trends(days=30, db=db, payload=payload)
        assert trends["data_mode"] == "recorded_events"
        assert trends["trends"][0]["total_orders"] == 1
        assert trends["trends"][0]["total_revenue"] == 399.0

        with pytest.raises(HTTPException) as exc:
            await ingest_order_event(event, Response(), db, {"role": "admin", "organization_id": organization.id + 999})
        assert exc.value.status_code == 404
