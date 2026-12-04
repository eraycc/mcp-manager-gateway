"""Persist global and personal console service ordering."""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column(
        "service_order_customized", sa.Boolean(), nullable=False, server_default=sa.false(),
    ))
    global_order = op.create_table(
        "mcp_global_order",
        sa.Column("service_id", sa.String(36), sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("sort_index", sa.Integer(), nullable=False),
    )
    op.create_table(
        "mcp_user_order",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("service_id", sa.String(36), sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("sort_index", sa.Integer(), nullable=False),
    )
    servers = sa.table("mcp_servers", sa.column("id"), sa.column("created_at"))
    op.execute(global_order.insert().from_select(
        ["service_id", "sort_index"],
        sa.select(servers.c.id, sa.func.row_number().over(
            order_by=(servers.c.created_at.desc(), servers.c.id),
        )),
    ))


def downgrade():
    op.drop_table("mcp_user_order")
    op.drop_table("mcp_global_order")
    op.drop_column("users", "service_order_customized")
