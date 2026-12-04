#!/bin/sh
# Migrate, then serve. A failed migration stops the deploy instead of starting
# the API against a schema it does not match.
set -eu

cd /app

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "Applying database migrations..."
  python -m alembic -c alembic.ini upgrade head
fi

if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
  echo "Seeding the decision-loop sandbox..."
  python -m backend.pipelines.seed_decision_sandbox
fi

# One worker by default: the outbox delivery loop and the realtime listener run
# inside the process, and the free instance has 512 MB.
echo "Starting Darkstori API on port ${PORT:-8000}..."
exec uvicorn backend.app:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-1}" --proxy-headers --forwarded-allow-ips='*'
