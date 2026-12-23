"""Add the tenant-scoped AP ledger, evidence and review history."""

from alembic import op

from aeai_os.storage.payment_schema_v1 import metadata

revision = "20261222_0004"
down_revision = "20260719_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    metadata.create_all(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    metadata.drop_all(op.get_bind(), checkfirst=True)
