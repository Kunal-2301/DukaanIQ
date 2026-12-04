"""Plans and subscriptions (platform-managed). Payment collection is not integrated: the platform admin records the
payment reference and extends the period. Nothing here ever blocks billing (see entitlements)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.commercial.entitlements import FEATURE_KEYS, LIMIT_KEYS
from app.commercial.models import Subscription, SubscriptionEvent, SubscriptionPlan
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.organisations.service import register_org_init_hook

CYCLE_DAYS = {"monthly": 30, "yearly": 365}


def _clean_limits(limits: dict[str, Any]) -> dict[str, int | None]:
    bad = set(limits) - set(LIMIT_KEYS)
    if bad:
        raise ValidationFailed(f"Unknown limit(s): {sorted(bad)}", code="bad_limit", details={"allowed": LIMIT_KEYS})
    out: dict[str, int | None] = {}
    for k, v in limits.items():
        if v is not None and (not isinstance(v, int) or v < 0):
            raise ValidationFailed(f"Limit {k} must be a non-negative integer or null (unlimited)", code="bad_limit")
        out[k] = v
    return out


def _clean_features(features: dict[str, Any]) -> dict[str, Any]:
    bad = set(features) - set(FEATURE_KEYS)
    if bad:
        raise ValidationFailed(f"Unknown feature(s): {sorted(bad)}", code="bad_feature", details={"allowed": FEATURE_KEYS})
    return dict(features)


def snapshot(plan: SubscriptionPlan) -> dict[str, Any]:
    return {
        "code": plan.code,
        "name": plan.name,
        "version": plan.version,
        "limits": dict(plan.limits or {}),
        "features": dict(plan.features or {}),
    }


def plan_dict(p: SubscriptionPlan) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "code": p.code,
        "name": p.name,
        "description": p.description,
        "currency": p.currency,
        "monthly_price": str(p.monthly_price) if p.monthly_price is not None else None,
        "yearly_price": str(p.yearly_price) if p.yearly_price is not None else None,
        "limits": {k: (p.limits or {}).get(k) for k in LIMIT_KEYS},
        "features": p.features or {},
        "trial_days": p.trial_days,
        "is_default": p.is_default,
        "is_public": p.is_public,
        "is_active": p.is_active,
        "sort_order": p.sort_order,
        "version": p.version,
    }


def list_plans(db: Session, *, public_only: bool = False) -> list[SubscriptionPlan]:
    q = select(SubscriptionPlan).order_by(SubscriptionPlan.sort_order, SubscriptionPlan.code)
    if public_only:
        q = q.where(SubscriptionPlan.is_public.is_(True), SubscriptionPlan.is_active.is_(True))
    return list(db.scalars(q))


def get_plan(db: Session, plan_id: uuid.UUID | None = None, code: str | None = None) -> SubscriptionPlan:
    q = select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id if plan_id else SubscriptionPlan.code == code)
    p = db.scalar(q)
    if p is None:
        raise NotFound("Plan not found", code="plan_not_found")
    return p


def _single_default(db: Session, plan: SubscriptionPlan) -> None:
    if plan.is_default:
        for other in db.scalars(
            select(SubscriptionPlan).where(SubscriptionPlan.id != plan.id, SubscriptionPlan.is_default.is_(True))
        ):
            other.is_default = False


def create_plan(db: Session, actor_id: uuid.UUID, data: dict[str, Any]) -> SubscriptionPlan:
    if db.scalar(select(SubscriptionPlan.id).where(SubscriptionPlan.code == data["code"])):
        raise Conflict("A plan with this code exists", code="plan_code_taken")
    p = SubscriptionPlan(
        **{
            **data,
            "limits": _clean_limits(data.get("limits") or {}),
            "features": _clean_features(data.get("features") or {}),
        }
    )
    db.add(p)
    db.flush()
    _single_default(db, p)
    audit.record(
        db, "platform.plan_created", user_id=actor_id, entity_type="subscription_plan", entity_id=p.id, data={"code": p.code}
    )
    return p


def update_plan(
    db: Session, actor_id: uuid.UUID, plan_id: uuid.UUID, changes: dict[str, Any], *, apply_to_subscribers: bool = False
) -> tuple[SubscriptionPlan, int]:
    """Edits bump the plan version. Existing subscribers keep their snapshot unless `apply_to_subscribers`."""
    p = get_plan(db, plan_id)
    if "limits" in changes:
        changes["limits"] = _clean_limits(changes["limits"] or {})
    if "features" in changes:
        changes["features"] = _clean_features(changes["features"] or {})
    before = plan_dict(p)
    for k, v in changes.items():
        setattr(p, k, v)
    if {"limits", "features", "name"} & set(changes):
        p.version += 1
    _single_default(db, p)
    updated = 0
    if apply_to_subscribers:
        from app.core.db import set_bypass

        set_bypass(db, True)
        try:
            for sub in db.scalars(select(Subscription).where(Subscription.plan_id == p.id)):
                sub.plan_snapshot = snapshot(p)
                db.add(
                    SubscriptionEvent(
                        org_id=sub.org_id,
                        subscription_id=sub.id,
                        kind="plan_refreshed",
                        data={"version": p.version},
                        actor_user_id=actor_id,
                    )
                )
                updated += 1
            db.flush()
        finally:
            set_bypass(db, False)
    audit.record(
        db,
        "platform.plan_updated",
        user_id=actor_id,
        entity_type="subscription_plan",
        entity_id=p.id,
        data={"changes": sorted(changes), "before_version": before["version"], "subscribers_updated": updated},
    )
    return p, updated


def subscription_dict(sub: Subscription | None) -> dict[str, Any] | None:
    if sub is None:
        return None
    return {
        "id": str(sub.id),
        "org_id": str(sub.org_id),
        "plan": sub.plan_snapshot,
        "billing_cycle": sub.billing_cycle,
        "status": sub.status,
        "current_period_start": sub.current_period_start.isoformat(),
        "current_period_end": sub.current_period_end.isoformat(),
        "trial_ends_on": sub.trial_ends_on.isoformat() if sub.trial_ends_on else None,
        "cancel_at_period_end": sub.cancel_at_period_end,
        "addons": sub.addons,
        "limit_overrides": sub.limit_overrides,
        "feature_overrides": sub.feature_overrides,
        "payment_reference": sub.payment_reference,
        "notes": sub.notes,
    }


def get_subscription(db: Session, org_id: uuid.UUID) -> Subscription | None:
    return db.scalar(select(Subscription).where(Subscription.org_id == org_id))


def set_subscription(db: Session, actor_id: uuid.UUID | None, org_id: uuid.UUID, data: dict[str, Any]) -> Subscription:
    """Create or change a business's subscription (platform admin). Every change is kept in subscription_events."""
    sub = db.scalar(select(Subscription).where(Subscription.org_id == org_id).with_for_update())
    today = dt.date.today()
    plan = get_plan(db, code=data["plan_code"]) if data.get("plan_code") else None
    if sub is None:
        if plan is None:
            raise ValidationFailed("plan_code is required for a new subscription", code="plan_required")
        cycle = data.get("billing_cycle", "monthly")
        start = data.get("current_period_start") or today
        sub = Subscription(
            org_id=org_id,
            plan_id=plan.id,
            plan_snapshot=snapshot(plan),
            billing_cycle=cycle,
            status=data.get("status", "active"),
            current_period_start=start,
            current_period_end=data.get("current_period_end") or start + dt.timedelta(days=CYCLE_DAYS[cycle]),
        )
        db.add(sub)
        kind = "created"
    else:
        kind = "changed"
        if plan is not None and plan.id != sub.plan_id:
            sub.plan_id, sub.plan_snapshot = plan.id, snapshot(plan)
    for k in (
        "billing_cycle",
        "status",
        "current_period_start",
        "current_period_end",
        "trial_ends_on",
        "cancel_at_period_end",
        "payment_reference",
        "notes",
    ):
        if k in data and data[k] is not None:
            setattr(sub, k, data[k])
    if "addons" in data and data["addons"] is not None:
        for a in data["addons"]:
            _clean_limits(a.get("limits_add") or {})
            _clean_features(a.get("features") or {})
        sub.addons = data["addons"]
    if "limit_overrides" in data and data["limit_overrides"] is not None:
        sub.limit_overrides = _clean_limits(data["limit_overrides"])
    if "feature_overrides" in data and data["feature_overrides"] is not None:
        sub.feature_overrides = _clean_features(data["feature_overrides"])
    if sub.current_period_end < sub.current_period_start:
        raise ValidationFailed("Period end is before its start", code="bad_period")
    db.flush()
    db.add(
        SubscriptionEvent(
            org_id=org_id,
            subscription_id=sub.id,
            kind=kind,
            actor_user_id=actor_id,
            data={k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in data.items()},
        )
    )
    audit.record(
        db,
        f"subscription.{kind}",
        org_id=org_id,
        user_id=actor_id,
        entity_type="subscription",
        entity_id=sub.id,
        data={"plan": (sub.plan_snapshot or {}).get("code"), "status": sub.status},
    )
    return sub


