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

## Highest-priority next work

1. Replace legacy synthetic E2E tests with isolated contract tests that create their own tenant, store, inventory batch and source order events.
2. Add cross-tenant negative tests for every read and mutation route.
3. Connect one real OMS/POS/WMS provider and verify ingestion, retries, idempotency, freshness and outage behavior in staging.
4. Add stock reconciliation and explicitly enforce available inventory before a transshipment or markdown can be applied.
5. Evaluate expiry recommendations against real operator outcomes before making savings claims.
6. Remove all production-facing local passport, demo persona, and simulated operational fallbacks, or label them visibly as sandbox-only.
7. Complete PostgreSQL staging migration, backups/restore drill, monitoring, alerts, and mobile/accessibility QA.
