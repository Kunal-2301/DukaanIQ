from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Money, Qty, TenantMixin, TimestampMixin, UnitCost, utcnow


class Supplier(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "suppliers"
    __table_args__ = (Index("ix_suppliers_org_name", "org_id", "name"),)
    name: Mapped[str] = mapped_column(String(200))
    contact_person: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(320))
    address_line: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    state_code: Mapped[str | None] = mapped_column(String(2))
    pincode: Mapped[str | None] = mapped_column(String(6))
    gstin: Mapped[str | None] = mapped_column(String(15))
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=0)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=1)
    opening_balance: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)


class SupplierProduct(IdMixin, TenantMixin, TimestampMixin, Base):
    """Supplier catalogue entry: how this supplier sells a product (pack size, MOQ, lead time)."""

    __tablename__ = "supplier_products"
    __table_args__ = (UniqueConstraint("supplier_id", "product_id"),)
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), index=True)
    supplier_sku: Mapped[str | None] = mapped_column(String(64))
    purchase_unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    units_per_purchase_unit: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))  # stock units per pack
    last_price: Mapped[Decimal | None] = mapped_column(UnitCost)  # per purchase unit, excl. tax
    last_price_on: Mapped[dt.date | None]
    moq: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))  # in purchase units
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    is_preferred: Mapped[bool] = mapped_column(Boolean, default=False)


class SupplierPrice(IdMixin, TenantMixin, Base):
    """Append-only price observations with provenance. Never overwritten: each GRN, invoice, quotation or import
    adds a row, so comparisons always know where a price came from and how fresh it is."""

    __tablename__ = "supplier_prices"
    __table_args__ = (Index("ix_supplier_prices_product_date", "product_id", "observed_on"),)
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    price: Mapped[Decimal] = mapped_column(UnitCost)  # per `unit_code`, excl. tax
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    price_per_stock_unit: Mapped[Decimal] = mapped_column(UnitCost)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    min_qty: Mapped[Decimal | None] = mapped_column(Qty)
    source: Mapped[str] = mapped_column(String(30))  # grn | purchase_invoice | quotation | document | manual | import
    source_ref: Mapped[str | None] = mapped_column(String(100))
    observed_on: Mapped[dt.date]
    valid_until: Mapped[dt.date | None]
    conditions: Mapped[str | None] = mapped_column(Text)
    verification_status: Mapped[str] = mapped_column(String(20), default="verified")  # verified | unverified
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class SupplierQuotation(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "supplier_quotations"
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    quote_ref: Mapped[str | None] = mapped_column(String(64))
    quote_date: Mapped[dt.date]
    valid_until: Mapped[dt.date | None]
    document_id: Mapped[uuid.UUID | None]
    notes: Mapped[str | None] = mapped_column(Text)


class SupplierPayment(IdMixin, TenantMixin, Base):
    __tablename__ = "supplier_payments"
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    purchase_invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_invoices.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    method: Mapped[str] = mapped_column(String(20))  # cash | upi | bank_transfer | cheque | card
    reference: Mapped[str | None] = mapped_column(String(100))
    paid_on: Mapped[dt.date]
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
