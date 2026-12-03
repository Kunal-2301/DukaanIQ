from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, Money, Qty, StoreMixin, TenantMixin, TimestampMixin, UnitCost

PO_STATUSES = ("draft", "pending_approval", "approved", "partially_received", "received", "cancelled", "closed")


class PurchaseRequisition(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "purchase_requisitions"
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | converted | rejected
    notes: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_orders.id"))
    items: Mapped[list[PurchaseRequisitionItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class PurchaseRequisitionItem(IdMixin, TenantMixin, Base):
    __tablename__ = "purchase_requisition_items"
    requisition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchase_requisitions.id", ondelete="CASCADE"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[Decimal] = mapped_column(Qty)  # stock units
    note: Mapped[str | None] = mapped_column(String(200))


class PurchaseOrder(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("org_id", "po_number"),)
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    po_number: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    order_date: Mapped[dt.date]
    expected_date: Mapped[dt.date | None]
    notes: Mapped[str | None] = mapped_column(Text)
    subtotal: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    tax_total: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | recommendation | requisition | copilot
    recommendation_id: Mapped[uuid.UUID | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[dt.datetime | None]
    cancelled_reason: Mapped[str | None] = mapped_column(String(300))
    items: Mapped[list[PurchaseOrderItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class PurchaseOrderItem(IdMixin, TenantMixin, Base):
    __tablename__ = "purchase_order_items"
    po_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    factor_to_stock: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))
    qty_ordered: Mapped[Decimal] = mapped_column(Qty)  # in unit_code
    qty_received: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))  # in unit_code
    unit_price: Mapped[Decimal] = mapped_column(UnitCost)  # per unit_code, excl. tax
    tax_rate_pct: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    line_total: Mapped[Decimal] = mapped_column(Money)


class GoodsReceivedNote(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "goods_received_notes"
    __table_args__ = (UniqueConstraint("org_id", "grn_number"), UniqueConstraint("org_id", "client_txn_id"))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    po_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    grn_number: Mapped[str] = mapped_column(String(40))
    received_at: Mapped[dt.datetime]
    supplier_invoice_no: Mapped[str | None] = mapped_column(String(64))
    notes: Mapped[str | None] = mapped_column(Text)
    total_value: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    received_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    client_txn_id: Mapped[str | None] = mapped_column(String(100))
    items: Mapped[list[GrnItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class GrnItem(IdMixin, TenantMixin, Base):
    __tablename__ = "grn_items"
    grn_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("goods_received_notes.id", ondelete="CASCADE"), index=True)
    po_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_order_items.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    factor_to_stock: Mapped[Decimal] = mapped_column(Qty)
    qty: Mapped[Decimal] = mapped_column(Qty)  # in unit_code
    stock_qty: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)  # per unit_code, excl. tax
    stock_unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
    line_value: Mapped[Decimal] = mapped_column(Money)
    po_unit_price: Mapped[Decimal | None] = mapped_column(UnitCost)
    price_variance: Mapped[Decimal | None] = mapped_column(Money)  # (actual - PO price) * qty
    batch_no: Mapped[str | None] = mapped_column(String(64))
    mfg_date: Mapped[dt.date | None]
    expiry_date: Mapped[dt.date | None]
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory_batches.id"))


class PurchaseInvoice(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "purchase_invoices"
    __table_args__ = (UniqueConstraint("org_id", "supplier_id", "invoice_no"),)
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    invoice_no: Mapped[str] = mapped_column(String(64))
    invoice_date: Mapped[dt.date]
    due_date: Mapped[dt.date | None]
    grn_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("goods_received_notes.id"))
    po_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_orders.id"))
    subtotal: Mapped[Decimal] = mapped_column(Money)
    discount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    cgst: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    sgst: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    igst: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    other_charges: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Money)
    amount_paid: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="unpaid")  # unpaid | partially_paid | paid
    document_id: Mapped[uuid.UUID | None]
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | document
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    items: Mapped[list[PurchaseInvoiceItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class PurchaseInvoiceItem(IdMixin, TenantMixin, Base):
    __tablename__ = "purchase_invoice_items"
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchase_invoices.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id"))
    description: Mapped[str] = mapped_column(String(300))
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_code: Mapped[str | None] = mapped_column(ForeignKey("units.code"))
    rate: Mapped[Decimal] = mapped_column(UnitCost)
    tax_rate_pct: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    line_total: Mapped[Decimal] = mapped_column(Money)


class PurchaseReturn(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "purchase_returns"
    __table_args__ = (UniqueConstraint("org_id", "return_number"),)
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    grn_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("goods_received_notes.id"))
    return_number: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(300))
    total_value: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    items: Mapped[list[PurchaseReturnItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class PurchaseReturnItem(IdMixin, TenantMixin, Base):
    __tablename__ = "purchase_return_items"
    return_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchase_returns.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[Decimal] = mapped_column(Qty)  # stock units
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory_batches.id"))
