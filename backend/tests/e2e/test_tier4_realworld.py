"""Tier 4: real-world workflow scenarios for the kept API surface."""



def test_e2e_multitenant_auth_and_security_isolation(e2e_client, unauthenticated_client):
    """TC-T4-010: Multi-Tenant Authorization & Security Isolation Flow.
    1. Send request without token to protected store route -> expect 401/403.
    2. Send request with valid token -> expect 200 OK.
    """
    res_unauth = unauthenticated_client.post("/api/v1/stores/", json={"name": "Protected Store"})
    assert res_unauth.status_code in [401, 403]

    from backend.core.security import create_access_token
    token = create_access_token({"sub": "tenant_test@darkstor.io", "org_id": 1, "role": "admin"})
    res_auth = e2e_client.get("/api/v1/stores", headers={"Authorization": f"Bearer {token}"})
    assert res_auth.status_code == 200
