"""Drop tables from earlier versions of the product.

Site selection, competitor tracking, rider payouts, the model registry and the
other features these tables served were removed from the application; every
one of them was empty in production. The downgrade recreates them, empty, from
``backend/database/models/legacy.py``.

Revision ID: 011_drop_legacy_tables
Revises: 010_stock_ledger_movements
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

import backend.database.models.legacy  # noqa: F401  (registers the tables below)
from backend.database.models.models import Base

revision = "011_drop_legacy_tables"
down_revision = "010_stock_ledger_movements"
branch_labels = None
depends_on = None

LEGACY_TABLES = (
    "cannibalization_simulations",
    "competitive_moves",
    "competitor_pricing",
    "competitor_stores",
    "customer_cohorts",
    "delivery_sla_metrics",
    "economic_projections",
    "expansion_decisions",
    "focus_cities",
    "inventory_recommendations",
    "local_events",
    "market_metrics",
    "ml_feature_drift",
    "ml_performance_metrics",
    "ml_predictions",
    "ml_training_jobs",
    "neighborhood_dna",
    "neighborhoods",
    "orders_synthetic",
    "packing_verifications",
    "pilot_customers",
    "pincode_coverage",
    "placement_scores",
    "playbook_executions",
    "playbooks",
    "pricing_strategies",
    "rider_settlements",
    "store_layouts",
    "store_simulations",
    "user_reviews",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # CASCADE also removes foreign keys and triggers that point at these tables.
        for name in LEGACY_TABLES:
            op.execute(f"DROP TABLE IF EXISTS {name} CASCADE")
        return
    existing = set(sa.inspect(bind).get_table_names())
    tables = [Base.metadata.tables[name] for name in LEGACY_TABLES if name in existing]
    Base.metadata.drop_all(bind=bind, tables=tables)


def downgrade() -> None:
    tables = [Base.metadata.tables[name] for name in LEGACY_TABLES]
    Base.metadata.create_all(bind=op.get_bind(), tables=tables, checkfirst=True)
