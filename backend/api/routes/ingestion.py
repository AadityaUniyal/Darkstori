"""Authenticated ingestion endpoints for operator-owned operational events."""

import asyncio
from datetime import datetime, timezone
import ipaddress
import json
import logging
import socket
import time
from typing import Any, List, Literal, Optional
from urllib.parse import urlparse
import httpx

from fastapi import APIRouter, Depends, HTTPException, Request, Header, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.security import require_roles
from backend.database.connection import get_db
from backend.database.models.models import (
    AuditLog, DarkStore, OrderEvent, Organization, ProductBatch, StockLedger, User,
)
from backend.services import catalog_webhook, inbound_webhook, stock_ledger

logger = logging.getLogger(__name__)
router = APIRouter()


_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".lan")
_BLOCKED_HOSTS = {"localhost", "metadata.google.internal"}


def _is_public_ip(ip: ipaddress._BaseAddress) -> bool:
    """True only for globally routable unicast addresses (no private, loopback, metadata, CGNAT...)."""
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class WebhookTarget(BaseModel):
    """A webhook destination checked against SSRF, pinned to one resolved public address."""
    scheme: Literal["http", "https"]
    hostname: str
    port: int
    path: str
    ip: str

    def request_url(self) -> str:
        host = f"[{self.ip}]" if ":" in self.ip else self.ip
        return f"{self.scheme}://{host}:{self.port}{self.path}"

    def host_header(self) -> str:
        default = 443 if self.scheme == "https" else 80
        return self.hostname if self.port == default else f"{self.hostname}:{self.port}"


def _parse_webhook_url(url: str):
    """Split a URL into (scheme, hostname, port, path), or None when it may not be a webhook target."""
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return None
    hostname = parsed.hostname.lower().strip(".")
    if hostname in _BLOCKED_HOSTS or hostname.endswith(_BLOCKED_HOST_SUFFIXES):
        return None
    port = port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return parsed.scheme, hostname, port, path


def _public_addresses(addresses) -> list[str] | None:
    """The addresses as strings if every one is public; None if any is not (or there are none)."""
    checked = []
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(str(raw).split("%", 1)[0])
        except ValueError:
            return None
        if not _is_public_ip(ip):
            return None
        checked.append(str(ip))
    return checked or None


def _is_safe_webhook_url(url: str) -> bool:
    """Synchronous check used for validation only; delivery goes through :func:`_resolve_webhook_target`."""
    parts = _parse_webhook_url(url)
    if parts is None:
        return False
    try:
        return _public_addresses([ipaddress.ip_address(parts[1])]) is not None
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(parts[1], parts[2], proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False
    return _public_addresses(info[4][0] for info in infos) is not None


async def _resolve_webhook_target(url: str) -> WebhookTarget | None:
    """Resolve the host once, require every address to be public, and pin the request to one of them.

    Connecting to the address that was checked (rather than letting the HTTP
    client resolve the name again) closes the DNS-rebinding gap where a name
    answers with a public address for the check and a private one for the request.
    """
    parts = _parse_webhook_url(url)
    if parts is None:
        return None
    scheme, hostname, port, path = parts
    try:
        addresses = [ipaddress.ip_address(hostname)]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            return None
        addresses = [info[4][0] for info in infos]
    public = _public_addresses(addresses)
    if public is None:
        return None
    return WebhookTarget(scheme=scheme, hostname=hostname, port=port, path=path, ip=public[0])


class OrderEventIn(BaseModel):
    """One OMS/dispatch event. ``source_event_id`` makes retries safe."""

    source: str = Field(min_length=2, max_length=80)
    source_event_id: str = Field(min_length=1, max_length=160)
    store_id: int = Field(gt=0)
    event_type: Literal["created", "packed", "dispatched", "delivered", "cancelled"]
    occurred_at: datetime
    order_value: float | None = Field(default=None, ge=0)
    delivery_mins: float | None = Field(default=None, ge=0)
    delivery_latitude: float | None = Field(default=None, ge=-90, le=90)
    delivery_longitude: float | None = Field(default=None, ge=-180, le=180)
    pincode: str | None = Field(default=None, max_length=10)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source", "source_event_id")
    @classmethod
    def normalize_identifiers(cls, value: str) -> str:
        return value.strip()


class BatchSyncIn(BaseModel):
    """A stock snapshot for one product batch from a WMS, POS or CSV export.

    ``quantity`` is the units on hand now; the ledger records the difference.
    ``event_id`` (the source's own id for this record) makes retries safe and
    ``occurred_at`` lets late or replayed snapshots be ignored. ``movement``
    says what a change was; without it a decrease is treated as a sale.
    """

    source: str = Field(min_length=2, max_length=80, description="Upstream WMS/POS identifier")
    batch_code: str = Field(min_length=1, max_length=100, description="Unique batch SKU or barcode")
    store_id: int = Field(gt=0)
    product_name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=0)
    base_price: float = Field(gt=0)
    current_price: float | None = Field(default=None, gt=0)
    expiry_time: datetime
    freshness_score: float | None = Field(default=1.0, ge=0.0, le=1.0)
    decay_rate_per_hour: float | None = Field(default=0.02, ge=0.0)
    event_id: str | None = Field(default=None, min_length=1, max_length=120)
    occurred_at: datetime | None = None
    movement: Literal["received", "sold", "written_off", "adjusted"] | None = None

    @field_validator("source", "batch_code", "product_name", "category")
    @classmethod
    def normalize_strings(cls, value: str) -> str:
        return value.strip()


