"""Edge <-> cloud synchronisation tables. See docs/SYNC_DESIGN.md.

Edge (local business server): writes `sync_outbox` rows in the same transaction as each business transaction.
Cloud: records every received event id in `sync_inbox` (primary key = event id) so replays are no-ops.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TenantMixin, utcnow
from app.core.ids import new_id


class SyncOutbox(TenantMixin, Base):
    __tablename__ = "sync_outbox"
    __table_args__ = (Index("ix_sync_outbox_pending", "status", "next_attempt_at"),)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)  # local ordering
    event_id: Mapped[uuid.UUID] = mapped_column(unique=True, default=new_id)
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    aggregate_type: Mapped[str] = mapped_column(String(40))
    aggregate_id: Mapped[uuid.UUID]
    event_type: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending | sent | failed | dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
    sent_at: Mapped[dt.datetime | None]


class SyncInbox(TenantMixin, Base):
    __tablename__ = "sync_inbox"
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    source_node_id: Mapped[uuid.UUID | None]
    event_type: Mapped[str] = mapped_column(String(60))
    aggregate_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(String(12))  # applied | duplicate | conflict | rejected
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class SyncCursor(TenantMixin, Base):
    """Per-node position in a cloud->edge stream (e.g. configuration changes)."""

    __tablename__ = "sync_cursors"
    node_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    stream: Mapped[str] = mapped_column(String(40), primary_key=True)
    position: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class SyncConflict(TenantMixin, Base):
    __tablename__ = "sync_conflicts"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    event_id: Mapped[uuid.UUID | None]
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[uuid.UUID | None]
    description: Mapped[str] = mapped_column(Text)
    local_payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    remote_payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    resolution: Mapped[str | None] = mapped_column(String(20))  # cloud_wins | edge_wins | manual
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | resolved
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class ChangeLog(TenantMixin, Base):
    """Cloud->edge stream of centrally-managed configuration (products, prices, tax rates, roles).
    Monotonic `position` lets each edge node pull changes after its cursor."""

    __tablename__ = "change_log"
    position: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[uuid.UUID]
    version: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class EdgeNode(TenantMixin, Base):
    """A registered local business server. Authenticates to the cloud sync API with a per-node secret."""

    __tablename__ = "edge_nodes"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(String(120))
    secret_hash: Mapped[str] = mapped_column(String(64))
    app_version: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), default="active")
    last_seen_at: Mapped[dt.datetime | None]
    last_push_at: Mapped[dt.datetime | None]
    pending_reported: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
