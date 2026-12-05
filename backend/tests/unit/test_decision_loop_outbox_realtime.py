"""Contracts for the decision-loop state machine, transactional outbox,
optimistic locking and tenant-scoped Socket.IO.

Each integration test below replays a failure the previous design allowed:

* the catalog webhook fired before the database commit, so a failed commit
  left the external catalog with a price the database never recorded;
* two "apply" requests for one recommendation could both succeed;
* two editors of one batch silently overwrote each other;
* any Socket.IO client could connect anonymously and receive every tenant's
  events.
"""

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta

import httpx
import pytest
import socketio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.orm.exc import StaleDataError

import importlib.util
from pathlib import Path

from backend import app as app_module
from backend.api.routes import decision_loop
from backend.app import app
from backend.core.realtime import authenticate_socket, emit_to_tenant, store_room, tenant_room
from backend.core.security import create_access_token, create_refresh_token, verify_token
from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal, get_db, init_db
from backend.database.models.models import (
    DarkStore, MarkdownDecision, Organization, OutboxEvent, ProductBatch,
)
from backend.services import outbox
from backend.services.catalog_webhook import build_http_sender, canonical_body
from backend.services.decisions import InvalidTransition, next_state

_MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "008_decisions_outbox_locking.py"
_spec = importlib.util.spec_from_file_location("migration_008", _MIGRATION)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)
build_decisions_from_audit_rows = _migration.build_decisions_from_audit_rows


@pytest.fixture(autouse=True)
def real_auth_and_clean_tenant():
    saved = app.dependency_overrides.pop(verify_token, None)
    clear_current_tenant_id()
    yield
    clear_current_tenant_id()
    if saved is not None:
        app.dependency_overrides[verify_token] = saved


def _bearer(org_id: int, role: str = "store-gm") -> dict:
    token = create_access_token({"sub": f"user-{org_id}", "role": role, "org_id": org_id})
    return {"Authorization": f"Bearer {token}"}


async def _seed(freshness: float = 0.4, hours_to_expiry: float = 6.0):
    """One organization, one store, one near-expiry batch."""
    await init_db()
    clear_current_tenant_id()
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Org-{tag}")
        db.add(org)
        await db.flush()
        store = DarkStore(platform="own", store_name=f"S-{tag}", city=f"City-{tag}",
                          latitude=18.5, longitude=73.8, organization_id=org.id)
        db.add(store)
        await db.flush()
        batch = ProductBatch(
            store_id=store.id, product_name=f"Paneer-{tag}", category="Dairy",
            quantity=20, base_price=100.0, current_price=100.0, discount_rate=0.0,
            freshness_score=freshness, expiry_time=datetime.utcnow() + timedelta(hours=hours_to_expiry),
        )
        db.add(batch)
        await db.commit()
        return org.id, store.id, store.city, batch.id


async def _queue_item(client, city, org_id, batch_id):
    res = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
    assert res.status_code == 200, res.text
    return next(r for r in res.json()["recommendations"] if r["batch_id"] == batch_id)


async def _count(model, **filters):
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        query = select(func.count(model.id))
        for key, value in filters.items():
            query = query.where(getattr(model, key) == value)
        return await db.scalar(query)


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ── State machine (pure) ─────────────────────────────────────────────────────


@pytest.mark.parametrize("current,action,expected", [
    (None, "apply", "applied"),
    (None, "defer", "deferred"),
    (None, "dismiss", "dismissed"),
    ("deferred", "apply", "applied"),
    ("deferred", "dismiss", "dismissed"),
    ("applied", "record_outcome", "completed"),
])
def test_allowed_transitions(current, action, expected):
    assert next_state(current, action) == expected


@pytest.mark.parametrize("current,action", [
    (None, "record_outcome"),
    ("applied", "apply"),
    ("applied", "dismiss"),
    ("dismissed", "apply"),
    ("completed", "record_outcome"),
    ("completed", "apply"),
])
def test_rejected_transitions(current, action):
    with pytest.raises(InvalidTransition):
        next_state(current, action)


