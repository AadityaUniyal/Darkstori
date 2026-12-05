# Darkstori system design

**Status:** describes the code as of 5 December 2026. Every behaviour below is
implemented and, where marked, covered by tests. Planned work is listed
separately under [Known gaps](#10-known-gaps), never mixed into the
description of what exists. Measured figures appear only in
[Evaluation](#9-evaluation), each with the script that produced it.

## 1. Scope and maturity

| Component | Maturity | Notes |
| --- | --- | --- |
| Auth, tenancy, audit | Implemented, tested | JWT access + rotating refresh tokens, roles, session-level tenant isolation |
| Stock ingestion and ledger | Implemented, tested | Snapshots become append-only movements; idempotency keys stored in Postgres; stale snapshots ignored |
| Order-event ingestion | Implemented, tested | Webhook signed per organization (org and timestamp in the signed string, 5-minute window) and authenticated API; idempotent on a unique constraint |
| Expiry markdown decision loop | Implemented, tested | Rule or DP policy per store, explicit decision state machine, transactional outbox, optimistic locking, outcomes posted to the ledger; UI at `/decisions` |
| Public sandbox | Implemented, tested | Shared sample workspace that reseeds itself; a stand-in catalog receiver so outbox delivery can be watched |
| Demand estimate for pricing | Implemented, evaluated | Stockout-aware (censored Poisson) rate with a time-of-day profile and pooling across stores, backtested on 50,000 series; feeds the live plan |
| Policy evaluation | Implemented, evaluated in simulation | Guarded price exploration logs a propensity with every applied markdown; DM / IPS / SNIPS / DR estimates served live |
| Demand forecasting (daily) | Evaluated offline | LightGBM backtest on a public dataset, single and rolling origin; not used by the plan |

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
`011_drop_legacy_tables`, which removed the tables of features cut from the
product). Shared databases are rejected at startup unless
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
| Explicit allowlist (`/api/v1/auth/*` without a token, the signed webhook) | none; these handlers scope their own queries |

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
- Every `POST/PUT/PATCH/DELETE` route depends on `verify_token`; applying a
  markdown, recording an outcome, ingesting stock, changing a store's policy
  and re-queuing a dead outbox event also require a role (`require_roles`).
- A route-table test walks FastAPI's dependency graph and fails if a write route
  is reachable without `verify_token`, unless it is on an explicit, commented
  allowlist (login, registration, refresh, password reset, signed webhook).

## 5. Order-event ingestion

`POST /api/v1/ingestion/storefront/webhook/receive`

1. Look up the signing secret of the organization in `X-Darkstori-Organization`
   (`organizations.inbound_webhook_secret`, Fernet-encrypted at rest, created and
   rotated by an admin through `POST /ingestion/storefront/webhook/secret/rotate`).
2. Verify `X-Darkstori-Signature: t=<unix>,v1=<HMAC-SHA256(secret, "t.org.body")>`
   with a constant-time compare (`backend/services/inbound_webhook.py`). The
   organization and timestamp are inside the signed string, so a request cannot be
   re-addressed to another workspace, and it stops verifying 5 minutes after it was
   signed. An organization without a secret is refused. The old platform-wide,
   body-only signature is accepted only behind `ALLOW_LEGACY_INBOUND_SIGNATURE`.
3. Bind the organization as the tenant context.
4. Require the referenced store to belong to that organization.
5. Insert into `order_events`, which has a unique constraint on
   `(organization_id, source, source_event_id)`. A concurrent duplicate that
   loses the constraint race returns `duplicate_ignored`, not a 500.
6. Write an audit row in the same transaction. A replay inside the window has
   the same event id and is answered `duplicate_ignored`.

The in-process dedup set is only a fast path and is updated after the commit;
the database constraint is the source of truth.

**Timestamps.** Every `DateTime` column is `TIMESTAMP WITHOUT TIME ZONE` holding
UTC. Sources send `Z` or an offset, so the column type (`UTCDateTime` in
`models.py`) converts aware values to UTC before binding. asyncpg rejects aware
values for a naive column; SQLite accepted them, so the defect was invisible
until the Postgres load test made every order insert fail.

**Idempotency-Key on other mutations** (`backend/core/idempotency.py`). The key
is scoped to tenant, method and path. One request per key runs: the lock is a
single atomic `SET NX EX` (`cache.set_nx`), released compare-and-delete by its
owner. A concurrent duplicate waits up to 5 s for the first response and
replays it, or gets `409` with `Retry-After`; it never runs the handler. A
completed 2xx response is stored for an hour with a fingerprint of the request
body, and the same key with a different body is refused with `422`. With Redis
the lock is shared by every instance (tested against a real Redis in CI with two
app instances); without it the lock is per process, and the routes that matter
have a database backstop: ingestion receipts, the `order_events` constraint and
the `(batch_id, recommendation_key)` constraint on decisions.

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
  (`backend/services/markdown_dp.py`). Demand per hour comes from
  `backend/services/demand.py`: the ledger is replayed into intervals between
  sales reports, counting only time with stock on the shelf; an interval whose
  sales emptied the shelf is *censored* (demand was at least what sold) and
  enters a Poisson likelihood as `P(D ≥ s)`. Exposure is weighted by a local
  hour-of-day profile, and the rate is shrunk toward the same product's rate at
  the organization's other stores (empirical-Bayes Gamma prior, 24 weighted
  hours), which also covers a product new to a store. Discounted sales
  (markdown outcomes, or below 98 % of full price) are excluded. The plan then
  applies a constant price elasticity (1.5, the FreshRetailNet-50K estimate),
  a linear freshness penalty and the same hour-of-day profile over the hours
  ahead. The offline simulator calls the same solver, so the evaluated policy is the
  shipped one.
