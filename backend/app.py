"""Darkstori API application entry point."""

import os
from backend.api.routes import auth, catalog_sandbox, decision_loop, evidence, ingestion, stock, stores
import asyncio
import socketio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy import select, text
from sqlalchemy.orm.exc import StaleDataError

from backend.core.config import settings  # noqa: E402
from backend.core.logger import logger  # noqa: E402
from backend.core.metrics import get_metrics, MetricsMiddleware  # noqa: E402
from backend.core.cache import cache as redis_cache  # noqa: E402
from backend.core.rate_limiter import rate_limit_dependency  # noqa: E402

from backend.database.connection import close_db, init_db  # noqa: E402


# Lifespan context manager for startup/shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events."""
    # Startup
    logger.info("Starting Darkstori markdown decision API...")
    heartbeat_task = None
    listener_task = None
    outbox_task = None

    # Validate production configuration
    if settings.ENVIRONMENT == "production":
        if settings.DEBUG:
            raise RuntimeError(
                "CRITICAL: DEBUG=True is not allowed in production! Set DEBUG=False in .env"
            )
        logger.info("Production configuration validated")

    # Initialize database
    await init_db()
    logger.info("Database connected")

    # Fresh development database: load the decision-loop sandbox (two clearly
    # labelled "Sandbox" stores with near-expiry batches and stock history).
    if settings.ENVIRONMENT == "development" and settings.SEED_DEMO_DATA:
        try:
            from backend.database.connection import AsyncSessionLocal
            from backend.database.models.models import DarkStore
            async with AsyncSessionLocal() as init_session:
                has_stores = (await init_session.execute(select(DarkStore.id).limit(1))).first()
            if not has_stores:
                from backend.pipelines.seed_decision_sandbox import seed as seed_sandbox
                logger.info("Fresh database detected; seeding the decision-loop sandbox")
                logger.info("Sandbox seeded: %s", await seed_sandbox())
        except Exception as seed_err:
            logger.warning(f"Sandbox seed skipped: {seed_err}")

    is_serverless = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))

    if not is_serverless:
        # Forward PostgreSQL change notifications (batches, stock, stores) to
        # tenant rooms. SQLite has no NOTIFY, so development runs without it.
        from backend.database.connection import engine
        if engine.dialect.name == "postgresql":
            from backend.database.realtime_listener import start_realtime_listener
            listener_task = asyncio.create_task(start_realtime_listener(sio))
            logger.info("Database listener background task spawned")

        # Initialize cache layer
        await redis_cache.init()
        logger.info("Cache layer ready")

        # Start WebSocket heartbeat
        async def websocket_heartbeat():
            while True:
                try:
                    await sio.emit('heartbeat', {'ts': asyncio.get_event_loop().time()})
                    await asyncio.sleep(25)
                except asyncio.CancelledError:
                    break
                except Exception:
                    await asyncio.sleep(25)
        
        heartbeat_task = asyncio.create_task(websocket_heartbeat())
        logger.info("WebSocket heartbeat task spawned")

        # Deliver transactional-outbox events (catalog price updates)
        from backend.services.catalog_webhook import build_http_sender, delivery_configured
        if delivery_configured():
            from backend.database.connection import AsyncSessionLocal
            from backend.services.outbox import run_outbox_worker
            outbox_task = asyncio.create_task(run_outbox_worker(
                AsyncSessionLocal,
                build_http_sender(settings.CATALOG_WEBHOOK_URL, settings.CATALOG_WEBHOOK_SECRET),
            ))
            logger.info("Outbox delivery worker spawned")
        else:
            logger.info("Outbox delivery off: CATALOG_WEBHOOK_URL / CATALOG_WEBHOOK_SECRET not set; events stay pending")
    else:
        logger.info("Serverless environment detected: skipping persistent background loops")

    logger.info("Darkstori API ready — configured markets: %s", len(settings.FOCUS_CITIES))

    yield

    # Shutdown
    logger.info("Shutting down Darkstori API...")

    if heartbeat_task:
        logger.info("Cancelling WebSocket heartbeat task...")
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            logger.info("WebSocket heartbeat task cancelled cleanly")

    if outbox_task:
        outbox_task.cancel()
        try:
            await outbox_task
        except asyncio.CancelledError:
            logger.info("Outbox worker cancelled cleanly")

    if listener_task:
        logger.info("Cancelling database listener task...")
        listener_task.cancel()
        try:
            await listener_task
        except asyncio.CancelledError:
            logger.info("Database listener task cancelled cleanly")

    await redis_cache.close()
    logger.info("Cache layer closed")

    await close_db()
    logger.info("Database disconnected")