def test_migration_backfill_replays_audit_history():
    rows = [
        ("DECISION_LOOP_FEEDBACK", 1, None, {"recommendation_id": "batch-1-9", "outcome": "deferred"}, None, 5, 7),
        ("DECISION_LOOP_APPLY", 1, 3, json.dumps({"recommendation_id": "batch-1-9", "current_price": 60.0,
                                                  "applied_quantity": 10}), {"current_price": 100.0}, 5, 7),
        ("DECISION_LOOP_OUTCOME", 1, 3, {"recommendation_id": "batch-1-9", "sold_units": 8, "wasted_units": 2,
                                         "remaining_units": 0}, None, 5, 7),
        ("DECISION_LOOP_FEEDBACK", 2, None, {"recommendation_id": "batch-2-9", "outcome": "dismissed"}, None, 5, 7),
        ("DECISION_LOOP_APPLY", 2, None, {"recommendation_id": "batch-2-9"}, None, 5, 7),  # after dismiss: ignored
        ("DECISION_LOOP_APPLY", 3, None, "not json", None, 5, 7),
    ]
    decisions = {d["batch_id"]: d for d in build_decisions_from_audit_rows(rows)}
    assert set(decisions) == {1, 2}
    assert decisions[1]["state"] == "completed"
    assert decisions[1]["price_before"] == 100.0 and decisions[1]["applied_quantity"] == 10
    assert decisions[1]["wasted_units"] == 2 and decisions[1]["organization_id"] == 7
    assert decisions[2]["state"] == "dismissed"


# ── Apply: atomic with its outbox event, safe under concurrency ──────────────


async def test_apply_writes_decision_and_outbox_event_without_calling_out(monkeypatch):
    async def no_network(*args, **kwargs):
        raise AssertionError("the request path must not call the catalog")
    # Any real outbound HTTP (not the in-process ASGI test client) fails the test.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)

    org_id, _, city, batch_id = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_id, batch_id)
        assert item["decision_state"] is None and item["can_apply"]
        res = await client.post(f"/api/v1/decision-loop/{item['id']}/apply",
                                json={"batch_version": item["batch_version"]}, headers=_bearer(org_id))
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["catalog_sync"]["status"] == "pending"
        assert body["batch_version"] == item["batch_version"] + 1

        again = await _queue_item(client, city, org_id, batch_id)
        assert again["decision_state"] == "applied" and again["needs_outcome"]
        assert again["catalog_sync"]["event_id"] == body["catalog_sync"]["event_id"]

    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        decision = await db.scalar(select(MarkdownDecision).where(MarkdownDecision.batch_id == batch_id))
        event = await db.get(OutboxEvent, decision.outbox_event_id)
        assert decision.state == "applied" and decision.organization_id == org_id
        assert event.status == "pending" and event.organization_id == org_id
        assert event.payload["batch_id"] == batch_id
        assert event.payload["pricing"]["new_price"] == body["after"]["current_price"]


async def test_failed_commit_leaves_neither_price_change_nor_outbox_event():
    org_id, _, city, batch_id = await _seed()

    async def failing_commit_db():
        async with AsyncSessionLocal() as session:
            async def boom():
                raise RuntimeError("database went away")
            session.commit = boom
            yield session

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        item = await _queue_item(client, city, org_id, batch_id)
        app.dependency_overrides[get_db] = failing_commit_db
        try:
            res = await client.post(f"/api/v1/decision-loop/{item['id']}/apply", headers=_bearer(org_id))
        finally:
            app.dependency_overrides.pop(get_db, None)
    assert res.status_code == 500
    assert await _count(OutboxEvent, aggregate_type="markdown_decision", organization_id=org_id) == 0
    assert await _count(MarkdownDecision, batch_id=batch_id) == 0
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        assert (await db.get(ProductBatch, batch_id)).current_price == 100.0


async def test_second_apply_is_rejected_by_the_state_machine():
    org_id, _, city, batch_id = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_id, batch_id)
        first = await client.post(f"/api/v1/decision-loop/{item['id']}/apply", headers=_bearer(org_id))
        second = await client.post(f"/api/v1/decision-loop/{item['id']}/apply", headers=_bearer(org_id))
    assert first.status_code == 200
    assert second.status_code == 409
    assert await _count(MarkdownDecision, batch_id=batch_id) == 1


