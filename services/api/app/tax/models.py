"""GST configuration. Rates and regulatory figures are data (with effective dates, source URL and verification date),
never constants in code. Platform-provided reference rows have org_id NULL and are readable by every tenant."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Qty, TenantMixin, TimestampMixin, utcnow


class TaxConfiguration(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "tax_configurations"
    __table_args__ = (UniqueConstraint("org_id"),)
    gst_status: Mapped[str] = mapped_column(String(20), default="unknown")  # unregistered|regular|composition|unknown
    gstin: Mapped[str | None] = mapped_column(String(15))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    registration_state_code: Mapped[str | None] = mapped_column(String(2))
    composition_category: Mapped[str | None] = mapped_column(String(20))  # trader | manufacturer | restaurant
    prices_include_tax: Mapped[bool] = mapped_column(Boolean, default=True)
    round_off_bills: Mapped[bool] = mapped_column(Boolean, default=True)
    # self_declared: entered by the business; verified: checked against an official source by the platform
    verification_status: Mapped[str] = mapped_column(String(20), default="self_declared")
    verified_at: Mapped[dt.datetime | None]
    effective_from: Mapped[dt.date]
    e_invoicing_applicable: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)


class TaxConfigurationHistory(IdMixin, TenantMixin, Base):
    """Append-only snapshots so historical bills keep their original GST context after a status change."""

    __tablename__ = "tax_configuration_history"
    snapshot: Mapped[dict[str, Any]] = mapped_column(default=dict)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    effective_from: Mapped[dt.date]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class TaxRate(IdMixin, TimestampMixin, Base):
    """tax_rule_versions: a GST rate slab version. org_id NULL = platform reference data (read-only for tenants)."""

    __tablename__ = "tax_rates"
    __table_args__ = (Index("ix_tax_rates_code_from", "org_id", "code", "effective_from"),)
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))  # e.g. GST_5, GST_18, EXEMPT
    name: Mapped[str] = mapped_column(String(100))
    rate_pct: Mapped[Decimal] = mapped_column(Qty)  # total GST (CGST+SGST or IGST)
    cess_pct: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    effective_from: Mapped[dt.date]
    effective_to: Mapped[dt.date | None]
    source_url: Mapped[str | None] = mapped_column(Text)
    verified_on: Mapped[dt.date | None]
    notes: Mapped[str | None] = mapped_column(Text)


class RegulatoryParameter(IdMixin, TimestampMixin, Base):
    """Versioned regulatory figures (composition rates, thresholds, FSSAI categories) with provenance.
    Platform rows only (org_id NULL). Used for guidance, never to make legal conclusions."""

    __tablename__ = "regulatory_parameters"
    __table_args__ = (UniqueConstraint("key", "jurisdiction", "effective_from"),)
    key: Mapped[str] = mapped_column(String(80))
    jurisdiction: Mapped[str] = mapped_column(String(40), default="IN")
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
    effective_from: Mapped[dt.date]
    effective_to: Mapped[dt.date | None]
    source_url: Mapped[str] = mapped_column(Text)
    verified_on: Mapped[dt.date]
    rule_version: Mapped[str] = mapped_column(String(40))
    notes: Mapped[str | None] = mapped_column(Text)
