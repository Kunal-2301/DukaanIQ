"""Recommendation lifecycle: dedupe/flood control, statuses, feedback, explicit-approval application, outcomes.

Statuses: new -> viewed -> accepted | rejected | snoozed -> applied -> (outcome measured) ; expired ; resolved.
Applying never happens automatically: `apply` is only called from an explicit user action and re-checks the
permission for the side effect (create draft PO / change price / create *draft* promotion).
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.intelligence.models import Recommendation, RecommendationFeedback

OPEN = ("new", "viewed", "accepted")
MAX_NEW_ALERTS_PER_RUN = 7
REJECT_COOLDOWN_DAYS = 30


def upsert(db: Session, org_id: uuid.UUID, rec: dict) -> Recommendation | None:
    """Create a recommendation unless an equivalent one is open, snoozed, or was recently rejected.
    Open duplicates get their evidence refreshed instead of a new notification."""
    fp = rec["fingerprint"]
    existing = db.scalars(
        select(Recommendation)
        .where(Recommendation.org_id == org_id, Recommendation.fingerprint == fp)
        .order_by(Recommendation.created_at.desc())
    ).first()
    now = utcnow()
    if existing is not None:
        if existing.status in OPEN:
            for k in ("evidence", "impact", "explanation", "priority", "severity", "proposal", "assumptions"):
                if k in rec:
                    setattr(existing, k, rec[k])
            return None
        if existing.status == "snoozed" and existing.snoozed_until and existing.snoozed_until > now:
            return None
        if (
            existing.status == "rejected"
            and existing.acted_at
            and existing.acted_at > now - dt.timedelta(days=REJECT_COOLDOWN_DAYS)
        ):
            return None
    r = Recommendation(org_id=org_id, **rec)
    db.add(r)
    db.flush()
    return r


def expire_stale(db: Session, org_id: uuid.UUID) -> int:
    now = utcnow()
    n = 0
    for r in db.scalars(
        select(Recommendation).where(
            Recommendation.org_id == org_id,
            Recommendation.status.in_(OPEN),
            Recommendation.valid_until.is_not(None),
            Recommendation.valid_until < now,
        )
    ):
        r.status = "expired"
        n += 1
    for r in db.scalars(
        select(Recommendation).where(
            Recommendation.org_id == org_id, Recommendation.status == "snoozed", Recommendation.snoozed_until < now
        )
    ):
        r.status = "new"
    return n


def get(db: Session, org_id: uuid.UUID, rid: uuid.UUID) -> Recommendation:
    r = db.scalar(select(Recommendation).where(Recommendation.id == rid, Recommendation.org_id == org_id))
    if r is None:
        raise NotFound("Recommendation not found")
    return r


def list_recs(
    db: Session,
    org_id: uuid.UUID,
    *,
    status: list[str] | None = None,
    kind: str | None = None,
    category: str | None = None,
    store_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Recommendation], int]:
    from sqlalchemy import func

    q = select(Recommendation).where(Recommendation.org_id == org_id)
    if status:
        q = q.where(Recommendation.status.in_(status))
    if kind:
        q = q.where(Recommendation.kind == kind)
    if category:
        q = q.where(Recommendation.category == category)
    if store_id:
        q = q.where((Recommendation.store_id == store_id) | Recommendation.store_id.is_(None))
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(
        q.order_by(Recommendation.priority.desc(), Recommendation.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total


def _feedback(
    db: Session,
    r: Recommendation,
    ctx: AuthContext,
    action: str,
    reason: str | None = None,
    comment: str | None = None,
    useful: bool | None = None,
) -> None:
    db.add(
        RecommendationFeedback(
            org_id=r.org_id,
            recommendation_id=r.id,
            user_id=ctx.user_id,
            action=action,
            reason=reason,
            comment=comment,
            useful=useful,
        )
    )


def mark_viewed(db: Session, r: Recommendation, ctx: AuthContext) -> None:
    if r.status == "new":
        r.status = "viewed"
        _feedback(db, r, ctx, "viewed")


def act(
    db: Session,
    r: Recommendation,
    ctx: AuthContext,
    action: str,
    *,
    reason: str | None = None,
    comment: str | None = None,
    useful: bool | None = None,
    snooze_days: int = 7,
) -> Recommendation:
    allowed = {
        "accept": ("new", "viewed"),
        "reject": ("new", "viewed", "accepted"),
        "snooze": ("new", "viewed"),
        "resolve": ("new", "viewed", "accepted", "applied"),
    }
    if action not in allowed:
        raise ValidationFailed("Unknown action")
    if r.status not in allowed[action]:
        raise Conflict(f"Cannot {action} a recommendation that is {r.status}", code="invalid_status")
    r.status = {"accept": "accepted", "reject": "rejected", "snooze": "snoozed", "resolve": "resolved"}[action]
    r.acted_by, r.acted_at = ctx.user_id, utcnow()
    if action == "snooze":
        r.snoozed_until = utcnow() + dt.timedelta(days=snooze_days)
    _feedback(
        db,
        r,
        ctx,
        {"accept": "accepted", "reject": "rejected", "snooze": "snoozed", "resolve": "resolved"}[action],
        reason,
        comment,
        useful,
    )
    audit.record(
        db,
        f"recommendation.{action}",
        ctx=ctx,
        entity_type="recommendation",
        entity_id=r.id,
        data={"kind": r.kind, "reason": reason},
    )
    return r


def feedback(
    db: Session, r: Recommendation, ctx: AuthContext, *, useful: bool | None, comment: str | None, reason: str | None
) -> None:
    _feedback(db, r, ctx, "comment", reason, comment, useful)


def apply(db: Session, r: Recommendation, ctx: AuthContext) -> Recommendation:
    """Explicit approval: performs the proposal's side effect. Only creates drafts for POs and promotions."""
    if r.status not in ("new", "viewed", "accepted"):
        raise Conflict(f"Recommendation is {r.status}", code="invalid_status")
    prop = r.proposal or {}
    if r.kind == "reorder":
        ctx.require("procurement.po.create")
        from app.organisations.models import Store
        from app.procurement import schemas as ps
        from app.procurement import service as procurement

        store = db.get(Store, r.store_id)
        if store is None or not ctx.store_allowed(store.id):
            raise NotFound("Store not found")
        lines = [
            ps.POItemIn(
                product_id=uuid.UUID(i["product_id"]),
                qty=Decimal(i["qty"]),
                unit_code=i.get("unit_code"),
                unit_price=Decimal(i["unit_price"]) if i.get("unit_price") else None,
            )
            for i in prop.get("lines", [])
        ]
        if not lines:
            raise ValidationFailed("Nothing to order")
        po = procurement.create_po(
            db,
            ctx,
            store,
            ps.POIn(
                supplier_id=uuid.UUID(prop["supplier_id"]),
                items=lines,
                source="recommendation",
                recommendation_id=r.id,
                notes="Created from a DukaanIQ reorder suggestion",
            ),
        )
        r.applied_ref = {"purchase_order_id": str(po.id), "po_number": po.po_number, "status": po.status}
    elif r.kind == "price_change":
        ctx.require("prices.manage")
        from app.products import schemas as prs
        from app.products import service as products

        pid = uuid.UUID(prop["product_id"])
        before = products.get_product(db, r.org_id, pid)
        old = str(before.selling_price)
        products.update_product(
            db,
            ctx,
            pid,
            prs.ProductUpdateIn(
                selling_price=Decimal(prop["new_price"]), price_change_reason="Applied DukaanIQ price suggestion"
            ),
        )
        r.applied_ref = {
            "product_id": str(pid),
            "old_price": old,
            "new_price": prop["new_price"],
            "applied_on": utcnow().date().isoformat(),
        }
    elif r.kind in ("bundle", "clearance", "happy_hour"):
        ctx.require("promotions.manage")
        from app.promotions.models import Promotion

        promo = Promotion(
            org_id=r.org_id,
            store_id=r.store_id,
            name=prop.get("name", r.title)[:200],
            kind=prop.get("promotion_kind", r.kind),
            rules=prop.get("rules", {}),
            starts_on=None,
            ends_on=None,
            days_of_week=prop.get("days_of_week"),
            start_hour=prop.get("start_hour"),
            end_hour=prop.get("end_hour"),
            status="draft",
            recommendation_id=r.id,
            expected_impact={**r.impact, "is_estimate": True},
        )
        db.add(promo)
        db.flush()
        r.applied_ref = {
            "promotion_id": str(promo.id),
            "status": "draft",
            "note": "Created as a draft. Activate it from Promotions when you are ready.",
        }
    else:
        raise ValidationFailed("This recommendation has nothing to apply; mark it resolved instead.", code="not_applicable")
    r.status = "applied"
    r.acted_by, r.acted_at = ctx.user_id, utcnow()
    _feedback(db, r, ctx, "applied")
    audit.record(
        db,
        "recommendation.applied",
        ctx=ctx,
        entity_type="recommendation",
        entity_id=r.id,
        data={"kind": r.kind, **{k: str(v) for k, v in r.applied_ref.items()}},
    )
    return r


