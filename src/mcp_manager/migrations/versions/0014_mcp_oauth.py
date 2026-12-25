"""Inbound MCP OAuth. Downgrade permanently discards inbound authorizations."""
import sqlalchemy as sa
from alembic import op

from mcp_manager.db_types import UTCDateTime, exact_string

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "oauth_mcp_clients",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("client_id", exact_string(96), unique=True, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("client_secret_hash", exact_string(64), nullable=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("client_uri", sa.Text, nullable=False),
        sa.Column("logo_uri", sa.Text, nullable=False),
        sa.Column("redirect_uris", sa.JSON, nullable=False),
        sa.Column("grant_types", sa.JSON, nullable=False),
        sa.Column("response_types", sa.JSON, nullable=False),
        sa.Column("token_endpoint_auth_method", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("disabled", sa.Boolean, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("last_used_at", UTCDateTime(), nullable=True),
        sa.Column("registration_access_token_hash", exact_string(64), nullable=True),
    )
    op.create_table(
        "oauth_mcp_grants",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("api_token_id", sa.String(36), sa.ForeignKey("api_tokens.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", exact_string(512), nullable=False),
        sa.Column("client_kind", sa.String(16), nullable=False),
        sa.Column("client_name_snapshot", sa.String(128), nullable=False),
        sa.Column("client_host", sa.String(255), nullable=False),
        sa.Column("redirect_host", sa.String(255), nullable=False),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("resource", sa.String(512), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("revoked_at", UTCDateTime(), nullable=True),
        sa.Column("revoke_reason", sa.String(64), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.Column("last_used_at", UTCDateTime(), nullable=True),
    )
    op.create_index("ix_oauth_mcp_grants_user_id", "oauth_mcp_grants", ["user_id"])
    op.create_index("ix_oauth_mcp_grants_api_token_id", "oauth_mcp_grants", ["api_token_id"])
    op.create_table(
        "oauth_mcp_authorization_codes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("allow_refresh", sa.Boolean(), nullable=False),
        sa.Column("code_hash", exact_string(64), unique=True, nullable=False),
        sa.Column("grant_id", sa.String(36), sa.ForeignKey("oauth_mcp_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", exact_string(512), nullable=False),
        sa.Column("redirect_uri", sa.Text, nullable=False),
        sa.Column("code_challenge", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("resource", sa.String(512), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.Column("consumed_at", UTCDateTime(), nullable=True),
    )
    op.create_index("ix_oauth_mcp_authorization_codes_grant_id", "oauth_mcp_authorization_codes", ["grant_id"])
    op.create_index("ix_oauth_mcp_authorization_codes_expires_at", "oauth_mcp_authorization_codes", ["expires_at"])
    op.create_table(
        "oauth_mcp_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("grant_id", sa.String(36), sa.ForeignKey("oauth_mcp_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("token_hash", exact_string(64), unique=True, nullable=False),
        sa.Column("family_id", sa.String(36), nullable=False),
        sa.Column("parent_id", sa.String(36), nullable=True),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("resource", sa.String(512), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.Column("revoked_at", UTCDateTime(), nullable=True),
        sa.Column("replaced_by", sa.String(36), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("last_used_at", UTCDateTime(), nullable=True),
    )
    op.create_index("ix_oauth_mcp_tokens_grant_id", "oauth_mcp_tokens", ["grant_id"])
    op.create_index("ix_oauth_mcp_tokens_family_id", "oauth_mcp_tokens", ["family_id"])
    op.create_index("ix_oauth_mcp_tokens_expires_at", "oauth_mcp_tokens", ["expires_at"])
    op.create_table(
        "oauth_mcp_authorize_requests",
        sa.Column("id", exact_string(64), primary_key=True),
        sa.Column("params", sa.JSON, nullable=False),
        sa.Column("client_snapshot", sa.JSON, nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.Column("consumed_at", UTCDateTime(), nullable=True),
    )
    op.create_index("ix_oauth_mcp_authorize_requests_expires_at", "oauth_mcp_authorize_requests", ["expires_at"])


def downgrade():
    op.drop_table("oauth_mcp_authorize_requests")
    op.drop_table("oauth_mcp_tokens")
    op.drop_table("oauth_mcp_authorization_codes")
    op.drop_table("oauth_mcp_grants")
    op.drop_table("oauth_mcp_clients")
