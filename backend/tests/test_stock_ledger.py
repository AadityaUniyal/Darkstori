"""Stock ledger: retries change nothing, old snapshots are ignored, on-hand matches the ledger."""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from backend.app import app
from backend.core.security import create_access_token
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, IngestReceipt, Organization, ProductBatch, StockLedger, User
from backend.services import stock_ledger

URL = "/api/v1/ingestion/inventory/batches"
# Fixed so a resent snapshot is byte-for-byte the same payload, as a real retry is.
EXPIRY = (datetime.utcnow() + timedelta(hours=10)).replace(microsecond=0).isoformat()


async def _workspace():
    await init_db()
    tag = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Ledger Org {tag}", subscription_tier="Enterprise")
        db.add(org)
        await db.flush()
        user = User(email=f"ledger_{tag}@example.com", username=f"ledger_{tag}", hashed_password="x",
                    full_name="Ledger Tester", role="store-gm", organization_id=org.id)
        store = DarkStore(store_name=f"Ledger Store {tag}", store_code=f"LED-{tag}", city="Pune",
                          latitude=18.5, longitude=73.8, platform="Darkstori", organization_id=org.id, is_active=True)
        db.add_all([user, store])
        await db.commit()
        token = create_access_token({"sub": str(user.id), "user_id": user.id, "role": "store-gm",
                                     "org_id": org.id, "organization_id": org.id})
        return {"Authorization": f"Bearer {token}"}, store.id, org.id, tag


def _snapshot(store_id: int, tag: str, quantity: int, **extra) -> dict:
    return {
        "source": "test_wms",
        "batch_code": f"SPINACH-{tag}",
        "store_id": store_id,
        "product_name": f"Spinach 250g {tag}",
        "category": "Vegetables",
        "quantity": quantity,
        "base_price": 40.0,
        "expiry_time": EXPIRY,
        "freshness_score": 0.7,
        **extra,
    }


async def _ledger(batch_id: int) -> list[StockLedger]:
    async with AsyncSessionLocal() as db:
        return list((await db.scalars(
            select(StockLedger).where(StockLedger.batch_id == batch_id).order_by(StockLedger.id)
        )).all())


async def _quantity(batch_id: int) -> int:
    async with AsyncSessionLocal() as db:
        return (await db.get(ProductBatch, batch_id)).quantity


@pytest.mark.asyncio
async def test_retried_event_writes_nothing_and_returns_the_first_result():
    headers, store_id, org_id, tag = await _workspace()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post(URL, json=_snapshot(store_id, tag, 20, event_id="e1"), headers=headers)).json()
        first = await client.post(URL, json=_snapshot(store_id, tag, 14, event_id="e2"), headers=headers)
        # A later snapshot, then the network retries e2.
        await client.post(URL, json=_snapshot(store_id, tag, 9, event_id="e3"), headers=headers)
        retry = await client.post(URL, json=_snapshot(store_id, tag, 14, event_id="e2"), headers=headers)

    assert first.status_code == retry.status_code == 200
    assert retry.json()["replayed"] is True
    assert retry.json()["movement"] == first.json()["movement"] == {"type": "SOLD", "quantity": -6}
    batch_id = created["id"]
    assert await _quantity(batch_id) == 9  # the retry did not wind stock back to 14
    rows = await _ledger(batch_id)
    assert [(r.event_type, r.quantity_changed) for r in rows] == [("RECEIVED", 20), ("SOLD", -6), ("SOLD", -5)]
    assert all(r.unit_price == 40.0 and r.source == "test_wms" and r.occurred_at for r in rows)


@pytest.mark.asyncio
async def test_reused_event_id_with_a_different_payload_is_rejected():
    headers, store_id, _, tag = await _workspace()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.post(URL, json=_snapshot(store_id, tag, 20, event_id="same"), headers=headers)
        clash = await client.post(URL, json=_snapshot(store_id, tag, 3, event_id="same"), headers=headers)
    assert clash.status_code == 409


@pytest.mark.asyncio
async def test_older_snapshot_is_ignored():
    headers, store_id, _, tag = await _workspace()
    t0 = datetime(2026, 12, 4, 18, 0)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post(URL, json=_snapshot(store_id, tag, 20, occurred_at=t0.isoformat()),
                                     headers=headers)).json()
        await client.post(URL, json=_snapshot(store_id, tag, 12, occurred_at=(t0 + timedelta(hours=2)).isoformat()),
                          headers=headers)
        late = await client.post(URL, json=_snapshot(store_id, tag, 17, occurred_at=(t0 + timedelta(hours=1)).isoformat()),
                                 headers=headers)
    assert late.json()["status"] == "stale"
    assert late.json()["movement"] is None
    assert await _quantity(created["id"]) == 12
    assert len(await _ledger(created["id"])) == 2


