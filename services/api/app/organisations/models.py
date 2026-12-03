from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Money, StoreMixin, TenantMixin, TimestampMixin


class Organisation(IdMixin, TimestampMixin, Base):
    """The tenant (a business). RLS: visible to its members and to explicitly bypassed system sessions."""

    __tablename__ = "organisations"
    name: Mapped[str] = mapped_column(String(200))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    business_type: Mapped[str] = mapped_column(String(20))  # qsr | kirana | restaurant | retail
    business_category: Mapped[str | None] = mapped_column(String(100))
    enabled_modules: Mapped[list[Any]] = mapped_column(default=list)
    address_line: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    state_code: Mapped[str | None] = mapped_column(String(2))  # GST state code e.g. "07" Delhi
    pincode: Mapped[str | None] = mapped_column(String(6))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(320))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    locale: Mapped[str] = mapped_column(String(10), default="en-IN")
    financial_year_start_month: Mapped[int] = mapped_column(Integer, default=4)
    operating_hours: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Optional, owner-entered planning info. Clearly an owner estimate, not verified data.
    planning_info: Mapped[dict[str, Any]] = mapped_column(default=dict)
    onboarding_status: Mapped[str] = mapped_column(String(20), default="in_progress")  # in_progress | completed
    onboarding_completed_steps: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | suspended | closed
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    data_consent: Mapped[dict[str, Any]] = mapped_column(default=dict)  # e.g. {"benchmarking": false, "at": ...}
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class Store(IdMixin, TenantMixin, TimestampMixin, Base):
    """A branch, outlet or warehouse. Each has its own inventory, staff, devices and (optionally) edge server."""

    __tablename__ = "stores"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20), default="outlet")  # outlet | warehouse
    address_line: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    state_code: Mapped[str | None] = mapped_column(String(2))
    pincode: Mapped[str | None] = mapped_column(String(6))
    phone: Mapped[str | None] = mapped_column(String(20))
    timezone: Mapped[str | None] = mapped_column(String(64))
    bill_prefix: Mapped[str] = mapped_column(String(10), default="B")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    storage_capacity_note: Mapped[str | None] = mapped_column(Text)


class Device(IdMixin, TenantMixin, StoreMixin, TimestampMixin, Base):
    __tablename__ = "devices"
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="pos")  # pos | edge_server | tablet | printer
    fingerprint: Mapped[str | None] = mapped_column(String(128))
    last_seen_at: Mapped[dt.datetime | None]
    status: Mapped[str] = mapped_column(String(20), default="active")
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)


class DocumentSequence(TenantMixin, StoreMixin, Base):
    """Per-store gap-free numbering for bills, POs, GRNs etc. Row-locked when incremented."""

    __tablename__ = "document_sequences"
    __table_args__ = (UniqueConstraint("store_id", "doc_type", "fiscal_year"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc_type: Mapped[str] = mapped_column(String(30))
    fiscal_year: Mapped[str] = mapped_column(String(9))  # e.g. "2026-27"
    prefix: Mapped[str] = mapped_column(String(20))
    next_value: Mapped[int] = mapped_column(Integer, default=1)


class BusinessEvent(IdMixin, TenantMixin, TimestampMixin, Base):
    """Local event calendar (festivals, weddings, holidays, owner events). Candidate forecasting features."""

    __tablename__ = "business_events"
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(String(200))
    # festival | public_holiday | school_holiday | wedding_season | local_event | business
    event_type: Mapped[str] = mapped_column(String(30))
    start_date: Mapped[dt.date]
    end_date: Mapped[dt.date]
    intensity: Mapped[int] = mapped_column(Integer, default=1)  # owner-estimated 1..3
    source: Mapped[str] = mapped_column(String(30), default="owner")  # owner | calendar_import | platform
    source_ref: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    expected_impact_note: Mapped[str | None] = mapped_column(Text)  # owner's expectation; NOT used as a fact


class OrgBudget(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "org_budgets"
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    kind: Mapped[str] = mapped_column(String(30))  # purchasing_weekly | purchasing_monthly | investment
    amount: Mapped[Decimal] = mapped_column(Money)
    notes: Mapped[str | None] = mapped_column(Text)
