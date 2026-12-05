"""Orchestrates the independent engines into recommendations for one store, with flood control."""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.money import ZERO, q2
from app.intelligence import data_quality, offers, pricing, recommendations, replenishment, risk
from app.organisations.models import Organisation, Store
from app.products.models import Product
from app.suppliers.models import SupplierPrice

log = logging.getLogger(__name__)


def _names(group: list) -> str:
    more = f" and {len(group) - 4} more" if len(group) > 4 else ""
    return ", ".join(i.name for i in group[:4]) + more


def reorder_recs(db: Session, org: Organisation, store: Store) -> list[dict]:
    res = replenishment.suggest(db, org.id, store.id)
    by_supplier: dict = {}
    deferred = 0
    for s in res["items"]:
        if s.urgency == "ok" or s.supplier_id is None:
            continue
        if s.budget_status != "within_budget":
            deferred += 1
            continue
        by_supplier.setdefault((s.supplier_id, s.supplier_name), []).append(s)
    out = []
    for (sid, sname), items in by_supplier.items():
        cost = sum((i.est_cost or ZERO for i in items), ZERO)
        now = [i for i in items if i.urgency == "order_now"]
        soon = [i for i in items if i.urgency == "order_soon"]

        reasons = []
        if now:
            reasons.append(f"{len(now)} item(s) will run out within the supplier lead time: {_names(now)}.")
        if soon:
            reasons.append(f"{len(soon)} item(s) will run out within 3 days after it: {_names(soon)}.")
        if deferred:
            reasons.append(f"{deferred} more item(s) across suppliers wait for the purchasing budget (₹{res['budget']}).")
        lines = [
            {
                "product_id": str(i.product_id),
                "name": i.name,
                "qty": str(i.suggested_qty),
                "unit_code": i.unit_code,
                "unit_price": str(i.unit_price) if i.unit_price is not None else None,
                "explanation": i.explanation,
                "days_of_cover": str(i.days_of_cover) if i.days_of_cover else None,
            }
            for i in items
        ]
        out.append(
            {
                "kind": "reorder",
                "category": "action",
                "source": "replenishment",
                "store_id": store.id,
                "entity_type": "supplier",
                "entity_id": sid,
                "title": f"Order {len(items)} item(s) from {sname} (≈₹{q2(cost)})",
                "explanation": " ".join(
                    [*reasons, "Quantities cover lead time + 7 days plus safety stock, minus stock on hand and on order."]
                ),
                "evidence": {"lines": lines, "forecast_run_id": res["forecast_run_id"]},
                "assumptions": ["Supplier lead times and prices are as last recorded."],
                "impact": {"estimated_cost": str(q2(cost)), "is_estimate": True},
                "proposal": {
                    "supplier_id": str(sid),
                    "lines": [{k: v for k, v in ln.items() if k in ("product_id", "qty", "unit_price")} for ln in lines],
                },
                "severity": "warning" if now else "info",
                "priority": 80 if now else 60,
                "confidence": min((i.confidence for i in items), key=["low", "medium", "high"].index),
                "fingerprint": f"reorder:{store.id}:{sid}",
                "valid_until": utcnow() + dt.timedelta(days=2),
            }
        )
    return out