def subscription_history(db: Session, org_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SubscriptionEvent)
        .where(SubscriptionEvent.org_id == org_id)
        .order_by(SubscriptionEvent.created_at.desc())
        .limit(100)
    )
    return [
        {
            "kind": e.kind,
            "data": e.data,
            "actor_user_id": str(e.actor_user_id) if e.actor_user_id else None,
            "created_at": e.created_at.isoformat(),
        }
        for e in rows
    ]


@register_org_init_hook
def _start_trial(db: Session, org: Any, store: Any, data: Any) -> None:
    """New businesses start a trial on the platform's default plan, when one is configured (SaaS only)."""
    if get_settings().commercial_model != "subscription":
        return
    plan = db.scalar(
        select(SubscriptionPlan).where(SubscriptionPlan.is_default.is_(True), SubscriptionPlan.is_active.is_(True))
    )
    if plan is None:
        return
    today = dt.date.today()
    trial_end = today + dt.timedelta(days=plan.trial_days)
    sub = Subscription(
        org_id=org.id,
        plan_id=plan.id,
        plan_snapshot=snapshot(plan),
        billing_cycle="monthly",
        status="trialing" if plan.trial_days else "active",
        current_period_start=today,
        current_period_end=trial_end if plan.trial_days else today + dt.timedelta(days=30),
        trial_ends_on=trial_end if plan.trial_days else None,
    )
    db.add(sub)
    db.flush()
    db.add(
        SubscriptionEvent(
            org_id=org.id,
            subscription_id=sub.id,
            kind="created",
            data={"plan_code": plan.code, "trial_days": plan.trial_days, "source": "signup"},
        )
    )
