from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, Money, Qty, StoreMixin, TenantMixin, TimestampMixin, utcnow


class DiningTable(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "dining_tables"
    __table_args__ = (UniqueConstraint("store_id", "name"),)
    name: Mapped[str] = mapped_column(String(40))
    area: Mapped[str | None] = mapped_column(String(60))
    seats: Mapped[int] = mapped_column(Integer, default=4)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class RestaurantOrder(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    """An open dine-in/takeaway order. Inventory is consumed when the order is billed (converted to a Sale)."""

    __tablename__ = "restaurant_orders"
    __table_args__ = (UniqueConstraint("org_id", "client_txn_id"),)
    table_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dining_tables.id"), index=True)
    order_number: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(20), default="dine_in")  # dine_in | takeaway | delivery
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | billed | cancelled
    covers: Mapped[int] = mapped_column(Integer, default=1)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"))
    waiter_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    opened_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    closed_at: Mapped[dt.datetime | None]
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sales.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    client_txn_id: Mapped[str | None] = mapped_column(String(100))
    items: Mapped[list[RestaurantOrderItem]] = relationship(lazy="selectin", cascade="all, delete-orphan",
                                                            order_by="RestaurantOrderItem.created_at")


class RestaurantOrderItem(IdMixin, TenantMixin, Base):
    __tablename__ = "restaurant_order_items"
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("restaurant_orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    name: Mapped[str] = mapped_column(String(200))
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_price: Mapped[Decimal] = mapped_column(Money)
    notes: Mapped[str | None] = mapped_column(String(300))
    kot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("kots.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # pending (not yet sent) | sent | preparing | ready | served | cancelled
    cancelled_reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Kot(IdMixin, TenantMixin, StoreMixin, Base):
    """Kitchen Order Ticket: the batch of items sent to the kitchen at one time."""

    __tablename__ = "kots"
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("restaurant_orders.id"), index=True)
    kot_number: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="new")  # new | preparing | ready | served | cancelled
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow, onupdate=utcnow)
