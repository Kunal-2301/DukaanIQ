from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from app.commercial import licensing
from app.commercial import service as commercial
from app.compliance import service as compliance
from app.core.db import set_bypass
from app.core.deps import DB, AuthContext, require_perm, require_platform_role
from app.core.errors import NotFound
from app.core.schemas import Schema
from app.platform import service

router = APIRouter(tags=["platform"])


def _admin(*roles: str) -> Any:
    base = require_platform_role(*roles)

    def dep(db: DB, ctx: AuthContext = Depends(base)) -> AuthContext:
        set_bypass(db, True)  # platform staff work across tenants; every write below is audited
        return ctx

    return dep


Staff = Annotated[AuthContext, Depends(_admin("super_admin", "support"))]
SuperAdmin = Annotated[AuthContext, Depends(_admin("super_admin"))]
SupportUser = Annotated[AuthContext, Depends(require_perm("support.use"))]


# ------------------------------------------------------------------------------------------------ overview
@router.get("/admin/overview")
def overview(ctx: Staff, db: DB) -> dict:
    return service.overview(db)


@router.get("/admin/health")
def health(ctx: Staff, db: DB) -> dict:
    return service.system_health(db)


@router.get("/admin/audit")
def platform_audit(ctx: SuperAdmin, db: DB, limit: Annotated[int, Query(ge=1, le=1000)] = 200) -> list[dict]:
    return service.platform_audit(db, limit)


# ------------------------------------------------------------------------------------------------ businesses
class OrgStatusIn(Schema):
    status: Literal["active", "suspended"]
    reason: str = Field(min_length=3, max_length=300)


@router.get("/admin/orgs")
def orgs(
    ctx: Staff,
    db: DB,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    return service.list_orgs(db, q, status, limit, offset)


@router.get("/admin/orgs/{org_id}")
def org(org_id: uuid.UUID, ctx: Staff, db: DB) -> dict:
    return service.org_detail(db, org_id)


@router.post("/admin/orgs/{org_id}/status")
def org_status(org_id: uuid.UUID, body: OrgStatusIn, ctx: SuperAdmin, db: DB) -> dict:
    out = service.set_org_status(db, ctx, org_id, body.status, body.reason)
    db.commit()
    return out


@router.get("/admin/usage")
def usage(ctx: Staff, db: DB, month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None) -> dict:
    return service.usage_report(db, month)


@router.get("/admin/edge-nodes")
def edge_nodes(ctx: Staff, db: DB) -> list[dict]:
    return service.edge_nodes(db)


# ------------------------------------------------------------------------------------------------ plans/subscriptions
class PlanIn(Schema):
    code: str = Field(pattern=r"^[a-z0-9_]{2,40}$")
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    monthly_price: Decimal | None = Field(default=None, ge=0)
    yearly_price: Decimal | None = Field(default=None, ge=0)
    limits: dict[str, int | None] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    trial_days: int = Field(default=0, ge=0, le=90)
    is_default: bool = False
    is_public: bool = True
    is_active: bool = True
    sort_order: int = 0


class PlanUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    monthly_price: Decimal | None = Field(default=None, ge=0)
    yearly_price: Decimal | None = Field(default=None, ge=0)
    limits: dict[str, int | None] | None = None
    features: dict[str, Any] | None = None
    trial_days: int | None = Field(default=None, ge=0, le=90)
    is_default: bool | None = None
    is_public: bool | None = None
    is_active: bool | None = None
    sort_order: int | None = None
    apply_to_subscribers: bool = False


class AddonIn(Schema):
    code: str = Field(max_length=40)
    name: str = Field(max_length=100)
    limits_add: dict[str, int] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    price: Decimal | None = Field(default=None, ge=0)


class SubscriptionIn(Schema):
    plan_code: str | None = Field(default=None, max_length=40)
    billing_cycle: Literal["monthly", "yearly"] | None = None
    status: Literal["trialing", "active", "past_due", "cancelled", "expired"] | None = None
    current_period_start: dt.date | None = None
    current_period_end: dt.date | None = None
    trial_ends_on: dt.date | None = None
    cancel_at_period_end: bool | None = None
    addons: list[AddonIn] | None = None
    limit_overrides: dict[str, int | None] | None = None
    feature_overrides: dict[str, Any] | None = None
    payment_reference: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)