# A first delivery of a snapshot can race a duplicate to create its batch.
SNAPSHOT_RACE_ATTEMPTS = 4
INGEST_ROLES = ("admin", "regional_head", "store-gm", "store_gm", "gm")


def _organization_id(payload: dict) -> int:
    raw_org = payload.get("org_id") or payload.get("organization_id")
    if not str(raw_org or "").isdigit() or int(raw_org) <= 0:
        raise HTTPException(status_code=403, detail="An organization-scoped account is required")
    return int(raw_org)


async def _user_id_if_present(db: AsyncSession, payload: dict) -> int | None:
    raw_user_id = payload.get("user_id")
    if not str(raw_user_id or "").isdigit():
        return None
    user_id = int(raw_user_id)
    exists = await db.scalar(select(User.id).where(User.id == user_id))
    return user_id if exists else None


def _valid_request_key(key: str | None) -> str | None:
    if key is None:
        return None
    key = key.strip()
    if not 1 <= len(key) <= 200:
        raise HTTPException(status_code=422, detail="Idempotency-Key must be 1-200 characters")
    return key


@router.post("/orders", status_code=status.HTTP_201_CREATED)
async def ingest_order_event(
    event: OrderEventIn,
    response: Response,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles(*INGEST_ROLES)),
):
    """Persist a source-attributed order event without accepting benchmark data."""
    organization_id = _organization_id(payload)

    store = await db.scalar(
        select(DarkStore).where(DarkStore.id == event.store_id, DarkStore.organization_id == organization_id)
    )
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in this workspace")

    async def find_existing():
        return await db.scalar(
            select(OrderEvent).where(
                OrderEvent.organization_id == organization_id,
                OrderEvent.source == event.source,
                OrderEvent.source_event_id == event.source_event_id,
            )
        )

    existing = await find_existing()
    if existing:
        response.status_code = status.HTTP_200_OK
        return {"id": existing.id, "status": "duplicate", "received_at": existing.received_at}

    record = OrderEvent(organization_id=organization_id, **event.model_dump())
    db.add(record)
    try:
        # The INSERT returns id and received_at; read them before COMMIT expires
        # the instance, instead of a refresh that costs three more round trips.
        await db.flush()
        accepted = {"id": record.id, "status": "accepted", "received_at": record.received_at}
        await db.commit()
    except IntegrityError:
        # A concurrent request inserted the same event between our check and
        # commit; the unique constraint decided, so this one is the duplicate.
        await db.rollback()
        existing = await find_existing()
        response.status_code = status.HTTP_200_OK
        return {"id": existing.id if existing else None, "status": "duplicate",
                "received_at": existing.received_at if existing else None}
    return accepted


def _batch_result(batch: ProductBatch, item: BatchSyncIn, status_: str, now: datetime, moved: StockLedger | None) -> dict:
    hours_left = max(0.0, round((batch.expiry_time - now).total_seconds() / 3600.0, 1))
    return {
        "id": batch.id,
        "batch_code": item.batch_code,
        "status": status_,
        "quantity": batch.quantity,
        "current_price": batch.current_price,
        "hours_to_expiry": hours_left,
        "freshness_score": batch.freshness_score,
        "movement": None if moved is None else {"type": moved.event_type, "quantity": moved.quantity_changed},
        "synced_at": now.isoformat(),
    }


