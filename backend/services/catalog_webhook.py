"""Outbound catalog price events: payload shape, signing and HTTP delivery.

Nothing here is called from a request handler. The decision loop writes the
event to the transactional outbox (``backend.services.outbox``) in the same
database transaction as the price change, and the outbox worker delivers it
with :func:`build_http_sender`. This keeps the local price and the external
catalog from disagreeing when either side fails.

Signature scheme (receivers should verify it and de-duplicate on event id):

    X-Darkstori-Event-Id:   <uuid>
    X-Darkstori-Timestamp:  <unix seconds>
    X-Darkstori-Signature:  t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + body)>

Signing the timestamp lets a receiver reject replays outside a short window.
"""

import hashlib
import hmac
import json
import time
from typing import Awaitable, Callable, Optional, Tuple

import httpx

from backend.core.config import settings

PRICE_MARKDOWN_EVENT = "catalog.price_markdown.applied"
# 4xx responses mean the receiver rejected the event itself; retrying cannot
# help, except for these "try again later" codes.
RETRYABLE_4XX = {408, 425, 429}

SendResult = Tuple[bool, Optional[int], Optional[str], bool]
Sender = Callable[[object], Awaitable[SendResult]]


def build_price_markdown_payload(*, store, batch, decision_id: int, old_price: float,
                                 new_price: float, discount_rate: float) -> dict:
    return {
        "event_type": PRICE_MARKDOWN_EVENT,
        "organization_id": store.organization_id,
        "store_id": store.id,
        "store_code": getattr(store, "store_code", None),
        "batch_id": batch.id,
        "batch_code": getattr(batch, "qr_code_hash", None),
        "product_name": batch.product_name,
        "decision_id": decision_id,
        "pricing": {
            "previous_price": round(float(old_price), 2),
            "new_price": round(float(new_price), 2),
            "discount_pct": round(float(discount_rate) * 100, 1),
            "currency": "INR",
        },
    }


def canonical_body(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sign(body: bytes, timestamp: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def delivery_configured() -> bool:
    return bool(settings.CATALOG_WEBHOOK_URL and len(settings.CATALOG_WEBHOOK_SECRET) >= 32)


def build_http_sender(url: str, secret: str, timeout_seconds: float = 5.0,
                      client: Optional[httpx.AsyncClient] = None) -> Sender:
    """Return ``send(event) -> (ok, http_status, error, retryable)``."""

    async def send(event) -> SendResult:
        body = canonical_body(event.payload)
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Darkstori-Outbox/1.0",
            "X-Darkstori-Event-Id": event.event_id,
            "X-Darkstori-Event-Type": event.event_type,
            "X-Darkstori-Timestamp": timestamp,
            "X-Darkstori-Signature": sign(body, timestamp, secret),
        }
        try:
            if client is not None:
                resp = await client.post(url, content=body, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=timeout_seconds) as owned:
                    resp = await owned.post(url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            return False, None, f"{type(exc).__name__}: {exc}"[:500], True
        if 200 <= resp.status_code < 300:
            return True, resp.status_code, None, False
        retryable = resp.status_code >= 500 or resp.status_code in RETRYABLE_4XX
        return False, resp.status_code, f"HTTP {resp.status_code}", retryable

    return send
