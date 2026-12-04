"""DarkStori API application entry point."""

import os
from backend.api.routes import (
    auth,
    seed_data,
    stores,
    resilience,
    predictions,
    neighborhoods,
    simulator,
    placement,
    recommendations,
    analytics_advanced,
    sla,
    cohorts,
    economics,
    analytics_heatmap,
    ml_models,
    events,
    playbooks,
    cannibalization,
    mood_score,
    expansion,
    geo,
    autonomous_grid,
    decision_loop,
    ingestion,
    vision_pack,
    benchmarks,
)
import asyncio
import socketio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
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

try:
    from backend.ml.mlflow_config import mlflow_config  # noqa: E402
    from backend.ml.mlflow_server import get_server_manager  # noqa: E402
    MLFLOW_AVAILABLE = True
except Exception:
    MLFLOW_AVAILABLE = False
    mlflow_config = type("MLflowConfig", (), {"enable_tracking": False})()
    get_server_manager = None

from backend.database.connection import close_db, init_db  # noqa: E402


# Lifespan context manager for startup/shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events."""
    # Startup
    logger.info("Starting DarkStori — Autonomous Quick-Commerce Operating System API...")
    scheduler_task = None
    heartbeat_task = None
    listener_task = None
    outbox_task = None

    # Validate production configuration
    if settings.ENVIRONMENT == "production":
        if settings.DEBUG:
            raise RuntimeError(
                "CRITICAL: DEBUG=True is not allowed in production! Set DEBUG=False in .env"
            )
        logger.info("[OK] Production configuration validated")

    # Initialize database
    await init_db()
    logger.info("[OK] Database connected")

    # Auto-seed baseline data if empty (e.g., fresh SQLite development environment)
    if settings.ENVIRONMENT == "development" and settings.SEED_DEMO_DATA:
        try:
            from backend.database.connection import AsyncSessionLocal
            from backend.database.models.models import DarkStore
            from sqlalchemy import select
            async with AsyncSessionLocal() as init_session:
                res = await init_session.execute(select(DarkStore).limit(1))
                if not res.scalars().first():
                    logger.info("Fresh database detected; executing automatic baseline seed...")
                    from backend.api.routes.seed_data import run_seed_database
                    await run_seed_database(init_session)
                    logger.info("[OK] Baseline demo data seeded")
        except Exception as seed_err:
            logger.warning(f"Auto-seed notification: {seed_err}")

    is_serverless = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))

    if not is_serverless:
        # Start Real-time database listener if PostgreSQL
        from backend.database.connection import engine
        listener_task = None
        if engine.dialect.name == "postgresql":
            from backend.database.realtime_listener import start_realtime_listener
            listener_task = asyncio.create_task(start_realtime_listener(sio))
            logger.info("[OK] Database listener background task spawned")
        else:
            from backend.database.realtime_listener import start_sqlite_polling_listener
            listener_task = asyncio.create_task(start_sqlite_polling_listener(sio))
            logger.info("[OK] SQLite polling listener background task spawned")

        # Initialize cache layer
        await redis_cache.init()
        logger.info("[OK] Cache layer ready")

        # Start Background Scheduler
        from backend.utils.scheduler import global_scheduler
        scheduler_task = asyncio.create_task(global_scheduler.run())
        logger.info("[OK] Background scheduler task spawned")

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
        logger.info("[OK] WebSocket heartbeat task spawned")

        # Deliver transactional-outbox events (catalog price updates)
        from backend.services.catalog_webhook import build_http_sender, delivery_configured
        if delivery_configured():
            from backend.database.connection import AsyncSessionLocal
            from backend.services.outbox import run_outbox_worker
            outbox_task = asyncio.create_task(run_outbox_worker(
                AsyncSessionLocal,
                build_http_sender(settings.CATALOG_WEBHOOK_URL, settings.CATALOG_WEBHOOK_SECRET),
            ))
            logger.info("[OK] Outbox delivery worker spawned")
        else:
            logger.info("Outbox delivery off: CATALOG_WEBHOOK_URL / CATALOG_WEBHOOK_SECRET not set; events stay pending")
    else:
        logger.info("[OK] Serverless environment detected: skipping persistent background loops")

    # Start MLflow server if enabled
    if mlflow_config.enable_tracking and get_server_manager is not None:
        if settings.MLFLOW_START_SERVER_SUBPROCESS:
            try:
                mlflow_manager = get_server_manager()
                mlflow_manager.start_server()
                logger.info("[OK] MLflow server started as subprocess")
            except Exception as e:
                logger.error(f"Failed to start MLflow server: {e}")
                logger.warning("Continuing without MLflow tracking")
        else:
            logger.info("Decoupled MLflow mode: Skipping server subprocess startup")
            # Verify connectivity to decoupled MLflow tracking server
            try:
                import httpx
                with httpx.Client(timeout=2.0) as client:
                    # Simple GET request to verify server is reachable
                    response = client.get(f"{settings.MLFLOW_TRACKING_URI}/health")
                    if response.status_code == 200:
                        logger.info(f"[OK] Successfully verified connection to decoupled MLflow server at {settings.MLFLOW_TRACKING_URI}")
                    else:
                        logger.warning(f"Decoupled MLflow server at {settings.MLFLOW_TRACKING_URI} returned status {response.status_code}")
            except Exception as conn_err:
                logger.warning(f"Could not connect to decoupled MLflow server at {settings.MLFLOW_TRACKING_URI}: {conn_err}. Fallbacks will be used.")
    else:
        logger.info("MLflow tracking disabled")

    logger.info("[OK] DarkStori API ready — configured markets: %s", len(settings.FOCUS_CITIES))

    yield

    # Shutdown
    logger.info("Shutting down DarkStori API...")

    if scheduler_task:
        logger.info("Cancelling scheduler task...")
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            logger.info("Scheduler task cancelled cleanly")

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

    # Stop MLflow server if started as subprocess
    if mlflow_config.enable_tracking and settings.MLFLOW_START_SERVER_SUBPROCESS and get_server_manager is not None:
        try:
            mlflow_manager = get_server_manager()
            mlflow_manager.stop_server()
            logger.info("[OK] MLflow server stopped")
        except Exception as e:
            logger.error(f"Error stopping MLflow server: {e}")

    await redis_cache.close()
    logger.info("[OK] Cache layer closed")

    await close_db()
    logger.info("[OK] Database disconnected")


