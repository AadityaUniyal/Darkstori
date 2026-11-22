"""Add tenant-owned, source-attributed operational order events.

Revision ID: 006_order_events
Revises: 005_rider_settlements
Create Date: 2026-11-20
"""

from alembic import op
import sqlalchemy as sa


revision = "006_order_events"
down_revision = "005_rider_settlements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "order_events" in tables:
        return
    op.create_table(
        "order_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("store_id", sa.Integer(), sa.ForeignKey("dark_stores.id"), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("source_event_id", sa.String(length=160), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("order_value", sa.Float()),
        sa.Column("delivery_mins", sa.Float()),
        sa.Column("delivery_latitude", sa.Float()),
        sa.Column("delivery_longitude", sa.Float()),
        sa.Column("pincode", sa.String(length=10)),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("received_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organization_id", "source", "source_event_id", name="uq_order_event_source"),
    )
    op.create_index("ix_order_events_organization_id", "order_events", ["organization_id"])
    op.create_index("ix_order_events_store_id", "order_events", ["store_id"])
    op.create_index("ix_order_events_occurred_at", "order_events", ["occurred_at"])
    op.create_index("idx_order_events_org_occurred", "order_events", ["organization_id", "occurred_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "order_events" in set(sa.inspect(bind).get_table_names()):
        op.drop_table("order_events")
