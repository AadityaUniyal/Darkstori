"""Guarded price exploration and the propensity of every applied markdown.

* ``dark_stores.exploration_rate``: share of recommendations (0 to 0.3) whose
  discount is drawn at random from the guarded action set instead of the
  store's policy. 0, the default, turns exploration off.
* ``markdown_decisions.propensity``: probability that the logging policy
  recommended the discount that was applied. With the outcome it is what
  off-policy evaluation (``backend/services/ope.py``) needs.

Revision ID: 012_exploration_propensity
Revises: 011_drop_legacy_tables
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision = "012_exploration_propensity"
down_revision = "011_drop_legacy_tables"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "exploration_rate" not in _columns("dark_stores"):
        with op.batch_alter_table("dark_stores") as batch:
            batch.add_column(sa.Column("exploration_rate", sa.Float(), nullable=False, server_default="0"))
    if "propensity" not in _columns("markdown_decisions"):
        with op.batch_alter_table("markdown_decisions") as batch:
            batch.add_column(sa.Column("propensity", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("markdown_decisions") as batch:
        batch.drop_column("propensity")
    with op.batch_alter_table("dark_stores") as batch:
        batch.drop_column("exploration_rate")
