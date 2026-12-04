"""Give product batches explicit organization ownership.

Batches were only tenant-isolated when a query joined through dark_stores, so
an id-based lookup (e.g. a markdown apply) could reach another organization's
inventory. The column is backfilled from the owning store, which is
unambiguous because every batch belongs to exactly one store.

Revision ID: 007_product_batch_ownership
Revises: 006_order_events
Create Date: 2026-12-04
"""

from alembic import context, op
import sqlalchemy as sa


revision = "007_product_batch_ownership"
down_revision = "006_order_events"
branch_labels = None
depends_on = None

TABLE = "product_batches"
INDEX = "ix_product_batches_organization_id"
FK = "fk_product_batches_organization_id_organizations"
BACKFILL = """
    UPDATE product_batches
    SET organization_id = (
        SELECT dark_stores.organization_id FROM dark_stores
        WHERE dark_stores.id = product_batches.store_id
    )
    WHERE organization_id IS NULL AND store_id IS NOT NULL
"""


def upgrade() -> None:
    if not context.is_offline_mode():
        inspector = sa.inspect(op.get_bind())
        if TABLE not in inspector.get_table_names():
            return
        if "organization_id" in {col["name"] for col in inspector.get_columns(TABLE)}:
            return

    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(FK, "organizations", ["organization_id"], ["id"])
        batch.create_index(INDEX, ["organization_id"])
    op.execute(sa.text(BACKFILL))


def downgrade() -> None:
    # SQLite does not persist foreign-key names; batch mode rebuilds the table
    # without the dropped column (and its FK), so only drop the named FK where
    # the dialect actually stores it.
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_index(INDEX)
        if not is_sqlite:
            batch.drop_constraint(FK, type_="foreignkey")
        batch.drop_column("organization_id")
