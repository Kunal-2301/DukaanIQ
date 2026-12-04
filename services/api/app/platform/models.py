"""Support requests between businesses and the platform team."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin, utcnow


class SupportRequest(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "support_requests"
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    subject: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(30), default="other")  # billing|technical|sync|data|compliance|other
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # low | normal | high | urgent
    # open | in_progress | waiting_on_customer | resolved | closed
    status: Mapped[str] = mapped_column(String(25), default="open")
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[dt.datetime | None]


class SupportMessage(IdMixin, TenantMixin, Base):
    """Append-only conversation on a request."""

    __tablename__ = "support_messages"
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("support_requests.id"), index=True)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    author_kind: Mapped[str] = mapped_column(String(10))  # customer | platform
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
