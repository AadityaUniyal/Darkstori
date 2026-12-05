"""Closed-loop HTTP load test and duplicate-retry storms for the write paths.

Starts its own API server, seeds one organization, store and near-expiry
batches, runs each throughput scenario at fixed concurrency for a fixed
duration, then fires retry storms (many identical requests at once) and counts
the resulting rows in the database. Writes ``docs/evaluation/load_test.md``.

    python loadtest/run_load.py                                  # throwaway SQLite, 1 worker
    python loadtest/run_load.py --database-url-env LOADTEST_DATABASE_URL --workers 4

``--database-url-env`` names an environment variable holding a PostgreSQL URL
(for example a Neon branch made for the test), so the URL never appears on a
command line or in the report. The database is migrated to head first. Never
point it at a production database: the test writes thousands of rows.

Throughput scenarios
* ``ingest_new``     – POST /api/v1/ingestion/orders, a unique event each time (insert path)
* ``ingest_replay``  – the same event id over and over (idempotent duplicate path)
* ``decision_queue`` – GET /api/v1/decision-loop/?city=… (read path, 30 near-expiry batches)

Retry storms (``--storm-rounds`` rounds of ``--storm-size`` identical concurrent requests)
* ``storm_order``  – the same order event: exactly one ``order_events`` row may result
* ``storm_stock``  – the same stock snapshot (one ``event_id``): exactly one ledger movement
* ``storm_apply``  – applying the same markdown with one Idempotency-Key: exactly one decision
  and one outbox event

Latency is reported twice: the client's round trip and the server's own time
from the ``X-Response-Time-Ms`` header, so network distance to the database is
visible separately from time spent waiting for it.

Run it on an otherwise idle machine: the generator and the server share the CPU.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]

# Network round-trip time to the database, measured through the API's own engine
# (median of 30 ``SELECT 1`` on one pooled connection). Server time divided by it
# is roughly the number of sequential database round trips per request.
RTT_SCRIPT = r'''
import asyncio, json, statistics, time
from sqlalchemy import text
from backend.database.connection import engine

async def main():
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
        samples = []
        for _ in range(30):
            started = time.perf_counter()
            await conn.execute(text("SELECT 1"))
            samples.append((time.perf_counter() - started) * 1000)
    await engine.dispose()
    print(json.dumps({"rtt_ms": statistics.median(samples)}))

asyncio.run(main())
'''

SEED_SCRIPT = r'''
import asyncio, json, sys, uuid
from datetime import datetime, timedelta
from backend.api.routes.decision_loop import _recommendation_id
from backend.core.security import create_access_token
from backend.database.connection import AsyncSessionLocal, init_db
from backend.database.models.models import DarkStore, Organization, ProductBatch

APPLY_BATCHES = int(sys.argv[1])

async def main():
    await init_db()
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Load test org {tag}")
        db.add(org); await db.flush()
        store = DarkStore(platform="own", store_name=f"LOAD-{tag}", city=f"Loadville-{tag}", latitude=12.9,
                          longitude=77.6, organization_id=org.id)
        db.add(store); await db.flush()
        now = datetime.utcnow()
        for i in range(30):
            db.add(ProductBatch(store_id=store.id, organization_id=org.id, product_name=f"Item {i}",
                                category="Dairy", quantity=20, base_price=60.0, current_price=60.0,
                                freshness_score=0.3 + i / 100, expiry_time=now + timedelta(hours=2 + i % 20)))
        apply = []
        for i in range(APPLY_BATCHES):
            batch = ProductBatch(store_id=store.id, organization_id=org.id, product_name=f"Storm {i}",
                                 category="Dairy", quantity=15, base_price=80.0, current_price=80.0,
                                 freshness_score=0.35, expiry_time=now + timedelta(hours=30 + i))
            db.add(batch)
            apply.append(batch)
        await db.commit()
        # Outside the 24-hour action window while the throughput steps run, so the
        # queue scenario reads the same 30 batches; the storm moves them inside.
        token = create_access_token({"sub": "loadtest", "role": "store-gm", "org_id": org.id},
                                    expires_delta=timedelta(hours=3))
        print(json.dumps({"token": token, "org_id": org.id, "store_id": store.id, "city": store.city,
                          "apply_batches": [b.id for b in apply]}))

asyncio.run(main())
'''

WINDOW_SCRIPT = r'''
import asyncio, json, sys
from datetime import datetime, timedelta
from sqlalchemy import select
from backend.api.routes.decision_loop import _recommendation_id
from backend.database.connection import AsyncSessionLocal
from backend.database.models.models import ProductBatch

async def main():
    ids = json.loads(sys.argv[1])
    async with AsyncSessionLocal() as db:
        batches = (await db.execute(select(ProductBatch).where(ProductBatch.id.in_(ids)))).scalars().all()
        now = datetime.utcnow()
        for b in batches:
            b.expiry_time = now + timedelta(hours=8)
        await db.commit()
        print(json.dumps({b.id: _recommendation_id(b) for b in batches}))

asyncio.run(main())
'''

VERIFY_SCRIPT = r'''
import asyncio, json, sys
from sqlalchemy import func, select
from backend.database.connection import AsyncSessionLocal
from backend.database.models.models import MarkdownDecision, OrderEvent, OutboxEvent, ProductBatch, StockLedger

async def main():
    keys = json.loads(sys.argv[1])
    out = {}
    async with AsyncSessionLocal() as db:
        out["order_rows_per_event"] = [await db.scalar(select(func.count(OrderEvent.id)).where(
            OrderEvent.organization_id == keys["org_id"], OrderEvent.source_event_id == e))
            for e in keys["orders"]]
        out["ledger_rows_per_snapshot"] = [await db.scalar(
            select(func.count(StockLedger.id)).join(ProductBatch, StockLedger.batch_id == ProductBatch.id)
            .where(ProductBatch.organization_id == keys["org_id"], ProductBatch.qr_code_hash == code))
            for code in keys["stock_batches"]]
        out["decisions_per_batch"] = [await db.scalar(select(func.count(MarkdownDecision.id)).where(
            MarkdownDecision.batch_id == b)) for b in keys["apply_batches"]]
        out["outbox_events_per_batch"] = [await db.scalar(
            select(func.count(OutboxEvent.id)).join(MarkdownDecision, MarkdownDecision.outbox_event_id == OutboxEvent.id)
            .where(MarkdownDecision.batch_id == b)) for b in keys["apply_batches"]]
    print(json.dumps(out))

asyncio.run(main())
'''


def server_env(db_path: Path, database_url: str | None) -> dict:
    env = os.environ.copy()
    url = database_url or f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env.update({
        "DATABASE_URL": url,
        "ALEMBIC_DATABASE_URL": url,
        "ENVIRONMENT": "development",
        "DEBUG": "false",
        "SEED_DEMO_DATA": "false",
        "PUBLIC_SANDBOX": "false",
        "JWT_SECRET_KEY": secrets.token_urlsafe(48),
        "REDIS_URL": "redis://127.0.0.1:1/0",   # unreachable on purpose: in-process cache/limiter
        "RATE_LIMIT_PER_MINUTE": "100000000",  # measure the handlers, not the limiter
        "MLFLOW_ENABLE_TRACKING": "false",
        "CATALOG_WEBHOOK_URL": "",
        "PYTHONPATH": str(ROOT),
    })
    return env


def _run(script: str, env: dict, *args) -> dict:
    out = subprocess.run([sys.executable, "-c", script, *args], env=env, cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    return json.loads(out.strip().splitlines()[-1])


def _port_in_use(port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _stop_server(server: subprocess.Popen) -> None:
    """Stop uvicorn and its worker processes.

    On Windows ``terminate`` kills only the parent; the spawned workers keep the
    port open, and the next run's server binds beside them, so its requests
    reach a server with a different signing key (seen as a run of 401s).
    """
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(server.pid)], capture_output=True)
    else:
        server.terminate()
    server.wait(timeout=20)


def _server_ms(response) -> float | None:
    value = response.headers.get("X-Response-Time-Ms")
    return float(value) if value and value.replace(".", "", 1).isdigit() else None


async def run_scenario(client: httpx.AsyncClient, name: str, make_request, concurrency: int, duration: float):
    latencies, server, statuses = [], [], {}
    deadline = time.perf_counter() + duration

    async def worker():
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            try:
                response = await make_request(client)
                status = response.status_code
                ms = _server_ms(response)
                if ms is not None:
                    server.append(ms)
            except httpx.HTTPError as exc:
                status = type(exc).__name__
            latencies.append((time.perf_counter() - started) * 1000)
            statuses[status] = statuses.get(status, 0) + 1

    wall = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    wall = time.perf_counter() - wall
    ok = sum(count for status, count in statuses.items() if isinstance(status, int) and status < 400)
    total = sum(statuses.values())
    lat, srv = np.array(latencies), np.array(server) if server else np.array([np.nan])
    return {
        "scenario": name,
        "concurrency": concurrency,
        "requests": total,
        "throughput_rps": total / wall,
        "error_rate": 1 - ok / total if total else None,
        "statuses": {str(k): v for k, v in statuses.items()},
        "p50_ms": float(np.percentile(lat, 50)),
        "p95_ms": float(np.percentile(lat, 95)),
        "p99_ms": float(np.percentile(lat, 99)),
        "max_ms": float(lat.max()),
        "server_p50_ms": float(np.nanpercentile(srv, 50)),
        "server_p95_ms": float(np.nanpercentile(srv, 95)),
    }


async def storms(client: httpx.AsyncClient, seed: dict, recommendation_ids: dict, rounds: int, size: int):
    """Fire ``size`` identical requests at once, ``rounds`` times per storm; return statuses and the keys used."""
    statuses = {"storm_order": {}, "storm_stock": {}, "storm_apply": {}}
    keys = {"org_id": seed["org_id"], "orders": [], "stock_batches": [], "apply_batches": []}

    def count(name, responses):
        for r in responses:
            code = str(r.status_code) if isinstance(r, httpx.Response) else type(r).__name__
            if isinstance(r, httpx.Response) and r.headers.get("X-Cache") == "HIT-IDEMPOTENT":
                code += " (replayed)"
            statuses[name][code] = statuses[name].get(code, 0) + 1

    async def burst(send):
        return await asyncio.gather(*(send() for _ in range(size)), return_exceptions=True)

    now = datetime.now(timezone.utc)
    for i in range(rounds):
        event = f"storm-order-{uuid.uuid4().hex}"
        keys["orders"].append(event)
        order = {"source": "loadtest", "source_event_id": event, "store_id": seed["store_id"],
                 "event_type": "created", "occurred_at": now.isoformat(), "order_value": 99.0}
        count("storm_order", await burst(lambda: client.post("/api/v1/ingestion/orders", json=order)))

        code = f"storm-stock-{uuid.uuid4().hex[:12]}"
        keys["stock_batches"].append(code)
        snapshot = {"source": "loadtest-wms", "batch_code": code, "store_id": seed["store_id"],
                    "product_name": f"Storm stock {i}", "category": "Dairy", "quantity": 24, "base_price": 50.0,
                    "expiry_time": (now + timedelta(days=2)).isoformat(), "event_id": f"snap-{code}",
                    "occurred_at": now.isoformat(), "movement": "received"}
        count("storm_stock", await burst(lambda: client.post("/api/v1/ingestion/inventory/batches", json=snapshot)))

    for batch_id, rec in list(recommendation_ids.items())[:rounds]:
        keys["apply_batches"].append(int(batch_id))
        headers = {"Idempotency-Key": f"apply-{rec}"}
        count("storm_apply", await burst(lambda: client.post(f"/api/v1/decision-loop/{rec}/apply", json={},
                                                             headers=headers)))
    return statuses, keys


def render(results, storm_statuses, verified, args, meta) -> str:
    database = ("PostgreSQL 17 on a Neon branch (direct endpoint, TLS), reached over the internet from the "
                "load machine" if args.database_url_env else "SQLite (file, WAL, `busy_timeout` 30 s)")
    lines = [
        "# Load test — ingestion, decision queue and duplicate retries",
        "",
        "Generated by `python loadtest/run_load.py`"
        + (f" `--database-url-env {args.database_url_env} --workers {args.workers}`" if args.database_url_env else "")
        + f". Closed-loop clients (each sends its next request when the previous one returns), {args.duration:.0f} s "
        f"per step, measured on {meta['date']}.",
        "",
        f"* Machine: {meta['cpu']}, {meta['cores']} logical cores, {meta['os']}; Python {meta['python']}.",
        f"* Server: uvicorn, {args.workers} worker(s), {database}; in-process cache (no Redis); rate limiter",
        "  raised out of the way so the handlers are measured. The load generator runs on the same machine.",
        "* Latency: *round trip* is what the client measured; *server* is the API's own time per request",
        "  (`X-Response-Time-Ms`), which includes waiting for the database.",
    ]
    networked = bool(args.database_url_env)
    if networked:
        lines.append(f"* Database round-trip time from the API process: {meta['db_rtt_ms']:.1f} ms (median of 30 "
                     "`SELECT 1`). *Server p50 in RTTs* divides by it: roughly the sequential database round trips "
                     "per request.")
    lines += [
        "",
        "| Scenario | Clients | Requests | Throughput (req/s) | Round trip p50 / p95 / p99 ms | Server p50 / p95 ms "
        + ("| Server p50 in RTTs " if networked else "") + "| Errors |",
        "| --- | ---: | ---: | ---: | ---: | ---: | " + ("---: | " if networked else "") + "---: |",
    ]
    for r in results:
        errors = f"{100 * r['error_rate']:.2f} %" if r["error_rate"] is not None else "—"
        lines.append(f"| `{r['scenario']}` | {r['concurrency']} | {r['requests']:,} | {r['throughput_rps']:.0f} "
                     f"| {r['p50_ms']:.0f} / {r['p95_ms']:.0f} / {r['p99_ms']:.0f} "
                     f"| {r['server_p50_ms']:.0f} / {r['server_p95_ms']:.0f} "
                     + (f"| {r['server_p50_ms'] / meta['db_rtt_ms']:.1f} " if networked else "")
                     + f"| {errors} |")
    if args.database_url_env:
        lines += [
            "",
            "Reading the rows: the load machine is far from the database, so server time is almost entirely",
            "waiting on sequential round trips (the *in RTTs* column), not handler CPU. The deployed API runs in",
            "the database's AWS region, where a round trip is about a millisecond; there the same requests should",
            "cost roughly their RTT count in milliseconds plus handler time. That is an expectation from these",
            "counts, not a measurement of the deployment.",
        ]
    if storm_statuses:
        expected = {"storm_order": ("order_rows_per_event", "order_events rows per event"),
                    "storm_stock": ("ledger_rows_per_snapshot", "stock_ledger rows per snapshot"),
                    "storm_apply": ("decisions_per_batch", "markdown_decisions rows per batch")}
        lines += [
            "",
            f"## Duplicate retry storms ({args.storm_rounds} rounds × {args.storm_size} identical concurrent requests)",
            "",
            "| Storm | Responses | Rows written, checked in SQL afterwards |",
            "| --- | --- | --- |",
        ]
        for name, (field, label) in expected.items():
            counts = verified[field]
            responses = ", ".join(f"{k}: {v}" for k, v in sorted(storm_statuses[name].items()))
            lines.append(f"| `{name}` | {responses} | {label}: min {min(counts)}, max {max(counts)} "
                         f"over {len(counts)} keys |")
        outbox = verified["outbox_events_per_batch"]
        lines += [
            "",
            f"Outbox events per applied batch: min {min(outbox)}, max {max(outbox)}. "
            "Every key produced exactly one row when min = max = 1.",
            "",
            "How each duplicate is stopped: orders by the `(organization_id, source, source_event_id)` unique "
            "constraint; stock snapshots by their durable receipt (`event_id`, payload hash); markdown applies by "
            "the Idempotency-Key lock and, across workers without a shared Redis, by the "
            "`(batch_id, recommendation_key)` unique constraint (the losers get 409, never a second write).",
        ]
    lines += ["", "Status codes per step are in `load_test.json`.", ""]
    return "\n".join(lines)


async def main_async(args, base_url, seed, env):
    headers = {"Authorization": f"Bearer {seed['token']}"}
    connections = max(max(args.concurrency), args.storm_size) + 8
    limits = httpx.Limits(max_connections=connections, max_keepalive_connections=connections)
    replay_id = f"replay-{uuid.uuid4().hex}"

    def order(event_id):
        return {"source": "loadtest", "source_event_id": event_id, "store_id": seed["store_id"],
                "event_type": "created", "occurred_at": datetime.now(timezone.utc).isoformat(), "order_value": 412.5}

    scenarios = {
        "ingest_new": lambda c: c.post("/api/v1/ingestion/orders", json=order(uuid.uuid4().hex)),
        "ingest_replay": lambda c: c.post("/api/v1/ingestion/orders", json=order(replay_id)),
        "decision_queue": lambda c: c.get("/api/v1/decision-loop/", params={"city": seed["city"]}),
    }
    results = []
    async with httpx.AsyncClient(base_url=base_url, headers=headers, timeout=60, limits=limits) as client:
        await scenarios["ingest_replay"](client)  # create the event the replay scenario repeats
        for name in args.scenarios:
            for concurrency in args.concurrency:
                await run_scenario(client, name, scenarios[name], concurrency, min(3.0, args.duration))  # warm-up
                result = await run_scenario(client, name, scenarios[name], concurrency, args.duration)
                print(json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in result.items()}))
                results.append(result)
        storm_statuses, keys = {}, None
        if args.storm_rounds:
            recommendation_ids = _run(WINDOW_SCRIPT, env, json.dumps(seed["apply_batches"]))
            storm_statuses, keys = await storms(client, seed, recommendation_ids, args.storm_rounds, args.storm_size)
            print(json.dumps(storm_statuses))
    return results, storm_statuses, keys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 16, 64])
    parser.add_argument("--scenarios", nargs="+", default=["ingest_new", "ingest_replay", "decision_queue"])
    parser.add_argument("--storm-rounds", type=int, default=20)
    parser.add_argument("--storm-size", type=int, default=16)
    parser.add_argument("--database-url-env", default=None,
                        help="environment variable holding a PostgreSQL URL (default: a throwaway SQLite file)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--out", default=str(ROOT / "docs/evaluation/load_test.md"))
    args = parser.parse_args(argv)

    if _port_in_use(args.port):
        parser.error(f"port {args.port} is already in use (a server from an earlier run?); free it or pass --port")
    database_url = None
    if args.database_url_env:
        database_url = os.environ.get(args.database_url_env)
        if not database_url:
            parser.error(f"{args.database_url_env} is not set")
    workdir = Path(tempfile.mkdtemp(prefix="darkstori-load-"))
    env = server_env(workdir / "load.db", database_url)
    subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"], env=env, cwd=ROOT,
                   check=True, capture_output=True)
    seed = _run(SEED_SCRIPT, env, str(args.storm_rounds))
    rtt_ms = _run(RTT_SCRIPT, env)["rtt_ms"]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.app:app", "--port", str(args.port), "--workers", str(args.workers),
         "--log-level", "warning", "--no-access-log"],
        env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=open(workdir / "server.log", "w"),
    )
    base_url = f"http://127.0.0.1:{args.port}"
    try:
        for _ in range(120):
            try:
                if httpx.get(f"{base_url}/health/live", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError(f"server did not start; see {workdir / 'server.log'}")
        results, storm_statuses, keys = asyncio.run(main_async(args, base_url, seed, env))
    finally:
        _stop_server(server)
    verified = _run(VERIFY_SCRIPT, env, json.dumps(keys)) if keys else {}
    print(json.dumps(verified))

    meta = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "cpu": platform.processor() or platform.machine(),
        "cores": os.cpu_count(),
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "db_rtt_ms": round(rtt_ms, 2),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(results, storm_statuses, verified, args, meta), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps({
        "meta": meta, "args": {k: v for k, v in vars(args).items()}, "results": results,
        "storms": storm_statuses, "verified_rows": verified,
    }, indent=2), encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