def price_recs(db: Session, org: Organisation, store: Store, target_drop_pts: Decimal = Decimal(5)) -> list[dict]:
    """Suggest restoring the previous margin when a recent supplier price increase squeezed it."""
    out = []
    since = dt.date.today() - dt.timedelta(days=30)
    recent = db.scalars(
        select(SupplierPrice.product_id).where(SupplierPrice.org_id == org.id, SupplierPrice.observed_on >= since).distinct()
    )
    for pid in recent:
        p = db.get(Product, pid)
        if p is None or p.status != "active" or not p.selling_price:
            continue
        hist = db.scalars(
            select(SupplierPrice)
            .where(SupplierPrice.product_id == pid)
            .order_by(SupplierPrice.observed_on, SupplierPrice.created_at)
        ).all()
        if len(hist) < 2:
            continue
        old_cost, new_cost = Decimal(hist[-2].price_per_stock_unit), Decimal(hist[-1].price_per_stock_unit)
        if new_cost <= old_cost:
            continue
        net, rate = pricing.net_price(db, org.id, p, Decimal(p.selling_price))
        if net <= 0:
            continue
        old_margin, new_margin = (net - old_cost) / net * 100, (net - new_cost) / net * 100
        if old_margin - new_margin < target_drop_pts or old_margin <= 0:
            continue
        suggested = pricing.margin_restoring_price(new_cost, old_margin, rate, p.price_includes_tax)
        if suggested <= Decimal(p.selling_price):
            continue
        out.append(
            {
                "kind": "price_change",
                "category": "action",
                "source": "pricing",
                "store_id": store.id,
                "entity_type": "product",
                "entity_id": p.id,
                "title": f"{p.name}: margin fell from {q2(old_margin)}% to {q2(new_margin)}% after a cost increase",
                "explanation": (
                    f"Purchase cost rose from ₹{q2(old_cost)} to ₹{q2(new_cost)}. Selling at ₹{suggested} "
                    f"instead of ₹{p.selling_price} would restore the {q2(old_margin)}% margin. Use the what-if "
                    "tool to see the effect if customers buy less at the higher price."
                ),
                "evidence": {
                    "old_cost": str(old_cost),
                    "new_cost": str(new_cost),
                    "current_price": str(p.selling_price),
                    "old_margin_pct": str(q2(old_margin)),
                    "new_margin_pct": str(q2(new_margin)),
                },
                "assumptions": ["Sales volume is not modelled here; see the what-if scenarios."],
                "impact": {"unit_contribution_restored": str(q2(new_cost - old_cost)), "is_estimate": True},
                "proposal": {"product_id": str(p.id), "new_price": str(suggested), "old_price": str(p.selling_price)},
                "severity": "warning",
                "priority": 58,
                "confidence": "medium",
                "fingerprint": f"price:{p.id}:{hist[-1].observed_on}",
                "valid_until": utcnow() + dt.timedelta(days=14),
            }
        )
    return out[:5]


def dq_recs(db: Session, org: Organisation, store: Store) -> tuple[list[dict], dict]:
    report = data_quality.run_checks(db, store, tz=org.timezone)
    out = []
    for c in report["checks"]:
        if c["status"] == "pass":
            continue
        out.append(
            {
                "kind": "data_quality",
                "category": "data_quality",
                "source": "data_quality",
                "store_id": store.id,
                "title": c["title"],
                "explanation": c["message"],
                "evidence": {"count": c["count"], "examples": c["examples"], "affects": c["affects"]},
                "assumptions": [],
                "impact": {},
                "proposal": {},
                "severity": "warning" if c["status"] == "fail" else "info",
                "priority": 50 if c["status"] == "fail" else 30,
                "confidence": "high",
                "fingerprint": f"dq:{store.id}:{c['code']}",
                "valid_until": utcnow() + dt.timedelta(days=7),
            }
        )
    return out, report


def generate_all(db: Session, org_id, store_id) -> dict:
    org = db.get(Organisation, org_id)
    store = db.get(Store, store_id)
    assert org and store
    expired = recommendations.expire_stale(db, org.id)
    data_source = "synthetic" if org.is_demo else "real"
    created: dict[str, int] = {}
    errors: dict[str, str] = {}
    dq: list[dict] = []
    report = None
    try:
        dq, report = dq_recs(db, org, store)
    except Exception as e:
        log.exception("data quality failed")
        errors["data_quality"] = str(e)
    groups: list[tuple[str, list[dict], int | None]] = [("data_quality", dq, None)]
    for name, fn, cap in (
        ("replenishment", reorder_recs, None),
        ("pricing", price_recs, 5),
        (
            "offers",
            lambda d, o, s: (
                offers.bundle_offers(d, o, s) + offers.clearance_offers(d, o, s) + offers.happy_hour_offers(d, o, s)
            ),
            5,
        ),
        ("risk", risk.detect, recommendations.MAX_NEW_ALERTS_PER_RUN),
    ):
        try:
            with db.begin_nested():
                recs = fn(db, org, store)
            groups.append((name, sorted(recs, key=lambda r: -r["priority"]), cap))
        except Exception as e:
            log.exception("engine %s failed", name)
            errors[name] = f"{type(e).__name__}: {e}"
    for name, recs, cap in groups:
        n = 0
        for r in recs:
            if cap is not None and n >= cap:
                break
            r.setdefault("data_source", data_source)
            if recommendations.upsert(db, org.id, r) is not None:
                n += 1
        created[name] = n
    recommendations.measure_outcomes(db, org.id)
    db.flush()
    return {
        "created": created,
        "expired": expired,
        "errors": errors,
        "data_quality_score": report["score"] if report else None,
    }
