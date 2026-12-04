"""Edge <-> cloud synchronisation tables. See docs/SYNC_DESIGN.md.

Capture is done by the Postgres trigger `sync_capture()` (same transaction as the business write):
* on an edge server (`app.sync_role = 'edge'`) every replicated row change becomes a `sync_outbox` event;
* on the cloud (`app.sync_role = 'cloud'`) changes to centrally managed configuration become `change_log` entries
  that edge servers pull.
The cloud records every received event id in `sync_inbox` (primary key = event id) so replays are no-ops.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TenantMixin, utcnow
from app.core.ids import new_id


class SyncOutbox(TenantMixin, Base):
    """Edge: pending events, one per row change. `txid` groups the events of one local transaction so the cloud can
    apply them atomically and in order."""

    __tablename__ = "sync_outbox"
    __table_args__ = (Index("ix_sync_outbox_pending", "status", "next_attempt_at", "seq"),)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[uuid.UUID] = mapped_column(unique=True, server_default=text("gen_random_uuid()"))
    store_id: Mapped[uuid.UUID | None]
    table_name: Mapped[str] = mapped_column(String(60))
    op: Mapped[str] = mapped_column(String(1))  # I | U | D
    pk: Mapped[dict[str, Any]] = mapped_column(default=dict)
    row_data: Mapped[dict[str, Any] | None]  # new row (I/U); None for D
    old_data: Mapped[dict[str, Any] | None]  # previous row (U/D)
    txid: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10), server_default="pending")  # pending | sent | dead
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[str | None] = mapped_column(String(12))  # applied | duplicate | conflict | rejected (from cloud)
    next_attempt_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    sent_at: Mapped[dt.datetime | None]


class SyncInbox(TenantMixin, Base):
    """Cloud: one row per received event id (idempotency + audit of what each edge sent and what happened)."""

    __tablename__ = "sync_inbox"
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    source_node_id: Mapped[uuid.UUID | None]
    node_seq: Mapped[int | None] = mapped_column(BigInteger)
    table_name: Mapped[str] = mapped_column(String(60))
    op: Mapped[str] = mapped_column(String(1))
    status: Mapped[str] = mapped_column(String(12))  # applied | duplicate | conflict | rejected
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class SyncCursor(TenantMixin, Base):
    """Edge: position in a cloud->edge stream (`config` = change_log position, `users` = epoch ms)."""

    __tablename__ = "sync_cursors"
    node_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    stream: Mapped[str] = mapped_column(String(40), primary_key=True)
    position: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class SyncConflict(TenantMixin, Base):
    __tablename__ = "sync_conflicts"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    event_id: Mapped[uuid.UUID | None]
    node_id: Mapped[uuid.UUID | None]
    store_id: Mapped[uuid.UUID | None]
    entity_type: Mapped[str] = mapped_column(String(60))  # table name
    entity_id: Mapped[uuid.UUID | None]
    pk: Mapped[dict[str, Any]] = mapped_column(default=dict)
    description: Mapped[str] = mapped_column(Text)
    local_payload: Mapped[dict[str, Any]] = mapped_column(default=dict)  # what the edge sent (old + new)
    remote_payload: Mapped[dict[str, Any]] = mapped_column(default=dict)  # cloud row at the time
    resolution: Mapped[str | None] = mapped_column(String(20))  # cloud_wins | edge_wins | merged | manual
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | resolved
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[dt.datetime | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class ChangeLog(TenantMixin, Base):
    """Cloud: monotonic stream of configuration changes for edge servers to pull (`position` > cursor)."""

    __tablename__ = "change_log"
    position: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    table_name: Mapped[str] = mapped_column(String(60))
    op: Mapped[str] = mapped_column(String(1))
    pk: Mapped[dict[str, Any]] = mapped_column(default=dict)
    row_data: Mapped[dict[str, Any] | None]
    origin_node_id: Mapped[uuid.UUID | None]  # set when the change came from an edge push
    txid: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())


class EdgeNode(TenantMixin, Base):
    """A registered local business server. Authenticates to the cloud sync API with a per-node secret (only its
    SHA-256 is stored)."""

    __tablename__ = "edge_nodes"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(String(120))
    secret_hash: Mapped[str] = mapped_column(String(64))
    app_version: Mapped[str | None] = mapped_column(String(20))
    schema_rev: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | revoked
    last_seen_at: Mapped[dt.datetime | None]
    last_push_at: Mapped[dt.datetime | None]
    last_pull_at: Mapped[dt.datetime | None]
    pending_reported: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
