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
    
    # Credentials in the URL, carrier-grade NAT and IPv4-mapped loopback
    assert not _is_safe_webhook_url("https://user:pass@93.184.215.14/hook")
    assert not _is_safe_webhook_url("http://100.64.0.1/hook")
    assert not _is_safe_webhook_url("http://[::ffff:127.0.0.1]/hook")

    # Valid public address
    assert _is_safe_webhook_url("https://93.184.215.14/webhook")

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
    async def public_target(url):
        return ingestion.WebhookTarget(scheme="https", hostname="storefront.example.com", port=443,
                                       path="/webhook", ip="93.184.215.14")

    monkeypatch.setattr(ingestion, "_resolve_webhook_target", public_target)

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


def _fake_getaddrinfo(answers):
    async def getaddrinfo(self, host, port, **kwargs):
        return [(2, 1, 6, "", (ip, port)) for ip in answers[host]]
    return getaddrinfo


@pytest.mark.asyncio
async def test_resolved_name_with_any_private_address_is_refused(monkeypatch):
    import asyncio
    from backend.api.routes import ingestion

    loop_type = type(asyncio.get_running_loop())
    monkeypatch.setattr(loop_type, "getaddrinfo", _fake_getaddrinfo({
        "rebind.example.com": ["93.184.215.14", "10.0.0.5"],
        "public.example.com": ["93.184.215.14"],
    }))
    assert await ingestion._resolve_webhook_target("https://rebind.example.com/hook") is None

    target = await ingestion._resolve_webhook_target("https://public.example.com:8443/hook?x=1")
    assert target.ip == "93.184.215.14"
    assert target.request_url() == "https://93.184.215.14:8443/hook?x=1"
    assert target.host_header() == "public.example.com:8443"


def test_webhook_test_connects_to_the_checked_address(auth_headers, monkeypatch):
    """The request goes to the pinned IP with the original Host and SNI, so DNS is not consulted twice."""
    import httpx
    from backend.api.routes import ingestion

    async def public_target(url):
        return ingestion.WebhookTarget(scheme="https", hostname="storefront.example.com", port=443,
                                       path="/webhook", ip="93.184.215.14")

    seen = {}

    async def capture(self, request):
        seen["url"] = str(request.url)
        seen["host"] = request.headers["host"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, request=request)

    monkeypatch.setattr(ingestion, "_resolve_webhook_target", public_target)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", capture)
    response = TestClient(app).post(
        "/api/v1/ingestion/storefront/webhook/test",
        json={"webhook_url": "https://storefront.example.com/webhook", "hmac_secret": "s" * 32},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "delivered"
    assert seen == {"url": "https://93.184.215.14/webhook", "host": "storefront.example.com",
                    "sni": "storefront.example.com"}
