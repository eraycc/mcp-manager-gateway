"""Async database models and Alembic initialization."""
import copy
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, event, false, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .config import Settings
from .db_types import UTCDateTime, engine_options, exact_string


def now():
    return datetime.now(UTC)


def uid():
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(exact_string(64), unique=True)
    email: Mapped[str] = mapped_column(String(254), default="")
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), default="user")
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    auth_version: Mapped[int] = mapped_column(Integer, default=1)
    scope_mode: Mapped[str] = mapped_column(String(16), default="selected")
    mcp_ids: Mapped[list] = mapped_column(JSON, default=list)
    service_order_customized: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    prefix: Mapped[str] = mapped_column(String(24))
    token_hash: Mapped[str] = mapped_column(exact_string(64), unique=True)
    token_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    scope_mode: Mapped[str] = mapped_column(String(16), default="selected")
    mcp_ids: Mapped[list] = mapped_column(JSON, default=list)
    discovery_mode: Mapped[str] = mapped_column(String(16), default="discovery")
    enable_resource_tools: Mapped[bool] = mapped_column(Boolean, default=False)
    enable_mcp_proposal: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class McpServer(Base):
    __tablename__ = "mcp_servers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    slug: Mapped[str] = mapped_column(exact_string(128), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    transport: Mapped[str] = mapped_column(String(32))
    auth_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    config_isolation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="lazy")
    isolation: Mapped[str] = mapped_column(String(16), default="service")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class McpGlobalOrder(Base):
    __tablename__ = "mcp_global_order"
    service_id: Mapped[str] = mapped_column(ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True)
    sort_index: Mapped[int] = mapped_column(Integer)


class McpUserOrder(Base):
    __tablename__ = "mcp_user_order"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    service_id: Mapped[str] = mapped_column(ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True)
    sort_index: Mapped[int] = mapped_column(Integer)


class McpProposal(Base):
    __tablename__ = "mcp_proposals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_id: Mapped[str] = mapped_column(ForeignKey("api_tokens.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(128), default="agent")
    purpose: Mapped[str] = mapped_column(Text, default="")
    declared_capabilities: Mapped[list] = mapped_column(JSON, default=list)
    requested_permissions: Mapped[list] = mapped_column(JSON, default=list)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    isolation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    config_isolation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rejection_reason: Mapped[str] = mapped_column(Text, default="")
    approved_mcp_id: Mapped[str | None] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="SET NULL"), nullable=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=1)
    test_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    tested_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    test_status: Mapped[str] = mapped_column(String(32), default="pending")
    test_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    test_error: Mapped[str] = mapped_column(Text, default="")
    tested_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    auth_version: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.engine = create_async_engine(settings.database_url, **engine_options(settings))
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine.sync_engine, "connect")
            def configure_sqlite(connection, record):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=10000")
                database = self.engine.url.database or ""
                if database != ":memory:" and not database.startswith(("//", "\\\\")):
                    cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=FULL")
                cursor.close()
        self.session = async_sessionmaker(self.engine, expire_on_commit=False)
        self.derived = None

    async def initialize(self, *, allow_storage_migration=None, runtime_guard=None):
        from .storage.storage_migration import initialize_storage
        from .storage.storage_runtime import warn_sqlite_runtime

        warn_sqlite_runtime()
        await initialize_storage(self, allow_migration=allow_storage_migration, runtime_guard=runtime_guard)

    async def close(self):
        if self.derived is not None:
            await self.derived.close()
        await self.engine.dispose()

    @asynccontextmanager
    async def locked(self):
        """Serialize identity invariants across workers using a preseeded DB mutex."""
        async with self.session() as session:
            if self.engine.dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            else:
                await session.execute(select(SystemSetting).where(
                    SystemSetting.key == "_identity_lock").with_for_update())
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise


SETTING_CACHE_TTL = 60.0


def invalidate_setting_cache(db: Database, keys=None) -> None:
    cache = getattr(db, "_setting_cache", None)
    if not cache:
        return
    if keys is None:
        cache.clear()
        return
    for key in keys:
        cache.pop(key, None)


async def get_setting(db: Database, key: str, default: Any = None) -> Any:
    cache = getattr(db, "_setting_cache", None)
    if cache is None:
        cache = db._setting_cache = {}
    cached = cache.get(key)
    current = time.monotonic()
    if cached and cached[0] > current:
        return copy.deepcopy(cached[1])
    async with db.session() as session:
        item = await session.get(SystemSetting, key)
        if not item:
            cache.pop(key, None)
            return default
        value = copy.deepcopy(item.value)
        cache[key] = (current + SETTING_CACHE_TTL, value)
        return copy.deepcopy(value)


async def set_setting(db: Database, key: str, value: Any) -> None:
    async with db.locked() as session:
        item = await session.get(SystemSetting, key)
        if item:
            item.value = value
        else:
            session.add(SystemSetting(key=key, value=value))
    invalidate_setting_cache(db, [key])


# Register auxiliary models after Base and the identity models exist (shared Alembic metadata).
from .proposals import catalog_control  # noqa: F401
from .catalog import catalog_models  # noqa: F401
from .search import embedding_models  # noqa: F401
from .jobs import job_models  # noqa: F401