# Initialize FastAPI app
app = FastAPI(
    title="Darkstor — Hyperlocal Delivery Intelligence",
    description=(
        "Decision support for dark-store operators. Market coverage depends on "
        "configured operating data and geospatial providers."
    ),
    version="3.0.0",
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
        "version": "3.0.0",
        "platform": "DarkStori — Autonomous Quick-Commerce Operating System",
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

    # Check MLflow
    mlflow_healthy = False
    if MLFLOW_AVAILABLE and mlflow_config.enable_tracking:
        try:
            import httpx
            async with httpx.AsyncClient(timeout=2) as hc:
                resp = await hc.get(f"{mlflow_config.tracking_uri}/health")
            mlflow_healthy = resp.status_code == 200
            health_status["components"]["mlflow"] = "healthy" if mlflow_healthy else "unhealthy"
        except Exception:
            logger.error("MLflow health check failed", exc_info=True)
            health_status["components"]["mlflow"] = "unhealthy"
    else:
        health_status["components"]["mlflow"] = "disabled"
        mlflow_healthy = True # Assume healthy if disabled

    # Check model availability (only if MLflow is reachable and enabled)
    if mlflow_healthy and MLFLOW_AVAILABLE and mlflow_config.enable_tracking:
        try:
            from backend.ml.model_registry import ModelRegistry
            registry = ModelRegistry()
            model_version = await asyncio.wait_for(
                asyncio.to_thread(registry.get_latest_model, "demand_forecasting_model", stage="Production"),
                timeout=3
            )
            health_status["components"]["model"] = "healthy" if model_version else "no production model"
        except asyncio.TimeoutError:
            logger.warning("MLflow model registry timeout")
            health_status["components"]["model"] = "unavailable"
        except Exception:
            logger.error("Model registry check failed", exc_info=True)
            health_status["components"]["model"] = "unavailable"
    else:
        health_status["components"]["model"] = "skipped"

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
        "message": "Darkstor — Autonomous Quick-Commerce Operating System API",
        "version": "3.0.0",
        "focus_cities": settings.FOCUS_CITIES,
        "docs": "/api/docs",
        "health_live": "/health/live",
        "health_ready": "/health/ready",
    }


