# Darkstori API image. Runtime dependencies only: LightGBM/pandas are for the
# offline forecast evaluation (backend/requirements/ml.txt), not the service.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl && \
    rm -rf /var/lib/apt/lists/*

COPY backend/requirements/base.txt ./requirements.txt
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY alembic.ini ./
COPY backend/ ./backend/
# Committed evaluation reports served by /api/v1/evidence
COPY docs/evaluation/ ./docs/evaluation/
COPY docker-entrypoint.sh ./

RUN chmod +x docker-entrypoint.sh && \
    adduser --disabled-password --gecos '' --uid 1001 appuser && \
    mkdir -p logs && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s \
  CMD curl -fsS "http://localhost:${PORT:-8000}/health/live" || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
