"""Commercial model: subscription plans (SaaS), per-business subscriptions, one-time software licences and their
installation activations, and the local licence state of a self-hosted installation.

Plans and their limits are data managed by the platform admin, never constants in business logic. A subscription keeps
a snapshot of its plan (limits + features) so entitlements resolve identically on the cloud and on a local server,
which has no copy of the platform's plan table.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, SmallInteger, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Money, TenantMixin, TimestampMixin, utcnow


class SubscriptionPlan(IdMixin, TimestampMixin, Base):
    """Platform-level plan definition (no org_id)."""

    __tablename__ = "subscription_plans"
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    monthly_price: Mapped[Decimal | None] = mapped_column(Money)
    yearly_price: Mapped[Decimal | None] = mapped_column(Money)
    # limit key -> int (None/absent = unlimited); see entitlements.LIMIT_KEYS
    limits: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # feature key -> bool / level; see entitlements.FEATURE_KEYS
    features: Mapped[dict[str, Any]] = mapped_column(default=dict)
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)  # new businesses start a trial on it
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Subscription(IdMixin, TenantMixin, TimestampMixin, Base):
    """The business's current subscription (one row per organisation; history in subscription_events).
    Payment collection is not integrated: the platform admin records payments and extends periods."""

    __tablename__ = "subscriptions"
    __table_args__ = (UniqueConstraint("org_id"),)
    # plain reference (no FK): subscriptions replicate to local servers, which have no platform plan table; the
    # snapshot below is what entitlements use
    plan_id: Mapped[uuid.UUID] = mapped_column(index=True)
    plan_snapshot: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {code, name, version, limits, features}
    billing_cycle: Mapped[str] = mapped_column(String(10), default="monthly")  # monthly | yearly
    status: Mapped[str] = mapped_column(String(20), default="trialing")  # trialing|active|past_due|cancelled|expired
    current_period_start: Mapped[dt.date]
    current_period_end: Mapped[dt.date]
    trial_ends_on: Mapped[dt.date | None]
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    # [{"code": "extra_branch", "name": "...", "limits_add": {"branches": 1}, "features": {}, "price": "999.00"}]
    addons: Mapped[list[Any]] = mapped_column(default=list)
    limit_overrides: Mapped[dict[str, Any]] = mapped_column(default=dict)
    feature_overrides: Mapped[dict[str, Any]] = mapped_column(default=dict)
    payment_reference: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)


class SubscriptionEvent(IdMixin, TenantMixin, Base):
    """Append-only history of subscription changes."""

    __tablename__ = "subscription_events"
    subscription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("subscriptions.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # created | changed | plan_refreshed
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class SoftwareLicence(IdMixin, TimestampMixin, Base):
    """A one-time licence for a self-hosted installation, issued by the platform (licensing server side).
    The licence key is shown once; only its SHA-256 hash is stored. Limits/features are copied at issue time, so later
    SaaS plan edits never change what a licence holder bought."""

    __tablename__ = "software_licences"
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    key_hint: Mapped[str] = mapped_column(String(8))
    licensee_name: Mapped[str] = mapped_column(String(200))
    licensee_email: Mapped[str | None] = mapped_column(String(320))
    edition: Mapped[str] = mapped_column(String(40))
    limits: Mapped[dict[str, Any]] = mapped_column(default=dict)
    features: Mapped[dict[str, Any]] = mapped_column(default=dict)
    max_installations: Mapped[int] = mapped_column(Integer, default=1)
    valid_until: Mapped[dt.date | None]  # None = perpetual right to use
    maintenance_until: Mapped[dt.date]  # releases published on or before this date are included
    offline_grace_days: Mapped[int] = mapped_column(Integer, default=30)
    refresh_interval_days: Mapped[int] = mapped_column(Integer, default=30)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | suspended | revoked
    issued_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    notes: Mapped[str | None] = mapped_column(Text)


class LicenceActivation(IdMixin, TimestampMixin, Base):
    __tablename__ = "licence_activations"
    __table_args__ = (UniqueConstraint("licence_id", "installation_id"),)
    licence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("software_licences.id"), index=True)
    installation_id: Mapped[str] = mapped_column(String(64))
    installation_name: Mapped[str | None] = mapped_column(String(120))
    fingerprint_hash: Mapped[str | None] = mapped_column(String(64))
    app_version: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | deactivated
    activated_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[dt.datetime | None]
    deactivated_at: Mapped[dt.datetime | None]
    tokens_issued: Mapped[int] = mapped_column(Integer, default=0)
    method: Mapped[str] = mapped_column(String(10), default="online")  # online | offline


class InstallationLicence(Base):
    """Local licence state of this installation (single row). Lives in the installation's own database."""

    __tablename__ = "installation_licence"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    installation_id: Mapped[str] = mapped_column(String(64))
    token: Mapped[str | None] = mapped_column(Text)
    installed_at: Mapped[dt.datetime | None]
    last_refresh_at: Mapped[dt.datetime | None]
    last_refresh_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AppRelease(IdMixin, TimestampMixin, Base):
    """Published application versions (update entitlement for licences is judged against `released_on`)."""

    __tablename__ = "app_releases"
    __table_args__ = (UniqueConstraint("version", "channel"),)
    version: Mapped[str] = mapped_column(String(20))
    channel: Mapped[str] = mapped_column(String(20), default="stable")
    released_on: Mapped[dt.date]
    notes: Mapped[str | None] = mapped_column(Text)
    schema_rev: Mapped[str | None] = mapped_column(String(40))
    download_url: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
