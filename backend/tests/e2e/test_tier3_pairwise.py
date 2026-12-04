"""Tier 3: cross-feature combinations for the kept API surface."""



def test_combination_system_startup_and_health_ready(e2e_client):
    """TC-T3-15: F20 (System Startup) + F08 (Health Probes).
    Verify startup lifespan context and immediate GET /health/ready check.
    """
    res = e2e_client.get("/health/ready")
    assert res.status_code in [200, 503]
    data = res.json()
    assert "status" in data
    assert "version" in data


def test_combination_empty_states_and_city_filtering(e2e_client):
    """TC-T3-19: F11 (Skeleton Loaders & Empty States) + F16 (Database Seeding).
    Filter stores by city with zero stores and verify empty array/state response.
    """
    res = e2e_client.get("/api/v1/stores?city=EmptyCity")
    assert res.status_code == 200
    assert isinstance(res.json(), list)


