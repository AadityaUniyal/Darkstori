<div align="center">

# Darkstori

### Markdown pricing for quick-commerce dark stores

**Which near-expiry batches should be discounted tonight, by how much, and did it work?**

[![CI](https://github.com/AadityaUniyal/Darkstori/actions/workflows/ci.yml/badge.svg)](https://github.com/AadityaUniyal/Darkstori/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)

**[Live demo → darkstori.vercel.app](https://darkstori.vercel.app)** · press *Try the sandbox*

</div>

---

Every night a dark store holds perishable stock that expires at midnight. Whatever is unsold is thrown
away. Today the discount is a rule of thumb applied by a tired shift manager, with no record of whether
it worked.

**Darkstori closes that loop.** It estimates real demand from the stock ledger, even when shelves sell
out. It plans the best discount for every batch with a dynamic program, and the manager approves it in
one tap. The new price reaches the storefront exactly once, and the recorded outcome makes the next
decision better.

```
 ingest stock & orders ─► estimate demand ─► plan the discount ─► manager approves
          ▲              (stockout-aware)     (DP over stock      │
          │                                    × hours left)      ▼
   record what sold ◄──── storefront gets the price exactly once (transactional outbox)
          │
          └──► value other pricing policies from the logs (off-policy evaluation)
```

## Highlights

- 📉 **Demand that accounts for sold-out hours.** Once a shelf is empty, sales stop, so raw sales
  understate demand for the best sellers. A censored-Poisson estimate with empirical-Bayes pooling
  across stores cuts Poisson deviance by **21.9 %** on 50,000 real series.
- 🧮 **Pricing as a decision problem, not a rule.** A finite-horizon dynamic program over
  *(units left × hours to expiry)* chooses each discount. In simulation it loses a median **1.4 %** of
  batch value against the optimum. The age-only rule it replaces loses **16.8 %**.
- 🎲 **Learns from its own decisions safely.** Opt-in guarded exploration logs the probability of each
  price it suggests. That lets doubly-robust off-policy evaluation value a new policy *before* it goes
  live.
- 🔁 **Correct under retries and concurrency.** 960 identical concurrent requests on three write paths
  produced **exactly one row per key** on real Postgres. The guarantees come from idempotency keys,
  database receipts, a transactional outbox, optimistic locking and an explicit state machine.
- 🔐 **Multi-tenant by construction.** Tenant filters are applied in the data layer, so a query that
  forgets its `WHERE` clause still cannot cross tenants. Each tenant's webhooks are HMAC-signed, and
  tests replay real cross-tenant exploits.
- 📊 **Every number is reproducible.** Each figure below comes from a committed script that writes its
  own report. The reports are served by the API and shown on the app's **Evidence** screen.

## Results at a glance

| Question | Result | Kind | Report |
| --- | --- | --- | --- |
| Does the forecaster beat simple baselines? | WAPE **33.0 % vs 36.1 %** (7-day moving average), an 8.6 % reduction. Over 5 rolling origins: 8.4 % (95 % CI 8.2–8.6 %), winning every fold | Real data, offline | [forecast](docs/evaluation/demand_forecast.md), [rolling](docs/evaluation/demand_forecast_rolling.md) |
| Does the stockout-aware demand estimate beat the rate it replaced? | Poisson deviance **−21.9 %** (95 % CI 21.7–22.1 %), hourly WAPE −11.2 %, on 50,000 series × 8 origins | Real data, offline | [demand estimate](docs/evaluation/demand_estimate.md) |
| Does it hold up when shelves sell out? | When evenings are made to sell out (+37.5 % stockout hours), the old estimate falls to **0.64×** its true value and the new one stays at **0.92×** | Controlled experiment on real demand paths | same |
| How far is each pricing policy from optimal? | Median regret **1.4 %** of batch value for the DP plan vs **16.8 %** for the age-only rule (20 scenarios × 2,000 paired runs) | Simulation | [policies](docs/evaluation/markdown_policy.md) |
| Can a new policy be valued from logs before it goes live? | Doubly robust stays within about ±1 point of the truth: RMSE 3.1 points from 1,000 decisions at ε = 0.2, with 87–98 % interval coverage. The direct method's coverage falls to 1 % | Simulation with known truth | [off-policy evaluation](docs/evaluation/off_policy_evaluation.md) |
| Do duplicate retries ever write twice? | 960 identical concurrent requests on three write paths: **exactly one row per key**, no 5xx | Postgres (Neon) | [load test](docs/evaluation/load_test.md) |

> **Honesty note.** No real store runs Darkstori yet. The forecast and demand figures are measured on
> a public dataset ([FreshRetailNet-50K](docs/evaluation/README.md)). The policy comparison and the
> off-policy evaluation are simulations with known ground truth. The load test ran local API workers
> against a temporary Neon Postgres branch. Each report states which of these it is.

## The app

| Screen | What the store manager does there |
| --- | --- |
| **Tonight** | Works through the markdown queue: near-expiry batches, a suggested price with a *pricing receipt* explaining it, apply or dismiss in one tap, then record what sold. Admins set each store's policy and exploration rate, and the policy-evaluation panel values the alternative policy from logged decisions. |
| **Stock** | Sees every batch and its full movement ledger (received, sold, written off, adjusted). |
| **Evidence** | Sees how the pricing is tested: backtests, policy simulation, off-policy evaluation and the load test, each with its caveats. |

The design borrows from the shelf label itself: paper and ink, signage type, sticker yellow reserved
for markdown prices, and day and night-shift modes.

## How the pricing works

1. **Demand** (`backend/services/demand.py`). The full-price hourly rate is estimated from the stock
   ledger. Hours that ended sold out count as "at least this much" (censored-Poisson likelihood). An
   hour-of-day profile weights the exposure. A Gamma prior worth 24 hours of evidence pulls a sparse
   store toward the same product's rate at the organization's other stores. Discounted sales are
   excluded.
2. **Policy** (`backend/services/markdown_policy.py`, `markdown_dp.py`). Each store runs either a
   freshness rule or a dynamic-programming plan that maximises expected revenue minus disposal cost.
   The plan uses an assumed price response: elasticity 1.5, close to the 1.54 that a regression on
   the public data gives. Prices only ever go down. The other policy always runs as a shadow, so the
   two can be compared on every batch.
3. **Exploration** (opt-in, `backend/services/exploration.py`). With probability ε ≤ 0.3 a deeper
   discount is drawn from a guarded grid (never above 70 %, never on a batch the policy would hold).
   The draw is a hash of the recommendation id, so it is reproducible, and the propensity is stored
   with every applied markdown.
4. **Apply.** One transaction writes the price, the decision, an audit entry and an outbox event. A
   worker delivers the price to the storefront at least once, HMAC-signed and timestamped, and the
   storefront de-duplicates on the event id.
5. **Outcome and evaluation** (`backend/services/ope.py`). The recorded outcome posts sold and wasted
   units to the ledger. Each applied markdown is one bandit round, valued with direct-method, IPS,
   self-normalised IPS and doubly-robust estimators. Below 30 logged decisions the app answers "not
   enough data" instead of guessing.

## Engineering

**Correctness under retries and concurrency**

- **Append-only stock ledger.** Upstream systems send snapshots ("batch X has 18 units"). The ledger
  stores the movement (−6, `SOLD`) and updates the batch in the same transaction, so stock can
  always be recomputed. A snapshot older than the last applied one is ignored, so a replayed export
  cannot wind stock back.
- **Idempotency at three layers.**
  - **HTTP layer.** An `Idempotency-Key` middleware takes an atomic Redis `SET NX EX` lock, stores the
    response with a fingerprint of the body, and releases the lock with a compare-and-delete Lua
    script. A concurrent duplicate waits and replays, or gets `409` with `Retry-After`. It never runs
    the handler twice.
  - **Database receipts.** Ingestion keeps durable receipts in Postgres: the key, a hash of the
    payload, and the stored response.
  - **Unique constraints** are the last line of defence behind all of it.
- **Transactional outbox.** The decision and its outbound price event commit together. This fixed a
  real bug: the old code called the catalog *before* committing, so a failed commit left the
  storefront with a price the database never recorded. Workers claim rows with
  `FOR UPDATE SKIP LOCKED` and retry with capped exponential backoff. Events that keep failing are
  marked dead, where an admin can see them.
- **Concurrency control.** Optimistic locking (`version_id`) on batches and decisions, plus an
  explicit decision state machine (`backend/services/decisions.py`). An illegal transition gets `409`.

**Security and tenancy**

- **Isolation in the data layer.** `TenantScopedSession` adds the tenant filter to every query, joins
  included. A `before_flush` guard stamps and checks every write. Tenant resolution fails closed: an
  anonymous or invalid token sees only the demo workspace.
- **Per-tenant signed webhooks.** Each workspace has its own secret, Fernet-encrypted at rest. The
  signature covers the timestamp, the organization and the body, so a request cannot be replayed or
  re-addressed to another tenant.
- **Auth.** Access JWTs plus rotating, revocable refresh tokens. Role checks per route.
  A test walks FastAPI's dependency graph and fails if any write route is reachable without
  authentication. Rate limiting, bcrypt, a non-root container, and CodeQL in CI.

**Operations**

- **Migrations as code.** Alembic revisions 000–013 run up → down → up on SQLite and PostgreSQL 17 in
  CI. Every deploy migrates before the API starts, and a failed migration stops the deploy.
- **Tested on the real database.** The Postgres load test found three defects that SQLite had hidden,
  all fixed:
  - timezone-aware timestamps that asyncpg rejected, so every order insert failed;
  - concurrent first stock snapshots answering 500;
  - a post-commit refresh that cost three extra round trips per order.

## Architecture

```mermaid
flowchart LR
  WMS[WMS / POS / CSV] -- snapshots + idempotency key --> ING[Ingestion API]
  SF[Storefront webhooks] -- signed per tenant --> ING
  ING -->|one transaction| LEDGER[(stock_ledger + product_batches)]
  LEDGER --> DEMAND[Demand estimate<br/>censored Poisson + pooling]
  DEMAND --> POLICY[Markdown policy<br/>rule or DP plan<br/>+ guarded exploration]
  POLICY --> QUEUE[Tonight queue]
  QUEUE -- apply --> TX{{decision + propensity<br/>+ outbox event}}
  TX --> WORKER[Outbox worker] -- signed webhook --> CATALOG[Storefront catalog]
  QUEUE -- outcome --> LEDGER
  TX --> OPE[Policy evaluation<br/>DM / IPS / SNIPS / DR]
  subgraph Neon PostgreSQL
    LEDGER
    TX
  end
```

| Layer | Stack | Hosting |
| --- | --- | --- |
| Web app | React 18, Vite, Tailwind, TanStack Query, Zustand, Socket.IO client | Vercel (proxies `/api` and `/socket.io` to the API, so the browser stays same-origin) |
| API | FastAPI (async), SQLAlchemy 2 + asyncpg, Alembic, Socket.IO, Redis (optional), NumPy/SciPy | Render, Docker, same AWS region as the database |
| Database | PostgreSQL 17 (SQLite for local development and tests) | Neon |
| Evaluation | LightGBM, pandas, offline scripts in `backend/ml/` | Reports committed in `docs/evaluation/` |
| CI | GitHub Actions: tests, lint, migrations on Postgres 17, Docker build, frontend tests and build; CodeQL | GitHub |

Design, trade-offs and known gaps are in [`docs/SYSTEM_DESIGN.md`](docs/SYSTEM_DESIGN.md).

### Main endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/decision-loop/` | Tonight's queue with suggested prices and reasoning |
| `POST /api/v1/decision-loop/{id}/apply` · `/outcome` | Apply a markdown (accepts `Idempotency-Key`); record what sold |
| `GET /api/v1/decision-loop/policy-evaluation` | Value the store's other policy from logged decisions |
| `PUT /api/v1/decision-loop/stores/{id}/markdown-policy` | Set a store's policy and exploration rate (admin, audited) |
| `POST /api/v1/ingestion/orders` · `/inventory/batches[/bulk]` | Idempotent order and stock-snapshot ingestion |
| `POST /api/v1/ingestion/storefront/webhook/receive` | Signed inbound storefront events |
| `GET /api/v1/stock` · `/{batch_id}/movements` | Stock on hand and its ledger |
| `GET /api/v1/evidence/{name}` | The committed evaluation reports |

Interactive API docs are served at `/api/docs` when the API is running.

## Run it locally

```bash
cp .env.example .env              # then set POSTGRES_PASSWORD, JWT_SECRET_KEY, ENCRYPTION_KEY
docker compose up --build         # Postgres + API + web on http://localhost:8080
```

Without Docker (SQLite):

```bash
pip install -r backend/requirements/dev.txt
ENVIRONMENT=development SEED_DEMO_DATA=true ALLOW_DEMO_LOGIN=true uvicorn backend.app:app
cd frontend && npm ci && npm run dev
```

## Tests

```bash
python -m pytest backend/tests -q        # 210 tests: API contracts, ledger, tenancy, idempotency, estimators
cd frontend && npx vitest run && npm run build
```

Two backend tests need a real Redis and are skipped unless `TEST_REDIS_URL` is set; CI sets it.

## Reproducing the evaluations

Each command rewrites its report in `docs/evaluation/`. The dataset scripts read FreshRetailNet-50K
from `data/external/freshretailnet/`; the download commands are in
[`docs/evaluation/README.md`](docs/evaluation/README.md). The full demand backtest takes about 15
minutes.

| Report | Command |
| --- | --- |
| Forecast, single origin | `python -m backend.ml.forecast_eval` |
| Forecast, rolling origins | `python -m backend.ml.forecast_eval --rolling` |
| Demand estimate | `python -m backend.ml.demand_eval` |
| Policy simulation | `python -m backend.ml.markdown_policy_sim` |
| Off-policy evaluation | `python -m backend.ml.ope_sim` |
| Load test (SQLite) | `python loadtest/run_load.py` |
| Load test (Postgres) | `python loadtest/run_load.py --database-url-env LOADTEST_DATABASE_URL --workers 4` |

For the Postgres run, put a **throwaway** database's URL (for example a Neon branch made for the test)
in the named environment variable; the URL never appears on the command line or in the report.

## Repository layout

```
backend/
  api/routes/      FastAPI routers: decision loop, ingestion, stock, stores, evidence, auth
  services/        demand, markdown_policy, markdown_dp, exploration, ope, stock_ledger, outbox, …
  core/            config, security, tenancy, idempotency, cache, rate limiting, realtime, encryption
  database/        models, tenant-scoped session; alembic/ holds migrations 000–013
  ml/              evaluation scripts that write docs/evaluation/
  tests/           API contracts, ledger, tenancy, idempotency, policies, estimators
frontend/src/      React app: features/decisions, features/stock, features/benchmarks
loadtest/          run_load.py (Postgres load + retry storms), ingestion.k6.js
docs/              SYSTEM_DESIGN.md, ROADMAP.md, evaluation/
```

## Limitations and next steps

- **No field evidence yet.** Waste reduction and profit uplift need a pilot store's recorded outcomes,
  ideally with exploration on. The live policy-evaluation endpoint currently reads only the sandbox's
  simulated decisions.
- **Simulated results depend on their assumptions.** In 8 of the 20 simulated scenarios even the DP
  plan does significantly worse than no markdown at all (the age-only rule: 14 of 20). The report
  lists which.
- **Assumed price response.** One elasticity (1.5) for every product, estimated from observational
  discounts: an association, not a causal effect.
- **Borrowed daily rhythm.** The hour-of-day profile comes from Chinese fresh retail. Indian
  quick-commerce evening peaks need a per-store profile.
- **Load test from far away.** The load machine was 245 ms from the database, so its latencies are
  mostly network. At 64 clients, 2.6 % of new-order requests exceeded the client's 60 s timeout; the
  cause is not yet diagnosed.
- **One API worker in production** (free plan, no Redis). Scaling out needs `REDIS_URL` for the shared
  idempotency lock. The database constraints already reject duplicate writes across workers.

**Next:**
- a pilot store's real outcomes with exploration on;
- a per-store demand profile;
- per-category price response;
- a managed Redis before scaling out.

The full list, with risks and planned fixes, is in
[`docs/SYSTEM_DESIGN.md` §10](docs/SYSTEM_DESIGN.md#10-known-gaps) and
[`docs/ROADMAP.md`](docs/ROADMAP.md).

---

<div align="center">

Built by **[Aaditya Uniyal](https://github.com/AadityaUniyal)**

</div>
