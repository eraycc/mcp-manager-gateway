"""Console sign-in identities. Only local profile snapshots survive exchange."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db_types import UTCDateTime, exact_string
from .base import Base, now, uid


class Provider(Base):
    __tablename__ = "oauth_identity_providers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    slug: Mapped[str] = mapped_column(exact_string(48), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    preset_key: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer)
    settings: Mapped[dict] = mapped_column(JSON)
    client_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[str] = mapped_column(String(36), default=uid)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class Binding(Base):
    __tablename__ = "user_oauth_bindings"
    __table_args__ = (
        UniqueConstraint("user_id", "provider_id"),
        UniqueConstraint("provider_id", "provider_user_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider_id: Mapped[str] = mapped_column(String(36), ForeignKey("oauth_identity_providers.id", ondelete="RESTRICT"), index=True)
    provider_user_id: Mapped[str] = mapped_column(exact_string(255))
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Flow(Base):
    __tablename__ = "oauth_login_flows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    state_hash: Mapped[str] = mapped_column(exact_string(64), unique=True)
    browser_hash: Mapped[str] = mapped_column(exact_string(64))
    intent: Mapped[str] = mapped_column(String(16))
    provider_id: Mapped[str] = mapped_column(String(36), ForeignKey("oauth_identity_providers.id", ondelete="CASCADE"), index=True)
    revision: Mapped[str] = mapped_column(String(36), default=uid)
    user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("auth_sessions.id", ondelete="CASCADE"), index=True)
    nonce: Mapped[str] = mapped_column(String(128))
    code_verifier_encrypted: Mapped[str | None] = mapped_column(Text)
    redirect_uri: Mapped[str] = mapped_column(String(1024))
    consent_id: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Pending(Base):
    __tablename__ = "oauth_pending_registrations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    token_hash: Mapped[str] = mapped_column(exact_string(64), unique=True)
    csrf_hash: Mapped[str] = mapped_column(exact_string(64))
    provider_id: Mapped[str] = mapped_column(String(36), ForeignKey("oauth_identity_providers.id", ondelete="CASCADE"), index=True)
    revision: Mapped[str] = mapped_column(String(36), default=uid)
    provider_user_id: Mapped[str] = mapped_column(exact_string(255))
    profile_snapshot: Mapped[dict] = mapped_column(JSON)
    consent_id: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
