"""Per-organization inbound webhook signing secrets.

* ``organizations.inbound_webhook_secret``: the organization's signing secret,
  Fernet-encrypted at rest (``EncryptedString``). NULL until an admin creates
  one; inbound webhooks for the organization are rejected until then.
* ``organizations.inbound_webhook_secret_rotated_at``: when it was last set.

See ``backend/services/inbound_webhook.py`` for the signature scheme.

Revision ID: 013_org_webhook_secrets
Revises: 012_exploration_propensity
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision = "013_org_webhook_secrets"
down_revision = "012_exploration_propensity"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    columns = _columns("organizations")
    with op.batch_alter_table("organizations") as batch:
        if "inbound_webhook_secret" not in columns:
            batch.add_column(sa.Column("inbound_webhook_secret", sa.String(255), nullable=True))
        if "inbound_webhook_secret_rotated_at" not in columns:
            batch.add_column(sa.Column("inbound_webhook_secret_rotated_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("organizations") as batch:
        batch.drop_column("inbound_webhook_secret_rotated_at")
        batch.drop_column("inbound_webhook_secret")
