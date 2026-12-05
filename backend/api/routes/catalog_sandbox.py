"""A stand-in storefront catalog for the public sandbox.

In a real deployment the outbox delivers applied markdown prices to the
retailer's catalog service. The public sandbox has no such service, so this
endpoint plays its part: it verifies the delivery exactly as a real receiver
should (HMAC over "<timestamp>.<body>", a five-minute replay window, de-duplication
on the event id) and acknowledges it. The outbox row then moves to
``delivered`` with the receiver's HTTP status, which the app shows.

It is mounted only when ``PUBLIC_SANDBOX`` is on and does not touch the database.
"""

import hashlib
import hmac
import json
import time
from collections import OrderedDict

from fastapi import APIRouter, Header, HTTPException, Request

from backend.core.config import settings

router = APIRouter()
REPLAY_WINDOW_SECONDS = 300
_SEEN: "OrderedDict[str, float]" = OrderedDict()
_SEEN_LIMIT = 5000


def _parse_signature(header: str) -> tuple[str, str]:
    parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
    if "t" not in parts or "v1" not in parts:
        raise HTTPException(status_code=401, detail="Malformed signature header")
    return parts["t"], parts["v1"]


@router.post("/receive")
async def receive_price_event(
    request: Request,
    x_darkstori_event_id: str = Header(..., alias="X-Darkstori-Event-Id"),
    x_darkstori_signature: str = Header(..., alias="X-Darkstori-Signature"),
):
    secret = settings.CATALOG_WEBHOOK_SECRET
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Sandbox catalog is not configured")
    body = await request.body()
    timestamp, received = _parse_signature(x_darkstori_signature)
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > REPLAY_WINDOW_SECONDS:
        raise HTTPException(status_code=401, detail="Signature timestamp outside the replay window")
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise HTTPException(status_code=401, detail="Invalid signature")

    if x_darkstori_event_id in _SEEN:
        return {"status": "duplicate", "event_id": x_darkstori_event_id}
    try:
        event = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Body is not JSON")
    _SEEN[x_darkstori_event_id] = time.time()
    while len(_SEEN) > _SEEN_LIMIT:
        _SEEN.popitem(last=False)
    pricing = event.get("pricing") or {}
    return {
        "status": "accepted",
        "event_id": x_darkstori_event_id,
        "catalog": "darkstori-sandbox-catalog",
        "product_name": event.get("product_name"),
        "new_price": pricing.get("new_price"),
    }
