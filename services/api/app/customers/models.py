"""Optional customer records. Minimum personal data: a name or phone. Marketing requires explicit consent.
Erasure requests anonymise the profile while keeping (de-identified) financial history intact."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Money, TenantMixin, TimestampMixin, utcnow


class Customer(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (UniqueConstraint("org_id", "phone"), Index("ix_customers_org_name", "org_id", "name"))
    name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(320))
    gstin: Mapped[str | None] = mapped_column(String(15))
    notes: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[Any]] = mapped_column(default=list)
    marketing_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_recorded_at: Mapped[dt.datetime | None]
    loyalty_points: Mapped[int] = mapped_column(Integer, default=0)
    credit_balance: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))  # udhaar outstanding
    first_visit_at: Mapped[dt.datetime | None]
    last_visit_at: Mapped[dt.datetime | None]
    visit_count: Mapped[int] = mapped_column(Integer, default=0)
    total_spent: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    is_anonymised: Mapped[bool] = mapped_column(Boolean, default=False)
    anonymised_at: Mapped[dt.datetime | None]
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)


class LoyaltyEntry(IdMixin, TenantMixin, Base):
    """loyalty_accounts ledger: append-only points earned/redeemed."""

    __tablename__ = "loyalty_entries"
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), index=True)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sales.id"))
    points: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(40))  # earn | redeem | adjust | expire
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class CustomerCreditEntry(IdMixin, TenantMixin, Base):
    """Udhaar (store credit) ledger: + when a sale is put on credit, - when the customer pays."""

    __tablename__ = "customer_credit_entries"
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), index=True)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sales.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    method: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class CustomerFeedback(IdMixin, TenantMixin, Base):
    __tablename__ = "customer_feedback"
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"), index=True)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sales.id"))
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