async def _apply_snapshot(
    db: AsyncSession, item: BatchSyncIn, organization_id: int, user_id: int | None, now: datetime,
) -> dict:
    """Apply one snapshot without committing: projection, movement and audit row together."""
    key = digest = None
    if item.event_id:
        key = f"event:{item.event_id}"
        digest = stock_ledger.payload_hash(item.model_dump(mode="json"))
        receipt = await stock_ledger.find_receipt(db, organization_id, item.source, key)
        if receipt:
            return stock_ledger.replay(receipt, digest)

    store = await db.scalar(
        select(DarkStore).where(DarkStore.id == item.store_id, DarkStore.organization_id == organization_id)
    )
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in this workspace")

    occurred_at = stock_ledger.naive_utc(item.occurred_at) or now
    expiry_time = stock_ledger.naive_utc(item.expiry_time)
    resolved_price = item.current_price if item.current_price is not None else item.base_price
    batch = await db.scalar(
        select(ProductBatch).where(
            ProductBatch.store_id == item.store_id,
            ProductBatch.qr_code_hash == item.batch_code,
        )
    )

    moved = None
    previous = None
    if batch is None:
        batch = ProductBatch(
            organization_id=organization_id,
            product_name=item.product_name,
            category=item.category,
            store_id=item.store_id,
            quantity=item.quantity,
            base_price=item.base_price,
            current_price=resolved_price,
            discount_rate=0.0,
            freshness_score=item.freshness_score if item.freshness_score is not None else 1.0,
            arrival_time=occurred_at,
            expiry_time=expiry_time,
            decay_rate_per_hour=item.decay_rate_per_hour or 0.02,
            qr_code_hash=item.batch_code,
            source_updated_at=occurred_at,
        )
        db.add(batch)
        await db.flush()
        if item.quantity:
            moved = stock_ledger.movement(
                batch=batch, organization_id=organization_id, delta=item.quantity,
                event_type=stock_ledger.RECEIVED, source=item.source, occurred_at=occurred_at,
                reason="WMS_INITIAL_RESTOCK",
            )
        status_ = "created"
    elif batch.source_updated_at and item.occurred_at and occurred_at <= batch.source_updated_at:
        # Older than the snapshot already applied: keep the newer state.
        status_ = "stale"
    else:
        previous = {"quantity": batch.quantity, "price": batch.current_price}
        delta = item.quantity - (batch.quantity or 0)
        if delta:
            try:
                event_type = stock_ledger.classify(delta, item.movement, created=False)
            except stock_ledger.MovementMismatch:
                direction = "decrease" if delta < 0 else "increase"
                raise HTTPException(
                    status_code=422,
                    detail=f"{item.batch_code}: the declared movement cannot {direction} stock",
                ) from None
        batch.quantity = item.quantity
        batch.current_price = resolved_price
        batch.expiry_time = expiry_time
        batch.source_updated_at = max(occurred_at, batch.source_updated_at or occurred_at)
        if item.freshness_score is not None:
            batch.freshness_score = item.freshness_score
        if item.decay_rate_per_hour is not None:
            batch.decay_rate_per_hour = item.decay_rate_per_hour
        if delta:
            moved = stock_ledger.movement(
                batch=batch, organization_id=organization_id, delta=delta, event_type=event_type,
                source=item.source, occurred_at=occurred_at, reason="WMS_SYNC_ADJUSTMENT",
            )
        status_ = "updated"

    if moved is not None:
        db.add(moved)
    if status_ != "stale":
        db.add(AuditLog(
            organization_id=organization_id,
            user_id=user_id,
            action="WMS_BATCH_CREATE" if status_ == "created" else "WMS_BATCH_UPDATE",
            target_table="product_batches",
            target_id=batch.id,
            previous_state=previous,
            new_state={"quantity": item.quantity, "price": resolved_price, "source": item.source,
                       "event_id": item.event_id},
        ))
    await db.flush()
    result = _batch_result(batch, item, status_, now, moved)
    if key:
        stock_ledger.record_receipt(db, organization_id, item.source, key, digest, result)
    return result