async def test_concurrent_apply_loses_on_the_unique_constraint(monkeypatch):
    """Simulate the race: both requests read "no decision yet" before either commits."""
    org_id, store_id, city, batch_id = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_id, batch_id)
        clear_current_tenant_id()
        async with AsyncSessionLocal() as db:  # the other operator's request commits first
            db.add(MarkdownDecision(organization_id=org_id, store_id=store_id, batch_id=batch_id,
                                    recommendation_key=item["id"], state="dismissed"))
            await db.commit()

        async def stale_read(db, batch_id, recommendation_id):
            return None
        monkeypatch.setattr(decision_loop, "_load_decision", stale_read)
        res = await client.post(f"/api/v1/decision-loop/{item['id']}/apply", headers=_bearer(org_id))
    assert res.status_code == 409
    assert await _count(OutboxEvent, organization_id=org_id) == 0
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        assert (await db.get(ProductBatch, batch_id)).current_price == 100.0


async def test_apply_with_a_stale_batch_version_is_rejected():
    org_id, _, city, batch_id = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_id, batch_id)
        clear_current_tenant_id()
        async with AsyncSessionLocal() as db:  # someone recounts the batch meanwhile
            batch = await db.get(ProductBatch, batch_id)
            batch.quantity = 18
            await db.commit()
        res = await client.post(f"/api/v1/decision-loop/{item['id']}/apply",
                                json={"batch_version": item["batch_version"]}, headers=_bearer(org_id))
    assert res.status_code == 409


async def test_concurrent_batch_edits_raise_instead_of_overwriting():
    _, _, _, batch_id = await _seed()
    clear_current_tenant_id()
    async with AsyncSessionLocal() as first, AsyncSessionLocal() as second:
        a = await first.get(ProductBatch, batch_id)
        b = await second.get(ProductBatch, batch_id)
        a.current_price = 80.0
        await first.commit()
        b.current_price = 70.0
        with pytest.raises(StaleDataError):
            await second.commit()
    async with AsyncSessionLocal() as db:
        assert (await db.get(ProductBatch, batch_id)).current_price == 80.0


async def test_outcome_flow_and_impact_read_the_decision_table():
    org_id, _, city, batch_id = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_id, batch_id)
        url = f"/api/v1/decision-loop/{item['id']}"
        early = await client.post(f"{url}/outcome", json={"sold_units": 20, "wasted_units": 0,
                                                          "remaining_units": 0, "realized_avg_price": 50},
                                  headers=_bearer(org_id))
        assert early.status_code == 409  # not applied yet
        assert (await client.post(f"{url}/apply", headers=_bearer(org_id))).status_code == 200
        wrong = await client.post(f"{url}/outcome", json={"sold_units": 1, "wasted_units": 0,
                                                          "remaining_units": 0, "realized_avg_price": 50},
                                  headers=_bearer(org_id))
        assert wrong.status_code == 422
        ok = await client.post(f"{url}/outcome", json={"sold_units": 15, "wasted_units": 3,
                                                       "remaining_units": 2, "realized_avg_price": 55},
                               headers=_bearer(org_id))
        assert ok.status_code == 200, ok.text
        twice = await client.post(f"{url}/outcome", json={"sold_units": 15, "wasted_units": 3,
                                                          "remaining_units": 2, "realized_avg_price": 55},
                                  headers=_bearer(org_id))
        assert twice.status_code == 409

        impact = (await client.get("/api/v1/decision-loop/impact", headers=_bearer(org_id))).json()
        assert impact["completed_batches"] == 1
        assert impact["wasted_units"] == 3 and impact["reported_waste_pct"] == 15.0

        queue = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
        assert all(r["batch_id"] != batch_id for r in queue.json()["recommendations"])


async def test_dismissed_recommendation_leaves_the_queue_and_cannot_be_applied():
    org_id, _, city, batch_id = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_id, batch_id)
        url = f"/api/v1/decision-loop/{item['id']}"
        res = await client.post(f"{url}/feedback", json={"outcome": "dismissed"}, headers=_bearer(org_id))
        assert res.status_code == 200
        queue = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
        assert all(r["batch_id"] != batch_id for r in queue.json()["recommendations"])
        assert (await client.post(f"{url}/apply", headers=_bearer(org_id))).status_code == 409


async def test_outbox_listing_is_tenant_scoped():
    org_a, _, city, batch_id = await _seed()
    org_b, _, _, _ = await _seed()
    async with _client() as client:
        item = await _queue_item(client, city, org_a, batch_id)
        assert (await client.post(f"/api/v1/decision-loop/{item['id']}/apply",
                                  headers=_bearer(org_a))).status_code == 200
        mine = (await client.get("/api/v1/decision-loop/outbox", headers=_bearer(org_a))).json()
        theirs = (await client.get("/api/v1/decision-loop/outbox", headers=_bearer(org_b))).json()
    assert mine["counts"]["pending"] == 1
    assert theirs["counts"]["pending"] == 0 and theirs["events"] == []


