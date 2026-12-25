"""Account login providers, one-use flows and optional local passwords."""
from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

from mcp_manager.db_types import UTCDateTime, exact_string

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def password_nullability(nullable):
    if op.get_bind().dialect.name != "sqlite":
        op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=nullable)
        return
    # Rebuilding users with FK enforcement cascades into tokens and sessions.
    # Replace just this unindexed column, leaving the referenced table intact.
    suffix = "" if nullable else " NOT NULL DEFAULT ''"
    op.execute("ALTER TABLE users ADD COLUMN password_copy TEXT" + suffix)
    op.execute("UPDATE users SET password_copy=password_hash")
    op.execute("ALTER TABLE users DROP COLUMN password_hash")
    op.execute("ALTER TABLE users RENAME COLUMN password_copy TO password_hash")


def upgrade():
    password_nullability(True)
    op.add_column("users", sa.Column("display_name", sa.String(128)))
    op.add_column("users", sa.Column("avatar_url", sa.Text()))
    providers = op.create_table(
        "oauth_identity_providers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("slug", exact_string(48), unique=True, nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("preset_key", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("sort_order", sa.Integer, nullable=False),
        sa.Column("settings", sa.JSON, nullable=False),
        sa.Column("client_secret_encrypted", sa.Text, nullable=True),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
    )
    op.create_table(
        "user_oauth_bindings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider_id", sa.String(36), sa.ForeignKey("oauth_identity_providers.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("provider_user_id", exact_string(255), nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.Column("last_login_at", UTCDateTime(), nullable=True),
        sa.UniqueConstraint("user_id", "provider_id"),
        sa.UniqueConstraint("provider_id", "provider_user_id"),
    )
    op.create_index("ix_user_oauth_bindings_user_id", "user_oauth_bindings", ["user_id"])
    op.create_index("ix_user_oauth_bindings_provider_id", "user_oauth_bindings", ["provider_id"])
    op.create_table(
        "oauth_login_flows",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("state_hash", exact_string(64), unique=True, nullable=False),
        sa.Column("browser_hash", exact_string(64), nullable=False),
        sa.Column("intent", sa.String(16), nullable=False),
        sa.Column("provider_id", sa.String(36), sa.ForeignKey("oauth_identity_providers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=True),
        sa.Column("nonce", sa.String(128), nullable=False),
        sa.Column("code_verifier_encrypted", sa.Text, nullable=True),
        sa.Column("redirect_uri", sa.String(1024), nullable=False),
        sa.Column("consent_id", sa.String(64), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.Column("consumed_at", UTCDateTime(), nullable=True),
    )
    op.create_index("ix_oauth_login_flows_provider_id", "oauth_login_flows", ["provider_id"])
    op.create_index("ix_oauth_login_flows_user_id", "oauth_login_flows", ["user_id"])
    op.create_index("ix_oauth_login_flows_session_id", "oauth_login_flows", ["session_id"])
    op.create_index("ix_oauth_login_flows_expires_at", "oauth_login_flows", ["expires_at"])
    op.create_table(
        "oauth_pending_registrations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("token_hash", exact_string(64), unique=True, nullable=False),
        sa.Column("csrf_hash", exact_string(64), nullable=False),
        sa.Column("provider_id", sa.String(36), sa.ForeignKey("oauth_identity_providers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("provider_user_id", exact_string(255), nullable=False),
        sa.Column("profile_snapshot", sa.JSON, nullable=False),
        sa.Column("consent_id", sa.String(64), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.Column("consumed_at", UTCDateTime(), nullable=True),
    )
    op.create_index("ix_oauth_pending_registrations_provider_id", "oauth_pending_registrations", ["provider_id"])
    op.create_index("ix_oauth_pending_registrations_expires_at", "oauth_pending_registrations", ["expires_at"])
    stamp = datetime.now(UTC)
    seeds = [("github", "GitHub"), ("linuxdo", "LinuxDO"), ("discord", "Discord"),
             ("telegram", "Telegram"), ("wechat", "微信"), ("oidc", "OpenID Connect")]
    op.bulk_insert(providers, [{
        "id": str(uuid4()), "slug": slug, "preset_key": slug, "name": name, "enabled": False,
        "sort_order": order * 10, "settings": {}, "revision": str(uuid4()), "created_at": stamp, "updated_at": stamp,
    } for order, (slug, name) in enumerate(seeds, 1)])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM users WHERE password_hash IS NULL")):
        raise RuntimeError("Set a password for all passwordless users before downgrade")
    op.drop_table("oauth_pending_registrations")
    op.drop_table("oauth_login_flows")
    op.drop_table("user_oauth_bindings")
    op.drop_table("oauth_identity_providers")
    op.drop_column("users", "avatar_url")
    op.drop_column("users", "display_name")
    password_nullability(False)
