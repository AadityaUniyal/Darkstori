# Darkstori

**Markdown pricing for quick-commerce dark stores.** Every night a dark store holds perishable stock
that expires at midnight. Darkstori tells the store manager which batches to mark down, to what
price and why, sends the applied price to the storefront exactly once, and records what sold so the
next price is better.

**Live:** [darkstori.vercel.app](https://darkstori.vercel.app). Press *Try the sandbox* for a shared
sample workspace that rebuilds itself when its batches run out or turn a day old. The API is on a
free instance that sleeps when idle, so the first request after a quiet spell can take about a
minute; the app says so while it wakes.

> **Honesty note.** No real store runs Darkstori yet. Forecast and demand accuracy are measured on a
> public dataset; the policy comparison and off-policy evaluation are simulations with known ground
> truth; the load test runs local API workers against a temporary Neon Postgres branch. Every figure
> in the app and in this file says which of these it is, and links to the script that produced it.

---

## Results at a glance

| Question | Result | Kind | Report |
| --- | --- | --- | --- |
| Does the forecaster beat simple baselines? | WAPE **33.0 % vs 36.1 %** (7-day moving average), an 8.6 % reduction; over 5 rolling origins 8.4 % (95 % CI 8.2–8.6 %), winning every fold | Real data, offline | [forecast](docs/evaluation/demand_forecast.md), [rolling](docs/evaluation/demand_forecast_rolling.md) |
| Does the stockout-aware demand estimate beat the rate it replaced? | Poisson deviance **−21.9 %** (95 % CI 21.7–22.1 %), hourly WAPE −11.2 %, on 50,000 series × 8 origins | Real data, offline | [demand estimate](docs/evaluation/demand_estimate.md) |
| Does it hold up when shelves sell out? | Making evenings sell out (+37.5 % stockout hours) moves the old estimate to **0.64×** of its true value and the new one to **0.92×** | Controlled experiment on real demand paths | same |
| How far is each pricing policy from optimal? | Median regret **1.4 %** of batch value for the DP plan vs **16.8 %** for the age-only rule (20 scenarios × 2,000 paired runs) | Simulation | [policies](docs/evaluation/markdown_policy.md) |
| Can a new policy be valued from logs before it goes live? | Doubly robust stays within about ±1 point of the truth, RMSE 3.1 points from 1,000 decisions at ε = 0.2, 87–98 % interval coverage; the direct method's coverage falls to 1 % | Simulation with known truth | [off-policy evaluation](docs/evaluation/off_policy_evaluation.md) |
| Do duplicate retries ever write twice? | 960 identical concurrent requests on three write paths: **exactly one row per key**, no 5xx | Postgres (Neon) | [load test](docs/evaluation/load_test.md) |

All six reports are served unchanged by `GET /api/v1/evidence/{name}` and drawn on the app's
**Evidence** screen.

## The problem

Q-commerce dark stores (Blinkit, Zepto, Swiggy Instamart style) stock perishables in small,
fast-turning batches. What is unsold at expiry is written off. Today the markdown is a rule of thumb
("30 % off in the last few hours") applied by a tired shift manager, with no record of whether it
worked.

A good markdown needs three things the rule of thumb ignores: **how much is left**, **how fast it
sells at full price**, and **how much a discount actually moves it**. Discount too little and stock
is wasted; discount by age alone and margin is given away on stock that would have sold anyway. And
"how fast it sells" is itself hard: once the shelf is empty, sales stop, so sales understate demand
exactly on the products that sell best.

## What it does

| Screen | Purpose |
| --- | --- |
| **Tonight** | The markdown queue: near-expiry batches, a suggested price per store policy with its reasoning as a "pricing receipt", apply or dismiss in one tap, then record the outcome. Admins set each store's policy and exploration rate here, and the policy-evaluation panel values the alternative policy from logged decisions. |
| **Stock** | Batches and stock on hand, each with its full movement ledger (received, sold, written off, adjusted). |
| **Evidence** | How the pricing is tested: forecast and demand-estimate backtests, policy simulation, off-policy evaluation and the load test, each with its caveats. |

## How the pricing works

1. **Demand.** For each batch, `backend/services/demand.py` estimates the full-price hourly demand
   rate from the stock ledger. Hours that ended sold out count as "at least this much"
   (censored-Poisson likelihood), an hour-of-day profile spreads the day's demand over its hours, and
   an empirical-Bayes Gamma prior worth 24 hours of evidence pulls a sparse store toward the same
   SKU's rate at the workspace's other stores. Discounted markdown-window sales are excluded.
2. **Policy.** Each store runs one of two policies (`backend/services/markdown_policy.py`): a
   freshness rule (a sigmoid on recorded freshness), or an inventory-aware dynamic-programming plan
   over remaining stock and hours to expiry with an assumed price response (elasticity 1.5; a
   regression on the public data gives 1.54). Prices only ever go down.
3. **Exploration (opt-in).** With probability ε ≤ 0.3, a store's suggestion is replaced by a deeper
   discount drawn from a guarded grid (never above 70 %). The draw is a hash of the recommendation
   id, so it is reproducible, and every applied markdown stores its propensity
   (`backend/services/exploration.py`).
4. **Apply.** One transaction writes the decision and an outbox event; a worker delivers the price
   to the storefront at least once, HMAC-signed and timestamped.
5. **Outcome and evaluation.** The manager records what sold and what was wasted; the ledger gets
   the movements. `GET /api/v1/decision-loop/policy-evaluation` treats each applied markdown as one
   bandit round and values the store's other policy with direct-method, IPS, self-normalised IPS and
   doubly-robust estimators, with intervals and effective sample size (`backend/services/ope.py`).
   Below 30 logged decisions it says "not enough data" instead of guessing.

## Engineering highlights

**Correctness under retries and concurrency**

- **Append-only stock ledger.** Upstream systems send *snapshots* ("batch X has 18 units"); the
  ledger stores the *movement* (−6, `SOLD`) and updates the batch projection in the same
  transaction, so on-hand stock can always be recomputed and checked
  (`backend/services/stock_ledger.py`). A snapshot older than the last applied one is ignored, so a
  late or replayed export cannot wind stock back.
- **Retry-safe ingestion.** Each source event or uploaded file carries an idempotency key; its
  receipt (payload hash and response) is stored durably in Postgres. A retry returns the original
  response and writes nothing; the same key with a different payload is refused. A file is applied
  in one transaction: every row lands or none does.
- **Atomic request idempotency.** `Idempotency-Key` takes its lock with one Redis `SET NX EX`
  (in-process fallback without Redis), stores the response with a fingerprint of the body (reuse
  with a different body gets 422), and releases the lock with a compare-and-delete Lua script. A
  concurrent duplicate waits, then replays or gets 409 with `Retry-After`; it never runs the handler
  twice (`backend/core/idempotency.py`). A CI test runs two app instances against one real Redis.
- **Transactional outbox.** The decision and its outbound price event commit together; the worker
  delivers at least once with signed, timestamped webhooks (`backend/services/outbox.py`,
  `catalog_webhook.py`). In the sandbox it delivers to a stand-in catalog that verifies the
  signature, a five-minute window and the event id, so an applied price shows *delivered* seconds
  later.
- **Concurrency control.** Optimistic locking (`version_id`) on batches, so two managers cannot
  silently overwrite each other; an explicit decision state machine
  (`backend/services/decisions.py`); database unique constraints as the last line behind every
  idempotency check.

**Security and tenancy**

- **Per-tenant signed inbound webhooks.** Each workspace has its own secret, Fernet-encrypted at
  rest, rotated by an admin and shown once. `X-Darkstori-Signature: t=…,v1=HMAC(secret, "t.org.body")`
  covers the timestamp, the organization and the body, so a request cannot be replayed after five
  minutes or re-addressed to another workspace (`backend/services/inbound_webhook.py`).
- **Multi-tenant isolation.** A session-level tenant filter plus per-query organization checks;
  tests assert one workspace cannot read or write another's stock, decisions or webhooks.
- **Auth.** JWT access and rotating refresh tokens, role checks per route, rate limiting, CodeQL in
  CI.

**Operations**

- **Migrations as code.** Alembic revisions 000–013 run up → down → up on PostgreSQL 17 in CI, and
  every deploy migrates Neon before the API starts (`docker-entrypoint.sh`); no hand-run SQL.
- **Tested on the real database.** `loadtest/run_load.py` runs four API workers against a temporary
  Neon branch, then fires retry storms (20 rounds × 16 identical concurrent requests) at each write
  path and counts rows in SQL afterwards. The Postgres runs found defects SQLite had hidden, all
  fixed: timezone-aware timestamps that asyncpg rejected (every order insert failed), concurrent
  first stock snapshots answering 500, and a post-commit refresh that cost three extra database
  round trips per order (9 → 6).

**Frontend (React, Vite, Tailwind, TanStack Query)**

- A visual language taken from the shelf label itself: paper and ink, signage type, sticker yellow
  reserved for markdown prices, a pricing *receipt* for every suggestion, day and night-shift modes.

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

| Layer | Where | Hosting |
| --- | --- | --- |
| Web app | `frontend/` | Vercel |
| API | `backend/` (FastAPI, async SQLAlchemy, Docker) | Render (`render.yaml`), same AWS region as the database |
| Database | Alembic migrations in `backend/alembic/` | Neon PostgreSQL 17 |
| Evaluation | `backend/ml/`, reports in `docs/evaluation/` | offline scripts |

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

More detail: [`docs/SYSTEM_DESIGN.md`](docs/SYSTEM_DESIGN.md) (design, trade-offs and known gaps) and
[`docs/ROADMAP.md`](docs/ROADMAP.md).

## Repository layout

```
backend/
  api/routes/      FastAPI routers (decision loop, ingestion, stock, evidence, auth)
  services/        demand, markdown_policy, markdown_dp, exploration, ope, stock_ledger, outbox, …
  core/            config, security, idempotency, cache, encryption
  database/        models and connection; alembic/ holds migrations 000–013
  ml/              evaluation scripts that write docs/evaluation/
  tests/           API contracts, ledger, tenancy, idempotency, policies, estimators
frontend/src/      React app: features/decisions, features/stock, features/benchmarks
loadtest/          run_load.py (Postgres load + retry storms), ingestion.k6.js
docs/              SYSTEM_DESIGN.md, ROADMAP.md, evaluation/
```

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

Two of them need a real Redis and are skipped unless `TEST_REDIS_URL` is set; CI sets it. CI
(`.github/workflows/ci.yml`) runs the backend suite with a Redis service, migrations up → down → up
on PostgreSQL 17, the Docker image build, lint, the frontend tests and the production build; CodeQL
scans both languages.

## Reproducing the evaluations

Each command rewrites its report in `docs/evaluation/`. The dataset scripts read
FreshRetailNet-50K from `data/external/freshretailnet/` (download commands in
[`docs/evaluation/README.md`](docs/evaluation/README.md)); the full demand backtest takes about 15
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

For the Postgres run, put a **throwaway** database's URL (for example a Neon branch made for the
test) in the named environment variable; the URL never appears on the command line or in the report.