# ── Outbox delivery ──────────────────────────────────────────────────────────


async def _stage_event(org_id=None) -> str:
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        event = outbox.enqueue(db, event_type="test.event", aggregate_type="test", aggregate_id=1,
                               payload={"hello": "world"}, organization_id=org_id)
        await db.commit()
        return event.event_id


async def _event(event_id: str) -> OutboxEvent:
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        return await db.scalar(select(OutboxEvent).where(OutboxEvent.event_id == event_id))


async def _drain_others():
    """Mark any events left by other tests as delivered so counts are exact."""
    async def ok(event):
        return True, 200, None, False
    await outbox.deliver_due_events(AsyncSessionLocal, ok, now=outbox.utcnow() + timedelta(days=1), limit=10_000)


async def test_outbox_delivers_and_retries_with_backoff():
    await init_db()
    await _drain_others()
    event_id = await _stage_event()
    now = outbox.utcnow()

    async def flaky(event):
        return False, 503, "HTTP 503", True
    counts = await outbox.deliver_due_events(AsyncSessionLocal, flaky, now=now)
    assert counts == {"delivered": 0, "retrying": 1, "dead": 0}
    event = await _event(event_id)
    assert event.status == "pending" and event.attempts == 1 and event.last_http_status == 503
    assert event.next_attempt_at == now + timedelta(seconds=outbox.BASE_BACKOFF_SECONDS)

    sent = []

    async def ok(event):
        sent.append(event.event_id)
        return True, 204, None, False
    # Not due yet: nothing is sent.
    assert (await outbox.deliver_due_events(AsyncSessionLocal, ok, now=now))["delivered"] == 0
    later = now + timedelta(seconds=outbox.BASE_BACKOFF_SECONDS)
    assert (await outbox.deliver_due_events(AsyncSessionLocal, ok, now=later))["delivered"] == 1
    assert sent == [event_id]
    event = await _event(event_id)
    assert event.status == "delivered" and event.attempts == 2 and event.last_error is None


async def test_outbox_dead_letters_permanent_failures_and_admin_can_retry():
    await init_db()
    await _drain_others()
    rejected = await _stage_event(org_id=None)
    exhausted = await _stage_event(org_id=None)

    async def reject_first(event):
        if event.event_id == rejected:
            return False, 400, "HTTP 400", False
        return False, None, "ConnectError", True
    now = outbox.utcnow()
    for attempt in range(outbox.MAX_ATTEMPTS):
        await outbox.deliver_due_events(AsyncSessionLocal, reject_first, now=now)
        now += timedelta(seconds=outbox.MAX_BACKOFF_SECONDS)
    assert (await _event(rejected)).status == "dead" and (await _event(rejected)).attempts == 1
    assert (await _event(exhausted)).status == "dead"
    assert (await _event(exhausted)).attempts == outbox.MAX_ATTEMPTS

    admin = {"Authorization": "Bearer " + create_access_token({"sub": "ops", "role": "admin"})}
    async with _client() as client:
        assert (await client.post(f"/api/v1/decision-loop/outbox/{rejected}/retry",
                                  headers=_bearer(0, role="store-gm"))).status_code == 403
        res = await client.post(f"/api/v1/decision-loop/outbox/{rejected}/retry", headers=admin)
        assert res.status_code == 200, res.text
        assert (await client.post(f"/api/v1/decision-loop/outbox/{rejected}/retry",
                                  headers=admin)).status_code == 409
    assert (await _event(rejected)).status == "pending"


def test_backoff_is_exponential_and_capped():
    assert [outbox.backoff_seconds(n) for n in (1, 2, 3)] == [30, 60, 120]
    assert outbox.backoff_seconds(50) == outbox.MAX_BACKOFF_SECONDS


