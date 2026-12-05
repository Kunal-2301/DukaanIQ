"""Promotions: owner-created or recommendation-drafted offers. Activation is always an explicit, audited owner
action. Running offers are applied by the POS itself (app/promotions/engine.py, mirrored on the device); the sale
records each line's offer and the part of its discount that came from it."""

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import DB, AuthContext, OrgAuth, require_perm
from app.core.errors import NotFound, ValidationFailed
from app.core.schemas import Schema
from app.promotions import service
from app.promotions.models import Promotion

router = APIRouter(prefix="/promotions", tags=["promotions"])
Manage = Annotated[AuthContext, Depends(require_perm("promotions.manage"))]


class PromotionIn(Schema):
    name: str = Field(min_length=2, max_length=200)
    kind: Literal["percent_off", "flat_off", "combo_price", "bogo"]
    rules: dict[str, Any]
    store_id: uuid.UUID | None = None
    starts_on: dt.date | None = None
    ends_on: dt.date | None = None
    days_of_week: list[int] | None = None
    start_hour: int | None = Field(default=None, ge=0, le=23)
    end_hour: int | None = Field(default=None, ge=1, le=24)
    budget_note: str | None = None


class StatusIn(Schema):
    status: Literal["active", "paused", "ended"]


def _out(p: Promotion) -> dict:
    return {
        "id": str(p.id),
        "name": p.name,
        "kind": p.kind,
        "rules": p.rules,
        "status": p.status,
        "store_id": str(p.store_id) if p.store_id else None,
        "starts_on": p.starts_on.isoformat() if p.starts_on else None,
        "ends_on": p.ends_on.isoformat() if p.ends_on else None,
        "days_of_week": p.days_of_week,
        "start_hour": p.start_hour,
        "end_hour": p.end_hour,
        "expected_impact": p.expected_impact,
        "recommendation_id": str(p.recommendation_id) if p.recommendation_id else None,
        "approved_at": p.approved_at.isoformat() if p.approved_at else None,
    }


@router.get("")
def list_promotions(ctx: OrgAuth, db: DB, status: str | None = None) -> list[dict]:
    q = select(Promotion).where(Promotion.org_id == ctx.require_org())
    if status:
        q = q.where(Promotion.status.in_(status.split(",")))
    return [_out(p) for p in db.scalars(q.order_by(Promotion.created_at.desc()))]


def _check_rules(data: PromotionIn) -> None:
    r = data.rules
    if data.kind == "percent_off" and not 0 < float(r.get("percent", 0)) <= 90:
        raise ValidationFailed("percent must be between 0 and 90")
    if data.kind == "flat_off" and not float(r.get("amount", 0)) > 0:
        raise ValidationFailed("amount (off each unit) must be more than 0")
    if data.kind == "combo_price" and (len(set(r.get("product_ids") or [])) < 2 or not float(r.get("combo_price", 0)) > 0):
        raise ValidationFailed("A combo needs at least two products and a price")
    if data.kind == "bogo" and not r.get("product_id"):
        raise ValidationFailed("Choose the product to buy (product_id)")


@router.post("", status_code=201)
def create(data: PromotionIn, ctx: Manage, db: DB) -> dict:
    _check_rules(data)
    p = Promotion(org_id=ctx.require_org(), status="draft", **data.model_dump())
    db.add(p)
    db.commit()
    return _out(p)


@router.post("/{pid}/status")
def set_status(pid: uuid.UUID, data: StatusIn, ctx: Manage, db: DB) -> dict:
    p = db.scalar(select(Promotion).where(Promotion.id == pid, Promotion.org_id == ctx.org_id))
    if not p:
        raise NotFound("Promotion not found")
    if data.status == "active" and p.status not in ("draft", "paused"):
        raise ValidationFailed(f"Cannot activate from {p.status}")
    p.status = data.status
    if data.status == "active" and not p.approved_at:
        p.approved_by, p.approved_at = ctx.user_id, utcnow()
    audit.record(db, f"promotion.{data.status}", ctx=ctx, entity_type="promotion", entity_id=p.id)
    db.commit()
    return _out(p)


@router.get("/{pid}/performance")
def performance(pid: uuid.UUID, ctx: OrgAuth, db: DB) -> dict:
    p = db.scalar(select(Promotion).where(Promotion.id == pid, Promotion.org_id == ctx.org_id))
    if not p:
        raise NotFound("Promotion not found")
    return service.observed_performance(db, p)
