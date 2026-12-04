from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from app.compliance import service
from app.core.deps import DB, AuthContext, require_perm
from app.core.schemas import Schema

router = APIRouter(prefix="/compliance", tags=["compliance"])
View = Annotated[AuthContext, Depends(require_perm("compliance.view"))]
Manage = Annotated[AuthContext, Depends(require_perm("compliance.manage"))]


class SettingsIn(Schema):
    food_business: bool | None = None
    reminder_days: int | None = Field(default=None, ge=1, le=365)


class FoodLicenceIn(Schema):
    status: Literal["recorded", "pending", "not_provided", "needs_verification", "deemed_category", "not_applicable"]
    licence_kind: Literal["registration", "state_licence", "central_licence", "unknown"] = "unknown"
    number: str | None = Field(default=None, max_length=20)
    issued_on: dt.date | None = None
    valid_until: dt.date | None = None
    kind_of_business: str | None = Field(default=None, max_length=200)
    premises_address: str | None = Field(default=None, max_length=500)
    application_reference: str | None = Field(default=None, max_length=100)
    status_note: str | None = Field(default=None, max_length=1000)
    print_on_bills: bool = True
    document_id: uuid.UUID | None = None


class ItemIn(Schema):
    status: Literal["not_started", "in_progress", "recorded", "not_applicable", "needs_verification"]
    reference_number: str | None = Field(default=None, max_length=100)
    issuing_authority: str | None = Field(default=None, max_length=200)
    issued_on: dt.date | None = None
    valid_until: dt.date | None = None
    applicability_note: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=2000)
    document_id: uuid.UUID | None = None


class LinkIn(Schema):
    label: str = Field(max_length=120)
    url: str = Field(max_length=500, pattern=r"^https://")


class CustomRequirementIn(Schema):
    title: str = Field(min_length=3, max_length=200)
    category: Literal[
        "food_safety",
        "shops_establishments",
        "trade_licence",
        "fire_safety",
        "employment",
        "weights_measures",
        "business_registration",
        "tax",
        "other",
    ] = "other"
    guidance: str | None = Field(default=None, max_length=2000)
    per_store: bool = True
    tracks_expiry: bool = False
    links: list[LinkIn] = Field(default_factory=list, max_length=5)


@router.get("/overview")
def overview(ctx: View, db: DB) -> dict:
    out = service.overview(db, ctx)
    db.commit()  # alert refresh
    return out


@router.put("/settings")
def update_settings(body: SettingsIn, ctx: Manage, db: DB) -> dict:
    out = service.update_settings(db, ctx, body.food_business, body.reminder_days)
    db.commit()
    return out


@router.get("/fssai")
def fssai(ctx: View, db: DB) -> dict:
    return {"records": service.list_food_licences(db, ctx.require_org()), "guidance": service.fssai_guidance(db)}


@router.put("/fssai/{store_id}")
def set_fssai(store_id: uuid.UUID, body: FoodLicenceIn, ctx: Manage, db: DB) -> dict:
    rec, warnings = service.set_food_licence(db, ctx, store_id, body.model_dump(exclude_unset=False))
    db.commit()
    return {"record": rec, "warnings": warnings}


@router.get("/requirements")
def requirements(ctx: View, db: DB) -> list[dict]:
    assert ctx.org is not None
    return [service.requirement_dict(r) for r in service.applicable_requirements(db, ctx.org)]


@router.post("/requirements", status_code=201)
def add_requirement(body: CustomRequirementIn, ctx: Manage, db: DB) -> dict:
    data = body.model_dump()
    r = service.create_custom_requirement(db, ctx, data)
    db.commit()
    return service.requirement_dict(r)


@router.put("/requirements/{requirement_id}/record")
def set_item(
    requirement_id: uuid.UUID, body: ItemIn, ctx: Manage, db: DB, store_id: Annotated[uuid.UUID | None, Query()] = None
) -> dict:
    item = service.set_item(db, ctx, requirement_id, store_id, body.model_dump())
    db.commit()
    return service.item_dict(item) or {}


@router.get("/alerts")
def alerts(ctx: View, db: DB, include_resolved: bool = False) -> list[dict]:
    return service.list_alerts(db, ctx.require_org(), include_resolved)


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: uuid.UUID, ctx: View, db: DB) -> dict:
    out = service.acknowledge(db, ctx, alert_id)
    db.commit()
    return out
