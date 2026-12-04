import pytest


def test_cod_vault_ledger_get_and_deposit(test_client):
    # 1. GET /api/v1/sla/cod-vault
    res = test_client.get("/api/v1/sla/cod-vault")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    assert "settlements" in data

    # 2. POST /api/v1/sla/cod-vault/deposit
    deposit_res = test_client.post(
        "/api/v1/sla/cod-vault/deposit",
        json={
            "rider_code": "RD-SURESH-08",
            "deposit_amount_inr": 250.0,
            "notes": "Test shift deposit"
        }
    )
    assert deposit_res.status_code == 200
    dep_data = deposit_res.json()
    assert dep_data["status"] == "success"
    assert dep_data["amount_deposited_inr"] == 250.0


def test_dynamic_markdown_apply_requires_an_exact_batch(test_client):
    """A fuzzy SKU name must never select which batch gets repriced.

    This endpoint previously matched the first batch whose name contained the
    SKU text (or any batch for an empty body) and, when none matched, returned
    an invented "applied" price. Real apply behaviour is covered against a
    database in tests/unit/test_route_auth_and_tenant_isolation.py.
    """
    res = test_client.post(
        "/api/v1/resilience/dynamic-markdown/apply",
        json={"sku_name": "Amul Taaza Homogenised Milk 500ml", "discount_pct": 0.30},
    )
    assert res.status_code == 422

    missing = test_client.post(
        "/api/v1/resilience/dynamic-markdown/apply",
        json={"batch_id": 999999, "discount_pct": 0.30},
    )
    assert missing.status_code == 404
