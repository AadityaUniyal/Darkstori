"""Per-store markdown policy switch and the policy recorded on each decision.

* ``dark_stores.markdown_policy``: ``sigmoid`` (default, the existing rule) or
  ``dp`` (the inventory-aware plan in ``backend/services/markdown_policy.py``).
* ``markdown_decisions.policy`` / ``policy_snapshot``: which policy produced an
  applied markdown, with its inputs and expected outcomes, so recorded
  outcomes can be compared per policy.

Revision ID: 009_markdown_policy
Revises: 008_decisions_outbox_locking
Create Date: 2026-12-04
"""

from alembic import op
import sqlalchemy as sa


revision = "009_markdown_policy"
down_revision = "008_decisions_outbox_locking"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 000 builds some tables from the current models, so a column may already exist.
    if "markdown_policy" not in _columns("dark_stores"):
        with op.batch_alter_table("dark_stores") as batch:
            batch.add_column(sa.Column("markdown_policy", sa.String(20), nullable=False, server_default="sigmoid"))
    decision_columns = _columns("markdown_decisions")
    with op.batch_alter_table("markdown_decisions") as batch:
        if "policy" not in decision_columns:
            batch.add_column(sa.Column("policy", sa.String(20), nullable=True))
        if "policy_snapshot" not in decision_columns:
            batch.add_column(sa.Column("policy_snapshot", sa.JSON(), nullable=True))
    # Decisions applied before this revision all came from the freshness rule.
    op.execute("UPDATE markdown_decisions SET policy = 'sigmoid' WHERE policy IS NULL AND applied_at IS NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table("markdown_decisions") as batch:
        batch.drop_column("policy_snapshot")
        batch.drop_column("policy")
    with op.batch_alter_table("dark_stores") as batch:
        batch.drop_column("markdown_policy")