# Initialize FastAPI app
app = FastAPI(
    title="Darkstori — Expiry Markdown Decisions",
    description=(
        "Nightly expiry-markdown loop for dark-store managers: near-expiry batches, "
        "a suggested price per store policy, apply/dismiss with an outbox to the "
        "storefront, recorded outcomes and measured impact."
    ),
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url="/api/redoc",
    lifespan=lifespan,
)

from backend.core.idempotency import IdempotencyMiddleware  # noqa: E402

# Metrics middleware (add early to time the whole request)
app.add_middleware(MetricsMiddleware)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Idempotency middleware for mutation endpoints (added first so it processes before GZip compression)
app.add_middleware(IdempotencyMiddleware)

# GZip compression
app.add_middleware(GZipMiddleware, minimum_size=1000)


# Multi-tenancy organization scoping middleware
@app.middleware("http")
async def tenant_scoping_middleware(request, call_next):
    from backend.core.tenant import (
        clear_current_tenant_id,
        resolve_request_tenant,
        set_current_tenant_id,
    )
    from backend.core.security import decode_token

    # Fail closed: anonymous or invalid-token requests only ever see the
    # unassigned demo workspace, never every organization's rows.
    tenant_id = resolve_request_tenant(
        request.url.path, request.headers.get("Authorization"), decode_token
    )
    set_current_tenant_id(tenant_id)
    try:
        response = await call_next(request)
    finally:
        clear_current_tenant_id()
    return response


# Initialize Socket.io server (configured with CORS allowed origins and mounted after middleware)
sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=settings.ALLOWED_ORIGINS)
app.mount("/socket.io", socketio.ASGIApp(sio))

# Socket.IO event handlers: authenticated, tenant-scoped rooms only
# (see backend/core/realtime.py).
@sio.event
async def connect(sid, environ, auth=None):
    """Accept only connections with a valid access token; join the tenant room."""
    from backend.core.realtime import authenticate_socket, tenant_room
    from backend.core.security import decode_token

    identity = authenticate_socket(environ, auth, decode_token)
    if identity is None:
        raise socketio.exceptions.ConnectionRefusedError("authentication required")
    await sio.save_session(sid, identity)
    await sio.enter_room(sid, tenant_room(identity["tenant"]))
    logger.info(f"[WebSocket] Client {sid} connected to {tenant_room(identity['tenant'])}")


@sio.event
async def disconnect(sid, *args):
    """Handle WebSocket disconnection."""
    logger.info(f"[WebSocket] Client disconnected: {sid}")


async def _owned_store_room(sid, data):
    """Resolve {"store_id": n} to a room the caller's organization owns, else None."""
    from backend.core.realtime import store_room
    from backend.database.connection import AsyncSessionLocal
    from backend.database.models.models import DarkStore

    store_id = data.get("store_id") if isinstance(data, dict) else None
    if not isinstance(store_id, int) or isinstance(store_id, bool):
        return None
    identity = await sio.get_session(sid)
    async with AsyncSessionLocal() as db:
        found = (await db.execute(
            select(DarkStore.id, DarkStore.organization_id).where(DarkStore.id == store_id)
        )).first()
    if found is None or (found.organization_id or 0) != identity["tenant"]:
        return None
    return store_room(found.organization_id, store_id)


@sio.event
async def join_room(sid, data):
    """Join a store room ({"store_id": n}) if the caller's organization owns the store."""
    room = await _owned_store_room(sid, data)
    if room is None:
        return {"ok": False, "error": "store not found"}
    await sio.enter_room(sid, room)
    return {"ok": True, "room": room}


@sio.event
async def leave_room(sid, data):
    room = await _owned_store_room(sid, data)
    if room is not None:
        await sio.leave_room(sid, room)
    return {"ok": room is not None}

# Health check endpoint


@app.get("/health/live", tags=["System"])
@app.get("/api/health/live", tags=["System"])
async def liveness_check():
    """Kubernetes-style liveness check."""
    return {"status": "alive"}

