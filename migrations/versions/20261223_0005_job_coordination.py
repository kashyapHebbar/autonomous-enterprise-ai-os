"""Shared monitoring, alert and checkpointed risk job tables."""

from alembic import op

from aeai_os.storage.job_schema_v1 import metadata

revision = "20261223_0005"
down_revision = "20261222_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    metadata.create_all(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    metadata.drop_all(op.get_bind(), checkfirst=True)
