"""Signatures for inbound webhooks (storefront and ERP order events).

Every organization has its own signing secret (``organizations.inbound_webhook_secret``,
encrypted at rest, rotated by an admin). A sender signs each delivery::

    X-Darkstori-Organization: <org id>
    X-Darkstori-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<org id>.<raw body>")>

The signature covers the organization and the timestamp as well as the body,
so a valid request for one workspace cannot be pointed at another by editing
the header, and a captured request stops verifying ``TOLERANCE_SECONDS``
after it was signed. Within that window a replay carries the same event id,
which the receiver deduplicates by its ``(organization, source, event id)``
unique constraint.

The earlier scheme (one platform-wide secret over the body alone, hex or
base64) is accepted only when ``ALLOW_LEGACY_INBOUND_SIGNATURE`` is set, for
senders that cannot sign the new string yet.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

TOLERANCE_SECONDS = 300
SECRET_BYTES = 32


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(SECRET_BYTES)


def _digest(secret: str, timestamp: str, organization_id: int, body: bytes) -> str:
    message = f"{timestamp}.{organization_id}.".encode("ascii") + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def sign(secret: str, timestamp: int, organization_id: int, body: bytes) -> str:
    """The ``X-Darkstori-Signature`` value for one delivery."""
    return f"t={int(timestamp)},v1={_digest(secret, str(int(timestamp)), organization_id, body)}"


def _parse(header: str) -> tuple[str | None, list[str]]:
    timestamp, signatures = None, []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            timestamp = value
        elif key == "v1" and value:
            signatures.append(value)   # several v1 values are allowed while a secret is being rotated
    return timestamp, signatures


def verify(header: str | None, secret: str | None, organization_id: int, body: bytes, now: float) -> str | None:
    """None if the signature is valid now; otherwise why it is not."""
    if not header:
        return "Missing webhook signature"
    if not secret:
        return "Invalid webhook signature"   # no secret: fail closed, without saying whether the org exists
    timestamp, signatures = _parse(header)
    if timestamp is None or not timestamp.isdigit() or not signatures:
        return "Malformed webhook signature: expected t=<unix seconds>,v1=<hex HMAC>"
    if abs(now - int(timestamp)) > TOLERANCE_SECONDS:
        return "Webhook signature timestamp is outside the 5-minute window"
    expected = _digest(secret, timestamp, organization_id, body)
    if not any(hmac.compare_digest(expected, candidate) for candidate in signatures):
        return "Invalid webhook signature"
    return None


def verify_legacy(header: str | None, platform_secret: str, body: bytes) -> bool:
    """The old body-only HMAC with the platform secret (hex, ``sha256=`` hex or base64)."""
    if not header or len(platform_secret) < 32:
        return False
    mac = hmac.new(platform_secret.encode("utf-8"), body, hashlib.sha256)
    candidate = header.replace("sha256=", "").strip()
    return hmac.compare_digest(candidate, mac.hexdigest()) or \
        hmac.compare_digest(candidate, base64.b64encode(mac.digest()).decode("ascii"))
