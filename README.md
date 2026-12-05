# Darkstori

**Markdown pricing for quick-commerce dark stores.** Every night, a dark store holds stock that
expires at midnight. Darkstori tells the store manager which batches to mark down, to what price
and why, sends the applied price to the storefront, and records what sold so the next price is
better.

**Live:** [darkstori.vercel.app](https://darkstori.vercel.app) — press *Try the sandbox* (a shared
sample workspace that resets itself when its batches run out or turn a day old). The API runs on a
free instance that sleeps; the first request after a quiet spell takes about a minute, and the app
says so while it wakes.

> Honesty note: no real store runs Darkstori yet. Forecast accuracy is measured on a public
> dataset, the policy comparison and off-policy evaluation are simulations, and the load test runs
> local API workers against a temporary Neon branch. Every figure in the app and below says which of
> these it is.

---

## The problem

Q-commerce dark stores (Blinkit, Zepto, Swiggy Instamart style) stock perishables in small,
fast-turning batches. What is unsold at expiry is written off. Today the markdown decision is a
rule of thumb ("30 % off in the last few hours") applied by a tired shift manager, with no record
of whether it worked.

The decision needs three things the rule of thumb ignores: **how much is left**, **how fast it is
selling at full price**, and **how much a discount actually moves it**. Discount too little and
stock is wasted; discount by age alone and margin is given away on stock that would have sold
anyway.

## What it does

| Screen | Purpose |
| --- | --- |
| **Tonight** | The markdown queue: near-expiry batches, a suggested price per store policy, the reasoning as a "pricing receipt", apply or dismiss in one tap, then record the outcome. |
| **Stock** | Batches and stock on hand, each with its full movement ledger (received, sold, written off, adjusted). |
| **Evidence** | How the pricing is tested: forecast and demand-estimate backtests, policy simulation, off-policy evaluation, load test, with their caveats. |

## Engineering highlights

**Backend (FastAPI, async SQLAlchemy, PostgreSQL on Neon)**

- **Append-only stock ledger.** Upstream systems send *snapshots* ("batch X has 18 units"); the
  ledger stores the *movement* (−6, `SOLD`) and updates the batch projection in the same
  transaction, so on-hand stock can always be recomputed and checked
  (`backend/services/stock_ledger.py`).
- **Retry-safe ingestion.** Each source event or uploaded file carries an idempotency key; the
  receipt (payload hash + response) is stored durably in Postgres. A retry returns the original
  response and writes nothing; the same key with a different payload is rejected with 409. A file
  is applied in one transaction: every row lands or none does.
- **Atomic request idempotency.** `Idempotency-Key` takes a lock with one Redis `SET NX EX` (an
  in-process fallback without Redis), stores the response with a fingerprint of the body, and
  releases the lock with a compare-and-delete Lua script; a concurrent duplicate waits, then
  replays or gets 409, and never runs the handler twice (`backend/core/idempotency.py`).
- **Per-tenant signed inbound webhooks.** Each workspace has its own secret (Fernet-encrypted at
  rest, rotated by an admin and shown once). The signature covers a timestamp, the organization id
  and the body, so a request cannot be replayed after five minutes or into another workspace
  (`backend/services/inbound_webhook.py`).
- **Out-of-order safety.** A snapshot older than the last applied one is ignored, so a late or
  replayed export cannot wind stock back.
- **Transactional outbox.** Applying a markdown writes the decision and the outbound price event
  in one transaction; a worker delivers it at least once with HMAC-signed, timestamped webhooks
  (`backend/services/outbox.py`, `catalog_webhook.py`).
- **A closed loop.** Recording a batch's outcome writes its `WRITTEN_OFF` and `SOLD` movements
  (only the units upstream has not already reported) and sets stock to the reported remainder.
  Discounted markdown-window sales are kept out of the full-price demand estimate.
- **Delivery you can watch.** In the public sandbox the outbox delivers to a stand-in catalog
  receiver that verifies the signature, a five-minute replay window and the event id, so an
  applied price shows *delivered* in the queue seconds later.
- **Concurrency control.** Optimistic locking (`version_id`) on batches so two managers cannot
  silently overwrite each other; explicit decision state machine (`backend/services/decisions.py`).
- **Multi-tenant isolation.** A session-level tenant filter plus per-query organization checks;
  tests assert one workspace cannot read another's stock or decisions.
- **Migrations as code.** Alembic revisions 000–013, run up → down → up on PostgreSQL 17 in CI;
  011 drops the tables of features cut from the product, and its downgrade restores them.
- **Load and retry storms on Postgres.** `loadtest/run_load.py` runs 4 API workers against a
  temporary Neon branch, then fires 20 rounds of 16 identical concurrent requests at each write
  path and counts rows in SQL afterwards: every order, stock snapshot and markdown apply produced
  exactly one row (and one outbox event). The Postgres run also caught two defects SQLite hid,
  both fixed: timezone-aware timestamps rejected by asyncpg, and concurrent first snapshots
  returning 500. [Report](docs/evaluation/load_test.md).

