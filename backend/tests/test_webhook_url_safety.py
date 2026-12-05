"""Storefront webhook URLs: internal and metadata addresses are refused (SSRF), and errors leak no detail."""

import pytest
from fastapi.testclient import TestClient
from backend.app import app
from backend.api.routes.ingestion import _is_safe_webhook_url
from backend.core.security import create_access_token

@pytest.fixture
def auth_headers():
    token = create_access_token(data={"sub": "admin@darkstor.io", "role": "admin", "org_id": 1})
    return {"Authorization": f"Bearer {token}"}

def test_is_safe_webhook_url_blocks_internal_and_ssrf():
    # Loopback / local
    assert not _is_safe_webhook_url("http://localhost:8000/webhook")
    assert not _is_safe_webhook_url("http://127.0.0.1:8000/hook")
    assert not _is_safe_webhook_url("http://0.0.0.0:8000/hook")
    assert not _is_safe_webhook_url("http://[::1]:8000/hook")
    
    # Private IP ranges
    assert not _is_safe_webhook_url("http://10.0.0.1/api")
    assert not _is_safe_webhook_url("http://172.16.0.1/api")
    assert not _is_safe_webhook_url("http://192.168.1.1/api")
    
    # Cloud metadata
    assert not _is_safe_webhook_url("http://169.254.169.254/latest/meta-data")
    assert not _is_safe_webhook_url("http://metadata.google.internal/computeMetadata/v1")
    
    # Non-HTTP schemes
    assert not _is_safe_webhook_url("ftp://example.com/file")
    assert not _is_safe_webhook_url("file:///etc/passwd")
    
    # Valid public URL
    assert _is_safe_webhook_url("https://example.com/webhook")

def test_storefront_webhook_rejects_ssrf(auth_headers):
    client = TestClient(app)
    response = client.post(
        "/api/v1/ingestion/storefront/webhook/test",
        json={
            "webhook_url": "http://169.254.169.254/latest/meta-data",
            "hmac_secret": "s" * 32,
            "event_type": "inventory.price_update",
            "payload": {}
        },
        headers=auth_headers
    )
    assert response.status_code == 400
    res_data = response.json()
    error_msg = res_data.get("error") or res_data.get("detail") or ""
    assert "Invalid webhook target URL" in error_msg

def test_storefront_webhook_exception_detail_is_sanitized(auth_headers, monkeypatch):
    import httpx
    from backend.api.routes import ingestion

    # No real network: the target passes the SSRF check and the connection
    # fails with an internal error message that must not reach the client.
    monkeypatch.setattr(ingestion, "_is_safe_webhook_url", lambda url: True)

    async def refuse(self, request):
        raise httpx.ConnectError("[Errno 111] Connection refused by 10.0.0.7 Traceback Exception")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    client = TestClient(app)
    response = client.post(
        "/api/v1/ingestion/storefront/webhook/test",
        json={
            "webhook_url": "https://storefront.example.com/webhook",
            "hmac_secret": "s" * 32,
            "event_type": "inventory.price_update",
            "payload": {}
        },
        headers=auth_headers
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ("unreachable", "timeout", "http_error", "simulated")
    # Verify no raw python exception trace / internal error string is leaked
    assert "Traceback" not in data["detail"]
    assert "Exception" not in data["detail"]
    assert "Errno" not in data["detail"]
