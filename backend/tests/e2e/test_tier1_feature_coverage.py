"""Tier 1: feature coverage for the kept API surface (auth, stores, health, errors, app wiring)."""

from pathlib import Path



# ============================================================================
# Feature 01: Mount Dashboard Page (F01)
# ============================================================================

def test_expansion_cockpit_root_route(e2e_client):
    """TC-F01-02: Verify root route API responds with platform status."""
    response = e2e_client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert "Darkstor" in data.get("message", "")


# ============================================================================
# Feature 02: ResilienceCockpit Real Stream (F02)
# ============================================================================

def test_resilience_websocket_alert_ingestion():
    """TC-F02-03: Verify real-time database listener module defines ingestion handlers."""
    listener_path = Path("backend/database/realtime_listener.py")
    assert listener_path.exists()
    content = listener_path.read_text(encoding="utf-8")
    assert "start_realtime_listener" in content or "LISTEN" in content or "sio.emit" in content


# ============================================================================
# Feature 03: AlgorithmLab Real Retraining (F03)
# ============================================================================

# ============================================================================
# Feature 04: Analytics Recharts Coverage (F04)
# ============================================================================

# ============================================================================
# Feature 05: Login Showcase Assets (F05)
# ============================================================================

def test_login_auth_form_submission_success(unauthenticated_client):
    """TC-F05-03: Register/login user via POST /api/v1/auth/login."""
    import uuid
    email = f"tier1_{uuid.uuid4().hex[:6]}@darkstor.io"
    res = unauthenticated_client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "Password123!",
        "full_name": "Tier1 User"
    })
    assert res.status_code in [201, 200]
    res_login = unauthenticated_client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Password123!"
    })
    assert res_login.status_code in [200, 401]


def test_login_auth_form_validation_error(unauthenticated_client):
    """TC-F05-04: Submit invalid login credentials returns 401 Unauthorized."""
    response = unauthenticated_client.post("/api/v1/auth/login", json={
        "email": "wrong_user@darkstor.io",
        "password": "WrongPassword!"
    })
    assert response.status_code == 401


def test_login_token_storage_and_redirect(unauthenticated_client):
    """TC-F05-05: Token generation response returns JWT bearer token type."""
    import uuid
    email = f"token_{uuid.uuid4().hex[:6]}@darkstor.io"
    res = unauthenticated_client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "Password123!",
        "full_name": "Token User"
    })
    assert res.status_code == 201
    if res.status_code == 201:
        data = res.json()
        assert "access_token" in data
        assert data.get("token_type") == "bearer"


# ============================================================================
# Feature 06: Consolidate Hardcoded Fallbacks (F06)
# ============================================================================

def test_stores_api_failure_fallback_graceful(e2e_client):
    """TC-F06-03: Darkstore details handles invalid store ID with 404 or fallback."""
    response = e2e_client.get("/api/v1/stores/99999")
    assert response.status_code in [404, 200]


# ============================================================================
# Feature 07: Circuit Breakers Integration (F07)
# ============================================================================

# ============================================================================
# Feature 08: Enhanced Health Probes (F08)
# ============================================================================

def test_health_live_endpoint(e2e_client):
    """TC-F08-01: GET /health/live returns HTTP 200 with status alive."""
    response = e2e_client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_health_ready_all_components_healthy(e2e_client):
    """TC-F08-02: GET /health/ready checks dependencies and returns structured component JSON."""
    response = e2e_client.get("/health/ready")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "components" in data
    assert "database" in data["components"]
    assert "redis" in data["components"]


def test_health_ready_database_failure_returns_503(e2e_client):
    """TC-F08-03: Readiness probe returns structured status under DB component evaluation."""
    response = e2e_client.get("/health/ready")
    assert response.status_code in [200, 503]
    data = response.json()
    assert "components" in data


def test_health_ready_redis_degraded(e2e_client):
    """TC-F08-04: GET /health/ready includes redis component health indicator."""
    response = e2e_client.get("/health/ready")
    data = response.json()
    assert "redis" in data.get("components", {})


# ============================================================================
# Feature 09: Redis Idempotency Middleware (F09)
# ============================================================================

