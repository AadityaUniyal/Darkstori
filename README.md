# Darkstori

Darkstori is a web application for quick-commerce operators. Its first
production-grade workflow is expiry-aware inventory action: ingest recorded
store and batch data, review near-expiry stock, approve a markdown, and record
the final sale, waste, or remaining quantity.

The repository also contains tools for site evaluation, dispatch, store
layouts, competitor intelligence, demand forecasting, and vision quality
checks. Those areas have different maturity levels; several are explicitly
labelled simulations or modeled scenarios and should not be used as live
operational automation until their data sources and evaluation are connected.

## What is implemented

- React/Vite frontend with role-aware navigation, India-focused maps, search,
  responsive views, and clear loading/error/empty states.
- FastAPI API with JWT authentication, refresh-token rotation, organization
  workspaces, RBAC for sensitive actions, audit logs, rate limiting, and health
  endpoints.
- SQLAlchemy models and Alembic migrations for organizations, users, stores,
  batches, stock-ledger entries, audit history, decision records, and source
  attributed operational order events.
- Inventory decision loop that uses recorded batch expiry/freshness, requires
  operator approval for markdowns, and captures reported outcomes. It does not
  claim avoided-waste or causal improvement without a measured comparison.
- OMS/dispatch order-event ingestion endpoint with organization scoping and
  idempotency. Live order analytics use `order_events`, not benchmark rows in
  `orders_synthetic`.

## Data modes

| Mode | Meaning |
| --- | --- |
| `operational_live` / `recorded_events` | Derived from stored, source-attributed operator data. |
| `heuristic_simulation` / `synthetic_simulation` | A scenario or model exploration. It cannot trigger a real operation. |
| `unavailable` | Required data or integration is not connected. |

## Local setup

Create a local `.env` from `.env.example` and provide development-only values
for `JWT_SECRET_KEY`, `ENCRYPTION_KEY`, and `POSTGRES_PASSWORD` if using Docker.
Never commit secrets.

```powershell
python -m pip install -r backend/requirements/base.txt
$env:ALEMBIC_DATABASE_URL = 'sqlite+aiosqlite:///./darkstori-dev.db'
python -m alembic -c alembic.ini upgrade head

cd frontend
npm ci
npm run dev
```

Run the backend from the repository root:

```powershell
python -m uvicorn backend.app:app --host 0.0.0.0 --port 8000 --reload
```

## Verification

```powershell
python -m pytest backend/tests/unit -q
cd frontend; npm test; npm run build
```

The focused backend unit suite and frontend component suite currently pass.
The historical broad E2E suite still contains legacy expectations for seeded
demo outputs and is being replaced with contract tests for recorded data flows.

## Production gates

1. Connect OMS/order, POS/WMS inventory, store master, and dispatch data using
   authenticated source integrations.
2. Configure a managed India geocoder and validate address/PIN coverage and
   rate limits.
3. Migrate an isolated staging database, then test backup/restore and tenant
   isolation before any production migration.
4. Evaluate forecast and optimization logic against representative historical
   data using time-based holdouts and outcome monitoring.
5. Rotate all historic credentials, configure production secrets outside source
   control, and run browser/mobile accessibility and performance checks.

## Important security note

Do not run migrations against a shared database until its backup, current
Alembic revision, and tenant ownership mapping have been reviewed. The startup
path rejects shared databases that are not at the repository's Alembic head.
