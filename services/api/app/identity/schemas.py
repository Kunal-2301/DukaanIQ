from __future__ import annotations

import datetime as dt
import uuid

from pydantic import EmailStr, Field, field_validator, model_validator

from app.core.schemas import Schema


class RegisterIn(Schema):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    preferred_language: str = Field(default="en", pattern="^(en|hi)$")

    @field_validator("password")
    @classmethod
    def strong_enough(cls, v: str) -> str:
        return strong_password(v)


def strong_password(v: str) -> str:
    if v.isdigit() or v.isalpha() or len(set(v)) < 5:
        raise ValueError("Use a mix of letters and numbers (at least 8 characters)")
    return v


class PasswordChangeIn(Schema):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def strong_enough(cls, v: str) -> str:
        return strong_password(v)


class ProfileIn(Schema):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    preferred_language: str | None = Field(default=None, pattern="^(en|hi)$")

    @model_validator(mode="after")
    def required_stay_set(self) -> ProfileIn:
        for k in ("full_name", "preferred_language"):
            if k in self.model_fields_set and getattr(self, k) is None:
                raise ValueError(f"{k} cannot be cleared")
        return self


class LoginIn(Schema):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    device_label: str | None = Field(default=None, max_length=120)


class RefreshIn(Schema):
    refresh_token: str = Field(min_length=20, max_length=200)


class SwitchOrgIn(Schema):
    org_id: uuid.UUID


class MembershipOut(Schema):
    org_id: uuid.UUID
    org_name: str
    business_type: str
    role_code: str
    role_name: str
    is_demo: bool = False
    onboarding_status: str


class UserOut(Schema):
    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    platform_role: str | None
    preferred_language: str
    last_login_at: dt.datetime | None


class MeOut(Schema):
    user: UserOut
    memberships: list[MembershipOut]
    active_org_id: uuid.UUID | None = None
    permissions: list[str] = []
    role_code: str | None = None
    enabled_modules: list[str] = []


class TokenOut(Schema):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    active_org_id: uuid.UUID | None = None
