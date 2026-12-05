"""The per-store markdown policy: when the inventory-aware plan is used, when it
falls back to the freshness rule, and what the API records about it."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.core.tenant import clear_current_tenant_id
from backend.database.connection import AsyncSessionLocal
from backend.database.models.models import AuditLog, DarkStore, MarkdownDecision, ProductBatch, StockLedger
from backend.services import markdown_policy as mp
from backend.services import outbox
from backend.services.markdown_rule import calculate_sigmoid_discount
from backend.tests.unit.test_decision_loop_outbox_realtime import (  # noqa: F401  (fixture)
    _bearer, _client, _seed, real_auth_and_clean_tenant,
)

HISTORY = mp.DemandEstimate(units_per_hour=0.5, source="censored_poisson", depletion_events=6, history_hours=48)


def _recommend(**overrides):
    args = dict(policy_setting="dp", quantity=20, base_price=100.0, freshness=0.4, hours_left=6.0, demand=HISTORY)
    args.update(overrides)
    return mp.recommend(**args)


# ── Policy selection (pure) ──────────────────────────────────────────────────


def test_plan_is_used_when_the_store_opts_in_and_history_is_sufficient():
    result = _recommend()
    expected = mp.dp_plan(20, 100.0, 0.4, 6.0, HISTORY.units_per_hour)["discount_now"]
    assert result["policy"] == "dp" and result["fallback_reason"] is None
    assert result["discount"] == expected
    assert result["shadow"] == {"policy": "sigmoid", "discount": calculate_sigmoid_discount(0.4)}


def test_without_sales_history_the_plan_falls_back_to_the_rule_and_says_why():
    result = _recommend(demand=mp.DemandEstimate(units_per_hour=None))
    assert result["policy"] == "sigmoid"
    assert result["discount"] == calculate_sigmoid_discount(0.4)
    assert "No recorded sales" in result["fallback_reason"]
    assert result["shadow"] is None and result["model"] is None


def test_thin_history_is_not_trusted():
    thin = mp.DemandEstimate(units_per_hour=1.0, depletion_events=2, history_hours=10)
    assert not thin.usable
    assert "Too little sales history" in _recommend(demand=thin)["fallback_reason"]


def test_oversized_batch_falls_back():
    result = _recommend(quantity=mp.MAX_PLAN_UNITS + 1)
    assert result["policy"] == "sigmoid" and "limited to" in result["fallback_reason"]


def test_rule_stores_still_get_the_plan_as_a_shadow():
    result = _recommend(policy_setting="sigmoid")
    assert result["policy"] == "sigmoid" and result["fallback_reason"] is None
    assert result["shadow"]["policy"] == "dp"
    assert result["model"]["assumptions"]["demand_source"] == "censored_poisson"


def test_missing_freshness_blocks_any_discount():
    result = _recommend(freshness=None)
    assert result["discount"] is None


def test_ample_demand_means_hold_price_while_the_rule_still_discounts():
    fast = mp.DemandEstimate(units_per_hour=20.0, depletion_events=40, history_hours=48)
    result = _recommend(demand=fast)
    assert result["discount"] == 0.0
    assert result["shadow"]["discount"] > 0.5  # the age-only rule gives most of the price away


def test_model_estimates_rank_the_plan_first():
    expected = _recommend()["model"]["expected"]
    assert expected["dp"]["expected_net_inr"] >= expected["sigmoid"]["expected_net_inr"] - 0.01
    assert expected["dp"]["expected_net_inr"] >= expected["no_markdown"]["expected_net_inr"] - 0.01
    assert expected["dp"]["expected_leftover_units"] < expected["no_markdown"]["expected_leftover_units"]


# ── API ──────────────────────────────────────────────────────────────────────


async def _set_policy_and_history(store_id: int, product: str, policy: str, units_per_event: int, events: int = 6):
    clear_current_tenant_id()
    now = outbox.utcnow()
    async with AsyncSessionLocal() as db:
        store = await db.get(DarkStore, store_id)
        store.markdown_policy = policy
        db.add(StockLedger(store_id=store_id, organization_id=store.organization_id, sku_name=product,
                           quantity_changed=units_per_event * events + 10, reason="WMS_RESTOCK",
                           event_type="RECEIVED", created_at=now - timedelta(hours=56)))
        for i in range(events):
            db.add(StockLedger(store_id=store_id, organization_id=store.organization_id, sku_name=product,
                               quantity_changed=-units_per_event, reason="WMS_SYNC_ADJUSTMENT", event_type="SOLD",
                               created_at=now - timedelta(hours=48 - 8 * i)))
        await db.commit()


async def _product(batch_id: int) -> str:
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        return (await db.get(ProductBatch, batch_id)).product_name


@pytest.mark.asyncio
async def test_queue_and_apply_use_the_stores_plan_and_record_it():
    org_id, store_id, city, batch_id = await _seed(freshness=0.4, hours_to_expiry=6.0)
    await _set_policy_and_history(store_id, await _product(batch_id), "dp", units_per_event=4)  # 24 units / 48 h

    async with _client() as client:
        res = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
        item = next(r for r in res.json()["recommendations"] if r["batch_id"] == batch_id)
        assert item["policy"] == "dp" and item["policy_setting"] == "dp"
        assert item["model"]["assumptions"]["sale_intervals"] == 6
        assert item["model"]["assumptions"]["time_of_day_profile"] is True
        assert item["shadow"]["policy"] == "sigmoid"
        assert item["can_apply"]

        applied = await client.post(f"/api/v1/decision-loop/{item['id']}/apply",
                                    json={"batch_version": item["batch_version"]}, headers=_bearer(org_id))
    assert applied.status_code == 200, applied.text
    assert applied.json()["policy"] == "dp"
    assert applied.json()["after"]["discount_rate"] * 100 == pytest.approx(item["suggested_discount_pct"])

    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        decision = await db.scalar(select(MarkdownDecision).where(MarkdownDecision.batch_id == batch_id))
    assert decision.policy == "dp"
    assert decision.policy_snapshot["model"]["expected"]["dp"]["expected_net_inr"] is not None
    assert decision.policy_snapshot["shadow"]["policy"] == "sigmoid"


@pytest.mark.asyncio
async def test_queue_reports_batches_the_plan_holds_at_full_price():
    org_id, store_id, city, batch_id = await _seed(freshness=0.4, hours_to_expiry=6.0)
    await _set_policy_and_history(store_id, await _product(batch_id), "dp", units_per_event=160)  # 20 units/h

    async with _client() as client:
        res = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
    body = res.json()
    assert all(r["batch_id"] != batch_id for r in body["recommendations"])
    assert body["held_at_current_price"] == 1


@pytest.mark.asyncio
async def test_another_stores_history_is_not_used():
    org_id, store_id, city, batch_id = await _seed()
    _, other_store, _, other_batch = await _seed()
    await _set_policy_and_history(other_store, await _product(batch_id), "sigmoid", units_per_event=4)
    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        (await db.get(DarkStore, store_id)).markdown_policy = "dp"
        await db.commit()

    async with _client() as client:
        res = await client.get("/api/v1/decision-loop/", params={"city": city}, headers=_bearer(org_id))
    item = next(r for r in res.json()["recommendations"] if r["batch_id"] == batch_id)
    assert item["policy"] == "sigmoid"
    assert "No recorded sales" in item["fallback_reason"]


@pytest.mark.asyncio
async def test_only_admins_of_the_store_organization_can_switch_policy():
    org_id, store_id, city, _ = await _seed()
    other_org, _, _, _ = await _seed()
    url = f"/api/v1/decision-loop/stores/{store_id}/markdown-policy"
    async with _client() as client:
        as_gm = await client.put(url, json={"policy": "dp"}, headers=_bearer(org_id, "store-gm"))
        as_other_admin = await client.put(url, json={"policy": "dp"}, headers=_bearer(other_org, "admin"))
        bad_value = await client.put(url, json={"policy": "greedy"}, headers=_bearer(org_id, "admin"))
        ok = await client.put(url, json={"policy": "dp"}, headers=_bearer(org_id, "admin"))
        listed = await client.get("/api/v1/decision-loop/policies", params={"city": city}, headers=_bearer(org_id))
        other_view = await client.get("/api/v1/decision-loop/policies", params={"city": city},
                                      headers=_bearer(other_org))

    assert as_gm.status_code == 403
    assert as_other_admin.status_code == 404
    assert bad_value.status_code == 422
    assert ok.status_code == 200 and ok.json()["markdown_policy"] == "dp"
    assert [s["markdown_policy"] for s in listed.json()["stores"]] == ["dp"]
    assert other_view.json()["stores"] == []

    clear_current_tenant_id()
    async with AsyncSessionLocal() as db:
        audit = await db.scalar(select(AuditLog).where(
            AuditLog.action == "MARKDOWN_POLICY_CHANGE", AuditLog.target_id == store_id))
    assert audit.previous_state == {"markdown_policy": "sigmoid", "exploration_rate": 0.0}
    assert audit.new_state["markdown_policy"] == "dp"


def test_plans_are_fast_enough_for_a_full_queue():
    import time
    start = time.perf_counter()
    for quantity in range(150, 200):  # 50 distinct batches, no cache hits
        mp.dp_plan(quantity, 80.0, 0.5, 20.0, 1.0)
    assert time.perf_counter() - start < 5.0