- A `dp` store falls back to the rule, and says why, when the product has
  fewer than 3 sales reports over 24 h of history at this store and no other
  store of the organization sells it, the batch has no
  freshness reading, or it has more than 500 units.
- Whichever policy is active, the other is computed as a shadow and shown
  next to it, with the model's expected net revenue and leftover units for
  plan, rule and no markdown. Applied decisions store the policy, its inputs
  and those estimates (`markdown_decisions.policy`, `policy_snapshot`), so
  recorded outcomes can later be compared per policy.

**Exploration and policy evaluation.** If every applied discount came from the
store's policy, recorded outcomes could only say how that policy did. An admin
can set `dark_stores.exploration_rate` ε (at most 0.3): a share ε of
recommendations draws its discount uniformly from a guarded set (the plan's
grid values deeper than the current discount, at most 70 %, plus the policy's
own discount). Exploration never marks down a batch the policy would hold, the
operator still approves every markdown, and the receipt says when a discount
was drawn. The draw is a hash of the recommendation id, so the queue and the
apply request agree without storing anything. Every applied decision records
`propensity` = μ(a | x) = (1 − ε)·1[a = a₀] + ε / |A(x)|, what each policy would
have done, and the plan's expected net of holding each discount.
`GET /decision-loop/policy-evaluation` turns completed decisions into DM, IPS,
SNIPS and doubly robust estimates of each policy's net revenue share, with
intervals and effective sample size (`backend/services/ope.py`). Dismissed
recommendations have no outcome and are counted, not imputed. A target can only
be evaluated on decisions where the logging policy could have taken its action.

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
`X-Darkstori-Event-Id`. Delivery is at-least-once (a crash between send and
commit re-sends), so receivers de-duplicate on the event id. With no
`CATALOG_WEBHOOK_URL` / `CATALOG_WEBHOOK_SECRET` configured the worker does not
start and events stay `pending`; the UI says so.

In the public sandbox (`PUBLIC_SANDBOX=true`) the worker delivers to
`/api/v1/sandbox-catalog/receive`, a stand-in for a retailer's catalog that
checks the signature, a five-minute replay window and the event id, so an
applied price reaches `delivered` within seconds.