@app.get("/openapi.json", include_in_schema=False)
async def openapi_json():
    """Compatibility endpoint for OpenAPI schema at root."""
    return app.openapi()


# ── Core Routes ────────────────────────────────────────────────────────────────────
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(stores.router, prefix="/api/v1/stores", tags=["Stores"])
app.include_router(resilience.router, prefix="/api/v1/resilience", tags=["Zero-Waste Perishables"])
app.include_router(predictions.router, prefix="/api/v1/predictions", tags=["AI Demand Forecasting"])
app.include_router(ml_models.router, prefix="/api/v1/ml", tags=["Machine Learning"])

# ── Neighborhood Intelligence ──────────────────────────────────────────────────────
app.include_router(neighborhoods.router, prefix="/api/v1/neighborhoods", tags=["Neighborhoods"])
app.include_router(simulator.router, prefix="/api/v1/simulator", tags=["Store Simulator"])
app.include_router(placement.router, prefix="/api/v1/placement", tags=["Placement Scoring"])
app.include_router(recommendations.router, prefix="/api/v1/recommendations", tags=["Recommendations"])

# ── Analytics & Intelligence ───────────────────────────────────────────────────────
app.include_router(analytics_advanced.router, prefix="/api/v1/analytics/advanced", tags=["Advanced Analytics"])
app.include_router(analytics_advanced.router, prefix="/api/v1/dashboard", tags=["Dashboard Metrics Alias"])
app.include_router(analytics_heatmap.router, prefix="/api/v1/analytics", tags=["Heatmap Analytics"])
app.include_router(sla.router, prefix="/api/v1/sla", tags=["Delivery SLA"])
app.include_router(autonomous_grid.router, prefix="/api/v1/autonomous-grid", tags=["Autonomous Grid and War Room"])
app.include_router(ingestion.router, prefix='/api/v1/ingestion', tags=['Operational Ingestion'])
app.include_router(vision_pack.router, prefix="/api/v1/vision-pack", tags=["VisionPack AI Dispatch Gatekeeper"])
app.include_router(decision_loop.router, prefix="/api/v1/decision-loop", tags=["Operator Decision Loop"])
app.include_router(cohorts.router, prefix="/api/v1/cohorts", tags=["Customer Cohorts"])
app.include_router(economics.router, prefix="/api/v1/economics", tags=["Unit Economics"])
app.include_router(events.router, prefix="/api/v1/events", tags=["Local Events"])

# ── Competitive Moat Features ──────────────────────────────────────────────────────
app.include_router(playbooks.router, prefix="/api/v1/playbooks", tags=["Automation Playbooks"])
app.include_router(cannibalization.router, prefix="/api/v1/cannibalization", tags=["Cannibalization Simulator"])
app.include_router(mood_score.router, prefix="/api/v1/mood", tags=["Neighborhood Mood Score"])
app.include_router(expansion.router, prefix="/api/v1/expansion", tags=["Expansion Intelligence"])
app.include_router(geo.router, prefix="/api/v1/geo", tags=["Geo Intelligence"])

# ── Seed Data ────────────────────────────────────────────────────────────────────
app.include_router(seed_data.router, prefix="/api/v1", tags=["Seed Data"])
app.include_router(benchmarks.router, prefix="/api/v1/benchmarks", tags=["Live Algorithmic Benchmarks"])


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
@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc):
    """Handle HTTP exceptions."""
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