## Limitations

- **No field evidence yet.** Waste reduction and profit uplift need a pilot store's recorded
  outcomes, ideally with exploration on; the live policy-evaluation endpoint currently reads only
  the sandbox's simulated decisions.
- **Simulated policy results depend on their assumptions.** In 8 of the 20 simulated scenarios even
  the DP plan does significantly worse than no markdown at all (the age-only rule: 14 of 20); the
  report lists which.
- **Assumed price response.** One elasticity (1.5) for every product, estimated from observational
  discounts, so it is an association, not a causal effect.
- **Borrowed daily rhythm.** The hour-of-day profile comes from FreshRetailNet (Chinese fresh
  retail); Indian quick-commerce evening peaks need a per-store profile.
- **Load test from far away.** The load machine was 245 ms from the database, so its latencies are
  mostly network; the useful figures are round trips per request and the storm counts. At 64
  clients, 2.6 % of new-order requests exceeded the client's 60 s timeout, cause not yet diagnosed.
- **One API worker in production** (free plan, no Redis). Scaling out needs `REDIS_URL` for the
  shared idempotency lock; the database constraints already reject duplicate writes across workers.

The full list, with risks and planned fixes, is in
[`docs/SYSTEM_DESIGN.md` §10](docs/SYSTEM_DESIGN.md#10-known-gaps).

## Status

Built, tested and deployed; not yet used by a real store. Next: a pilot store's real sales and
markdown outcomes with exploration switched on, a per-store hour-of-day demand profile, and a
managed Redis before running more than one API worker. See [`docs/ROADMAP.md`](docs/ROADMAP.md).
