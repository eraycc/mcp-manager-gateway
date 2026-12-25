"""Inbound MCP authorization records. No recoverable OAuth credentials."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db_types import UTCDateTime, exact_string
from .base import Base, now, uid


class Client(Base):
    __tablename__ = "oauth_mcp_clients"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    client_id: Mapped[str] = mapped_column(exact_string(96), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    client_secret_hash: Mapped[str | None] = mapped_column(exact_string(64))
    name: Mapped[str] = mapped_column(String(128))
    client_uri: Mapped[str] = mapped_column(Text)
    logo_uri: Mapped[str] = mapped_column(Text)
    redirect_uris: Mapped[list] = mapped_column(JSON)
    grant_types: Mapped[list] = mapped_column(JSON)
    response_types: Mapped[list] = mapped_column(JSON)
    token_endpoint_auth_method: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str | None] = mapped_column(String(36))
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    registration_access_token_hash: Mapped[str | None] = mapped_column(exact_string(64))


class Grant(Base):
    __tablename__ = "oauth_mcp_grants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    api_token_id: Mapped[str] = mapped_column(String(36), ForeignKey("api_tokens.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(exact_string(512))
    client_kind: Mapped[str] = mapped_column(String(16))
    client_name_snapshot: Mapped[str] = mapped_column(String(128))
    client_host: Mapped[str] = mapped_column(String(255))
    redirect_host: Mapped[str] = mapped_column(String(255))
    scope: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16))
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revoke_reason: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Code(Base):
    __tablename__ = "oauth_mcp_authorization_codes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    allow_refresh: Mapped[bool] = mapped_column(Boolean)
    code_hash: Mapped[str] = mapped_column(exact_string(64), unique=True)
    grant_id: Mapped[str] = mapped_column(String(36), ForeignKey("oauth_mcp_grants.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(exact_string(512))
    redirect_uri: Mapped[str] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(512))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Token(Base):
    __tablename__ = "oauth_mcp_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    grant_id: Mapped[str] = mapped_column(String(36), ForeignKey("oauth_mcp_grants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(exact_string(64), unique=True)
    family_id: Mapped[str] = mapped_column(String(36), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(36))
    scope: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(512))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    replaced_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Authorization(Base):
    __tablename__ = "oauth_mcp_authorize_requests"
    id: Mapped[str] = mapped_column(exact_string(64), primary_key=True)
    params: Mapped[dict] = mapped_column(JSON)
    client_snapshot: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
