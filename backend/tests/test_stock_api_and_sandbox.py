"""Stock read API, the shared public sandbox and who may add stores."""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app import app
from backend.core.config import settings
from backend.core.security import create_access_token
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, Organization, User
from backend.pipelines.seed_decision_sandbox import seed

BATCHES = "/api/v1/ingestion/inventory/batches"
EXPIRY = (datetime.utcnow() + timedelta(hours=10)).replace(microsecond=0).isoformat()


async def _org_workspace(city: str):
    await init_db()
    tag = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Stock Org {tag}", subscription_tier="Enterprise")
        db.add(org)
        await db.flush()
        user = User(email=f"stock_{tag}@example.com", username=f"stock_{tag}", hashed_password="x",
                    full_name="Stock Tester", role="store-gm", organization_id=org.id)
        store = DarkStore(store_name=f"Stock Store {tag}", store_code=f"STK-{tag}", city=city,
                          latitude=28.6, longitude=77.2, platform="Darkstori", organization_id=org.id, is_active=True)
        db.add_all([user, store])
        await db.commit()
        token = create_access_token({"sub": str(user.id), "user_id": user.id, "role": "store-gm",
                                     "org_id": org.id, "organization_id": org.id})
        return {"Authorization": f"Bearer {token}"}, store.id, tag


def _row(store_id: int, tag: str, quantity: int, **extra) -> dict:
    return {"source": "test_wms", "batch_code": f"CURD-{tag}", "store_id": store_id,
            "product_name": f"Curd 400g {tag}", "category": "Dairy", "quantity": quantity,
            "base_price": 50.0, "expiry_time": EXPIRY, "freshness_score": 0.6, **extra}


@pytest.mark.asyncio
async def test_stock_lists_batches_with_ledger_balance_and_movement_history():
    city = f"Ledgerpur-{uuid4().hex[:6]}"
    headers, store_id, tag = await _org_workspace(city)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post(BATCHES, json=_row(store_id, tag, 12), headers=headers)).json()
        await client.post(BATCHES, json=_row(store_id, tag, 9), headers=headers)
        await client.post(BATCHES, json=_row(store_id, tag, 7, movement="written_off"), headers=headers)
        listing = await client.get("/api/v1/stock", params={"city": city}, headers=headers)
        history = await client.get(f"/api/v1/stock/{created['id']}/movements", headers=headers)
        other_headers, _, _ = await _org_workspace(city)
        foreign = await client.get(f"/api/v1/stock/{created['id']}/movements", headers=other_headers)
        foreign_list = await client.get("/api/v1/stock", params={"city": city}, headers=other_headers)

    assert listing.status_code == 200
    body = listing.json()
    assert body["summary"] == {"batches": 1, "units": 7, "value": 350.0, "expiring_24h": 1, "out_of_sync": 0}
    batch = body["batches"][0]
    assert batch["quantity"] == batch["ledger_quantity"] == 7 and batch["in_sync"] is True
    moves = history.json()["movements"]
    assert [(m["type"], m["quantity"], m["balance_after"]) for m in moves] == [
        ("WRITTEN_OFF", -2, 7), ("SOLD", -3, 9), ("RECEIVED", 12, 12)]
    assert foreign.status_code == 404
    assert foreign_list.json()["batches"] == []


@pytest.mark.asyncio
async def test_sandbox_seed_ledger_balances_every_batch():
    await seed()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        token = create_access_token({"sub": "0", "role": "store-gm"})
        listing = (await client.get("/api/v1/stock", headers={"Authorization": f"Bearer {token}"})).json()
    sandbox = [b for b in listing["batches"] if b["store_name"].startswith("Sandbox")]
    assert sandbox and all(b["in_sync"] for b in sandbox)


@pytest.mark.asyncio
async def test_public_sandbox_signs_in_one_fixed_persona(monkeypatch):
    await init_db()
    monkeypatch.setattr(settings, "ALLOW_DEMO_LOGIN", False)
    monkeypatch.setattr(settings, "PUBLIC_SANDBOX", True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post("/api/v1/auth/demo-login", json={"role": "admin", "email": "boss@darkstor.demo"})
        second = await client.post("/api/v1/auth/demo-login", json={"role": "store-gm"})
        token = first.json()["access_token"]
        queue = await client.get("/api/v1/decision-loop/", params={"city": "Bangalore"},
                                 headers={"Authorization": f"Bearer {token}"})
        add_store = await client.post("/api/v1/stores", headers={"Authorization": f"Bearer {token}"}, json={
            "platform": "x", "store_name": "Graffiti", "city": "Bangalore", "pincode": None, "latitude": 1, "longitude": 1})
    assert first.status_code == second.status_code == 200
    async with AsyncSessionLocal() as db:
        users = (await db.scalars(select(User).where(User.email.like("%@darkstor.demo")))).all()
    personas = {u.email: u.role for u in users}
    assert personas.get("sandbox@darkstor.demo") == "store-gm"
    assert "boss@darkstor.demo" not in personas  # requested email and role were ignored
    assert queue.status_code == 200 and len(queue.json()) > 0  # sample stores were seeded on demand
    assert add_store.status_code == 403  # visitors cannot change the shared sandbox


@pytest.mark.asyncio
async def test_demo_login_stays_closed_when_neither_flag_is_set(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_DEMO_LOGIN", False)
    monkeypatch.setattr(settings, "PUBLIC_SANDBOX", False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/v1/auth/demo-login", json={"role": "store-gm"})
    assert res.status_code == 404