**Pricing and ML**

- **Two policies per store.** A freshness rule (sigmoid on recorded freshness) and an
  inventory-aware dynamic-programming plan that uses remaining stock, hours to expiry, the
  full-price demand estimate, and an assumed price response
  (`backend/services/markdown_policy.py`). Only recorded *sales* count as demand; write-offs do
  not.
- **Stockout-aware demand.** Sales stop when the shelf is empty, so sales understate demand. The
  plan's input is a censored-Poisson estimate with an hour-of-day profile and empirical-Bayes
  pooling across stores (`backend/services/demand.py`). On 50,000 real series it cuts Poisson
  deviance by **21.9 %** (95 % CI 21.7–22.1 %) against the rate it replaced, and when evenings are
  made to sell out its estimate moves to 0.92× of the uncapped value where the old one fell to
  0.64×. [Report](docs/evaluation/demand_estimate.md).
- **Exploration and off-policy evaluation.** Stores can opt into guarded ε-exploration (only
  deeper discounts, at most 70 %, ε ≤ 0.3); every applied markdown logs its propensity. IPS,
  self-normalised IPS and doubly-robust estimators then value another policy on those logs before
  it is switched on. In a simulator with known truth, doubly robust stays within about ±1 point of
  the truth (RMSE 3.1 points from 1,000 decisions at ε = 0.2) while the direct method's intervals
  stop covering it. [Report](docs/evaluation/off_policy_evaluation.md).
- **Forecast backtest on real data.** On [FreshRetailNet-50K](https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K)
  (50,000 store×SKU perishable series, 7-day time-based holdout), LightGBM (Tweedie) reaches
  **33.0 % WAPE vs 36.1 %** for the best simple baseline (7-day moving average), an 8.6 % relative
  reduction; over five rolling origins 8.4 % (95 % CI 8.2–8.6 %), winning every fold.
  [Report](docs/evaluation/demand_forecast.md), [rolling](docs/evaluation/demand_forecast_rolling.md).
- **Policy simulation.** Across a 20-cell sensitivity grid (2,000 paired replicates each), the
  deployable DP policy leaves a median **1.4 %** of batch value on the table versus **16.8 %** for
  the age-only rule. Simulated, with stated assumptions. [Report](docs/evaluation/markdown_policy.md).

**Frontend (React, Vite, Tailwind, TanStack Query, framer-motion)**

- A deliberate visual language built from the shelf label itself: paper and ink, signage type,
  sticker-yellow reserved for markdown prices, a pricing *receipt* for every suggestion, day and
  night-shift modes.

## Architecture

```mermaid
flowchart LR
  WMS[WMS / POS / CSV] -- snapshots + idempotency key --> ING[Ingestion API]
  ING -->|one transaction| LEDGER[(stock_ledger + product_batches)]
  LEDGER --> POLICY[Markdown policy<br/>rule or DP plan]
  POLICY --> QUEUE[Tonight queue]
  QUEUE -- apply --> TX{{decision + outbox event<br/>one transaction}}
  TX --> WORKER[Outbox worker] -- signed webhook --> STOREFRONT[Storefront catalog]
  QUEUE -- outcome --> LEDGER
  subgraph Neon PostgreSQL
    LEDGER
    TX
  end
```

| Layer | Where | Hosting |
| --- | --- | --- |
| Web app | `frontend/` | Vercel |
| API | `backend/` (FastAPI, Docker) | Render, `render.yaml` |
| Database | Alembic in `backend/alembic/` | Neon PostgreSQL 17 |
| Evaluation | `backend/ml/`, reports in `docs/evaluation/` | offline scripts |

More: [`docs/SYSTEM_DESIGN.md`](docs/SYSTEM_DESIGN.md), [`docs/ROADMAP.md`](docs/ROADMAP.md).

## Run it locally

```bash
cp .env.example .env              # then fill POSTGRES_PASSWORD, JWT_SECRET_KEY, ENCRYPTION_KEY
docker compose up --build         # Postgres + API + web on http://localhost:8080
```

Without Docker: `pip install -r backend/requirements/dev.txt`, then
`ENVIRONMENT=development SEED_DEMO_DATA=true ALLOW_DEMO_LOGIN=true uvicorn backend.app:app`
(SQLite), and `cd frontend && npm ci && npm run dev`.

## Tests

```bash
python -m pytest backend/tests -q          # API, ledger, tenancy, outbox, policies
cd frontend && npx vitest run && npm run build
```

CI (`.github/workflows/ci.yml`) runs the backend suite, migrations on PostgreSQL 17, the Docker
image build, lint, frontend tests and the production build. CodeQL scans both languages.

## Status and next steps

Built and deployed; not yet used by a real store. Next: a pilot store's real sales and markdown
outcomes with exploration switched on, so the policy-evaluation endpoint reads real decisions
instead of the sandbox's simulated ones; a per-store hour-of-day profile; and a managed Redis
before running more than one API worker. See [`docs/ROADMAP.md`](docs/ROADMAP.md).
