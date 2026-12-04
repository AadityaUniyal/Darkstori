"""Stock ledger as typed, retry-safe movements.

* ``ingest_receipts``: one row per processed request or source event, unique
  per (organization, source, key), holding the payload hash and the response.
  A retry with the same payload returns the stored response and writes nothing.
* ``stock_ledger`` gains ``batch_id``, ``event_type`` (RECEIVED, SOLD,
  WRITTEN_OFF, ADJUSTED), ``unit_price``, ``source``, ``occurred_at`` (source
  time) and ``receipt_id``.
* ``product_batches.source_updated_at``: the source time of the newest applied
  snapshot, so late or replayed snapshots cannot wind stock back.

Existing ledger rows are typed from their ``reason``: restocks become
RECEIVED, WMS decreases SOLD, WMS increases RECEIVED and floor-count
corrections ADJUSTED. ``occurred_at`` is backfilled from ``created_at``.

Revision ID: 010_stock_ledger_movements
Revises: 009_markdown_policy
Create Date: 2026-12-04
"""

from alembic import op
import sqlalchemy as sa


revision = "010_stock_ledger_movements"
down_revision = "009_markdown_policy"
branch_labels = None
depends_on = None

LEDGER_COLUMNS = ("batch_id", "event_type", "unit_price", "source", "occurred_at", "receipt_id")


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "ingest_receipts" not in _tables():
        op.create_table(
            "ingest_receipts",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("source", sa.String(80), nullable=False),
            sa.Column("idempotency_key", sa.String(200), nullable=False),
            sa.Column("payload_hash", sa.String(64), nullable=False),
            sa.Column("response", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint("organization_id", "source", "idempotency_key", name="uq_ingest_receipts_key"),
        )

    existing = _columns("stock_ledger")
    with op.batch_alter_table("stock_ledger") as batch:
        if "batch_id" not in existing:
            batch.add_column(sa.Column("batch_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_stock_ledger_batch", "product_batches", ["batch_id"], ["id"], ondelete="SET NULL",
            )
        if "event_type" not in existing:
            batch.add_column(sa.Column("event_type", sa.String(20), nullable=True))
        if "unit_price" not in existing:
            batch.add_column(sa.Column("unit_price", sa.Float(), nullable=True))
        if "source" not in existing:
            batch.add_column(sa.Column("source", sa.String(80), nullable=True))
        if "occurred_at" not in existing:
            batch.add_column(sa.Column("occurred_at", sa.DateTime(), nullable=True))
        if "receipt_id" not in existing:
            batch.add_column(sa.Column("receipt_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_stock_ledger_receipt", "ingest_receipts", ["receipt_id"], ["id"], ondelete="SET NULL",
            )
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("stock_ledger")}
    if "idx_stock_ledger_batch" not in indexes:
        op.create_index("idx_stock_ledger_batch", "stock_ledger", ["batch_id"])

    if "source_updated_at" not in _columns("product_batches"):
        with op.batch_alter_table("product_batches") as batch:
            batch.add_column(sa.Column("source_updated_at", sa.DateTime(), nullable=True))

    op.execute("""
        UPDATE stock_ledger SET event_type = CASE
            WHEN reason = 'WMS_INITIAL_RESTOCK' THEN 'RECEIVED'
            WHEN reason = 'WMS_SYNC_ADJUSTMENT' AND quantity_changed < 0 THEN 'SOLD'
            WHEN reason = 'WMS_SYNC_ADJUSTMENT' THEN 'RECEIVED'
            ELSE 'ADJUSTED'
        END
        WHERE event_type IS NULL
    """)
    op.execute("UPDATE stock_ledger SET occurred_at = created_at WHERE occurred_at IS NULL")


def downgrade() -> None:
    with op.batch_alter_table("product_batches") as batch:
        batch.drop_column("source_updated_at")
    inspector = sa.inspect(op.get_bind())
    if "idx_stock_ledger_batch" in {index["name"] for index in inspector.get_indexes("stock_ledger")}:
        op.drop_index("idx_stock_ledger_batch", table_name="stock_ledger")
    # 000 may have built these foreign keys from the models, unnamed; drop the named ones.
    named_keys = [
        fk["name"] for fk in inspector.get_foreign_keys("stock_ledger")
        if fk["name"] and set(fk["constrained_columns"]) & {"batch_id", "receipt_id"}
    ]
    with op.batch_alter_table("stock_ledger") as batch:
        for name in named_keys:
            batch.drop_constraint(name, type_="foreignkey")
        for column in reversed(LEDGER_COLUMNS):
            batch.drop_column(column)
    op.drop_table("ingest_receipts")
