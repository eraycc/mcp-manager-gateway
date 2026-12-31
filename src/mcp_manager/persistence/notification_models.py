"""Notification outbox and administrator configuration in the primary database."""
from sqlalchemy import JSON, Boolean, Column, ForeignKey, Index, Integer, String

from ..db_types import UTCDateTime
from .base import Base


class Channel(Base):
    __tablename__ = "notification_channels"
    id = Column(String(36), primary_key=True)
    type_id = Column(String(32), nullable=False)
    name = Column(String(80), nullable=False)
    enabled = Column(Boolean, nullable=False)
    config = Column(JSON, nullable=False)
    secrets = Column(JSON, nullable=False)
    revision = Column(String(36), nullable=False)
    destination = Column(String(36), nullable=False)
    failures = Column(Integer, nullable=False)
    paused = Column(Boolean, nullable=False)
    last_test = Column(JSON, nullable=False)
    updated = Column(UTCDateTime(), nullable=False)
    sort_order = Column(Integer, nullable=False)
    retries = Column(Integer, nullable=False)
    __table_args__ = (
        Index("ix_nt_channels_0", enabled, sort_order, name, id),
    )


class Policy(Base):
    __tablename__ = "notification_policies"
    id = Column(String(36), primary_key=True)
    document = Column(JSON, nullable=False)
    created = Column(UTCDateTime(), nullable=False)
    actor = Column(String(36), nullable=False)
    retired = Column(Boolean, nullable=False, default=False, server_default="0")
    __table_args__ = (
        Index("ix_nt_policies_0", created),
    )


class Control(Base):
    __tablename__ = "notification_control"
    id = Column(String(36), primary_key=True)
    active = Column(String(36), nullable=False)
    history_limit = Column(Integer, nullable=False, default=3, server_default="3")
    paused = Column(Boolean, nullable=False)
    revision = Column(String(36), nullable=False)


class Event(Base):
    __tablename__ = "notification_events"
    id = Column(String(36), primary_key=True)
    kind = Column(String(32), nullable=False)
    title = Column(String(200), nullable=False)
    facts = Column(JSON, nullable=False)
    version = Column(String(36), nullable=False)
    state = Column(String(24), nullable=False)
    created = Column(UTCDateTime(), nullable=False)
    expires = Column(UTCDateTime(), nullable=False)
    cursor = Column(String(36), nullable=False)
    count = Column(Integer, nullable=False)
    __table_args__ = (
        Index("ix_nt_events_0", state, created, id),
        Index("ix_nt_events_1", kind, created, id),
        Index("ix_nt_events_2", created, id),
    )


class Delivery(Base):
    __tablename__ = "notification_deliveries"
    id = Column(String(36), primary_key=True)
    event_id = Column(String(36), ForeignKey("notification_events.id", ondelete="CASCADE"), nullable=False)
    target = Column(String(36), nullable=False)
    destination = Column(String(36), nullable=False)
    name = Column(String(80), nullable=False)
    provider = Column(String(32), nullable=False)
    status = Column(String(24), nullable=False)
    result = Column(JSON, nullable=False)
    attempt = Column(Integer, nullable=False)
    request_id = Column(String(64), nullable=False)
    via = Column(String(36), nullable=False)
    created = Column(UTCDateTime(), nullable=False)
    available = Column(UTCDateTime(), nullable=False)
    started = Column(UTCDateTime())
    finished = Column(UTCDateTime())
    priority = Column(Integer, nullable=False)
    __table_args__ = (
        Index("ix_nt_deliveries_0", event_id, target, attempt, unique=True),
        Index("ix_nt_deliveries_1", request_id, unique=True),
        Index("ix_nt_deliveries_2", status, available, id),
        Index("ix_nt_deliveries_3", target, status, available),
        Index("ix_nt_deliveries_4", status, priority, available),
    )


class Window(Base):
    __tablename__ = "notification_windows"
    id = Column(String(64), primary_key=True)
    expires = Column(UTCDateTime(), nullable=False)
    count = Column(Integer, nullable=False)
    data = Column(JSON, nullable=False)
    __table_args__ = (
        Index("ix_nt_windows_0", expires),
    )


class Run(Base):
    __tablename__ = "notification_refresh_runs"
    id = Column(String(36), primary_key=True)
    plan = Column(JSON, nullable=False)
    created = Column(UTCDateTime(), nullable=False)
    __table_args__ = (
        Index("ix_nt_refresh_runs_0", created),
    )
