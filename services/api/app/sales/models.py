"""Sales, bill items, payments, returns/refunds and cash registers.

A `Sale` is the bill/invoice document (its `document_type` records whether it was a GST tax invoice, a bill of
supply or a plain cash memo at the time of sale). Amount fields are immutable after creation: voids and returns
are recorded as status changes plus reversal rows, never by editing totals.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, Money, Qty, StoreMixin, TenantMixin, TimestampMixin, UnitCost, utcnow

Z = Decimal("0")


class Sale(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "sales"
    __table_args__ = (
        UniqueConstraint("org_id", "client_txn_id"),
        UniqueConstraint("org_id", "bill_number"),
        Index("ix_sales_store_sold_at", "store_id", "sold_at"),
    )
    client_txn_id: Mapped[str] = mapped_column(String(100))  # idempotency key from POS
    bill_number: Mapped[str] = mapped_column(String(40))
    document_type: Mapped[str] = mapped_column(String(20))  # tax_invoice | bill_of_supply | cash_memo
    channel: Mapped[str] = mapped_column(String(20), default="counter")  # counter | dine_in | takeaway | delivery
    status: Mapped[str] = mapped_column(String(20), default="completed")
    # completed | voided | partially_returned | returned
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(200))
    customer_gstin: Mapped[str | None] = mapped_column(String(15))
    cashier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    register_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("register_sessions.id"))
    device_id: Mapped[str | None] = mapped_column(String(64))
    restaurant_order_id: Mapped[uuid.UUID | None]
    sold_at: Mapped[dt.datetime]
    gross_amount: Mapped[Decimal] = mapped_column(Money, default=Z)  # sum(price*qty) as entered
    discount_total: Mapped[Decimal] = mapped_column(Money, default=Z)  # every discount, incl. offers and points
    loyalty_points_redeemed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    loyalty_discount: Mapped[Decimal] = mapped_column(Money, default=Z, server_default="0")  # value of those points
    taxable_value: Mapped[Decimal] = mapped_column(Money, default=Z)  # net of discount, excl. GST
    cgst: Mapped[Decimal] = mapped_column(Money, default=Z)
    sgst: Mapped[Decimal] = mapped_column(Money, default=Z)
    igst: Mapped[Decimal] = mapped_column(Money, default=Z)
    cess: Mapped[Decimal] = mapped_column(Money, default=Z)
    tax_total: Mapped[Decimal] = mapped_column(Money, default=Z)
    round_off: Mapped[Decimal] = mapped_column(Money, default=Z)
    grand_total: Mapped[Decimal] = mapped_column(Money, default=Z)
    cogs_total: Mapped[Decimal] = mapped_column(Money, default=Z)  # cost of goods at time of sale (WAC)
    tax_snapshot: Mapped[dict[str, Any]] = mapped_column(default=dict)  # GST status/GSTIN/place of supply at sale
    origin: Mapped[str] = mapped_column(String(20), default="online")  # online | edge_offline | device_offline
    notes: Mapped[str | None] = mapped_column(Text)
    voided_at: Mapped[dt.datetime | None]
    voided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    void_reason: Mapped[str | None] = mapped_column(String(300))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    items: Mapped[list[SaleItem]] = relationship(lazy="selectin", cascade="all, delete-orphan", order_by="SaleItem.line_no")
    payments: Mapped[list[Payment]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class SaleItem(IdMixin, TenantMixin, Base):
    __tablename__ = "sale_items"
    __table_args__ = (Index("ix_sale_items_product", "org_id", "product_id"),)
    sale_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int]
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    name: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str | None] = mapped_column(String(64))
    hsn_code: Mapped[str | None] = mapped_column(String(10))
    unit_code: Mapped[str] = mapped_column(String(12))
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_price: Mapped[Decimal] = mapped_column(Money)  # as charged (tax-inclusive if price_includes_tax)
    price_includes_tax: Mapped[bool] = mapped_column(Boolean, default=True)
    discount_amount: Mapped[Decimal] = mapped_column(Money, default=Z)  # all of it: manual + offer + bill share
    promotion_id: Mapped[uuid.UUID | None]
    promotion_discount: Mapped[Decimal] = mapped_column(Money, default=Z, server_default="0")  # the offer's part
    taxable_value: Mapped[Decimal] = mapped_column(Money, default=Z)
    tax_rate_code: Mapped[str | None] = mapped_column(String(30))
    tax_rate_pct: Mapped[Decimal] = mapped_column(Qty, default=Z)
    cgst: Mapped[Decimal] = mapped_column(Money, default=Z)
    sgst: Mapped[Decimal] = mapped_column(Money, default=Z)
    igst: Mapped[Decimal] = mapped_column(Money, default=Z)
    cess: Mapped[Decimal] = mapped_column(Money, default=Z)
    line_total: Mapped[Decimal] = mapped_column(Money)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost, default=Z)
    cost_total: Mapped[Decimal] = mapped_column(Money, default=Z)
    returned_qty: Mapped[Decimal] = mapped_column(Qty, default=Z)


class Payment(IdMixin, TenantMixin, StoreMixin, Base):
    """Payment records. Card data is never stored (only optional last-4 / terminal reference).
    UPI: `verification_status='recorded'` means the cashier marked it paid; only a provider callback or manual
    bank reconciliation may set 'verified'."""

    __tablename__ = "payments"
    __table_args__ = (Index("ix_payments_store_time", "store_id", "received_at"),)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(20))  # cash | upi | card | credit | wallet | other
    amount: Mapped[Decimal] = mapped_column(Money)
    tendered_amount: Mapped[Decimal | None] = mapped_column(Money)
    change_given: Mapped[Decimal | None] = mapped_column(Money)
    reference: Mapped[str | None] = mapped_column(String(100))
    verification_status: Mapped[str] = mapped_column(String(20), default="recorded")  # recorded | verified | failed
    verified_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[dt.datetime | None]
    received_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class SaleReturn(IdMixin, TenantMixin, StoreMixin, Base):
    """A return against an earlier bill. For GST-registered sellers this doubles as the credit note."""

    __tablename__ = "sale_returns"
    __table_args__ = (UniqueConstraint("org_id", "return_number"), UniqueConstraint("org_id", "client_txn_id"))
    sale_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sales.id"), index=True)
    return_number: Mapped[str] = mapped_column(String(40))
    client_txn_id: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(300))
    restock: Mapped[bool] = mapped_column(Boolean, default=True)
    taxable_value: Mapped[Decimal] = mapped_column(Money, default=Z)
    tax_total: Mapped[Decimal] = mapped_column(Money, default=Z)
    refund_total: Mapped[Decimal] = mapped_column(Money, default=Z)
    cost_reversal: Mapped[Decimal] = mapped_column(Money, default=Z)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    returned_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
    items: Mapped[list[SaleReturnItem]] = relationship(lazy="selectin", cascade="all, delete-orphan")
    refunds: Mapped[list[Refund]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class SaleReturnItem(IdMixin, TenantMixin, Base):
    __tablename__ = "sale_return_items"
    return_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sale_returns.id", ondelete="CASCADE"), index=True)
    sale_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sale_items.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[Decimal] = mapped_column(Qty)
    taxable_value: Mapped[Decimal] = mapped_column(Money)
    tax_amount: Mapped[Decimal] = mapped_column(Money)
    refund_amount: Mapped[Decimal] = mapped_column(Money)
    unit_cost: Mapped[Decimal] = mapped_column(UnitCost)
    restocked: Mapped[bool] = mapped_column(Boolean, default=True)


class Refund(IdMixin, TenantMixin, Base):
    __tablename__ = "refunds"
    return_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sale_returns.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Money)
    reference: Mapped[str | None] = mapped_column(String(100))
    refunded_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class CashRegister(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "cash_registers"
    __table_args__ = (UniqueConstraint("store_id", "name"),)
    name: Mapped[str] = mapped_column(String(60))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class RegisterSession(IdMixin, TenantMixin, StoreMixin, Base):
    """register_closings: one open→close cycle of a cash drawer, with expected vs counted cash."""

    __tablename__ = "register_sessions"
    register_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cash_registers.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | closed
    opened_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    opened_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    opening_float: Mapped[Decimal] = mapped_column(Money, default=Z)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[dt.datetime | None]
    expected_cash: Mapped[Decimal | None] = mapped_column(Money)
    counted_cash: Mapped[Decimal | None] = mapped_column(Money)
    variance: Mapped[Decimal | None] = mapped_column(Money)
    totals: Mapped[dict[str, Any]] = mapped_column(default=dict)  # per payment method, counts, refunds
    notes: Mapped[str | None] = mapped_column(Text)


class CashMovement(IdMixin, TenantMixin, StoreMixin, Base):
    """Pay-ins / pay-outs from the drawer (e.g. petty expense paid in cash)."""

    __tablename__ = "cash_movements"
    register_session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_sessions.id"), index=True)
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    amount: Mapped[Decimal] = mapped_column(Money)
    reason: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