**Outcomes.** Recording an outcome (sold, wasted, remaining units and the
realized price) posts the units upstream has not already reported to
`stock_ledger` (`WRITTEN_OFF`, then `SOLD`, then any unexplained remainder as
`ADJUSTED`) and sets the batch to the remaining count, in the same transaction
as the decision. `GET /decision-loop/impact` aggregates `completed` decisions
only. It makes no claim about avoided waste or causal effect.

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
| Demand estimate | Censored-Poisson MLE (vectorised bisection), hour-of-day exposure, empirical-Bayes pooling | `stock_ledger` movements of the last 14 days, all stores of the organization | O(movements) per (store, product) |
| Markdown plan | Finite-horizon DP over (hour, stock), Poisson demand, shared by API and simulator | `product_batches`, the demand estimate, elasticity prior | O(H · D · K · Q) per batch (§6) |
| Exploration | ε-mixture over the guarded discount grid, deterministic per recommendation (hash) | the policy's discount, current discount | O(grid) |
| Off-policy evaluation | DM, IPS, SNIPS, DR with normal intervals; reward model = the plan's expected net of holding each discount (closed form `E[min(D, Q)]`) | completed `markdown_decisions` with propensity | O(decisions) |
| Forecast (offline) | LightGBM, Tweedie loss, features lagged ≥ 7 days | FreshRetailNet-50K | training on 50,000 series |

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
categories, and the report lists them. A rolling-origin backtest
([report](evaluation/demand_forecast_rolling.md)) refits at five weekly origins
inside the training period: pooled WAPE 33.2 % against 36.2 % for the 7-day
moving average, an 8.4 % reduction (paired bootstrap 95 % CI 8.2–8.6 %), and
the model wins all five folds.

**Demand estimate used by pricing** ([report](evaluation/demand_estimate.md),
`backend/ml/demand_eval.py`). The plan's hourly demand input
(`backend/services/demand.py`) is replayed on FreshRetailNet's hourly sales and
stock-out flags: 50,000 series, eight weekly origins, a 14-day history and a
72-hour target scored only on fully in-stock hours. Against the rate it
replaced (units sold ÷ hours elapsed), the censored-Poisson estimate with an
hour-of-day profile and empirical-Bayes pooling cuts mean Poisson deviance by
21.9 % (95 % CI 21.7–22.1 %) and hourly WAPE by 11.2 % (11.0–11.5 %). The
ablation shows where the gain comes from: the censoring correction alone barely
moves deviance on in-stock hours (1.231 → 1.223), the hour-of-day profile does
most of the work (0.963), and
pooling matters at cold start (−5.6 % deviance with two days of history). Two
controlled experiments isolate censoring. Capping real demand paths so that
evenings sell out (+37.5 % stock-out hours) moves the old estimate to 0.64× of
its uncapped value and the shipped one to 0.92×, and the shipped estimator's
deviance does not get worse under the cap (0.968 → 0.960) while the old one's
does (1.238 → 1.377).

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

**Off-policy evaluation** ([report](evaluation/off_policy_evaluation.md),
`backend/ml/ope_sim.py`). Before a store switches policy, the question is what
the new policy would have earned on the decisions already logged. With a known
ground truth (1,500 simulated batches, true elasticity drawn from 0.8–2.5, a
reward model that wrongly assumes 1.5 and sees the demand rate with noise), the
logging policy is the sigmoid rule plus guarded ε-exploration, and the target
is the DP plan. Over 300 replications per cell, the direct method stays biased
by about +1.7 points and its interval coverage falls to 0 % as logs grow; IPS is
unbiased but noisy; doubly robust stays within about ±1 point of the truth with
RMSE 3.1 points at ε = 0.2 and 1,000 decisions (1.8 at ε = 0.3 and 2,000) and
87–98 % coverage. Exploring raised the logged reward here (+1.6 points at
ε = 0.2) only because the default rule is weak. The live endpoint
`GET /api/v1/decision-loop/policy-evaluation` applies the same estimators to a
workspace's recorded outcomes and says "not enough data" below 30 logged
decisions.