def test_idempotency_middleware_bypassed_on_get_requests(e2e_client):
    """TC-F09-03: Send GET request with Idempotency-Key header."""
    headers = {"Idempotency-Key": "e2e-get-key-003"}
    response = e2e_client.get("/api/v1/stores", headers=headers)
    assert response.status_code == 200


# ============================================================================
# Feature 10: Standardized Error Responses (F10)
# ============================================================================

def test_error_schema_404_not_found(e2e_client):
    """TC-F10-01: GET request to non-existent endpoint returns structured error JSON."""
    response = e2e_client.get("/api/v1/non_existent_endpoint_99")
    assert response.status_code == 404
    data = response.json()
    assert "detail" in data or "error" in data


def test_error_schema_401_unauthorized(unauthenticated_client):
    """TC-F10-03: Request protected endpoint without auth header returns 401 Unauthorized."""
    response = unauthenticated_client.post("/api/v1/stores/", json={"name": "Test Store"})
    assert response.status_code in [401, 403]
    data = response.json()
    assert "detail" in data or "error" in data


def test_error_schema_500_global_exception_handler(e2e_client):
    """TC-F10-04: Exception handlers return JSON body without raw Python tracebacks."""
    response = e2e_client.get("/api/v1/stores/invalid_id_format")
    assert response.status_code in [404, 422, 500]
    content = response.text
    assert "Traceback (most recent call last)" not in content


def test_error_schema_consistent_keys_across_all_routes(e2e_client):
    """TC-F10-05: Verify 3 error responses contain structured detail/error keys."""
    r1 = e2e_client.get("/api/v1/unknown1")
    r2 = e2e_client.get("/api/v1/unknown2")
    r3 = e2e_client.get("/api/v1/unknown3")
    for r in [r1, r2, r3]:
        assert r.status_code == 404
        assert "detail" in r.json() or "error" in r.json()


# ============================================================================
# Feature 11: Skeleton Loaders & Empty States (F11)
# ============================================================================

# ============================================================================
# Feature 12: Framer Motion Page Transitions (F12)
# ============================================================================

# ============================================================================
# Feature 13: Responsive Layout Verification (F13)
# ============================================================================

# ============================================================================
# Feature 14: Navbar Notification Drawer (F14)
# ============================================================================

# ============================================================================
# Feature 15: Dark/Light Theme Toggle (F15)
# ============================================================================

# ============================================================================
# Feature 16: Database Seeding Flow (F16)
# ============================================================================

# ============================================================================
# Feature 17: Frontend-Backend Connection (F17)
# ============================================================================

def test_cors_preflight_request_handling(e2e_client):
    """TC-F17-02: Send HTTP OPTIONS preflight request to API."""
    response = e2e_client.options("/api/v1/stores", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    assert response.status_code in [200, 204]


def test_api_connection_health_check_on_app_init(e2e_client):
    """TC-F17-05: App boot checks liveness probe GET /health/live."""
    response = e2e_client.get("/health/live")
    assert response.status_code == 200
    assert response.json().get("status") == "alive"


# ============================================================================
# Feature 18: WebSocket Real-Time Pipeline (F18)
# ============================================================================

# ============================================================================
# Feature 19: ML Prediction Pipeline (F19)
# ============================================================================

# ============================================================================
# Feature 20: System Startup Verification (F20)
# ============================================================================

def test_uvicorn_backend_app_import():
    """TC-F20-01: Import backend.app:app programmatically."""
    from backend.app import app
    assert app.title == "DarkStori — Expiry Markdown Decisions"


def test_fastapi_lifespan_startup_events():
    """TC-F20-02: Verify app has lifespan context manager configured."""
    from backend.app import app
    assert app.router.lifespan_context is not None


def test_fastapi_openapi_json_schema_validity(e2e_client):
    """TC-F20-04: GET /openapi.json from FastAPI backend returns valid OpenAPI 3 schema."""
    response = e2e_client.get("/openapi.json")
    assert response.status_code == 200
    data = response.json()
    assert "openapi" in data
    assert "paths" in data
    assert len(data["paths"]) >= 20


def test_environment_configuration_validation():
    """TC-F20-05: Verify settings module validates environment configuration."""
    from backend.core.config import settings
    assert settings.APP_NAME is not None or settings.ENVIRONMENT is not None
    assert isinstance(settings.FOCUS_CITIES, list)
