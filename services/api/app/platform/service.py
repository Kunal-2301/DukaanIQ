"""Platform administration (DukaanIQ staff). Separate from business dashboards.

Privacy stance: admins see accounts, plans, usage counts, AI consumption, node health and support threads, i.e.
aggregates. They do not browse a business's bills, customers or stock through these endpoints.
Every write is audited (org_id set when it concerns a business, NULL for platform-wide changes).
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.audit.models import AuditLog
from app.commercial import entitlements
from app.commercial.models import AppRelease, LicenceActivation, SoftwareLicence, Subscription, SubscriptionPlan
from app.compliance.models import ComplianceRequirement
from app.copilot.models import AIUsageRecord
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.models import Membership, User
from app.organisations.models import Organisation, Store
from app.platform.models import SupportMessage, SupportRequest
from app.sales.models import Sale
from app.sync.models import EdgeNode, SyncConflict
from app.tax.models import RegulatoryParameter

PLATFORM_ROLES = ("super_admin", "support")


def _month_bounds(month: str | None) -> tuple[dt.datetime, dt.datetime, str]:
    today = dt.date.today()
    if month:
        try:
            y, m = (int(x) for x in month.split("-"))
            first = dt.date(y, m, 1)
        except ValueError as e:
            raise ValidationFailed("month must be YYYY-MM", code="bad_month") from e
    else:
        first = today.replace(day=1)
    nxt = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    start = dt.datetime.combine(first, dt.time(), dt.UTC)
    end = dt.datetime.combine(nxt, dt.time(), dt.UTC)
    return start, end, first.strftime("%Y-%m")


# ------------------------------------------------------------------------------------------------ overview / health
def overview(db: Session) -> dict[str, Any]:
    today = dt.date.today()
    grace = get_settings().subscription_grace_days
    orgs_by_status = dict(
        db.execute(
            select(Organisation.status, func.count()).where(Organisation.is_demo.is_(False)).group_by(Organisation.status)
        ).all()
    )
    by_type = dict(
        db.execute(
            select(Organisation.business_type, func.count())
            .where(Organisation.is_demo.is_(False))
            .group_by(Organisation.business_type)
        ).all()
    )
    subs = list(db.scalars(select(Subscription)))
    plans = {p.id: p for p in db.scalars(select(SubscriptionPlan))}
    states: dict[str, int] = {}
    by_plan: dict[str, int] = {}
    mrr = Decimal("0")
    for s in subs:
        st, _ = entitlements.subscription_state(s, today, grace)
        states[st] = states.get(st, 0) + 1
        code = (s.plan_snapshot or {}).get("code", "?")
        by_plan[code] = by_plan.get(code, 0) + 1
        p = plans.get(s.plan_id)
        if p and st in ("active", "past_due") and s.status != "cancelled" and not s.cancel_at_period_end:  # will renew
            if s.billing_cycle == "yearly" and p.yearly_price is not None:
                mrr += p.yearly_price / 12
            elif p.monthly_price is not None:
                mrr += p.monthly_price
    start, end, label = _month_bounds(None)
    ai = db.execute(
        select(
            func.coalesce(func.sum(AIUsageRecord.input_tokens + AIUsageRecord.output_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.cost_usd), 0),
            func.count(),
        ).where(AIUsageRecord.created_at >= start, AIUsageRecord.created_at < end)
    ).one()
    from app.sync.service import node_dict

    nodes = [node_dict(n) for n in db.scalars(select(EdgeNode))]
    health: dict[str, int] = {}
    versions: dict[str, int] = {}
    for n in nodes:
        health[n["health"]] = health.get(n["health"], 0) + 1
        if n["status"] == "active":
            versions[n["app_version"] or "unknown"] = versions.get(n["app_version"] or "unknown", 0) + 1
    for v, c in db.execute(
        select(LicenceActivation.app_version, func.count())
        .where(LicenceActivation.status == "active")
        .group_by(LicenceActivation.app_version)
    ).all():
        versions[v or "unknown"] = versions.get(v or "unknown", 0) + c
    return {
        "businesses": {
            "by_status": orgs_by_status,
            "by_type": by_type,
            "demo": db.scalar(select(func.count()).select_from(Organisation).where(Organisation.is_demo.is_(True))) or 0,
        },
        "subscriptions": {
            "by_state": states,
            "by_plan": by_plan,
            "estimated_mrr_inr": str(mrr.quantize(Decimal("0.01"))),
            "mrr_basis": "list prices of active/past-due subscriptions that will renew; payments are not integrated",
        },
        "licences": {
            "active": db.scalar(select(func.count()).select_from(SoftwareLicence).where(SoftwareLicence.status == "active"))
            or 0,
            "activations": db.scalar(
                select(func.count()).select_from(LicenceActivation).where(LicenceActivation.status == "active")
            )
            or 0,
        },
        "ai_this_month": {"month": label, "tokens": int(ai[0]), "estimated_cost_usd": str(ai[1]), "calls": ai[2]},
        "local_servers": {
            "by_health": health,
            "open_sync_conflicts": db.scalar(
                select(func.count()).select_from(SyncConflict).where(SyncConflict.status == "open")
            )
            or 0,
        },
        "app_versions": versions,
        "support": dict(db.execute(select(SupportRequest.status, func.count()).group_by(SupportRequest.status)).all()),
    }


def system_health(db: Session) -> dict[str, Any]:
    settings = get_settings()
    checks: dict[str, Any] = {}
    try:
        checks["database"] = {
            "ok": db.execute(text("SELECT 1")).scalar() == 1,
            "schema_rev": db.execute(text("SELECT version_num FROM alembic_version")).scalar(),
        }
    except Exception as e:
        checks["database"] = {"ok": False, "error": type(e).__name__}
    try:
        import redis

        r = redis.Redis.from_url(settings.redis_url, socket_timeout=2)
        r.ping()
        checks["redis"] = {"ok": True, "job_queue_length": r.llen("celery")}
    except Exception as e:
        checks["redis"] = {"ok": False, "error": type(e).__name__}
    since = utcnow() - dt.timedelta(hours=24)
    checks["sync"] = {
        "nodes_reported_backlog": db.scalar(
            select(func.coalesce(func.sum(EdgeNode.pending_reported), 0)).where(EdgeNode.status == "active")
        ),
        "nodes_with_errors": db.scalar(
            select(func.count()).select_from(EdgeNode).where(EdgeNode.status == "active", EdgeNode.last_error.is_not(None))
        ),
    }
    checks["ai_errors_24h"] = db.scalar(
        select(func.count())
        .select_from(AIUsageRecord)
        .where(AIUsageRecord.created_at >= since, AIUsageRecord.outcome != "ok")
    )
    checks["config"] = {
        "deployment_mode": settings.deployment_mode,
        "commercial_model": settings.commercial_model,
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "licensing_configured": bool(settings.licence_private_key),
        "storage_backend": settings.storage_backend,
        "environment": settings.environment,
    }
    checks["ok"] = bool(checks["database"].get("ok") and checks["redis"].get("ok"))
    return checks


# ------------------------------------------------------------------------------------------------ businesses
def _org_row(db: Session, o: Organisation, today: dt.date, grace: int) -> dict[str, Any]:
    sub = db.scalar(select(Subscription).where(Subscription.org_id == o.id))
    state = entitlements.subscription_state(sub, today, grace)[0] if sub else None
    return {
        "id": str(o.id),
        "name": o.name,
        "business_type": o.business_type,
        "status": o.status,
        "is_demo": o.is_demo,
        "city": o.city,
        "state": o.state,
        "created_at": o.created_at.isoformat(),
        "stores": db.scalar(select(func.count()).select_from(Store).where(Store.org_id == o.id)) or 0,
        "members": db.scalar(
            select(func.count()).select_from(Membership).where(Membership.org_id == o.id, Membership.status == "active")
        )
        or 0,
        "plan": (sub.plan_snapshot or {}).get("code") if sub else None,
        "subscription_state": state,
        "last_sale_at": (lambda v: v.isoformat() if v else None)(
            db.scalar(select(func.max(Sale.sold_at)).where(Sale.org_id == o.id))
        ),
    }


def list_orgs(db: Session, q: str | None, status: str | None, limit: int, offset: int) -> dict[str, Any]:
    stmt = select(Organisation)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Organisation.name.ilike(like), Organisation.city.ilike(like), Organisation.email.ilike(like)))
    if status:
        stmt = stmt.where(Organisation.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    today, grace = dt.date.today(), get_settings().subscription_grace_days
    rows = db.scalars(stmt.order_by(Organisation.created_at.desc()).limit(limit).offset(offset))
    return {"items": [_org_row(db, o, today, grace) for o in rows], "total": total}


def org_detail(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    from app.commercial import service as commercial
    from app.sync.service import node_dict

    o = db.get(Organisation, org_id)
    if o is None:
        raise NotFound("Business not found")
    owner_rows = db.execute(
        select(User.full_name, User.email)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.org_id == org_id, Membership.status == "active")
        .limit(20)
    ).all()
    return {
        **_org_row(db, o, dt.date.today(), get_settings().subscription_grace_days),
        "contact": {"phone": o.phone, "email": o.email},
        "members_list": [{"name": n, "email": e} for n, e in owner_rows],
        "store_list": [
            {"id": str(s.id), "name": s.name, "code": s.code, "city": s.city, "is_active": s.is_active}
            for s in db.scalars(select(Store).where(Store.org_id == org_id))
        ],
        "entitlements": entitlements.report(db, org_id, o.timezone),
        "subscription": commercial.subscription_dict(commercial.get_subscription(db, org_id)),
        "subscription_history": commercial.subscription_history(db, org_id),
        "local_servers": [node_dict(n) for n in db.scalars(select(EdgeNode).where(EdgeNode.org_id == org_id))],
        "support_requests": db.scalar(
            select(func.count()).select_from(SupportRequest).where(SupportRequest.org_id == org_id)
        )
        or 0,
    }


def set_org_status(db: Session, ctx: AuthContext, org_id: uuid.UUID, status: str, reason: str) -> dict[str, Any]:
    o = db.get(Organisation, org_id)
    if o is None:
        raise NotFound("Business not found")
    before = o.status
    o.status = status
    audit.record(
        db,
        "platform.org_status_changed",
        org_id=org_id,
        user_id=ctx.user_id,
        entity_type="organisation",
        entity_id=org_id,
        ip=ctx.ip,
        data={"from": before, "to": status, "reason": reason[:300]},
    )
    return {"id": str(o.id), "status": o.status}


def usage_report(db: Session, month: str | None) -> dict[str, Any]:
    start, end, label = _month_bounds(month)
    sales = dict(
        db.execute(
            select(Sale.org_id, func.count()).where(Sale.sold_at >= start, Sale.sold_at < end).group_by(Sale.org_id)
        ).all()
    )
    ai = {
        r[0]: r[1:]
        for r in db.execute(
            select(
                AIUsageRecord.org_id,
                func.sum(AIUsageRecord.input_tokens + AIUsageRecord.output_tokens),
                func.sum(AIUsageRecord.cost_usd),
                func.count(),
            )
            .where(AIUsageRecord.created_at >= start, AIUsageRecord.created_at < end)
            .group_by(AIUsageRecord.org_id)
        ).all()
    }
    from app.documents.models import DocumentUpload

    storage = dict(
        db.execute(select(DocumentUpload.org_id, func.sum(DocumentUpload.size_bytes)).group_by(DocumentUpload.org_id)).all()
    )
    rows = []
    for o in db.scalars(select(Organisation).order_by(Organisation.name)):
        a = ai.get(o.id, (0, 0, 0))
        rows.append(
            {
                "org_id": str(o.id),
                "name": o.name,
                "bills": sales.get(o.id, 0),
                "ai_tokens": int(a[0] or 0),
                "ai_cost_usd": str(a[1] or 0),
                "ai_calls": a[2] or 0,
                "storage_mb": round((storage.get(o.id) or 0) / (1024 * 1024), 2),
            }
        )
    return {
        "month": label,
        "items": rows,
        "totals": {"bills": sum(r["bills"] for r in rows), "ai_tokens": sum(r["ai_tokens"] for r in rows)},
    }


def edge_nodes(db: Session) -> list[dict[str, Any]]:
    from app.sync.service import node_dict

    names = dict(db.execute(select(Organisation.id, Organisation.name)).all())
    return [
        {**node_dict(n), "org_id": str(n.org_id), "org_name": names.get(n.org_id)}
        for n in db.scalars(select(EdgeNode).order_by(EdgeNode.created_at.desc()))
    ]


# ------------------------------------------------------------------------------------------------ licences (admin)
def licence_dict(lic: SoftwareLicence, activations: int | None = None) -> dict[str, Any]:
    return {
        "id": str(lic.id),
        "key_hint": lic.key_hint,
        "licensee_name": lic.licensee_name,
        "licensee_email": lic.licensee_email,
        "org_id": str(lic.org_id) if lic.org_id else None,
        "edition": lic.edition,
        "limits": lic.limits,
        "features": lic.features,
        "max_installations": lic.max_installations,
        "active_installations": activations,
        "valid_until": lic.valid_until.isoformat() if lic.valid_until else None,
        "maintenance_until": lic.maintenance_until.isoformat(),
        "offline_grace_days": lic.offline_grace_days,
        "refresh_interval_days": lic.refresh_interval_days,
        "status": lic.status,
        "notes": lic.notes,
        "created_at": lic.created_at.isoformat() if lic.created_at else None,
    }


def list_licences(db: Session) -> list[dict[str, Any]]:
    counts = dict(
        db.execute(
            select(LicenceActivation.licence_id, func.count())
            .where(LicenceActivation.status == "active")
            .group_by(LicenceActivation.licence_id)
        ).all()
    )
    return [
        licence_dict(lic, counts.get(lic.id, 0))
        for lic in db.scalars(select(SoftwareLicence).order_by(SoftwareLicence.created_at.desc()))
    ]


def update_licence(db: Session, ctx: AuthContext, licence_id: uuid.UUID, changes: dict[str, Any]) -> dict[str, Any]:
    lic = db.get(SoftwareLicence, licence_id)
    if lic is None:
        raise NotFound("Licence not found")
    if lic.status == "revoked" and changes.get("status") not in (None, "revoked"):
        raise Conflict("A revoked licence cannot be reinstated; issue a new one", code="licence_revoked")
    for k, v in changes.items():
        setattr(lic, k, v)
    audit.record(
        db,
        "platform.licence_updated",
        org_id=lic.org_id,
        user_id=ctx.user_id,
        entity_type="software_licence",
        entity_id=lic.id,
        ip=ctx.ip,
        data={k: str(v) for k, v in changes.items()},
    )
    return licence_dict(lic)


def activations(db: Session, licence_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        {
            "id": str(a.id),
            "installation_id": a.installation_id,
            "installation_name": a.installation_name,
            "app_version": a.app_version,
            "status": a.status,
            "method": a.method,
            "activated_at": a.activated_at.isoformat(),
            "last_seen_at": a.last_seen_at.isoformat() if a.last_seen_at else None,
            "tokens_issued": a.tokens_issued,
        }
        for a in db.scalars(
            select(LicenceActivation)
            .where(LicenceActivation.licence_id == licence_id)
            .order_by(LicenceActivation.activated_at)
        )
    ]


def deactivate_activation(db: Session, ctx: AuthContext, licence_id: uuid.UUID, activation_id: uuid.UUID) -> dict:
    a = db.scalar(
        select(LicenceActivation).where(LicenceActivation.id == activation_id, LicenceActivation.licence_id == licence_id)
    )
    if a is None:
        raise NotFound("Activation not found")
    a.status, a.deactivated_at = "deactivated", utcnow()
    audit.record(
        db,
        "platform.activation_deactivated",
        user_id=ctx.user_id,
        entity_type="licence_activation",
        entity_id=a.id,
        ip=ctx.ip,
    )
    return {"id": str(a.id), "status": a.status}


# ------------------------------------------------------------------------------------------------ releases
def release_dict(r: AppRelease) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "version": r.version,
        "channel": r.channel,
        "released_on": r.released_on.isoformat(),
        "notes": r.notes,
        "schema_rev": r.schema_rev,
        "download_url": r.download_url,
        "is_active": r.is_active,
    }


def create_release(db: Session, ctx: AuthContext, data: dict[str, Any]) -> AppRelease:
    if db.scalar(
        select(AppRelease.id).where(
            AppRelease.version == data["version"], AppRelease.channel == data.get("channel", "stable")
        )
    ):
        raise Conflict("This version is already published on that channel", code="release_exists")
    r = AppRelease(**data)
    db.add(r)
    db.flush()
    audit.record(
        db,
        "platform.release_published",
        user_id=ctx.user_id,
        entity_type="app_release",
        entity_id=r.id,
        data={"version": r.version, "channel": r.channel},
    )
    return r


# ------------------------------------------------------------------------------------------------ regulatory data
def reg_dict(r: RegulatoryParameter) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "key": r.key,
        "jurisdiction": r.jurisdiction,
        "value": r.value,
        "effective_from": r.effective_from.isoformat(),
        "effective_to": r.effective_to.isoformat() if r.effective_to else None,
        "source_url": r.source_url,
        "verified_on": r.verified_on.isoformat(),
        "rule_version": r.rule_version,
        "notes": r.notes,
    }


def add_regulatory_version(db: Session, ctx: AuthContext, data: dict[str, Any]) -> RegulatoryParameter:
    """New version of a regulatory figure; the previous open version is closed the day before."""
    prev = db.scalar(
        select(RegulatoryParameter)
        .where(
            RegulatoryParameter.key == data["key"],
            RegulatoryParameter.jurisdiction == data["jurisdiction"],
            RegulatoryParameter.effective_to.is_(None),
        )
        .order_by(RegulatoryParameter.effective_from.desc())
        .limit(1)
    )
    if prev is not None:
        if data["effective_from"] <= prev.effective_from:
            raise ValidationFailed("effective_from must be after the current version's start", code="bad_effective_from")
        prev.effective_to = data["effective_from"] - dt.timedelta(days=1)
    r = RegulatoryParameter(**data)
    db.add(r)
    db.flush()
    audit.record(
        db,
        "platform.regulatory_updated",
        user_id=ctx.user_id,
        entity_type="regulatory_parameter",
        entity_id=r.id,
        ip=ctx.ip,
        data={"key": r.key, "effective_from": r.effective_from.isoformat(), "source_url": r.source_url},
    )
    return r


def upsert_catalogue_item(db: Session, ctx: AuthContext, data: dict[str, Any]) -> ComplianceRequirement:
    r = db.scalar(
        select(ComplianceRequirement).where(
            ComplianceRequirement.org_id.is_(None), ComplianceRequirement.code == data["code"]
        )
    )
    action = "updated"
    if r is None:
        r = ComplianceRequirement(
            org_id=None, code=data["code"], id=uuid.uuid5(uuid.NAMESPACE_URL, f"dukaaniq:compliance:{data['code']}")
        )
        db.add(r)
        action = "created"
    for k, v in data.items():
        setattr(r, k, v)
    db.flush()
    audit.record(
        db,
        f"platform.compliance_item_{action}",
        user_id=ctx.user_id,
        entity_type="compliance_requirement",
        entity_id=r.id,
        ip=ctx.ip,
        data={"code": r.code, "verified_on": str(r.verified_on)},
    )
    return r


# ------------------------------------------------------------------------------------------------ support
def request_dict(r: SupportRequest, org_name: str | None = None) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "org_id": str(r.org_id),
        "org_name": org_name,
        "subject": r.subject,
        "category": r.category,
        "priority": r.priority,
        "status": r.status,
        "store_id": str(r.store_id) if r.store_id else None,
        "created_by": str(r.created_by),
        "assigned_to": str(r.assigned_to) if r.assigned_to else None,
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat(),
        "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
    }


def org_name(db: Session, org_id: uuid.UUID) -> str | None:
    return db.scalar(select(Organisation.name).where(Organisation.id == org_id))


def messages(db: Session, request_id: uuid.UUID) -> list[dict[str, Any]]:
    names = {}
    out = []
    for m in db.scalars(
        select(SupportMessage).where(SupportMessage.request_id == request_id).order_by(SupportMessage.created_at)
    ):
        if m.author_id not in names:
            u = db.get(User, m.author_id)
            names[m.author_id] = u.full_name if u else None
        out.append(
            {
                "id": str(m.id),
                "author_kind": m.author_kind,
                "author_name": names[m.author_id],
                "body": m.body,
                "created_at": m.created_at.isoformat(),
            }
        )
    return out


def open_request(db: Session, ctx: AuthContext, data: dict[str, Any]) -> SupportRequest:
    org_id = ctx.require_org()
    r = SupportRequest(
        org_id=org_id,
        created_by=ctx.user_id,
        subject=data["subject"],
        category=data["category"],
        priority=data["priority"],
        store_id=data.get("store_id"),
    )
    db.add(r)
    db.flush()
    db.add(SupportMessage(org_id=org_id, request_id=r.id, author_id=ctx.user_id, author_kind="customer", body=data["body"]))
    audit.record(
        db,
        "support.opened",
        ctx=ctx,
        entity_type="support_request",
        entity_id=r.id,
        data={"category": r.category, "priority": r.priority},
    )
    return r


def get_request(db: Session, request_id: uuid.UUID, org_id: uuid.UUID | None = None) -> SupportRequest:
    q = select(SupportRequest).where(SupportRequest.id == request_id)
    if org_id is not None:
        q = q.where(SupportRequest.org_id == org_id)
    r = db.scalar(q)
    if r is None:
        raise NotFound("Support request not found")
    return r


def reply(db: Session, ctx: AuthContext, r: SupportRequest, body: str, kind: str) -> dict[str, Any]:
    if r.status == "closed":
        raise Conflict("This request is closed; open a new one", code="request_closed")
    db.add(SupportMessage(org_id=r.org_id, request_id=r.id, author_id=ctx.user_id, author_kind=kind, body=body))
    if kind == "customer" and r.status in ("waiting_on_customer", "resolved"):
        r.status, r.resolved_at = "open", None
    if kind == "platform" and r.status == "open":
        r.status = "in_progress"
    r.updated_at = utcnow()
    db.flush()
    return request_dict(r)


def update_request(db: Session, ctx: AuthContext, r: SupportRequest, changes: dict[str, Any]) -> dict[str, Any]:
    for k, v in changes.items():
        setattr(r, k, v)
    if changes.get("status") in ("resolved", "closed") and r.resolved_at is None:
        r.resolved_at = utcnow()
    elif changes.get("status") in ("open", "in_progress", "waiting_on_customer"):
        r.resolved_at = None  # reopened
    audit.record(
        db,
        "platform.support_updated",
        org_id=r.org_id,
        user_id=ctx.user_id,
        entity_type="support_request",
        entity_id=r.id,
        data={k: str(v) for k, v in changes.items()},
    )
    return request_dict(r)


def list_requests(
    db: Session, *, org_id: uuid.UUID | None = None, status: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    q = select(SupportRequest)
    if org_id is not None:
        q = q.where(SupportRequest.org_id == org_id)
    if status:
        q = q.where(SupportRequest.status == status)
    names = dict(db.execute(select(Organisation.id, Organisation.name)).all()) if org_id is None else {}
    return [
        request_dict(r, names.get(r.org_id)) for r in db.scalars(q.order_by(SupportRequest.updated_at.desc()).limit(limit))
    ]


def platform_audit(db: Session, limit: int = 200) -> list[dict[str, Any]]:
    rows = db.execute(
        select(AuditLog, User.full_name, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(or_(AuditLog.action.like("platform.%"), AuditLog.action.like("licence.%")))
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "action": a.action,
            "org_id": str(a.org_id) if a.org_id else None,
            "actor_user_id": str(a.actor_user_id) if a.actor_user_id else None,
            "actor_name": name,
            "actor_email": email,
            "entity_type": a.entity_type,
            "entity_id": a.entity_id,
            "data": a.data,
            "created_at": a.created_at.isoformat(),
        }
        for a, name, email in rows
    ]


def grant_platform_role(db: Session, email: str, role: str | None) -> User:
    if role is not None and role not in PLATFORM_ROLES:
        raise ValidationFailed(f"role must be one of {PLATFORM_ROLES}", code="bad_role")
    u = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if u is None:
        raise NotFound("No user with that email; register first")
    u.platform_role = role
    audit.record(
        db,
        "platform.role_granted",
        user_id=u.id,
        actor_kind="system",
        entity_type="user",
        entity_id=u.id,
        data={"role": role},
    )
    return u
