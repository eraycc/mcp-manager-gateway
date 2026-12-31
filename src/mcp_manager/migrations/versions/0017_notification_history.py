"""Bound policy history and remove the obsolete draft store."""
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("notification_control") as batch:
        batch.add_column(sa.Column("history_limit", sa.Integer(), nullable=False, server_default="3"))
        batch.drop_column("draft")
    op.add_column("notification_policies", sa.Column("retired", sa.Boolean(), nullable=False, server_default="0"))


def downgrade():
    with op.batch_alter_table("notification_control") as batch:
        batch.drop_column("history_limit")
        batch.add_column(sa.Column("draft", sa.JSON(), nullable=True))
    op.execute("UPDATE notification_control SET draft = '{}'")
    with op.batch_alter_table("notification_control") as batch:
        batch.alter_column("draft", existing_type=sa.JSON(), nullable=False)
    with op.batch_alter_table("notification_policies") as batch:
        batch.drop_column("retired")
