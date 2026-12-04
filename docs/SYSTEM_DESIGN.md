# Darkstori system design

**Status:** describes the code as of 4 December 2026. Every behaviour below is
implemented and, where marked, covered by tests. Planned work is listed
separately under [Known gaps](#10-known-gaps) and [Evaluation](#9-evaluation),
never mixed into the description of what exists. This document contains no
latency or accuracy figures because none have been measured under a stated
workload yet; section 8 says how they will be produced.

## 1. Scope and maturity

| Component | Maturity | Notes |
| --- | --- | --- |
| Auth, tenancy, audit | Implemented, tested | JWT access + rotating refresh tokens, roles, session-level tenant isolation |
| Order-event ingestion | Implemented, tested | HMAC-signed webhook and authenticated API; idempotent on a unique constraint |
| Expiry markdown decision loop | Implemented, tested | Rule-based recommendation, explicit decision state machine, transactional outbox, optimistic locking; UI at `/decisions` |
| Dispatch batching | Algorithm implemented | Clarke-Wright savings over haversine distance at a fixed speed; no road network or live telemetry |
| Slotting | Algorithm implemented | Simulated annealing on a built-in sample layout |
| Demand forecasting | Prototype | Training pipeline exists; only a synthetic sanity check has been run |
| Vision quality check | Prototype | Client-side colour analysis; item detection is simulated; no ML model |
| Expansion, cannibalization, economics | Scenario tools | Heuristic models for exploration, not investment recommendations |

## 2. Architecture

```mermaid
flowchart LR
    subgraph Client["React + Vite SPA"]
        UI[Feature pages]
    end
    subgraph API["FastAPI (async)"]
        MW["Middleware: latency → rate limit → tenant scope → gzip → idempotency → CORS → metrics"]
        R[Routers /api/v1/*]
        S[TenantScopedSession]
    end
    OMS[OMS / storefront] -- "HMAC-signed webhook" --> R
    UI -- "JWT bearer" --> MW --> R --> S
    S --> DB[(PostgreSQL / SQLite in dev)]
    R <--> C[(Redis, in-process fallback)]
    DB -- "LISTEN/NOTIFY (Postgres) or polling (SQLite)" --> WS["Socket.IO (token on connect, org rooms)"] -- "JWT in handshake" --> UI
    DB -- "outbox_events (pending)" --> W[Outbox worker] -- "signed, at-least-once" --> CAT[Retailer catalog]
```

Schema changes go through Alembic (`backend/alembic/versions`, head
`008_decisions_outbox_locking`). Shared databases are rejected at startup unless
they are at the Alembic head.

## 3. Multi-tenancy

Every organization-owned table carries `organization_id`. Isolation is enforced
in the data layer, not per route, so a route that forgets a `WHERE` clause
still cannot read or write another tenant's rows.

**Resolving the tenant (fail closed)** – `backend/core/tenant.py`

| Request | Tenant context |
| --- | --- |
| Valid access token with an org claim | that organization |
| Valid token without an org, missing token, invalid token, refresh token | `0` – the unassigned demo workspace (`organization_id IS NULL` rows only) |
| Explicit allowlist (`/api/v1/auth/*` without a token, the signed webhook, public QR passport lookup) | none; these handlers scope their own queries |

**Read path** – `TenantScopedSession.execute` adds
`with_loader_criteria(Model, Model.organization_id == tenant)` for every mapped
model with an `organization_id`, including inside joins and aliases. Bulk
`UPDATE`/`DELETE` statements get the same predicate.

**Write path** – a `before_flush` listener on the sync session class. It runs
for explicit flushes, autoflush and `commit()` alike. (An earlier version
overrode `AsyncSession.flush()`, which `commit()` never calls, so the guard did
not run for most routes.) It:

1. stamps new rows with the caller's organization and rejects rows claiming
   another one;
2. requires every row with a `store_id` to belong to that store's organization,
   deriving it from the store when no tenant is set (seeds, jobs).

**Tests** – `backend/tests/unit/test_route_auth_and_tenant_isolation.py`
replays the cross-tenant read and write exploits, the commit-path stamping and
the store-ownership rule.

## 4. Authentication and authorization

- Access tokens are short-lived JWTs; refresh tokens are long-lived, stored by
  `jti`, rotated on use and revocable. Refresh tokens are rejected as API
  credentials.
- Every `POST/PUT/PATCH/DELETE` route depends on `verify_token`; price, cash,
  slotting and expansion commits also require a role (`require_roles`).
- A route-table test walks FastAPI's dependency graph and fails if a write route
  is reachable without `verify_token`, unless it is on an explicit, commented
  allowlist (login, registration, refresh, password reset, signed webhook).

## 5. Order-event ingestion

`POST /api/v1/ingestion/storefront/webhook/receive`

1. Verify `HMAC-SHA256(body)` with a constant-time compare (hex or base64).
2. Bind the organization from `X-Darkstor-Organization` as the tenant context.
3. Require the referenced store to belong to that organization.
4. Insert into `order_events`, which has a unique constraint on
   `(organization_id, source, source_event_id)`. A concurrent duplicate that
   loses the constraint race returns `duplicate_ignored`, not a 500.
5. Write an audit row in the same transaction.

The in-process dedup set is only a fast path and is updated after the commit;
the database constraint is the source of truth. Analytics read `order_events`
only; synthetic benchmark rows live in a separate `orders_synthetic` table.

## 6. Expiry markdown decision loop

```
near-expiry batch ──► recommendation ──► operator decision ──► outbox event ──► outcome
  (≤24 h to expiry,     (store's policy:      (apply / defer /      (catalog price,    (sold / wasted /
   recorded freshness)   rule or DP plan)      dismiss, role check)  async delivery)    remaining units)
```

**Recommendations** are computed on read from `product_batches`; nothing is
stored until an operator acts. The recommendation id embeds the batch id and
expiry, so a recommendation for a batch whose expiry changed is rejected
(`409`).

**Markdown policy** (`backend/services/markdown_policy.py`), chosen per store
in `dark_stores.markdown_policy` by an admin (`PUT
/decision-loop/stores/{id}/markdown-policy`, audited):

- `sigmoid` (default): discount from recorded freshness alone.
- `dp`: a finite-horizon dynamic programme over (hours left, units on hand)
  that maximises expected revenue minus disposal cost
  (`backend/services/markdown_dp.py`). Demand per hour is the product's
  full-price stock depletion at that store over the last 14 days (WMS stock
  decreases in `stock_ledger`), scaled by a constant price elasticity (1.5,
  from the FreshRetailNet-50K estimate) and a linear freshness penalty. The
  offline simulator calls the same solver, so the evaluated policy is the
  shipped one.
- A `dp` store falls back to the rule, and says why, when the product has
  fewer than 3 stock decreases over 24 h of history, the batch has no
  freshness reading, or it has more than 500 units.
- Whichever policy is active, the other is computed as a shadow and shown
  next to it, with the model's expected net revenue and leftover units for
  plan, rule and no markdown. Applied decisions store the policy, its inputs
  and those estimates (`markdown_decisions.policy`, `policy_snapshot`), so
  recorded outcomes can later be compared per policy.

A solve is `O(H · D · K · Q)` for `H` hours, `D` discount levels, `Q` units and
`K` ≈ peak hourly demand (the Poisson tail beyond `λ + 12√λ` is dropped). A full
plan is one solve plus three policy evaluations (plan, rule, no markdown), each
batching every discount level into one table per hour. Over 24 h it takes about
7–8 ms for 50 units and 18 ms (NumPy 2.2) to 59 ms (the pinned NumPy 1.26) for
200 units, and is cached by input.

**Decisions** live in `markdown_decisions`, one row per
`(batch_id, recommendation_key)`, with an explicit state machine
(`backend/services/decisions.py`):

| From | apply | defer | dismiss | record outcome |
| --- | --- | --- | --- | --- |
| (none) | applied | deferred | dismissed | – |
| deferred | applied | deferred | dismissed | – |
| applied | – | – | – | completed |
| dismissed, completed | – | – | – | – |

Any other move is `409`. `audit_logs` still receives an append-only entry for
every decision but is never read back for workflow state (it used to be, with
capped JSON scans). Migration `008` backfills decisions from that audit
history.

**One transaction per decision.** Apply changes the batch price, writes an
optional `stock_ledger` recount entry, the decision row, the audit entry and an
`outbox_events` row, and commits once. Nothing leaves the process inside the
request: previously the catalog webhook was called *before* the commit, so a
failed commit left the retailer's catalog with a price the database never
recorded.

**Concurrency.**

- Two concurrent decisions on one recommendation: the unique constraint lets
  one commit; the other gets `IntegrityError` → `409`.
- Two concurrent edits of one batch: `product_batches.version_id` is a
  SQLAlchemy `version_id_col`, so every ORM `UPDATE` is
  `... WHERE id = ? AND version_id = ?`; the loser raises `StaleDataError`,
  which the API maps to `409` everywhere. The queue also returns
  `batch_version` and the client sends it back, so an apply based on a stale
  screen is rejected before any write.

**Outbox delivery** (`backend/services/outbox.py`). A background worker
claims due rows (`FOR UPDATE SKIP LOCKED` on PostgreSQL, so several API
instances never send the same row at once), POSTs them and records the result:

- `2xx` → `delivered`;
- network errors, `5xx`, `408`, `425`, `429` → retry after 30 s, 60 s, 120 s …
  capped at 1 h;
- other `4xx`, or 8 failed attempts → `dead`, visible at
  `GET /decision-loop/outbox`; an admin can re-queue it.

Requests are signed `HMAC-SHA256(secret, "<unix ts>." + body)` and carry
`X-Darkstor-Event-Id`. Delivery is at-least-once (a crash between send and
commit re-sends), so receivers de-duplicate on the event id. With no
`CATALOG_WEBHOOK_URL` / `CATALOG_WEBHOOK_SECRET` configured the worker does not
start and events stay `pending`; the UI says so.

**Outcomes.** `GET /decision-loop/impact` aggregates `completed` decisions
only: operator-reported sold, wasted and remaining units. It makes no claim
about avoided waste or causal effect.

## 7. Realtime (Socket.IO)

`backend/core/realtime.py`. A connection must present an access token in the
handshake `auth` payload (or an `Authorization` header); tokens in the query
string are ignored because URLs are logged. The server stores the identity in
the socket session and joins the connection to `org:<id>` (`org:0` for the
demo workspace). A client may additionally join `org:<id>:store:<store_id>`
only for a store its organization owns. Server code emits through
`emit_to_tenant` / `emit_to_store`; there is no broadcast of tenant data.
(Before: anonymous connections, free-form room names, every event broadcast to
everyone — and `enter_room` was never awaited, so rooms did not work at all.)

## 8. Algorithms

| Engine | Method | Inputs today | Complexity |
| --- | --- | --- | --- |
| Markdown rule | Sigmoid of recorded freshness → discount | `product_batches` | O(1) per batch |
| Markdown plan | Finite-horizon DP over (hour, stock), Poisson demand, shared by API and simulator | `product_batches`, WMS depletion in `stock_ledger`, elasticity prior | O(H · D · K · Q) per batch (§6) |
| Dispatch batching | Clarke-Wright savings, capacity- and time-limited | haversine distance, fixed 18 km/h | O(n² log n) |
| Slotting | Simulated annealing, exponential cooling | built-in sample layout and pick frequencies | O(iterations × swap cost) |
| Pick route | 2-opt, in the browser on the main thread | ~11 sample waypoints | O(n²) per pass |
| Rider clusters | k-means, in the browser | sample orders from the dispatch API | O(k · n · iterations) |
| Catchment | Huff gravity model | configured candidate sites | O(sites × competitors) |

## 9. Evaluation

Each result below comes from a script that writes its own report into
[`docs/evaluation/`](evaluation/README.md); numbers are not typed by hand.

**Demand forecasting** ([report](evaluation/demand_forecast.md),
`backend/ml/forecast_eval.py`). Public perishable-retail data
(FreshRetailNet-50K: 50,000 store × SKU daily series), 90 training days and a
7-day time-based holdout. Every feature is lagged at least 7 days, so the
whole holdout week is forecast from one origin without reading holdout values;
unit tests tamper with the holdout to prove that. A global LightGBM model
(Tweedie loss) reaches WAPE 33.0 % against 36.1 % for the best of four simple
baselines (7-day moving average), an 8.6 % relative reduction. Because sales are
censored by stockouts, metrics are also reported on fully in-stock days only
(30.0 % vs 32.5 %). The model is worse than the baseline in four of 28
categories, and the report lists them.

**Price response.** A within-series fixed-effects log-log regression on the same
data gives an own-discount elasticity of 1.54 (95 % cluster-bootstrap interval
1.52–1.56). This is associational: discounts are not randomised, so it is a
prior for the simulator, not a causal estimate.

**Markdown policy** ([report](evaluation/markdown_policy.md),
`backend/ml/markdown_policy_sim.py`). A Poisson demand simulator with stated
assumptions compares no markdown, late clearance, fixed steps, the production
sigmoid rule, a dynamic-programming policy solved once with a deliberately wrong
prior, and the DP optimum for the true parameters (an upper bound). Policies
share random numbers, so differences are paired. The DP value matches the
simulated mean, which checks the simulator and the solver against each other.
Across 20 elasticity × demand-load cells, the production sigmoid rule loses a
median 16.8 % of batch value against the optimum and is worse than no markdown
in 14 cells, because it discounts by age alone and ignores stock and demand.
The fixed-prior DP loses a median 1.4 %. `GET /api/v1/decision-loop/policy-simulation`
serves the same simulator, labelled as simulation.

**Load** ([report](evaluation/load_test.md), `loadtest/run_load.py`). A
closed-loop client against a local uvicorn server and a throwaway SQLite file.
Two defects it found are fixed: a shared SQLite connection that failed most
concurrent writes, and a rate limiter that answered 500 instead of 429. For
PostgreSQL capacity, `loadtest/ingestion.k6.js` runs an open-model test with
pass/fail thresholds against a staging deployment.

**Not yet evaluated.** Real waste reduction or profit uplift. That needs
operator outcomes recorded through the decision loop, ideally with some stores
or SKUs held back on the current policy.

`backend/ml/dry_run_benchmarks.py` (`/api/v1/ml/benchmark`) still trains on
synthetic rows from a known formula and says so in its payload; it is a pipeline
check, not forecast accuracy. `/api/v1/benchmarks/*` returns single-process
engine timings for spotting regressions.

## 10. Known gaps

| Gap | Risk | Planned fix |
| --- | --- | --- |
| One platform-wide webhook secret; org header not covered by the signature | a secret holder can target any org | per-tenant secrets, signed org and timestamp, replay window |
| Idempotency middleware lock is `get` then `set` | concurrent duplicates can both run | atomic `SET NX` in the cache layer |
| Vision passports store freshness/weight that may not have been measured | passports overstate verification | nullable measurements and an explicit "not measured" state |
| Socket.IO identity is checked at connect only; a revoked or expired token keeps its connection until it drops | events reach a signed-out user for the life of the socket | periodic re-validation or disconnect on logout/revocation |
| Core `UPDATE` statements and raw SQL bypass the batch version check (none touch `product_batches` today) | a future bulk job could interleave with an operator edit | keep batch writes on the ORM or add `version_id` to the `WHERE` |
| The outbox worker holds its row locks while it sends (5 s timeout per event, 50 events per pass) | a slow receiver delays other events in that pass | claim-then-release with a lease column if receivers are slow |
| Outcome recording does not move stock (sold/wasted units are not posted to `stock_ledger`) | inventory and reported outcomes can disagree | post outcome deltas to the ledger in the same transaction |
| Four `BaseHTTPMiddleware` layers and a second token decode on every request | about 15 ms of plumbing per request even for an idempotent duplicate | rewrite tenant, rate-limit, latency and idempotency middleware as plain ASGI; decode the token once per request |
| Forecast evaluated from one origin (one holdout week) | the 8.6 % improvement may not hold in other weeks | rolling-origin backtest over several weeks with a paired bootstrap interval |
| Elasticity is estimated from observational discounts | the simulator prior may be biased (discounts follow slow sales) | randomised price tests or an instrument; per-category estimates |
| Stores default to the age-only sigmoid rule; the plan is opt-in per store | the simulation says the rule over-discounts | compare recorded outcomes per policy (`markdown_decisions.policy`), then change the default |
| The plan's demand is WMS stock depletion: it includes write-offs and is censored by stockouts | demand is over- or under-stated for some products | ingest order line items and estimate demand from sales, with stockout hours flagged |
| One elasticity (1.5) and one freshness penalty for every product | wrong discounts for very elastic or inelastic categories | per-category estimates from recorded markdown outcomes |
| Markdowns are per batch, but quick-commerce listings price a SKU | a store with two batches of one SKU cannot show two prices | price at the SKU level and plan over the SKU's combined stock |
| The plan assumes prices may rise again later; the API only ever lowers them | a later hour's plan may want a higher price it cannot set | add the current discount to the DP state (×9 states) if this shows up in outcomes |
| Pages still on sample data (playbooks, inbound dock, portfolio, picker wave, markdown explorer) | visible but labelled "Simulation · sample data" | connect to recorded data or remove |