async def _commit_or_replay(db: AsyncSession, retry):
    """Commit; if a concurrent retry won the unique receipt key, return its stored result."""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        replayed = await retry()
        if replayed is None:
            raise HTTPException(status_code=409, detail="Conflicting concurrent stock update, retry")
        return replayed
    return None


@router.post("/inventory/batches", status_code=status.HTTP_200_OK)
async def sync_inventory_batch(
    item: BatchSyncIn,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles(*INGEST_ROLES)),
):
    """Apply one batch stock snapshot. Retrying with the same ``event_id`` changes nothing."""
    organization_id = _organization_id(payload)
    user_id = await _user_id_if_present(db, payload)

    async def retry():
        if not item.event_id:
            return None
        receipt = await stock_ledger.find_receipt(db, organization_id, item.source, f"event:{item.event_id}")
        if receipt is None:
            return None
        return stock_ledger.replay(receipt, stock_ledger.payload_hash(item.model_dump(mode="json")))

    conflict = HTTPException(status_code=409, detail=f"event_id {item.event_id} was already used for a different payload")
    try:
        for attempt in range(SNAPSHOT_RACE_ATTEMPTS):
            try:
                result = await _apply_snapshot(db, item, organization_id, user_id, datetime.utcnow())
                break
            except IntegrityError:
                # A concurrent delivery created this batch first (unique batch code):
                # answer with its stored result, or apply ours on top of its batch.
                await db.rollback()
                replayed = await retry()
                if replayed is not None:
                    return replayed
                if attempt == SNAPSHOT_RACE_ATTEMPTS - 1:
                    raise HTTPException(status_code=409, detail="Conflicting concurrent stock update, retry")
                await asyncio.sleep(0.02 * (attempt + 1))  # let the winner commit
        if result.get("replayed"):
            return result
        return await _commit_or_replay(db, retry) or result
    except stock_ledger.LedgerConflict as exc:
        raise conflict from exc