@router.get("/admin/plans")
def plans(ctx: Staff, db: DB) -> list[dict]:
    return [commercial.plan_dict(p) for p in commercial.list_plans(db)]


@router.post("/admin/plans", status_code=201)
def create_plan(body: PlanIn, ctx: SuperAdmin, db: DB) -> dict:
    p = commercial.create_plan(db, ctx.user_id, body.model_dump())
    db.commit()
    return commercial.plan_dict(p)


@router.patch("/admin/plans/{plan_id}")
def update_plan(plan_id: uuid.UUID, body: PlanUpdateIn, ctx: SuperAdmin, db: DB) -> dict:
    changes = body.model_dump(exclude_unset=True, exclude={"apply_to_subscribers"})
    p, n = commercial.update_plan(db, ctx.user_id, plan_id, changes, apply_to_subscribers=body.apply_to_subscribers)
    db.commit()
    return {**commercial.plan_dict(p), "subscribers_updated": n}


@router.put("/admin/orgs/{org_id}/subscription")
def set_subscription(org_id: uuid.UUID, body: SubscriptionIn, ctx: SuperAdmin, db: DB) -> dict:
    data = body.model_dump(exclude_unset=True)
    if "addons" in data and data["addons"] is not None:
        data["addons"] = [{**a, "price": str(a["price"]) if a.get("price") is not None else None} for a in data["addons"]]
    sub = commercial.set_subscription(db, ctx.user_id, org_id, data)
    db.commit()
    return commercial.subscription_dict(sub) or {}


# ------------------------------------------------------------------------------------------------ licences
class LicenceIn(Schema):
    licensee_name: str = Field(min_length=2, max_length=200)
    licensee_email: str | None = Field(default=None, max_length=320)
    org_id: uuid.UUID | None = None
    edition: str = Field(max_length=40, description="plan code used as the template for limits/features")
    limits: dict[str, int | None] | None = None
    features: dict[str, Any] | None = None
    max_installations: int = Field(default=1, ge=1, le=100)
    valid_until: dt.date | None = None
    maintenance_until: dt.date
    offline_grace_days: int | None = Field(default=None, ge=1, le=365)
    refresh_interval_days: int = Field(default=30, ge=1, le=365)
    notes: str | None = Field(default=None, max_length=2000)


class LicenceUpdateIn(Schema):
    status: Literal["active", "suspended", "revoked"] | None = None
    max_installations: int | None = Field(default=None, ge=1, le=100)
    valid_until: dt.date | None = None
    maintenance_until: dt.date | None = None
    offline_grace_days: int | None = Field(default=None, ge=1, le=365)
    notes: str | None = Field(default=None, max_length=2000)


class OfflineTokenIn(Schema):
    installation_id: str = Field(min_length=8, max_length=64)
    installation_name: str | None = Field(default=None, max_length=120)


@router.get("/admin/licences")
def licences(ctx: Staff, db: DB) -> list[dict]:
    return service.list_licences(db)


@router.post("/admin/licences", status_code=201)
def issue_licence(body: LicenceIn, ctx: SuperAdmin, db: DB) -> dict:
    data = body.model_dump()
    plan = commercial.get_plan(db, code=body.edition)
    data["limits"] = commercial._clean_limits(body.limits if body.limits is not None else dict(plan.limits or {}))
    data["features"] = commercial._clean_features(body.features if body.features is not None else dict(plan.features or {}))
    lic, key = licensing.issue_licence(db, ctx.user_id, data)
    db.commit()
    return {
        **service.licence_dict(lic, 0),
        "licence_key": key,
        "note": "Give this key to the customer. It is shown only once.",
    }


@router.patch("/admin/licences/{licence_id}")
def update_licence(licence_id: uuid.UUID, body: LicenceUpdateIn, ctx: SuperAdmin, db: DB) -> dict:
    out = service.update_licence(db, ctx, licence_id, body.model_dump(exclude_unset=True))
    db.commit()
    return out


