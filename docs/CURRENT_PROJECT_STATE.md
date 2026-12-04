# Darkstori current project state

**Reviewed:** 22 November 2026  
**Repository status:** active implementation; not ready to be represented as a fully autonomous quick-commerce operating system.

## Product map

| Area | Current status | Evidence and limit |
| --- | --- | --- |
| Workspace and authentication | Implemented | Registration creates an organization and scoped user; server routes still need systematic cross-tenant contract coverage. |
| Stores, batches, ledger and audit | Implemented | Database-backed records and write routes exist. Inventory actions require a store context. |
| Expiry decision loop | Implemented as decision support | Recorded freshness/expiry produces a markdown recommendation; operator approval and final outcome are required. It does not calculate causal savings. |
| OMS/dispatch ingestion | Foundation implemented | `POST /api/v1/ingestion/orders` stores idempotent, source-attributed order events. An upstream system still needs to be connected. |
| Order analytics | Implemented for ingested events | Trends, heatmap and source comparisons read `order_events`; historical synthetic benchmark rows are excluded. |
| Maps and place search | Implemented with provider dependency | Works with the configured geocoder/OSM setup. National production volume requires a contracted or self-hosted provider. |
| Forecasting and ML registry | Prototype / partial | Model metadata and heuristic fallbacks exist; no production evaluation evidence, data quality process, or drift response is complete. |
| Dispatch, transshipment and slotting | Mixed | Slotting can use recorded batch data. Route, swarm and grid outputs remain simulations or unavailable until telemetry and inventory integrations exist. |
| Vision quality and quality passports | Prototype | Frontend can use device media but has local fallback identifiers and simulated defect paths. It is not a certified computer-vision inspection system. |
| Expansion and cannibalization | Scenario analysis | Outputs are heuristic or simulation results, not lease or investment recommendations. |

## Verification on 22 November 2026

- Backend compilation and flake8 syntax linting passed (0 errors).
- 56 focused backend unit tests passed.
- Fresh SQLite Alembic migration completed through revision `006_order_events`.
- Frontend tests passed: 4 files / 9 tests.
- Frontend production build passed.
- Frontend ESLint completed with 0 errors (fixed undefined `Smartphone` in CommandPalette and JSX `{lat}`/`{lon}` in BenchmarksPage).

## Security hardening on 4 December 2026