async def test_http_sender_signs_timestamp_and_body():
    seen = {}

    def handler(request: httpx.Request):
        seen["headers"] = request.headers
        seen["body"] = request.content
        return httpx.Response(seen.get("status", 200))

    secret = "s" * 40
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        send = build_http_sender("https://catalog.test/hook", secret, client=client)
        event = OutboxEvent(event_id="evt-1", event_type="catalog.price_markdown.applied",
                            payload={"b": 2, "a": 1})
        assert await send(event) == (True, 200, None, False)
        headers = seen["headers"]
        assert headers["X-Darkstori-Event-Id"] == "evt-1"
        assert seen["body"] == canonical_body({"a": 1, "b": 2})
        timestamp = headers["X-Darkstori-Timestamp"]
        expected = hmac.new(secret.encode(), timestamp.encode() + b"." + seen["body"], hashlib.sha256).hexdigest()
        assert headers["X-Darkstori-Signature"] == f"t={timestamp},v1={expected}"

        seen["status"] = 500
        assert (await send(event))[3] is True    # server error: retry
        seen["status"] = 422
        assert (await send(event))[3] is False   # rejected: do not retry
        seen["status"] = 429
        assert (await send(event))[3] is True    # rate limited: retry


# ── Socket.IO authentication and tenant rooms ────────────────────────────────


def _decode(token: str) -> dict:
    from backend.core.security import decode_token
    return decode_token(token)


def test_socket_authentication_rules():
    access = create_access_token({"sub": "u", "role": "analyst", "org_id": 42})
    refresh, _ = create_refresh_token({"sub": "u", "user_id": 1, "org_id": 42})
    assert authenticate_socket({}, None, _decode) is None
    assert authenticate_socket({}, {"token": "garbage"}, _decode) is None
    assert authenticate_socket({}, {"token": refresh}, _decode) is None
    # Query-string tokens are ignored (they leak into logs).
    assert authenticate_socket({"QUERY_STRING": f"token={access}"}, None, _decode) is None
    assert authenticate_socket({}, {"token": access}, _decode)["tenant"] == 42
    assert authenticate_socket({"HTTP_AUTHORIZATION": f"Bearer {access}"}, None, _decode)["tenant"] == 42
    no_org = create_access_token({"sub": "demo", "role": "analyst"})
    assert authenticate_socket({}, {"token": no_org}, _decode)["tenant"] == 0


class FakeSio:
    def __init__(self):
        self.sessions, self.rooms, self.emitted = {}, {}, []

    async def save_session(self, sid, data):
        self.sessions[sid] = data

    async def get_session(self, sid):
        return self.sessions[sid]

    async def enter_room(self, sid, room):
        self.rooms.setdefault(sid, set()).add(room)

    async def leave_room(self, sid, room):
        self.rooms.get(sid, set()).discard(room)

    async def emit(self, event, data, room=None):
        self.emitted.append((event, room))


async def test_socket_connect_and_store_rooms_are_tenant_bound(monkeypatch):
    fake = FakeSio()
    monkeypatch.setattr(app_module, "sio", fake)
    own_org, own_store, _, _ = await _seed()
    _, other_store, _, _ = await _seed()

    with pytest.raises(socketio.exceptions.ConnectionRefusedError):
        await app_module.connect("anon", {}, None)

    token = create_access_token({"sub": "op", "role": "store-gm", "org_id": own_org})
    await app_module.connect("sid-1", {}, {"token": token})
    assert fake.rooms["sid-1"] == {tenant_room(own_org)}

    assert (await app_module.join_room("sid-1", {"store_id": other_store}))["ok"] is False
    assert (await app_module.join_room("sid-1", {"room": "org:1"}))["ok"] is False  # free-form rooms are gone
    joined = await app_module.join_room("sid-1", {"store_id": own_store})
    assert joined == {"ok": True, "room": store_room(own_org, own_store)}
    assert fake.rooms["sid-1"] == {tenant_room(own_org), store_room(own_org, own_store)}


async def test_server_events_go_to_the_owning_tenant_room_only():
    fake = FakeSio()
    await emit_to_tenant(fake, "db_event", {"x": 1}, 7)
    await emit_to_tenant(fake, "db_event", {"x": 1}, None)
    assert fake.emitted == [("db_event", "org:7"), ("db_event", "org:0")]


def test_postgres_notifications_route_to_the_row_owner():
    """The trigger nests the row under "data"; its owner, not the demo room, gets it."""
    from backend.database.realtime_listener import notification_tenant

    assert notification_tenant({"table": "product_batches", "data": {"organization_id": 7}}) == 7
    assert notification_tenant({"table": "product_batches", "data": {"organization_id": None}}) is None
    assert notification_tenant({"organization_id": 3}) == 3
    assert notification_tenant("not a dict") is None
