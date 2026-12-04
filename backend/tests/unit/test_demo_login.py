"""Demo login: only fixture accounts, never a real user's."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import app
from backend.core.config import settings
from backend.core.security import hash_password
from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import Organization, User

URL = "/api/v1/auth/demo-login"


@pytest.fixture(autouse=True)
def demo_enabled(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_DEMO_LOGIN", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "testing")
    clear_current_tenant_id()


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _real_user(*, with_org: bool) -> str:
    await init_db()
    clear_current_tenant_id()
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        org_id = None
        if with_org:
            org = Organization(name=f"Real-{tag}")
            db.add(org)
            await db.flush()
            org_id = org.id
        email = f"ops-{tag}@example.com" if with_org else f"ops-{tag}@darkstor.demo"
        db.add(User(email=email, username=f"ops-{tag}", full_name="Real", role="admin", is_active=True,
                    hashed_password=hash_password("Correct-Horse-1"), organization_id=org_id))
        await db.commit()
        return email


@pytest.mark.asyncio
async def test_persona_login_works():
    await init_db()
    async with _client() as client:
        response = await client.post(URL, json={"persona_id": f"gm-{uuid.uuid4().hex[:6]}", "role": "store-gm"})
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]


@pytest.mark.asyncio
async def test_cannot_impersonate_real_user_by_email():
    email = await _real_user(with_org=True)
    async with _client() as client:
        response = await client.post(URL, json={"email": email, "role": "store-gm"})
    assert response.status_code == 422
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        user = (await db.execute(User.__table__.select().where(User.email == email))).first()
    assert user.role == "admin"  # not re-roled


@pytest.mark.asyncio
async def test_demo_domain_user_in_an_organization_is_refused():
    email = await _real_user(with_org=False)
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Org-{uuid.uuid4().hex[:6]}")
        db.add(org)
        await db.flush()
        user = (await db.execute(User.__table__.select().where(User.email == email))).first()
        await db.execute(User.__table__.update().where(User.id == user.id).values(organization_id=org.id))
        await db.commit()
    async with _client() as client:
        response = await client.post(URL, json={"email": email, "role": "store-gm"})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_trick_domains_are_refused():
    await init_db()
    async with _client() as client:
        for email in ("x@darkstor.demo.evil.com", "a@b.com@darkstor.demo"):
            response = await client.post(URL, json={"email": email})
            assert response.status_code == 422, email