@pytest.mark.asyncio
async def test_write_off_is_recorded_as_such_and_a_contradiction_is_rejected():
    headers, store_id, _, tag = await _workspace()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post(URL, json=_snapshot(store_id, tag, 20), headers=headers)).json()
        wrote_off = await client.post(URL, json=_snapshot(store_id, tag, 15, movement="written_off"), headers=headers)
        contradiction = await client.post(URL, json=_snapshot(store_id, tag, 18, movement="sold"), headers=headers)
    assert wrote_off.json()["movement"] == {"type": "WRITTEN_OFF", "quantity": -5}
    assert contradiction.status_code == 422
    assert await _quantity(created["id"]) == 15


@pytest.mark.asyncio
async def test_same_file_twice_changes_nothing_and_a_bad_row_rolls_back_the_file():
    headers, store_id, org_id, tag = await _workspace()
    rows = [_snapshot(store_id, f"{tag}-{i}", 10 + i) for i in range(3)]
    key = {"Idempotency-Key": f"file-{tag}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(f"{URL}/bulk", json=rows, headers={**headers, **key})
        second = await client.post(f"{URL}/bulk", json=rows, headers={**headers, **key})
        other_file = await client.post(f"{URL}/bulk", json=rows[:1], headers={**headers, **key})
        broken = [_snapshot(store_id, f"{tag}-new", 4), {**_snapshot(store_id, f"{tag}-x", 4), "store_id": 999999}]
        failed = await client.post(f"{URL}/bulk", json=broken, headers=headers)

    assert first.status_code == second.status_code == 200
    assert second.json().get("replayed") is True, second.text
    assert second.json()["synced"] == first.json()["synced"]
    assert other_file.status_code == 409
    assert failed.status_code == 404
    async with AsyncSessionLocal() as db:
        names = [f"Spinach 250g {tag}-{suffix}" for suffix in ("0", "1", "2", "new")]
        counts = dict((await db.execute(
            select(StockLedger.sku_name, func.count()).where(StockLedger.sku_name.in_(names))
            .group_by(StockLedger.sku_name)
        )).all())
        receipts = await db.scalar(select(func.count()).select_from(IngestReceipt)
                                   .where(IngestReceipt.organization_id == org_id))
    assert counts == {names[0]: 1, names[1]: 1, names[2]: 1}  # nothing from the failed file
    assert receipts == 1


@pytest.mark.asyncio
async def test_on_hand_recomputed_from_ledger_matches_the_batch_projection():
    headers, store_id, _, tag = await _workspace()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post(URL, json=_snapshot(store_id, tag, 30), headers=headers)).json()
        for quantity, movement in ((24, None), (26, "received"), (25, "adjusted"), (19, None), (0, "written_off")):
            extra = {"movement": movement} if movement else {}
            await client.post(URL, json=_snapshot(store_id, tag, quantity, **extra), headers=headers)
    async with AsyncSessionLocal() as db:
        on_hand = await stock_ledger.ledger_on_hand(db, [created["id"]])
    assert on_hand[created["id"]] == await _quantity(created["id"]) == 0


def test_classify_defaults_and_rules():
    assert stock_ledger.classify(-3, None, created=False) == "SOLD"
    assert stock_ledger.classify(4, None, created=False) == "RECEIVED"
    assert stock_ledger.classify(-3, "adjusted", created=False) == "ADJUSTED"
    with pytest.raises(stock_ledger.MovementMismatch):
        stock_ledger.classify(2, "written_off", created=False)


@pytest.mark.asyncio
async def test_a_storm_of_identical_snapshots_writes_once_and_answers_every_request():
    """Found by the load test: concurrent first deliveries of one snapshot returned 500s."""
    import asyncio

    headers, store_id, org_id, tag = await _workspace()
    body = _snapshot(store_id, tag, 24, event_id="storm-1", movement="received")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        responses = await asyncio.gather(*[client.post(URL, json=body, headers=headers) for _ in range(12)])
    assert [r.status_code for r in responses] == [200] * 12, [r.text for r in responses if r.status_code != 200][:1]
    ids = {r.json()["id"] for r in responses}
    assert len(ids) == 1
    assert len(await _ledger(ids.pop())) == 1