@router.get("/admin/licences/{licence_id}/activations")
def licence_activations(licence_id: uuid.UUID, ctx: Staff, db: DB) -> list[dict]:
    return service.activations(db, licence_id)


@router.post("/admin/licences/{licence_id}/activations/{activation_id}/deactivate")
def deactivate(licence_id: uuid.UUID, activation_id: uuid.UUID, ctx: SuperAdmin, db: DB) -> dict:
    out = service.deactivate_activation(db, ctx, licence_id, activation_id)
    db.commit()
    return out


@router.post("/admin/licences/{licence_id}/offline-token")
def offline_token(licence_id: uuid.UUID, body: OfflineTokenIn, ctx: SuperAdmin, db: DB) -> dict:
    token = licensing.offline_token(db, ctx.user_id, licence_id, body.installation_id, body.installation_name)
    db.commit()
    return {"token": token, "installation_id": body.installation_id}


# ------------------------------------------------------------------------------------------------ releases
class ReleaseIn(Schema):
    version: str = Field(pattern=r"^\d+\.\d+\.\d+([-.][0-9A-Za-z.]+)?$", max_length=20)
    channel: Literal["stable", "beta"] = "stable"
    released_on: dt.date
    notes: str | None = Field(default=None, max_length=5000)
    schema_rev: str | None = Field(default=None, max_length=40)
    download_url: str | None = Field(default=None, max_length=500, pattern=r"^https://")


@router.get("/admin/releases")
def releases(ctx: Staff, db: DB) -> list[dict]:
    from sqlalchemy import select

    from app.commercial.models import AppRelease

    return [service.release_dict(r) for r in db.scalars(select(AppRelease).order_by(AppRelease.released_on.desc()))]


@router.post("/admin/releases", status_code=201)
def publish_release(body: ReleaseIn, ctx: SuperAdmin, db: DB) -> dict:
    r = service.create_release(db, ctx, body.model_dump())
    db.commit()
    return service.release_dict(r)


# ------------------------------------------------------------------------------------------------ compliance data
class RegulatoryIn(Schema):
    key: str = Field(pattern=r"^[a-z0-9_.]{3,80}$")
    jurisdiction: str = Field(default="IN", max_length=40)
    value: dict[str, Any]
    effective_from: dt.date
    source_url: str = Field(pattern=r"^https://", max_length=500)
    verified_on: dt.date
    rule_version: str = Field(max_length=40)
    notes: str | None = Field(default=None, max_length=2000)


class LinkIn(Schema):
    label: str = Field(max_length=120)
    url: str = Field(pattern=r"^https://", max_length=500)
    verified_on: dt.date | None = None


class CatalogueItemIn(Schema):
    code: str = Field(pattern=r"^[a-z0-9_]{2,60}$")
    category: str = Field(max_length=30)
    title: str = Field(max_length=200)
    guidance: str = Field(max_length=5000)
    business_types: list[str] = Field(default_factory=list)
    food_only: bool = False
    jurisdiction: str = Field(default="IN", max_length=40)
    per_store: bool = True
    tracks_expiry: bool = False
    links: list[LinkIn] = Field(default_factory=list)
    source_url: str | None = Field(default=None, pattern=r"^https://", max_length=500)
    verified_on: dt.date | None = None
    rule_version: str | None = Field(default=None, max_length=40)
    is_active: bool = True
    sort_order: int = 100


class VerifyIn(Schema):
    record_type: Literal["food_licence", "business_compliance"]
    record_id: uuid.UUID
    note: str | None = Field(default=None, max_length=300)


@router.get("/admin/regulatory-parameters")
def regulatory(ctx: Staff, db: DB) -> list[dict]:
    from sqlalchemy import select

    from app.tax.models import RegulatoryParameter

    rows = db.scalars(
        select(RegulatoryParameter).order_by(RegulatoryParameter.key, RegulatoryParameter.effective_from.desc())
    )
    return [service.reg_dict(r) for r in rows]