@router.post("/inventory/batches/bulk", status_code=status.HTTP_200_OK)
async def sync_inventory_batches_bulk(
    batches: List[BatchSyncIn],
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles(*INGEST_ROLES)),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Apply a file of batch snapshots in one transaction: every row lands or none does.

    Send an ``Idempotency-Key`` (for example a hash of the file) so uploading
    the same file twice returns the first result and writes nothing.
    """
    if len(batches) > 5000:
        raise HTTPException(status_code=413, detail="At most 5000 batches per request")
    organization_id = _organization_id(payload)
    request_key = _valid_request_key(idempotency_key)
    digest = stock_ledger.payload_hash([item.model_dump(mode="json") for item in batches])
    if request_key:
        receipt = await stock_ledger.find_receipt(db, organization_id, "bulk", request_key)
        if receipt:
            try:
                return stock_ledger.replay(receipt, digest)
            except stock_ledger.LedgerConflict as exc:
                raise HTTPException(status_code=409, detail="Idempotency-Key was already used for a different file") from exc

    user_id = await _user_id_if_present(db, payload)
    now = datetime.utcnow()

    async def retry():
        if not request_key:
            return None
        receipt = await stock_ledger.find_receipt(db, organization_id, "bulk", request_key)
        return stock_ledger.replay(receipt, digest) if receipt else None

    results = []
    try:
        for item in batches:
            results.append(await _apply_snapshot(db, item, organization_id, user_id, now))
    except stock_ledger.LedgerConflict:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="An event_id in this file was already used for a different payload",
        ) from None
    except IntegrityError:
        # A concurrent upload created one of these batches first.
        await db.rollback()
        replayed = await retry()
        if replayed is not None:
            return replayed
        raise HTTPException(status_code=409, detail="Conflicting concurrent stock update, retry")
    except HTTPException:
        await db.rollback()
        raise

    summary = {"total": len(results), "synced": results}
    if request_key:
        stock_ledger.record_receipt(db, organization_id, "bulk", request_key, digest, summary)
    return await _commit_or_replay(db, retry) or summary


class WebhookTestIn(BaseModel):
    webhook_url: str = Field(min_length=8, description="Target storefront webhook URL")
    hmac_secret: str = Field(min_length=32, description="Secret key for signing HMAC-SHA256 headers")
    event_type: str = Field(default="inventory.price_update")
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/storefront/webhook/test", status_code=status.HTTP_200_OK)
async def test_storefront_webhook(
    item: WebhookTestIn,
    payload: dict = Depends(require_roles("admin", "regional_head", "store-gm", "store_gm", "gm")),
):
    """Deliver a test webhook payload to consumer storefront (Shopify, WooCommerce, Blinkit, custom app)."""
    now = datetime.now(timezone.utc)
    test_body = {
        "event": item.event_type,
        "timestamp": now.isoformat(),
        "storefront_environment": "production",
        "data": item.payload or {
            "sku": "SKU-AMUL-500ML",
            "name": "Amul Taaza Toned Milk 500ml",
            "base_price": 27.0,
            "current_price": 27.0,
            "discount_pct": 0,
            "freshness_score": 1.0,
            "inventory_available": 142,
            "out_of_stock": False,
        },
    }

    # Signed exactly as real outbox deliveries are (catalog_webhook.sign), so a
    # receiver that verifies this test ping will also verify live price events.
    body = catalog_webhook.canonical_body(test_body)
    raw_json = body.decode("utf-8")
    timestamp = str(int(now.replace(tzinfo=timezone.utc).timestamp()))

    headers = {
        "Content-Type": "application/json",
        "X-Darkstori-Event-Id": f"test-{timestamp}",
        "X-Darkstori-Event-Type": item.event_type,
        "X-Darkstori-Timestamp": timestamp,
        "X-Darkstori-Signature": catalog_webhook.sign(body, timestamp, item.hmac_secret),
    }

    start_time = time.perf_counter()
    status_str = "simulated"
    code = 200
    detail = "Webhook payload signed and verified. Destination test simulated successfully."

    # External HTTP/HTTPS targets are checked against SSRF and pinged at the checked address.
    if item.webhook_url.startswith("http://") or item.webhook_url.startswith("https://"):
        target = await _resolve_webhook_target(item.webhook_url)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid webhook target URL. Target must be a publicly accessible HTTP/HTTPS destination.",
            )
        pinned_headers = {**headers, "Host": target.host_header()}
        extensions = {"sni_hostname": target.hostname} if target.scheme == "https" else {}
        try:
            async with httpx.AsyncClient(timeout=4.0, follow_redirects=False, trust_env=False) as client:
                res = await client.post(
                    target.request_url(), content=raw_json, headers=pinned_headers, extensions=extensions,
                )
                code = res.status_code
                status_str = "delivered" if res.is_success else "http_error"
                detail = f"Received HTTP {code} from storefront endpoint."
        except httpx.TimeoutException:
            status_str = "timeout"
            code = 504
            detail = "Webhook delivery timed out after 4 seconds."
            logger.warning("Webhook delivery timed out for host %s", target.hostname)
        except httpx.HTTPError:
            status_str = "unreachable"
            code = 502
            detail = "Unable to connect to storefront webhook endpoint."
            logger.warning("Webhook HTTP connection error for host %s", target.hostname)
        except Exception:
            status_str = "unreachable"
            code = 500
            detail = "Webhook test delivery failed due to a network connection error."
            logger.exception("Unexpected error during webhook delivery to host %s", target.hostname)

    latency_ms = round((time.perf_counter() - start_time) * 1000.0, 1)

    return {
        "status": status_str,
        "status_code": code,
        "target_url": item.webhook_url,
        "event_type": item.event_type,
        "hmac_signature": headers["X-Darkstori-Signature"],
        "latency_ms": latency_ms,
        "timestamp": now.isoformat(),
        "detail": detail,
        "sample_payload": test_body,
    }


def _signing_status(org: Organization) -> dict:
    rotated = org.inbound_webhook_secret_rotated_at
    return {
        "organization_id": org.id,
        "configured": bool(org.inbound_webhook_secret),
        "rotated_at": rotated.isoformat() if rotated else None,
        "signature": "X-Darkstori-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, \"<t>.<org id>.<raw body>\")>",
        "organization_header": f"X-Darkstori-Organization: {org.id}",
        "tolerance_seconds": inbound_webhook.TOLERANCE_SECONDS,
    }


async def _caller_organization(db: AsyncSession, payload: dict) -> Organization:
    org = await db.get(Organization, _organization_id(payload))
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return org


@router.get("/storefront/webhook/secret")
async def get_inbound_signing_status(
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles("admin")),
):
    """Whether this organization has an inbound signing secret, and how to sign (never the secret itself)."""
    return _signing_status(await _caller_organization(db, payload))


@router.post("/storefront/webhook/secret/rotate")
async def rotate_inbound_signing_secret(
    request: Request,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles("admin")),
):
    """Create or replace this organization's inbound signing secret.

    The new secret is returned once, here; it is stored encrypted and never
    shown again. Deliveries signed with the old secret stop verifying at once.
    """
    org = await _caller_organization(db, payload)
    secret = inbound_webhook.new_secret()
    replaced = bool(org.inbound_webhook_secret)
    org.inbound_webhook_secret = secret
    org.inbound_webhook_secret_rotated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(AuditLog(
        organization_id=org.id,
        user_id=await _user_id_if_present(db, payload),
        action="INBOUND_WEBHOOK_SECRET_ROTATED",
        target_table="organizations",
        target_id=org.id,
        previous_state={"configured": replaced},
        new_state={"configured": True, "rotated_at": org.inbound_webhook_secret_rotated_at.isoformat()},
        ip_address=request.client.host if request.client else None,
    ))
    await db.commit()
    return {**_signing_status(org), "secret": secret,
            "note": "Store this secret now; it is not shown again."}


# In-memory deduplication cache for high-throughput webhook idempotency (fallback / edge cache)
_PROCESSED_WEBHOOK_EVENTS = set()

# ── Inbound Webhook Ingestion Engine (Shopify, Unicommerce, Increff & Custom ERP) ──

@router.post("/storefront/webhook/receive", status_code=status.HTTP_200_OK)
async def receive_inbound_storefront_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_darkstori_signature: Optional[str] = Header(None, alias="X-Darkstori-Signature"),
    x_shopify_hmac_sha256: Optional[str] = Header(None, alias="X-Shopify-Hmac-SHA256"),
    x_darkstori_organization: Optional[int] = Header(None, alias="X-Darkstori-Organization"),
):
    """
    Receives and cryptographically verifies live inbound webhook events from external ERP/Storefronts
    (Shopify, Unicommerce, Increff, custom POS). Validates HMAC-SHA256 signature against registered secrets,
    deduplicates idempotently, updates live order events/inventory records, and logs an immutable AuditLog entry.
    """
    if not x_darkstori_organization or x_darkstori_organization <= 0:
        raise HTTPException(status_code=400, detail="X-Darkstori-Organization is required")

    raw_body = await request.body()
    if not raw_body:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty webhook payload.")

    # 1. Signature: the organization's own secret over timestamp, organization
    # and body (backend/services/inbound_webhook.py), checked before the body
    # is parsed or anything is looked up on the sender's behalf.
    signature_header = x_darkstori_signature or x_shopify_hmac_sha256
    secret = await db.scalar(
        select(Organization.inbound_webhook_secret).where(Organization.id == x_darkstori_organization)
    )
    problem = inbound_webhook.verify(signature_header, secret, x_darkstori_organization, raw_body, time.time())
    if problem is not None and settings.ALLOW_LEGACY_INBOUND_SIGNATURE and \
            inbound_webhook.verify_legacy(signature_header, settings.INBOUND_WEBHOOK_SECRET, raw_body):
        logger.warning("Inbound webhook accepted with the legacy platform-wide signature (org %s)",
                       x_darkstori_organization)
        problem = None
    if problem is not None:
        logger.warning("Inbound webhook rejected for org %s: %s", x_darkstori_organization, problem)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=problem)

    try:
        body_json = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON in webhook body.")

    # This path is exempt from token-based tenant scoping; once the signature
    # is verified, bind the organization so every query and write below is
    # isolated by the same session-level tenant filter as normal requests.
    from backend.core.tenant import set_current_tenant_id
    set_current_tenant_id(x_darkstori_organization)

    raw_event_type = body_json.get("event") or body_json.get("topic") or "created"
    event_type = str(raw_event_type).lower().split(".")[-1]
    if event_type not in {"created", "packed", "dispatched", "delivered", "cancelled"}:
        raise HTTPException(status_code=422, detail="Unsupported order event type")
    source = body_json.get("source") or "storefront_webhook"
    source_event_id = str(body_json.get("id") or body_json.get("order_id") or f"WH-{int(time.time()*1000)}")

    # 2. Extract Event Details
    order_data = body_json.get("data") or body_json
    if not order_data.get("store_id"):
        raise HTTPException(status_code=422, detail="Webhook data must include store_id")
    store_id = int(order_data["store_id"])
    customer_pincode = order_data.get("pincode") or order_data.get("shipping_pincode")
    total_amount = order_data.get("total_amount") or order_data.get("total_price")
    store = await db.scalar(
        select(DarkStore).where(DarkStore.id == store_id, DarkStore.organization_id == x_darkstori_organization)
    )
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in this workspace")

    # 3. Idempotent Deduplication Check
    event_dedup_key = f"{x_darkstori_organization}:{source}:{source_event_id}"
    if event_dedup_key in _PROCESSED_WEBHOOK_EVENTS:
        return {
            "status": "duplicate_ignored",
            "message": f"Webhook event {source_event_id} already ingested.",
            "source_event_id": source_event_id,
            "event_type": event_type
        }

    existing_event = None
    try:
        if hasattr(db, "scalar"):
            existing_event = await db.scalar(
                select(OrderEvent).where(
                    OrderEvent.organization_id == x_darkstori_organization,
                    OrderEvent.source == source,
                    OrderEvent.source_event_id == source_event_id,
                )
            )
        elif hasattr(db, "execute"):
            res = await db.execute(
                select(OrderEvent).where(
                    OrderEvent.organization_id == x_darkstori_organization,
                    OrderEvent.source == source,
                    OrderEvent.source_event_id == source_event_id,
                )
            )
            existing_event = res.scalar_one_or_none() if hasattr(res, "scalar_one_or_none") else None
    except Exception as db_err:
        logger.debug("Idempotent check skipped: %s", db_err)

    if existing_event:
        _PROCESSED_WEBHOOK_EVENTS.add(event_dedup_key)
        return {
            "status": "duplicate_ignored",
            "message": f"Webhook event {source_event_id} already ingested.",
            "source_event_id": source_event_id,
            "event_type": event_type
        }

    # 4. Insert Ingested Order Record
    new_event = OrderEvent(
        organization_id=x_darkstori_organization,
        store_id=store_id,
        source=source,
        source_event_id=source_event_id,
        event_type=event_type,
        occurred_at=datetime.now(timezone.utc),
        order_value=float(total_amount) if total_amount is not None else None,
        pincode=customer_pincode,
        payload=body_json,
    )
    db.add(new_event)
    await db.flush()

    # 5. Commit Audit Log Entry
    audit = AuditLog(
        organization_id=x_darkstori_organization,
        user_id=None,
        action="INBOUND_WEBHOOK_INGESTED",
        target_table="order_events",
        target_id=new_event.id,
        new_state={
            "source": source,
            "event_type": event_type,
            "store_id": store_id,
            "order_value": float(total_amount) if total_amount is not None else None,
            "pincode": customer_pincode
        },
        ip_address=request.client.host if request.client else "127.0.0.1"
    )
    db.add(audit)
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent delivery of the same event won the unique constraint
        # (organization_id, source, source_event_id): that is a duplicate, not
        # a server error.
        await db.rollback()
        _PROCESSED_WEBHOOK_EVENTS.add(event_dedup_key)
        return {
            "status": "duplicate_ignored",
            "message": f"Webhook event {source_event_id} already ingested.",
            "source_event_id": source_event_id,
            "event_type": event_type,
        }

    # Only cache after the event is durably stored: caching first meant a
    # failed insert turned every retry into "duplicate_ignored" and lost the
    # order. The database constraint remains the source of truth.
    if len(_PROCESSED_WEBHOOK_EVENTS) > 10000:
        _PROCESSED_WEBHOOK_EVENTS.clear()
    _PROCESSED_WEBHOOK_EVENTS.add(event_dedup_key)

    logger.info("Successfully processed inbound storefront webhook: %s (%s)", event_type, source_event_id)

    return {
        "status": "success",
        "action": "ingested",
        "event_type": event_type,
        "source": source,
        "source_event_id": source_event_id,
        "store_id": store_id,
        "audit_logged": True,
        "verified_hmac": bool(signature_header),
        "timestamp": datetime.now(timezone.utc).isoformat()
    }