- Tenant scoping now fails closed: anonymous and invalid-token requests see
  only the unassigned demo workspace (previously: every organization's rows).
  Cross-tenant paths are an explicit allowlist in `backend/core/tenant.py`.
- Every write route requires a verified access token; money and price changes
  also require a role. `backend/tests/unit/test_route_auth_and_tenant_isolation.py`
  walks the live route table, so a new unauthenticated write route fails CI.
- Refresh tokens are no longer accepted as API credentials.
- `product_batches.organization_id` added (migration `007_product_batch_ownership`,
  backfilled from the owning store).
- The dynamic-markdown endpoint now requires an exact `batch_id` and no longer
  reports a catalog sync it does not perform.
- A hardcoded database credential was removed from `database/connection.py`.
  It remains in git history, so the credential itself must be rotated.

Known remaining items: Socket.IO connections are unauthenticated and can join
any room; the inbound webhook uses one platform-wide secret with an unsigned
organization header; the decision loop calls the catalog webhook before the
database commit (needs a transactional outbox).

## Credibility cleanup on 4 December 2026

Goal: nothing on screen or in an API response states a number or an action
that did not happen.

- `/api/v1/ml/benchmark` now trains and scores models on each run (no typed-in
  fallback rows, no Prophet row that was never trained) and labels the result
  `data_source: synthetic_generator`. It includes a mean baseline. On the
  synthetic generator XGBoost reaches MAE ≈ 125 orders against ≈ 921 for the
  baseline. This shows the pipeline works; it is **not** forecast accuracy.
- `/api/v1/benchmarks/summary` read keys the slotting engine never returned,
  so it always showed a typed-in "34 %" reduction. It now reports the engine's
  own values (≈ 11.6 % on the sample layout). The micro-benchmark no longer
  silently caps iterations at 100.
- Idempotency cache keys now include tenant, method and path (a replayed key
  could previously return another tenant's response).
- Startup no longer stamps an unmigrated PostgreSQL database as "at head".
- Removed mock-only pages (NOC, Pan-India directory, Holodeck) and ten unused
  decorative components. Old URLs redirect to `/expansion`.
- UI actions that previously showed success without doing anything (ERP send,
  catalog price push, cluster assignment, COD deposit on failure, locally
  invented QR passports, deleting the offline pick queue on reconnect) now
  say what actually happened. Pages still on sample data carry a visible
  "Simulation · sample data" notice.
- `docs/SYSTEM_DESIGN.md` rewritten to describe only implemented behaviour, with
  a known-gaps table.

Verification: backend 461 passed / 6 failed (pre-existing: one sidebar E2E,
two CodeQL webhook tests, three stale inbound-webhook tests) / 27 skipped;
CI unit suite 141 passed; flake8 CI selection 0; migrations apply through
`007`; frontend vitest 9/9. The frontend build and ESLint fail on parse errors
in in-progress edits to `DispatchPage.jsx` and `InventoryPage.jsx`.

## Decision-loop depth on 4 December 2026

- `markdown_decisions` table with an explicit state machine
  (applied / deferred / dismissed / completed) replaces reading workflow state
  back out of audit-log JSON. Migration `008` backfills it from the audit trail.
- Transactional outbox: the catalog price event is written in the same commit
  as the price change and delivered by a background worker with signed
  requests, capped exponential backoff and a dead-letter state. The request
  path no longer makes any outbound HTTP call.
- Optimistic locking on `product_batches` (`version_id`) and on decisions;
  stale writes return `409`. The UI sends the `batch_version` it displayed.
- Socket.IO requires an access token on connect and only joins rooms of the
  caller's organization; all server emits are tenant-routed.
- The decision queue is mounted at `/decisions`. The "policy proof" panel is
  relabelled as a simulation on generated batches.

Verification: backend 491 passed / same 6 pre-existing failures / 27 skipped;
CI unit suite 171 passed (30 new in
`backend/tests/unit/test_decision_loop_outbox_realtime.py`); migrations
up/down/up through `008`; frontend vitest 9/9. Mutation check: removing the
batch version column or accepting tokenless sockets fails 5 of the new tests.

## Evidence on 4 December 2026

- Forecast evaluation on public data: `backend/ml/forecast_eval.py` scores four
  baselines and a global LightGBM model on FreshRetailNet-50K with a 7-day
  time-based holdout and lag ≥ 7 features. WAPE 33.0 % vs 36.1 % (7-day moving
  average); in-stock days 30.0 % vs 32.5 %; worse than the baseline in four
  categories. Own-discount elasticity 1.54 (1.52–1.56), associational.
- Markdown policy simulation: `backend/ml/markdown_policy_sim.py` replaces
  `evaluate_markdown_policy.py`, which simulated a different rule from
  production, had a "FIFO" baseline that applied a markdown and reported a
  deterministic "measured uplift". The new simulator uses the production
  sigmoid (moved to `backend/services/markdown_rule.py`), Poisson demand,
  common random numbers and a DP oracle. The production rule is worse than no
  markdown in 14 of 20 cells; a fixed-prior DP policy has median regret 1.4 %.
  `/decision-loop/backtest` became `/decision-loop/policy-simulation`, and the
  decision queue panel shows it with its assumptions.
- Load test: `loadtest/run_load.py` (local, SQLite) and
  `loadtest/ingestion.k6.js` (staging, open model, thresholds). Fixed what it
  found: file SQLite shared one connection across requests (most concurrent
  writes failed), a duplicate-ingestion race returned 500, duplicates returned
  201, and the rate limiter returned 500 instead of 429.
- Reports and regeneration commands: `docs/evaluation/README.md`.

## Inventory-aware markdown plan on 4 December 2026

- `backend/services/markdown_dp.py`: one DP solver for the API and the
  simulator, vectorised (Poisson tables in NumPy, one matrix product per hour,
  truncated pmf). Tested against a direct Bellman recursion.
- `backend/services/markdown_policy.py`: per-store policy (`sigmoid` default,
  `dp` opt-in), demand from 14 days of WMS stock depletion, fallback to the
  rule with a stated reason, shadow suggestion and model estimates.
- Migration `009_markdown_policy`: `dark_stores.markdown_policy`,
  `markdown_decisions.policy` and `policy_snapshot`.
- API: the queue and apply use the store's policy; `GET /decision-loop/policies`,
  admin-only `PUT /decision-loop/stores/{id}/markdown-policy` (audited);
  the queue reports batches the plan holds at full price.
- Fixed: the shrinkage reason written to `stock_ledger.reason` (VARCHAR(50))
  could exceed 50 characters, which PostgreSQL rejects.
- UI: per-store policy panel (admins can switch) and, on each queue item, the
  active policy, the other policy's suggestion, fallback reason and model
  estimate with its assumptions.

## Highest-priority next work

1. Replace legacy synthetic E2E tests with isolated contract tests that create their own tenant, store, inventory batch and source order events.
2. Add cross-tenant negative tests for every read and mutation route.
3. Connect one real OMS/POS/WMS provider and verify ingestion, retries, idempotency, freshness and outage behavior in staging.
4. Add stock reconciliation and explicitly enforce available inventory before a transshipment or markdown can be applied.
5. Evaluate expiry recommendations against real operator outcomes before making savings claims.
6. Remove all production-facing local passport, demo persona, and simulated operational fallbacks, or label them visibly as sandbox-only.
7. Complete PostgreSQL staging migration, backups/restore drill, monitoring, alerts, and mobile/accessibility QA.
