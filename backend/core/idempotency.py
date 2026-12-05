"""Idempotency-Key handling for mutation requests.

A client that retries a POST/PUT/PATCH/DELETE with the same
``Idempotency-Key`` header gets the first request's response, and the handler
runs once:

1. The key is scoped to the caller's tenant, method and path
   (:func:`scoped_key_hash`), so another tenant cannot replay it.
2. A completed 2xx response is stored for ``DEFAULT_IDEMPOTENCY_TTL`` with a
   fingerprint of the request (method, path, body). A retry with the same
   fingerprint replays it; the same key with a different body is rejected
   with 422 instead of silently returning another request's result.
3. Only one request per key may run: the lock is a single atomic
   ``SET NX EX`` (``cache.set_nx``), released compare-and-delete by its owner
   so a slow request cannot release a lock that expired and was re-taken.
4. A concurrent duplicate waits up to ``WAIT_SECONDS`` for the first one's
   response and replays it; if the first is still running it gets 409 with
   ``Retry-After``. It never runs the handler.

With Redis connected the lock and the stored responses are shared by every
worker and instance. Without Redis they are per-process, which still covers
retries to the same worker; ``tests/unit/test_idempotency_redis.py`` checks
the shared case against a real Redis across two app instances.

Routes that keep durable, payload-checked receipts in the database
(``SELF_IDEMPOTENT_PATHS``) skip this layer. Applying a markdown is also
protected by the ``(batch_id, recommendation_key)`` unique constraint, so a
duplicate that got past this layer would still get 409 from the database.
"""

import asyncio
import hashlib
import json
import logging
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from backend.core.cache import cache

logger = logging.getLogger(__name__)

MUTATION_METHODS = {"POST", "PUT", "DELETE", "PATCH"}
DEFAULT_IDEMPOTENCY_TTL = 3600   # seconds a completed response is replayed
LOCK_TTL = 60                    # longest a request may hold the key
WAIT_SECONDS = 5.0               # how long a duplicate waits for the first response
POLL_SECONDS = 0.05

# Routes that keep their own durable receipts in the database (keyed, with a
# payload hash, never expiring). The cache here would answer their retries
# first, without checking that the payload matches, so they skip it.
SELF_IDEMPOTENT_PATHS = frozenset({
    "/api/v1/ingestion/inventory/batches",
    "/api/v1/ingestion/inventory/batches/bulk",
})


def scoped_key_hash(request: Request, key: str) -> str:
    """Hash an Idempotency-Key together with the caller's tenant and route.

    A bare client key let a different tenant replay the same key and receive
    this tenant's cached response body. The tenant context is set by the
    tenant-scoping middleware, which runs outside this middleware.
    """
    from backend.core.tenant import get_current_tenant_id

    scope = f"{get_current_tenant_id()}|{request.method}|{request.url.path}|{key}"
    return hashlib.sha256(scope.encode("utf-8")).hexdigest()


def _fingerprint(request: Request, body: bytes) -> str:
    return hashlib.sha256(request.method.encode() + b"|" + request.url.path.encode() + b"|" + body).hexdigest()


def _replay(stored: dict) -> Response:
    headers = dict(stored.get("headers", {}))
    headers["X-Cache"] = "HIT-IDEMPOTENT"
    return Response(
        content=stored.get("body", "").encode("utf-8"),
        status_code=stored.get("status_code", 200),
        headers=headers,
        media_type=stored.get("media_type", "application/json"),
    )


def _mismatch() -> Response:
    return JSONResponse(status_code=422, content={
        "detail": "This Idempotency-Key was already used with a different request body; use a new key",
    })


async def _stored(store, cache_key: str) -> dict | None:
    try:
        raw = await store.get(cache_key)
        return json.loads(raw) if raw else None
    except Exception as err:  # a cache outage must not fail the request
        logger.warning("Idempotency cache read failed: %s", err)
        return None


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """Run a mutation once per Idempotency-Key and replay its response to retries."""

    def __init__(self, app, store=None):
        super().__init__(app)
        self.store = store or cache   # tests pass their own FeatureCache

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method not in MUTATION_METHODS or request.url.path.rstrip("/") in SELF_IDEMPOTENT_PATHS:
            return await call_next(request)
        key = (request.headers.get("Idempotency-Key") or "").strip()
        if not key:
            return await call_next(request)

        key_hash = scoped_key_hash(request, key)
        cache_key, lock_key = f"idempotency:{key_hash}", f"idempotency_lock:{key_hash}"
        fingerprint = _fingerprint(request, await request.body())

        stored = await _stored(self.store, cache_key)
        if stored is not None:
            return _replay(stored) if stored.get("fingerprint") == fingerprint else _mismatch()

        token = uuid.uuid4().hex
        try:
            acquired = await self.store.set_nx(lock_key, token, LOCK_TTL)
        except Exception as err:
            logger.warning("Idempotency lock failed (running without it): %s", err)
            acquired, token = True, None

        if not acquired:
            # Another request with this key is running: wait for its response.
            waited = 0.0
            while waited < WAIT_SECONDS:
                await asyncio.sleep(POLL_SECONDS)
                waited += POLL_SECONDS
                stored = await _stored(self.store, cache_key)
                if stored is not None:
                    return _replay(stored) if stored.get("fingerprint") == fingerprint else _mismatch()
            return JSONResponse(
                status_code=409,
                headers={"Retry-After": "1"},
                content={"detail": "A request with this Idempotency-Key is still being processed; retry shortly"},
            )

        try:
            # The first request may have finished between our read and taking the lock.
            stored = await _stored(self.store, cache_key)
            if stored is not None:
                return _replay(stored) if stored.get("fingerprint") == fingerprint else _mismatch()

            response = await call_next(request)
            body = b"".join([chunk async for chunk in response.body_iterator])
            if 200 <= response.status_code < 300:
                headers = {k: v for k, v in response.headers.items()
                           if k.lower() not in ("content-length", "content-encoding", "transfer-encoding")}
                try:
                    await self.store.set(cache_key, json.dumps({
                        "fingerprint": fingerprint,
                        "status_code": response.status_code,
                        "media_type": response.media_type or "application/json",
                        "headers": headers,
                        "body": body.decode("utf-8", errors="replace"),
                    }), ttl=DEFAULT_IDEMPOTENCY_TTL)
                except Exception as err:
                    logger.warning("Idempotency cache write failed: %s", err)
            return Response(content=body, status_code=response.status_code, headers=dict(response.headers),
                            media_type=response.media_type)
        finally:
            if token is not None:
                try:
                    await self.store.delete_if(lock_key, token)
                except Exception:
                    pass
