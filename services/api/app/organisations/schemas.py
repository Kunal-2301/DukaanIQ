from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import EmailStr, Field, model_validator

from app.core.schemas import DecimalStr, Schema

BusinessType = Literal["qsr", "kirana", "restaurant", "retail"]
GstStatus = Literal["unregistered", "regular", "composition", "unknown"]


class OrgCreateIn(Schema):
    name: str = Field(min_length=2, max_length=200)
    business_type: BusinessType
    business_category: str | None = Field(default=None, max_length=100)
    legal_name: str | None = Field(default=None, max_length=200)
    address_line: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    pincode: str | None = Field(default=None, pattern=r"^[1-9]\d{5}$")
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    email: EmailStr | None = None
    timezone: str = "Asia/Kolkata"
    currency: str = "INR"
    operating_hours: dict[str, Any] = Field(default_factory=dict)
    store_name: str | None = Field(default=None, max_length=200)
    number_of_branches: int = Field(default=1, ge=1, le=500)
    gst_status: GstStatus = "unknown"
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    planning_info: dict[str, Any] = Field(default_factory=dict)
    is_demo: bool = False

    @model_validator(mode="after")
    def gstin_consistency(self) -> OrgCreateIn:
        if self.gst_status == "unregistered" and self.gstin:
            raise ValueError("An unregistered business should not provide a GSTIN")
        return self


class OrgUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    business_category: str | None = Field(default=None, max_length=100)
    address_line: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    pincode: str | None = Field(default=None, pattern=r"^[1-9]\d{5}$")
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    email: EmailStr | None = None
    timezone: str | None = None
    locale: str | None = Field(default=None, pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    financial_year_start_month: int | None = Field(default=None, ge=1, le=12)
    operating_hours: dict[str, Any] | None = None
    planning_info: dict[str, Any] | None = None
    data_consent: dict[str, Any] | None = None

    @model_validator(mode="after")
    def required_stay_set(self) -> OrgUpdateIn:
        for k in ("name", "timezone", "locale", "financial_year_start_month"):
            if k in self.model_fields_set and getattr(self, k) is None:
                raise ValueError(f"{k} cannot be cleared")
        if self.timezone is not None:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError(f"Unknown timezone: {self.timezone}") from None
        return self


class OrgOut(Schema):
    id: uuid.UUID
    name: str
    legal_name: str | None
    business_type: str
    business_category: str | None
    enabled_modules: list[str]
    address_line: str | None
    city: str | None
    state: str | None
    state_code: str | None
    pincode: str | None
    phone: str | None
    email: str | None
    timezone: str
    currency: str
    locale: str
    financial_year_start_month: int
    operating_hours: dict[str, Any]
    planning_info: dict[str, Any]
    onboarding_status: str
    onboarding_completed_steps: list[str]
    status: str
    is_demo: bool
    data_consent: dict[str, Any]
    created_at: dt.datetime


class ModulesIn(Schema):
    enabled_modules: list[str]


class OnboardingStepIn(Schema):
    step: Literal["profile", "store", "tax", "compliance", "products", "suppliers", "inventory", "team", "done"]


class StoreIn(Schema):
    name: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    kind: Literal["outlet", "warehouse"] = "outlet"
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    pincode: str | None = Field(default=None, pattern=r"^[1-9]\d{5}$")
    phone: str | None = None
    bill_prefix: str = Field(default="B", max_length=10, pattern=r"^[A-Za-z0-9-]+$")


class StoreUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    pincode: str | None = Field(default=None, pattern=r"^[1-9]\d{5}$")
    phone: str | None = None
    bill_prefix: str | None = Field(default=None, max_length=10, pattern=r"^[A-Za-z0-9-]+$")
    is_active: bool | None = None

    @model_validator(mode="after")
    def required_stay_set(self) -> StoreUpdateIn:
        for k in ("name", "bill_prefix", "is_active"):
            if k in self.model_fields_set and getattr(self, k) is None:
                raise ValueError(f"{k} cannot be cleared")
        return self


class StoreOut(Schema):
    id: uuid.UUID
    name: str
    code: str
    kind: str
    address_line: str | None
    city: str | None
    state: str | None
    state_code: str | None
    pincode: str | None
    phone: str | None
    bill_prefix: str
    is_active: bool


class OrgCreatedOut(Schema):
    org: OrgOut
    store: StoreOut
    access_token: str


class MemberInviteIn(Schema):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    role_code: str
    store_ids: list[uuid.UUID] | None = None
    temporary_password: str = Field(min_length=8, max_length=128)


class MemberUpdateIn(Schema):
    role_code: str | None = None
    store_ids: list[uuid.UUID] | None = None
    all_stores: bool | None = None
    status: Literal["active", "disabled"] | None = None


class MemberOut(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role_code: str
    role_name: str
    store_ids: list[str] | None
    status: str


class RoleIn(Schema):
    code: str = Field(min_length=2, max_length=60, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=2, max_length=120)
    description: str | None = None
    permissions: list[str]
    limits: dict[str, str] = Field(default_factory=dict)


class RoleUpdateIn(Schema):
    name: str | None = None
    description: str | None = None
    permissions: list[str] | None = None
    limits: dict[str, str] | None = None


class RoleOut(Schema):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    is_system: bool
    limits: dict[str, Any]
    permissions: list[str]


class EventIn(Schema):
    name: str = Field(min_length=2, max_length=200)
    event_type: Literal[
        "festival",
        "public_holiday",
        "school_holiday",
        "wedding_season",
        "local_event",
        "business",
        "salary_period",
        "promotion",
    ]
    start_date: dt.date
    end_date: dt.date
    store_id: uuid.UUID | None = None
    intensity: int = Field(default=1, ge=1, le=3)
    notes: str | None = None
    expected_impact_note: str | None = None

    @model_validator(mode="after")
    def dates(self) -> EventIn:
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class EventOut(Schema):
    id: uuid.UUID
    name: str
    event_type: str
    start_date: dt.date
    end_date: dt.date
    store_id: uuid.UUID | None
    intensity: int
    source: str
    source_ref: str | None
    notes: str | None
    expected_impact_note: str | None


class BudgetIn(Schema):
    kind: Literal["purchasing_weekly", "purchasing_monthly", "investment"]
    amount: DecimalStr = Field(ge=0)
    store_id: uuid.UUID | None = None
    notes: str | None = None


class BudgetOut(Schema):
    id: uuid.UUID
    kind: str
    amount: DecimalStr
    store_id: uuid.UUID | None
    notes: str | None
    updated_at: dt.datetime


class VerticalOut(Schema):
    code: str
    label: str
    modules: list[str]
    is_food: bool
    default_categories: list[str]
