"""Business Compliance Centre: a configurable checklist with official links, per-business records, FSSAI details per
premises, and reminders. DukaanIQ is not a legal authority: requirements are guidance with sources; what a business
enters stays marked as self-declared until verified."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin


class ComplianceRequirement(IdMixin, TimestampMixin, Base):
    """Checklist item. org_id NULL = platform catalogue (read-only for tenants); org rows = the business's own items."""

    __tablename__ = "compliance_requirements"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"), index=True)
    code: Mapped[str] = mapped_column(String(60))
    # food_safety | shops_establishments | trade_licence | fire_safety | employment | weights_measures |
    # business_registration | tax | other
    category: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    guidance: Mapped[str] = mapped_column(Text)
    business_types: Mapped[list[Any]] = mapped_column(default=list)  # empty = every business type
    food_only: Mapped[bool] = mapped_column(Boolean, default=False)
    jurisdiction: Mapped[str] = mapped_column(String(40), default="IN")  # IN or a state code ("07")
    per_store: Mapped[bool] = mapped_column(Boolean, default=True)  # tracked per premises
    tracks_expiry: Mapped[bool] = mapped_column(Boolean, default=False)
    links: Mapped[list[Any]] = mapped_column(default=list)  # [{"label", "url", "verified_on"}]
    source_url: Mapped[str | None] = mapped_column(Text)
    verified_on: Mapped[dt.date | None]  # NULL: link/text not yet checked against the official source
    rule_version: Mapped[str | None] = mapped_column(String(40))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)


class BusinessCompliance(IdMixin, TenantMixin, TimestampMixin, Base):
    """The business's status for one checklist item (per store when the item is per premises)."""

    __tablename__ = "business_compliance"
    __table_args__ = (
        Index(
            "uq_business_compliance_item",
            "org_id",
            "requirement_id",
            "store_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )
    requirement_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("compliance_requirements.id"))
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"), index=True)
    # not_started | in_progress | recorded | not_applicable | needs_verification
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    reference_number: Mapped[str | None] = mapped_column(String(100))
    issuing_authority: Mapped[str | None] = mapped_column(String(200))
    issued_on: Mapped[dt.date | None]
    valid_until: Mapped[dt.date | None]
    applicability_note: Mapped[str | None] = mapped_column(Text)  # the business's own reasoning, e.g. "no employees"
    notes: Mapped[str | None] = mapped_column(Text)
    # plain references (no FK): these rows replicate to local servers, which hold neither cloud documents nor
    # platform staff accounts
    document_id: Mapped[uuid.UUID | None]
    verification_status: Mapped[str] = mapped_column(String(20), default="self_declared")  # self_declared|verified
    verified_by: Mapped[uuid.UUID | None]
    verified_at: Mapped[dt.datetime | None]
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class FoodLicenceRecord(IdMixin, TenantMixin, TimestampMixin, Base):
    """FSSAI registration/licence details for one premises (store). Optional: billing never depends on it."""

    __tablename__ = "food_licence_records"
    __table_args__ = (UniqueConstraint("store_id"),)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    # recorded | pending | not_provided | needs_verification | deemed_category | not_applicable
    status: Mapped[str] = mapped_column(String(25), default="not_provided")
    # registration | state_licence | central_licence | unknown
    licence_kind: Mapped[str] = mapped_column(String(20), default="unknown")
    number: Mapped[str | None] = mapped_column(String(14))
    issued_on: Mapped[dt.date | None]
    valid_until: Mapped[dt.date | None]  # as printed on the certificate (may be absent under perpetual validity)
    kind_of_business: Mapped[str | None] = mapped_column(String(200))
    premises_address: Mapped[str | None] = mapped_column(Text)
    application_reference: Mapped[str | None] = mapped_column(String(100))  # for pending applications
    status_note: Mapped[str | None] = mapped_column(Text)  # e.g. basis of a deemed category, in the business's words
    print_on_bills: Mapped[bool] = mapped_column(Boolean, default=True)
    # plain references (no FK): these rows replicate to local servers, which hold neither cloud documents nor
    # platform staff accounts
    document_id: Mapped[uuid.UUID | None]
    verification_status: Mapped[str] = mapped_column(String(20), default="self_declared")
    verified_by: Mapped[uuid.UUID | None]
    verified_at: Mapped[dt.datetime | None]
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class ComplianceAlert(IdMixin, TenantMixin, TimestampMixin, Base):
    """Reminder generated from records (refreshed daily and on every change). One live row per dedupe key."""

    __tablename__ = "compliance_alerts"
    __table_args__ = (UniqueConstraint("org_id", "dedupe_key"),)
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    kind: Mapped[str] = mapped_column(String(30))  # expiring | expired | missing | needs_verification | pending
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info | warning | critical
    source_type: Mapped[str] = mapped_column(String(30))  # food_licence | business_compliance
    source_id: Mapped[uuid.UUID | None]
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    due_on: Mapped[dt.date | None]
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | acknowledged | resolved
    dedupe_key: Mapped[str] = mapped_column(String(200))
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[dt.datetime | None]
    resolved_at: Mapped[dt.datetime | None]
