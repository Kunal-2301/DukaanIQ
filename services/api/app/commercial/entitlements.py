"""Entitlements: what a business may use, resolved from its subscription (SaaS) or this installation's licence.

Rules:
* Limits/features come from data (plan snapshot + add-ons + per-business overrides, or the signed licence claims).
* Daily operations are never gated: billing, payments, returns, stock, purchasing, customers, reports and exports work
  in every state. Only *growth* (new branches, users, POS registers, products, storage) and *premium* features
  (forecasting, advanced analytics, AI, local server sync) are checked here.
* A lapsed subscription or licence makes the business "restricted": growth and premium pause, nothing else changes.
* `monthly_transactions` is a soft limit: reported as a warning, never enforced on a sale.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.commercial.models import Subscription, SubscriptionPlan
from app.core.config import get_settings
from app.core.errors import Forbidden

LIMIT_KEYS = ("branches", "employees", "pos_devices", "products", "monthly_transactions", "storage_mb", "ai_tokens_monthly")
FEATURE_KEYS = ("forecasting", "advanced_analytics", "ai_assistant", "document_ai", "edge_server", "support_level")
LIMIT_LABELS = {
    "branches": "branches",
    "employees": "team members",
    "pos_devices": "POS registers",
    "products": "products",
    "monthly_transactions": "bills per month",
    "storage_mb": "document storage (MB)",
    "ai_tokens_monthly": "AI tokens per month",
}


@dataclass
class Entitlements:
    source: str  # subscription | licence | none | unconfigured
    state: str
    restricted: bool
    plan_code: str | None = None
    plan_name: str | None = None
    limits: dict[str, int | None] = field(default_factory=dict)
    features: dict[str, Any] = field(default_factory=dict)
    period_end: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def unrestricted(self) -> bool:
        return self.source in ("unconfigured",) or (self.source == "none" and not self.restricted)

    def limit(self, key: str) -> int | None:
        v = self.limits.get(key)
        return int(v) if v is not None else None

    def feature(self, key: str) -> bool:
        if self.unrestricted:
            return True
        if self.restricted:
            return False
        return bool(self.features.get(key))

    def as_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "limits": {k: self.limits.get(k) for k in LIMIT_KEYS},
            "features": {k: self.feature(k) if k != "support_level" else self.features.get(k) for k in FEATURE_KEYS},
        }


def _merge(snapshot: dict, addons: list, limit_overrides: dict, feature_overrides: dict) -> tuple[dict, dict]:
    limits: dict[str, int | None] = {k: snapshot.get("limits", {}).get(k) for k in LIMIT_KEYS}
    features: dict[str, Any] = dict(snapshot.get("features", {}))
    for a in addons or []:
        for k, n in (a.get("limits_add") or {}).items():
            cur = limits.get(k)
            if k in limits and cur is not None:
                limits[k] = int(cur) + int(n)
        features.update(a.get("features") or {})
    for k, v in (limit_overrides or {}).items():
        if k in LIMIT_KEYS:
            limits[k] = None if v is None else int(v)
    features.update(feature_overrides or {})
    return limits, features


def subscription_state(sub: Subscription, today: dt.date, grace_days: int) -> tuple[str, list[str]]:
    """Effective state from stored status + dates (nothing is mutated; the admin records renewals)."""
    end = sub.current_period_end
    if sub.status == "trialing":
        trial_end = sub.trial_ends_on or end
        if today <= trial_end:
            left = (trial_end - today).days
            return "trialing", [f"Trial ends on {trial_end.isoformat()} ({left} day(s) left)."] if left <= 7 else []
        return "lapsed", [f"The trial ended on {trial_end.isoformat()}. Choose a plan to keep premium features."]
    if sub.status == "expired":
        return "lapsed", ["The subscription has ended."]
    if sub.status == "cancelled":
        if today <= end:
            return "active", [f"Cancelled: the plan stays active until {end.isoformat()}."]
        return "lapsed", [f"The subscription was cancelled and ended on {end.isoformat()}."]
    if today <= end and sub.status == "active":
        return "active", []
    if today <= end + dt.timedelta(days=grace_days):
        return "past_due", [
            f"Payment for the period ending {end.isoformat()} is pending. Premium features pause after "
            f"{(end + dt.timedelta(days=grace_days)).isoformat()}; billing is never affected."
        ]
    return "lapsed", [f"The subscription period ended on {end.isoformat()} and was not renewed."]


def resolve(db: Session, org_id: uuid.UUID, today: dt.date | None = None) -> Entitlements:
    settings = get_settings()
    today = today or dt.date.today()
    if settings.commercial_model == "licence":
        from app.commercial import licensing

        st = licensing.local_status(db)
        limits = {k: st.get("limits", {}).get(k) for k in LIMIT_KEYS}
        return Entitlements(
            source="licence",
            state=st["state"],
            restricted=st["restricted"],
            plan_code=st.get("edition"),
            plan_name=st.get("edition"),
            limits=limits,
            features=st.get("features", {}),
            period_end=st.get("valid_until"),
            warnings=list(st.get("warnings", [])),
        )
    sub = db.scalar(select(Subscription).where(Subscription.org_id == org_id))
    if sub is None:
        if settings.unsubscribed_access == "restricted":
            return Entitlements(
                source="none",
                state="no_plan",
                restricted=True,
                warnings=[
                    "No plan is active for this business. Billing continues; premium features and growth need a plan."
                ],
            )
        configured = (
            db.scalar(select(func.count()).select_from(SubscriptionPlan).where(SubscriptionPlan.is_active.is_(True))) or 0
        )
        return Entitlements(
            source="unconfigured" if not configured else "none",
            state="unmanaged",
            restricted=False,
            warnings=[] if not configured else ["No plan assigned yet; all features are available."],
        )
    state, warnings = subscription_state(sub, today, settings.subscription_grace_days)
    limits, features = _merge(sub.plan_snapshot or {}, sub.addons, sub.limit_overrides, sub.feature_overrides)
    return Entitlements(
        source="subscription",
        state=state,
        restricted=state == "lapsed",
        plan_code=(sub.plan_snapshot or {}).get("code"),
        plan_name=(sub.plan_snapshot or {}).get("name"),
        limits=limits,
        features=features,
        period_end=sub.current_period_end.isoformat(),
        warnings=warnings,
    )


def check_limit(db: Session, org_id: uuid.UUID, key: str, current: int, adding: int = 1) -> None:
    """Call before creating a counted resource. Raises 403 plan_limit_reached / plan_restricted."""
    e = resolve(db, org_id)
    if e.unrestricted:
        return
    label = LIMIT_LABELS.get(key, key)
    if e.restricted:
        raise Forbidden(
            f"Adding {label} needs an active plan or licence. Billing and existing data are unaffected.",
            code="plan_restricted",
            details={"state": e.state, "limit": key},
        )
    limit = e.limit(key)
    if limit is not None and current + adding > limit:
        raise Forbidden(
            f"Your plan allows {limit} {label}; this would make {current + adding}. Upgrade the plan or "
            "add an add-on to continue.",
            code="plan_limit_reached",
            details={"limit": key, "allowed": limit, "current": current, "plan": e.plan_code},
        )


def require_feature(db: Session, org_id: uuid.UUID, key: str) -> None:
    e = resolve(db, org_id)
    if not e.feature(key):
        raise Forbidden(
            f"'{key.replace('_', ' ')}' is not included in the current plan" + (" (plan inactive)" if e.restricted else ""),
            code="feature_not_in_plan",
            details={"feature": key, "plan": e.plan_code, "state": e.state},
        )


def ai_token_budget(db: Session, org_id: uuid.UUID) -> int:
    """Monthly AI token allowance: the plan's figure when set, else the platform-wide safety cap."""
    e = resolve(db, org_id)
    plan = e.limit("ai_tokens_monthly") if not e.unrestricted else None
    return plan if plan is not None else get_settings().ai_monthly_token_budget