@app.get("/health/ready", tags=["System"])
@app.get("/api/health/ready", tags=["System"])
async def readiness_check():
    """Enhanced readiness check endpoint with component status."""
    health_status = {
        "status": "ready",
        "version": "1.0.0",
        "platform": "Darkstori — expiry markdown decisions",
        "focus_cities": settings.FOCUS_CITIES,
        "components": {},
    }

    # Check database
    try:
        from backend.database.connection import engine
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        health_status["components"]["database"] = "healthy"
    except Exception:
        logger.error("Database health check failed", exc_info=True)
        health_status["components"]["database"] = "unhealthy"
        health_status["status"] = "degraded"

    # Check Redis Cache
    try:
        # Simple ping check for redis
        redis_is_ready = getattr(redis_cache, "redis", None) is not None
        health_status["components"]["redis"] = "healthy" if redis_is_ready else "unhealthy"
        if not redis_is_ready:
            health_status["status"] = "degraded"
    except Exception:
        logger.error("Redis health check failed", exc_info=True)
        health_status["components"]["redis"] = "unhealthy"
        health_status["status"] = "degraded"

    return health_status


# Metrics endpoint
@app.get("/metrics", tags=["System"])
async def metrics():
    """Prometheus metrics endpoint."""
    return get_metrics()


# Root endpoint
@app.get("/", tags=["System"])
async def root():
    """Root endpoint with API information."""
    return {
        "message": "Darkstori — expiry markdown decision API",
        "version": "1.0.0",
        "focus_cities": settings.FOCUS_CITIES,
        "docs": "/api/docs",
        "health_live": "/health/live",
        "health_ready": "/health/ready",
    }


@app.get("/openapi.json", include_in_schema=False)
async def openapi_json():
    """Compatibility endpoint for OpenAPI schema at root."""
    return app.openapi()


# ── Routes ─────────────────────────────────────────────────────────────────────
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(stores.router, prefix="/api/v1/stores", tags=["Stores"])
app.include_router(ingestion.router, prefix="/api/v1/ingestion", tags=["Operational Ingestion"])
app.include_router(decision_loop.router, prefix="/api/v1/decision-loop", tags=["Markdown Decision Loop"])
app.include_router(evidence.router, prefix="/api/v1/evidence", tags=["Evaluation Evidence"])
app.include_router(stock.router, prefix="/api/v1/stock", tags=["Stock Ledger"])
if settings.PUBLIC_SANDBOX:
    # Stand-in storefront catalog so outbox deliveries complete in the public demo.
    app.include_router(catalog_sandbox.router, prefix="/api/v1/sandbox-catalog", tags=["Sandbox Catalog"])


# Rate limiting middleware — applies to all /api routes
@app.middleware("http")
async def rate_limit_middleware(request, call_next):
    # Test traffic runs against an isolated in-memory database and often makes
    # hundreds of requests in seconds. Keep the production limiter enabled,
    # while avoiding cross-test state leaking into unrelated test cases.
    if request.url.path.startswith("/api/") and settings.ENVIRONMENT.lower() != "testing":
        try:
            await rate_limit_dependency(request)
        except HTTPException as exc:
            # Exception handlers do not run for errors raised inside
            # @app.middleware, so re-raising here produced a 500. Answer 429 directly.
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": exc.detail, "status_code": exc.status_code},
                headers=getattr(exc, "headers", None) or {"Retry-After": "60"},
            )
    return await call_next(request)


# Latency tracking middleware
@app.middleware("http")
async def latency_middleware(request, call_next):
    import time
    start = time.time()
    response = await call_next(request)
    elapsed = (time.time() - start) * 1000
    if elapsed > 1000:
        logger.warning(f"Slow request: {request.method} {request.url.path} took {elapsed:.0f}ms")
    response.headers["X-Response-Time-Ms"] = f"{elapsed:.0f}"
    return response


# Error handlers
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request, exc):
    """One error shape for every HTTP error, including the router's own 404 and 405."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail, "status_code": exc.status_code},
    )


@app.exception_handler(StaleDataError)
async def stale_data_handler(request, exc):
    """An optimistic-lock check failed: someone else changed the row first."""
    return JSONResponse(
        status_code=409,
        content={"error": "This record was changed by someone else; reload and try again", "status_code": 409},
    )


@app.exception_handler(Exception)
async def general_exception_handler(request, exc):
    """Handle general exceptions."""
    logger.error(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "status_code": 500},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level="info",
    )
