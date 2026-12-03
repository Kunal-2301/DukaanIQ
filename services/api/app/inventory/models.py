from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, Money, Qty, StoreMixin, TenantMixin, TimestampMixin, UnitCost, utcnow


class StockLevel(TenantMixin, StoreMixin, Base):
    """Current-stock cache per store+product, maintained in the same transaction as each ledger movement
    (row-locked with SELECT ... FOR UPDATE). The ledger (`stock_movements`) is the source of truth and the cache can
    be rebuilt from it (`inventory.service.rebuild_stock_level`)."""

    __tablename__ = "stock_levels"
    __table_args__ = (UniqueConstraint("store_id", "product_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), index=True)
    qty_on_hand: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    reserved_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    avg_cost: Mapped[Decimal] = mapped_column(UnitCost, default=Decimal("0"))  # moving weighted average
    last_movement_at: Mapped[dt.datetime | None]
    last_sale_at: Mapped[dt.datetime | None]
    last_receipt_at: Mapped[dt.datetime | None]


class StockMovement(IdMixin, TenantMixin, StoreMixin, Base):
    """Append-only inventory ledger. qty is signed and expressed in the product's stock unit."""

    __tablename__ = "stock_movements"
    __table_args__ = (
        Index("ix_stock_movements_store_product_time", "store_id", "product_id", "occurred_at"),
        Index("ix_stock_movements_ref", "reference_type", "reference_id"),
        UniqueConstraint("org_id", "idempotency_key"),
    )
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    movement_type: Mapped[str] = mapped_column(String(24))
    # opening | purchase_receipt | purchase_return | sale | sale_return | sale_void | recipe_consumption |
    # adjustment | wastage | transfer_out | transfer_in | count_correction
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
    value: Mapped[Decimal] = mapped_column(Money)  # qty * unit_cost (signed)
    balance_after: Mapped[Decimal] = mapped_column(Qty)
    avg_cost_after: Mapped[Decimal] = mapped_column(UnitCost)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory_batches.id"))
    reference_type: Mapped[str | None] = mapped_column(String(30))
    reference_id: Mapped[uuid.UUID | None]
    reason: Mapped[str | None] = mapped_column(String(300))
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    occurred_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class InventoryBatch(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "inventory_batches"
    __table_args__ = (Index("ix_batches_store_product_expiry", "store_id", "product_id", "expiry_date"),)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    mfg_date: Mapped[dt.date | None]
    expiry_date: Mapped[dt.date | None]
    received_qty: Mapped[Decimal] = mapped_column(Qty)
    qty_remaining: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
    source_type: Mapped[str | None] = mapped_column(String(30))
    source_id: Mapped[uuid.UUID | None]
    received_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class StockAdjustment(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "stock_adjustments"
    reason_code: Mapped[str] = mapped_column(String(30))  # damage | theft | correction | found | opening | other
    notes: Mapped[str | None] = mapped_column(Text)
    total_value: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    client_txn_id: Mapped[str | None] = mapped_column(String(100))


class WastageRecord(IdMixin, TenantMixin, StoreMixin, Base):
    __tablename__ = "wastage_records"
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
    value: Mapped[Decimal] = mapped_column(Money)
    reason: Mapped[str] = mapped_column(String(30))  # expired | damaged | spoiled | preparation | overproduction | other
    notes: Mapped[str | None] = mapped_column(Text)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory_batches.id"))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    occurred_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    client_txn_id: Mapped[str | None] = mapped_column(String(100))


class StockCount(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "stock_counts"
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | posted | cancelled
    scope_note: Mapped[str | None] = mapped_column(String(300))
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    posted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    posted_at: Mapped[dt.datetime | None]
    variance_value: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    items: Mapped[list[StockCountItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class StockCountItem(IdMixin, TenantMixin, Base):
    __tablename__ = "stock_count_items"
    __table_args__ = (UniqueConstraint("count_id", "product_id"),)
    count_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_counts.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    expected_qty: Mapped[Decimal] = mapped_column(Qty)  # snapshot at count start
    counted_qty: Mapped[Decimal | None] = mapped_column(Qty)
    variance_qty: Mapped[Decimal | None] = mapped_column(Qty)
    variance_value: Mapped[Decimal | None] = mapped_column(Money)


class StockTransfer(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "stock_transfers"
    from_store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    to_store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    transfer_number: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="dispatched")  # dispatched | received | cancelled
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    received_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    received_at: Mapped[dt.datetime | None]
    items: Mapped[list[StockTransferItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class StockTransferItem(IdMixin, TenantMixin, Base):
    __tablename__ = "stock_transfer_items"
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_transfers.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