def usage(db: Session, org_id: uuid.UUID, tz: str = "Asia/Kolkata") -> dict[str, int]:
    """Current counts for every limit key (used by the entitlement page and the platform admin)."""
    from zoneinfo import ZoneInfo

    from app.copilot.usage import month_tokens
    from app.documents.models import DocumentUpload
    from app.identity.models import Membership
    from app.organisations.models import Store
    from app.products.models import Product
    from app.sales.models import CashRegister, Sale

    now = dt.datetime.now(ZoneInfo(tz))
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def count(q: Any) -> int:
        return int(db.scalar(q) or 0)

    storage = count(select(func.coalesce(func.sum(DocumentUpload.size_bytes), 0)).where(DocumentUpload.org_id == org_id))
    return {
        "branches": count(select(func.count()).select_from(Store).where(Store.org_id == org_id, Store.is_active.is_(True))),
        "employees": count(
            select(func.count()).select_from(Membership).where(Membership.org_id == org_id, Membership.status == "active")
        ),
        "pos_devices": count(
            select(func.count())
            .select_from(CashRegister)
            .where(CashRegister.org_id == org_id, CashRegister.is_active.is_(True))
        ),
        "products": count(
            select(func.count()).select_from(Product).where(Product.org_id == org_id, Product.status != "discontinued")
        ),
        "monthly_transactions": count(
            select(func.count()).select_from(Sale).where(Sale.org_id == org_id, Sale.sold_at >= month_start)
        ),
        "storage_mb": -(-storage // (1024 * 1024)),
        "ai_tokens_monthly": month_tokens(db, org_id, tz),
    }


def report(db: Session, org_id: uuid.UUID, tz: str = "Asia/Kolkata") -> dict[str, Any]:
    e = resolve(db, org_id)
    used = usage(db, org_id, tz)
    out = e.as_dict()
    out["usage"] = used
    if not e.unrestricted:
        tx_limit = e.limit("monthly_transactions")
        if tx_limit is not None and used["monthly_transactions"] > tx_limit:
            out["warnings"].append(
                f"{used['monthly_transactions']} bills this month exceed the plan's {tx_limit}. "
                "Billing continues; consider upgrading."
            )
    return out
