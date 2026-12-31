"""Durable notifications. Keep this schema independent of application models."""
import sqlalchemy as sa
from alembic import op

from mcp_manager.db_types import UTCDateTime

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_channels",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("type_id", sa.String(32), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("secrets", sa.JSON, nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("destination", sa.String(36), nullable=False),
        sa.Column("failures", sa.Integer, nullable=False),
        sa.Column("paused", sa.Boolean, nullable=False),
        sa.Column("last_test", sa.JSON, nullable=False),
        sa.Column("updated", UTCDateTime(), nullable=False),
        sa.Column("sort_order", sa.Integer, nullable=False),
        sa.Column("retries", sa.Integer, nullable=False),
    )
    op.create_index("ix_nt_channels_0", "notification_channels", ["enabled","sort_order","name","id"])
    op.create_table(
        "notification_policies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document", sa.JSON, nullable=False),
        sa.Column("created", UTCDateTime(), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
    )
    op.create_index("ix_nt_policies_0", "notification_policies", ["created"])
    op.create_table(
        "notification_control",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("active", sa.String(36), nullable=False),
        sa.Column("draft", sa.JSON, nullable=False),
        sa.Column("paused", sa.Boolean, nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
    )
    op.create_table(
        "notification_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("facts", sa.JSON, nullable=False),
        sa.Column("version", sa.String(36), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("created", UTCDateTime(), nullable=False),
        sa.Column("expires", UTCDateTime(), nullable=False),
        sa.Column("cursor", sa.String(36), nullable=False),
        sa.Column("count", sa.Integer, nullable=False),
    )
    op.create_index("ix_nt_events_0", "notification_events", ["state","created","id"])
    op.create_index("ix_nt_events_1", "notification_events", ["kind","created","id"])
    op.create_index("ix_nt_events_2", "notification_events", ["created","id"])
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("event_id", sa.String(36), sa.ForeignKey("notification_events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target", sa.String(36), nullable=False),
        sa.Column("destination", sa.String(36), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("result", sa.JSON, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("via", sa.String(36), nullable=False),
        sa.Column("created", UTCDateTime(), nullable=False),
        sa.Column("available", UTCDateTime(), nullable=False),
        sa.Column("started", UTCDateTime()),
        sa.Column("finished", UTCDateTime()),
        sa.Column("priority", sa.Integer, nullable=False),
    )
    op.create_index("ix_nt_deliveries_0", "notification_deliveries", ["event_id","target","attempt"], unique=True)
    op.create_index("ix_nt_deliveries_1", "notification_deliveries", ["request_id"], unique=True)
    op.create_index("ix_nt_deliveries_2", "notification_deliveries", ["status","available","id"])
    op.create_index("ix_nt_deliveries_3", "notification_deliveries", ["target","status","available"])
    op.create_index("ix_nt_deliveries_4", "notification_deliveries", ["status","priority","available"])
    op.create_table(
        "notification_windows",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("expires", UTCDateTime(), nullable=False),
        sa.Column("count", sa.Integer, nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
    )
    op.create_index("ix_nt_windows_0", "notification_windows", ["expires"])
    op.create_table(
        "notification_refresh_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("plan", sa.JSON, nullable=False),
        sa.Column("created", UTCDateTime(), nullable=False),
    )
    op.create_index("ix_nt_refresh_runs_0", "notification_refresh_runs", ["created"])


def downgrade():
    op.drop_table("notification_channels")
    op.drop_table("notification_policies")
    op.drop_table("notification_control")
    op.drop_table("notification_events")
    op.drop_table("notification_deliveries")
    op.drop_table("notification_windows")
    op.drop_table("notification_refresh_runs")
