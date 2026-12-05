"""Contract tests for tenant-owned operational order ingestion."""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select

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

        with pytest.raises(HTTPException) as exc:
            await ingest_order_event(event, Response(), db, {"role": "admin", "organization_id": organization.id + 999})
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_offset_timestamps_are_stored_as_naive_utc():
    """Webhooks send ``Z`` or ``+05:30``; columns are naive UTC (asyncpg rejects aware values)."""
    from datetime import timedelta

    from backend.database.models.models import UTCDateTime

    column_type = UTCDateTime()
    ist = timezone(timedelta(hours=5, minutes=30))
    assert column_type.process_bind_param(datetime(2026, 12, 5, 14, 0, tzinfo=ist), None) == datetime(2026, 12, 5, 8, 30)
    assert column_type.process_bind_param(datetime(2026, 12, 5, 8, 30), None) == datetime(2026, 12, 5, 8, 30)
    assert column_type.process_bind_param(None, None) is None

    await init_db()
    async with AsyncSessionLocal() as db:
        organization = Organization(name="offset-timestamp-workspace")
        db.add(organization)
        await db.flush()
        store = DarkStore(store_name="Offset store", platform="Darkstori", city="Pune",
                          latitude=18.52, longitude=73.85, organization_id=organization.id)
        db.add(store)
        await db.commit()
        event = OrderEventIn(source="oms", source_event_id="offset-1", store_id=store.id, event_type="created",
                             occurred_at=datetime(2026, 12, 5, 14, 0, tzinfo=ist), order_value=99.0)
        accepted = await ingest_order_event(event, Response(status_code=201), db,
                                            {"role": "admin", "organization_id": organization.id})
        assert accepted["status"] == "accepted" and accepted["id"] and accepted["received_at"] is not None
        row = (await db.execute(select(OrderEvent).where(OrderEvent.source_event_id == "offset-1"))).scalar_one()
        assert row.occurred_at.replace(tzinfo=None) == datetime(2026, 12, 5, 8, 30)
