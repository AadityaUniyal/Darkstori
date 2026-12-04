"""Markdown decision state table, transactional outbox and batch optimistic locking.

* ``markdown_decisions`` replaces reading workflow state back out of
  ``audit_logs`` JSON (capped scans, no constraints). Audit logs remain the
  append-only trail.
* ``outbox_events`` holds outbound side effects written in the same
  transaction as the decision and delivered at least once by a worker.
* ``product_batches.version_id`` is the SQLAlchemy optimistic-lock column.

Existing decisions are backfilled from the audit trail so operator history is
kept.

Revision ID: 008_decisions_outbox_locking
Revises: 007_product_batch_ownership
Create Date: 2026-12-04
"""

import json
from datetime import datetime

from alembic import context, op
import sqlalchemy as sa


revision = "008_decisions_outbox_locking"
down_revision = "007_product_batch_ownership"
branch_labels = None
depends_on = None

DECISION_COLUMNS = (
    "organization_id", "store_id", "batch_id", "recommendation_key", "state", "reason",
    "decided_by_user_id", "price_before", "price_after", "discount_rate", "applied_quantity",
    "physical_variance", "sold_units", "wasted_units", "remaining_units", "realized_avg_price",
    "sold_revenue_inr", "applied_at", "completed_at",
)


def _create_tables() -> None:
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("event_id", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("aggregate_type", sa.String(50), nullable=False),
        sa.Column("aggregate_id", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("event_id", name="uq_outbox_events_event_id"),
    )
    op.create_index("ix_outbox_events_organization_id", "outbox_events", ["organization_id"])
    op.create_index("ix_outbox_events_due", "outbox_events", ["status", "next_attempt_at"])

    op.create_table(
        "markdown_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("store_id", sa.Integer(), sa.ForeignKey("dark_stores.id"), nullable=False),
        sa.Column("batch_id", sa.Integer(), sa.ForeignKey("product_batches.id"), nullable=False),
        sa.Column("recommendation_key", sa.String(80), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("decided_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("price_before", sa.Float(), nullable=True),
        sa.Column("price_after", sa.Float(), nullable=True),
        sa.Column("discount_rate", sa.Float(), nullable=True),
        sa.Column("applied_quantity", sa.Integer(), nullable=True),
        sa.Column("physical_variance", sa.Integer(), nullable=True),
        sa.Column("sold_units", sa.Integer(), nullable=True),
        sa.Column("wasted_units", sa.Integer(), nullable=True),
        sa.Column("remaining_units", sa.Integer(), nullable=True),
        sa.Column("realized_avg_price", sa.Float(), nullable=True),
        sa.Column("sold_revenue_inr", sa.Float(), nullable=True),
        sa.Column("outbox_event_id", sa.Integer(), sa.ForeignKey("outbox_events.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("version_id", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("batch_id", "recommendation_key", name="uq_markdown_decision_recommendation"),
    )
    op.create_index("ix_markdown_decisions_organization_id", "markdown_decisions", ["organization_id"])
    op.create_index("ix_markdown_decisions_store_id", "markdown_decisions", ["store_id"])
    op.create_index("ix_markdown_decisions_batch_id", "markdown_decisions", ["batch_id"])
    op.create_index("ix_markdown_decisions_org_state", "markdown_decisions", ["organization_id", "state"])


def _as_dict(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    return None


def _parse_time(raw):
    try:
        return datetime.fromisoformat(str(raw)).replace(tzinfo=None) if raw else None
    except ValueError:
        return None


def build_decisions_from_audit_rows(rows):
    """Replay DECISION_LOOP_* audit entries (oldest first) into decision rows.

    Each row is ``(action, batch_id, user_id, new_state, previous_state,
    store_id, organization_id)``. Kept pure so it can be unit-tested.
    """
    decisions = {}
    for action, batch_id, user_id, new_state, previous_state, store_id, org_id in rows:
        state = _as_dict(new_state)
        if not state or not state.get("recommendation_id"):
            continue
        key = (batch_id, str(state["recommendation_id"])[:80])
        row = decisions.setdefault(key, {name: None for name in DECISION_COLUMNS})
        row.update({
            "organization_id": org_id, "store_id": store_id, "batch_id": batch_id,
            "recommendation_key": key[1],
        })
        row["decided_by_user_id"] = row["decided_by_user_id"] or user_id
        if action == "DECISION_LOOP_FEEDBACK" and row["state"] in (None, "deferred"):
            if state.get("outcome") in ("dismissed", "deferred"):
                row["state"] = state["outcome"]
                row["reason"] = state.get("reason")
        elif action == "DECISION_LOOP_APPLY" and row["state"] in (None, "deferred"):
            before = _as_dict(previous_state) or {}
            row.update({
                "state": "applied",
                "price_before": before.get("current_price"),
                "price_after": state.get("current_price"),
                "discount_rate": state.get("discount_rate"),
                "applied_quantity": state.get("applied_quantity", state.get("quantity")),
                "physical_variance": state.get("physical_variance"),
                "applied_at": _parse_time(state.get("applied_at")),
            })
        elif action == "DECISION_LOOP_OUTCOME" and row["state"] == "applied":
            row.update({
                "state": "completed",
                "sold_units": state.get("sold_units"),
                "wasted_units": state.get("wasted_units"),
                "remaining_units": state.get("remaining_units"),
                "realized_avg_price": state.get("realized_avg_price"),
                "sold_revenue_inr": state.get("sold_revenue_inr"),
                "completed_at": _parse_time(state.get("recorded_at")),
            })
    return [row for row in decisions.values() if row["state"]]


def _backfill_from_audit_log() -> None:
    rows = op.get_bind().execute(sa.text(
        "SELECT a.action, a.target_id, a.user_id, a.new_state, a.previous_state, "
        "b.store_id, s.organization_id "
        "FROM audit_logs a "
        "JOIN product_batches b ON b.id = a.target_id "
        "JOIN dark_stores s ON s.id = b.store_id "
        "WHERE a.target_table = 'product_batches' AND a.action IN "
        "('DECISION_LOOP_APPLY', 'DECISION_LOOP_OUTCOME', 'DECISION_LOOP_FEEDBACK') "
        "ORDER BY a.id"
    )).fetchall()
    values = build_decisions_from_audit_rows(rows)
    if values:
        table = sa.table("markdown_decisions", *[sa.column(name) for name in DECISION_COLUMNS])
        op.bulk_insert(table, values, multiinsert=False)


def upgrade() -> None:
    # 000 builds product_batches from current ORM metadata, so on a fresh
    # install the column already exists.
    columns = {col["name"] for col in sa.inspect(op.get_bind()).get_columns("product_batches")}
    if "version_id" not in columns:
        with op.batch_alter_table("product_batches") as batch:
            batch.add_column(sa.Column("version_id", sa.Integer(), nullable=False, server_default="1"))
    _create_tables()
    if not context.is_offline_mode():
        _backfill_from_audit_log()


def downgrade() -> None:
    op.drop_table("markdown_decisions")
    op.drop_table("outbox_events")
    with op.batch_alter_table("product_batches") as batch:
        batch.drop_column("version_id")