def measure_outcomes(db: Session, org_id: uuid.UUID, min_days: int = 14) -> int:
    """For applied price changes with enough elapsed time: compare units/day and contribution/day before vs after.
    Observational: other factors may also have changed."""
    from sqlalchemy import func

    from app.sales.models import Sale, SaleItem

    n = 0
    for r in db.scalars(
        select(Recommendation).where(
            Recommendation.org_id == org_id, Recommendation.status == "applied", Recommendation.kind == "price_change"
        )
    ):
        if r.outcome.get("measured"):
            continue
        applied = dt.date.fromisoformat(r.applied_ref.get("applied_on", (r.acted_at or r.created_at).date().isoformat()))
        if (utcnow().date() - applied).days < min_days:
            continue
        pid = uuid.UUID(r.applied_ref["product_id"])

        def window(a: dt.date, b: dt.date, pid: uuid.UUID = pid) -> tuple[float, float]:
            row = db.execute(
                select(
                    func.coalesce(func.sum(SaleItem.qty), 0),
                    func.coalesce(func.sum(SaleItem.taxable_value - SaleItem.cost_total), 0),
                )
                .join(Sale, Sale.id == SaleItem.sale_id)
                .where(
                    SaleItem.product_id == pid,
                    Sale.status != "voided",
                    func.date(Sale.sold_at) >= a,
                    func.date(Sale.sold_at) < b,
                )
            ).one()
            days = (b - a).days
            return float(row[0]) / days, float(row[1]) / days

        before = window(applied - dt.timedelta(days=min_days), applied)
        after = window(applied, applied + dt.timedelta(days=min_days))
        r.outcome = {
            "measured": True,
            "window_days": min_days,
            "units_per_day_before": round(before[0], 3),
            "units_per_day_after": round(after[0], 3),
            "contribution_per_day_before": round(before[1], 2),
            "contribution_per_day_after": round(after[1], 2),
            "note": "Before/after comparison; seasonality and other changes are not controlled for.",
        }
        n += 1
    return n


def to_dict(r: Recommendation) -> dict:
    return {
        "id": str(r.id),
        "store_id": str(r.store_id) if r.store_id else None,
        "kind": r.kind,
        "category": r.category,
        "source": r.source,
        "title": r.title,
        "explanation": r.explanation,
        "evidence": r.evidence,
        "assumptions": r.assumptions,
        "impact": r.impact,
        "proposal": r.proposal,
        "severity": r.severity,
        "priority": r.priority,
        "confidence": r.confidence,
        "status": r.status,
        "entity_type": r.entity_type,
        "entity_id": str(r.entity_id) if r.entity_id else None,
        "valid_until": r.valid_until.isoformat() if r.valid_until else None,
        "snoozed_until": r.snoozed_until.isoformat() if r.snoozed_until else None,
        "applied_ref": r.applied_ref,
        "outcome": r.outcome,
        "data_source": r.data_source,
        "created_at": r.created_at.isoformat(),
        "acted_at": r.acted_at.isoformat() if r.acted_at else None,
        "can_apply": r.kind in ("reorder", "price_change", "bundle", "clearance", "happy_hour"),
    }