**Load and duplicate retries** ([report](evaluation/load_test.md),
`loadtest/run_load.py`). Four local API workers against a temporary Neon
Postgres branch 245 ms away, closed-loop clients at 1, 16 and 64, then 20
rounds of 16 identical concurrent requests on each write path with rows
counted in SQL afterwards. Every order event, stock snapshot and markdown apply
produced exactly one row (and one outbox event per apply), with no 5xx. Server
time divided by the measured round-trip time gives about 10 sequential round
trips for a new order, 8 for a duplicate and 9–15 for a queue read, so from that
distance latency is the network, not the handler; the deployment sits in the
database's region. At 64 clients 11 of 427 new-order requests (2.6 %) exceeded
the client's 60 s timeout; the pool (4 × 30 connections) does not explain it,
and the cause is not yet diagnosed. The Postgres runs found three defects that
SQLite hid, all fixed: timezone-aware timestamps rejected by asyncpg (every
order insert failed), concurrent first snapshots answered 500, and a post-commit
refresh that cost three round trips per order. The script refuses a busy port
and stops the whole uvicorn process tree, after an orphaned server from one run
answered the next with a different signing key.

**Not yet evaluated.** Real waste reduction or profit uplift. That needs
operator outcomes recorded through the decision loop, ideally with some stores
or SKUs held back on the current policy.

The reports' JSON is served read-only at `GET /api/v1/evidence/{name}` and
rendered on the Evidence screen.

## 10. Known gaps

| Gap | Risk | Planned fix |
| --- | --- | --- |
| The deployment runs one worker without Redis, so the idempotency lock lives in that process | fine at one worker; with more workers or instances a duplicate reaching another process would run the handler (the database constraints still reject the second write with 409) | add a managed Redis before scaling out (the code needs only `REDIS_URL`) |
| Socket.IO identity is checked at connect only; a revoked or expired token keeps its connection until it drops | events reach a signed-out user for the life of the socket | periodic re-validation or disconnect on logout/revocation |
| Core `UPDATE` statements and raw SQL bypass the batch version check (none touch `product_batches` today) | a future bulk job could interleave with an operator edit | keep batch writes on the ORM or add `version_id` to the `WHERE` |
| The outbox worker holds its row locks while it sends (5 s timeout per event, 50 events per pass) | a slow receiver delays other events in that pass | claim-then-release with a lease column if receivers are slow |
| Four `BaseHTTPMiddleware` layers and a second token decode on every request | about 15 ms of plumbing per request even for an idempotent duplicate | rewrite tenant, rate-limit, latency and idempotency middleware as plain ASGI; decode the token once per request |
| Elasticity is estimated from observational discounts | the simulator prior may be biased (discounts follow slow sales) | randomised price tests or an instrument; per-category estimates |
| Stores default to the age-only sigmoid rule; the plan is opt-in per store | the simulation says the rule over-discounts | compare recorded outcomes per policy (`markdown_decisions.policy`), then change the default |
| The hour-of-day profile comes from FreshRetailNet (Chinese fresh retail) | Indian quick-commerce peaks (late evening) are underweighted | estimate the profile per store from its own sales once it has a few weeks |
| Exploration is on only in the sandbox, so live policy evaluation has simulated decisions only | the estimator is validated in simulation, not on real outcomes | switch on ε = 0.1–0.2 for a pilot store; the simulator says ~1,000 decisions give ±3 points |
| Each applied markdown is one bandit round (one discount held to the outcome) | a policy that would re-price within the batch's life is evaluated by its first price only | log every re-price as its own round if multi-step markdowns are added |
| One elasticity (1.5) and one freshness penalty for every product | wrong discounts for very elastic or inelastic categories | per-category estimates from recorded markdown outcomes |
| Markdowns are per batch, but quick-commerce listings price a SKU | a store with two batches of one SKU cannot show two prices | price at the SKU level and plan over the SKU's combined stock |
| The plan assumes prices may rise again later; the API only ever lowers them | a later hour's plan may want a higher price it cannot set | add the current discount to the DP state (×9 states) if this shows up in outcomes |
