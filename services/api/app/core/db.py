"""Database engine/session management and tenant (RLS) context.

Tenant isolation is enforced twice:
1. Application: every service query filters by the authenticated org_id.
2. PostgreSQL row-level security: each transaction sets `app.current_org_id` via `set_config(..., is_local=true)`
   in the Session `after_begin` hook. The API connects as a non-superuser role, so policies always apply.

`app.rls_bypass='on'` is used only by explicitly audited system paths (platform admin aggregates, schedulers that
enumerate tenants). It is never derived from client input.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, MetaData, Numeric, String, create_engine, event, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, declared_attr, mapped_column, sessionmaker

from app.core.ids import new_id

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

Money = Numeric(14, 2)
Qty = Numeric(16, 4)
UnitCost = Numeric(16, 6)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {
        uuid.UUID: UUID(as_uuid=True),
        dt.datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        Decimal: Money,
        str: String(255),
    }


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class TenantMixin:
    """Marks a table as tenant-owned. Migrations must enable RLS for every table with this column."""

    @declared_attr
    def org_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(ForeignKey("organisations.id", ondelete="RESTRICT"), index=True)


class StoreMixin:
    @declared_attr
    def store_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(ForeignKey("stores.id", ondelete="RESTRICT"), index=True)


class Database:
    """Holds one engine + session factory. Apps get their own instance (lets tests run edge+cloud side by side)."""

    def __init__(self, url: str, *, pool_size: int = 10, echo: bool = False, sync_role: str = "") -> None:
        self.engine: Engine = create_engine(
            url, pool_pre_ping=True, pool_size=pool_size, max_overflow=pool_size, echo=echo, future=True
        )
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False, autoflush=True)
        # "edge" -> row changes are captured into sync_outbox; "cloud" -> config changes into change_log
        # (see app/sync). "" disables capture (e.g. maintenance scripts).
        self.sync_role = sync_role

    def session(self) -> Session:
        s = self.session_factory()
        s.info["sync_role"] = self.sync_role
        return s

    @contextmanager
    def tenant_session(self, org_id: uuid.UUID | None, *, user_id: uuid.UUID | None = None) -> Iterator[Session]:
        """Session scoped to one tenant, committing on success. For workers and scripts."""
        s = self.session()
        set_tenant(s, org_id, user_id=user_id)
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    @contextmanager
    def system_session(self) -> Iterator[Session]:
        """RLS-bypassing session for audited system tasks only (tenant enumeration, platform aggregates)."""
        s = self.session()
        s.info["rls_bypass"] = True
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def dispose(self) -> None:
        self.engine.dispose()


def _apply_context(session: Session, connection: Any) -> None:
    org = session.info.get("org_id")
    user = session.info.get("user_id")
    bypass = "on" if session.info.get("rls_bypass") else "off"
    connection.execute(
        text(
            "SELECT set_config('app.current_org_id', :org, true), "
            "set_config('app.current_user_id', :usr, true), set_config('app.rls_bypass', :byp, true), "
            "set_config('app.sync_role', :role, true), set_config('app.sync_applying', :applying, true), "
            "set_config('app.sync_origin_node', :origin, true), set_config('TimeZone', 'UTC', true)"
        ),
        {
            "org": str(org) if org else "",
            "usr": str(user) if user else "",
            "byp": bypass,
            "role": session.info.get("sync_role", ""),
            "applying": "on" if session.info.get("sync_applying") else "",
            "origin": str(session.info.get("sync_origin_node") or ""),
        },
    )


@event.listens_for(Session, "after_begin")
def _after_begin(session: Session, transaction: Any, connection: Any) -> None:
    _apply_context(session, connection)


def set_tenant(session: Session, org_id: uuid.UUID | None, *, user_id: uuid.UUID | None = None) -> None:
    """Set (or change) the tenant context. Applies immediately if a transaction is already open."""
    session.info["org_id"] = org_id
    if user_id is not None:
        session.info["user_id"] = user_id
    if session.in_transaction():
        _apply_context(session, session.connection())


def set_sync_context(session: Session, *, applying: bool | None = None, origin_node: Any = None) -> None:
    """Mark the session as applying replicated changes (edge: don't re-capture them) / record the origin node."""
    if applying is not None:
        session.info["sync_applying"] = applying
    if origin_node is not None:
        session.info["sync_origin_node"] = origin_node
    if session.in_transaction():
        _apply_context(session, session.connection())


def set_bypass(session: Session, enabled: bool) -> None:
    session.info["rls_bypass"] = enabled
    if session.in_transaction():
        _apply_context(session, session.connection())


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