@router.post("/admin/regulatory-parameters", status_code=201)
def add_regulatory(body: RegulatoryIn, ctx: SuperAdmin, db: DB) -> dict:
    r = service.add_regulatory_version(db, ctx, body.model_dump())
    db.commit()
    return service.reg_dict(r)


@router.put("/admin/compliance-catalogue")
def upsert_catalogue(body: CatalogueItemIn, ctx: SuperAdmin, db: DB) -> dict:
    data = body.model_dump()
    data["links"] = [
        {**link, "verified_on": link["verified_on"].isoformat() if link.get("verified_on") else None}
        for link in data["links"]
    ]
    r = service.upsert_catalogue_item(db, ctx, data)
    db.commit()
    return compliance.requirement_dict(r)


@router.post("/admin/compliance/verify")
def verify_record(body: VerifyIn, ctx: Staff, db: DB) -> dict:
    out = compliance.mark_verified(db, ctx.user_id, body.record_type, body.record_id, body.note)
    db.commit()
    return out


# ------------------------------------------------------------------------------------------------ support (admin)
class AdminReplyIn(Schema):
    body: str = Field(min_length=1, max_length=5000)


class SupportUpdateIn(Schema):
    status: Literal["open", "in_progress", "waiting_on_customer", "resolved", "closed"] | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    assigned_to: uuid.UUID | None = None


@router.get("/admin/support")
def admin_support(ctx: Staff, db: DB, status: Annotated[str | None, Query(max_length=25)] = None) -> list[dict]:
    return service.list_requests(db, status=status)


@router.get("/admin/support/{request_id}")
def admin_support_detail(request_id: uuid.UUID, ctx: Staff, db: DB) -> dict:
    r = service.get_request(db, request_id)
    return {**service.request_dict(r, service.org_name(db, r.org_id)), "messages": service.messages(db, r.id)}


@router.post("/admin/support/{request_id}/messages")
def admin_reply(request_id: uuid.UUID, body: AdminReplyIn, ctx: Staff, db: DB) -> dict:
    out = service.reply(db, ctx, service.get_request(db, request_id), body.body, "platform")
    db.commit()
    return out


@router.patch("/admin/support/{request_id}")
def admin_update_request(request_id: uuid.UUID, body: SupportUpdateIn, ctx: Staff, db: DB) -> dict:
    out = service.update_request(db, ctx, service.get_request(db, request_id), body.model_dump(exclude_unset=True))
    db.commit()
    return out


# ------------------------------------------------------------------------------------------------ support (business)
class SupportIn(Schema):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=5000)
    category: Literal["billing", "technical", "sync", "data", "compliance", "other"] = "other"
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    store_id: uuid.UUID | None = None


class ReplyIn(Schema):
    body: str = Field(min_length=1, max_length=5000)


@router.get("/support/requests")
def my_requests(ctx: SupportUser, db: DB) -> list[dict]:
    return service.list_requests(db, org_id=ctx.require_org())


@router.post("/support/requests", status_code=201)
def open_request(body: SupportIn, ctx: SupportUser, db: DB) -> dict:
    r = service.open_request(db, ctx, body.model_dump())
    db.commit()
    return {**service.request_dict(r), "messages": service.messages(db, r.id)}


@router.get("/support/requests/{request_id}")
def my_request(request_id: uuid.UUID, ctx: SupportUser, db: DB) -> dict:
    r = service.get_request(db, request_id, ctx.require_org())
    return {**service.request_dict(r), "messages": service.messages(db, r.id)}


@router.post("/support/requests/{request_id}/messages")
def my_reply(request_id: uuid.UUID, body: ReplyIn, ctx: SupportUser, db: DB) -> dict:
    r = service.get_request(db, request_id, ctx.require_org())
    out = service.reply(db, ctx, r, body.body, "customer")
    db.commit()
    return out


@router.post("/support/requests/{request_id}/close")
def close_request(request_id: uuid.UUID, ctx: SupportUser, db: DB) -> dict:
    r = service.get_request(db, request_id, ctx.require_org())
    if r.status == "closed":
        raise NotFound("Already closed")
    out = service.update_request(db, ctx, r, {"status": "closed"})
    db.commit()
    return out
