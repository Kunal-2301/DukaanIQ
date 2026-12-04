"""Pricing intelligence: what-if scenarios and margin-restoring price suggestions.

Price elasticity is *estimated* only when the shop's own history contains at least two clearly different price
levels with enough days at each (log-log regression with weekday controls, |t| >= 2). Otherwise the what-if shows
scenarios under stated elasticity *assumptions* plus the break-even volume change, never a single "expected" figure.
"""

from __future__ import annotations

import datetime as dt
import math
import uuid
from decimal import Decimal

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.errors import NotFound, ValidationFailed
from app.core.money import ZERO, q2
from app.inventory.models import StockLevel
from app.products.models import Product
from app.recipes import service as recipes
from app.sales.models import Sale, SaleItem
from app.tax import service as tax

ASSUMED_ELASTICITIES = [0.0, -0.5, -1.0, -1.5]


def unit_cost(db: Session, product: Product, store_id: uuid.UUID) -> tuple[Decimal | None, str]:
    if product.product_type == "menu_item":
        recipe = recipes.active_recipe(db, product.id)
        if recipe is not None:
            _, total = recipes.cost_breakdown(db, recipe, store_id)
            return total, "recipe cost at current ingredient costs"
    lv = db.scalar(select(StockLevel).where(StockLevel.store_id == store_id, StockLevel.product_id == product.id))
    if lv and lv.avg_cost and Decimal(lv.avg_cost) > 0:
        return Decimal(lv.avg_cost), "moving average purchase cost"
    if product.standard_cost:
        return Decimal(product.standard_cost), "standard cost (entered, not measured)"
    return None, "missing"


def net_price(db: Session, org_id: uuid.UUID, product: Product, price: Decimal) -> tuple[Decimal, Decimal]:
    cfg = tax.get_config(db, org_id)
    rate = ZERO
    if cfg.gst_status == "regular":
        r = tax.resolve_rate(db, org_id, product.tax_rate_code, dt.date.today())
        rate = Decimal(r.rate_pct) + Decimal(r.cess_pct or 0) if r else ZERO
    if product.price_includes_tax and rate:
        return price * 100 / (100 + rate), rate
    return price, rate


def daily_history(db: Session, store_id: uuid.UUID, product_id: uuid.UUID, days: int = 365) -> list[tuple]:
    since = utcnow() - dt.timedelta(days=days)
    return list(
        db.execute(
            select(func.date(Sale.sold_at), func.sum(SaleItem.qty), func.sum(SaleItem.qty * SaleItem.unit_price))
            .join(Sale, Sale.id == SaleItem.sale_id)
            .where(
                Sale.store_id == store_id, Sale.status != "voided", Sale.sold_at >= since, SaleItem.product_id == product_id
            )
            .group_by(func.date(Sale.sold_at))
            .order_by(func.date(Sale.sold_at))
        ).tuples()
    )


def estimate_elasticity(rows: list[tuple]) -> dict:
    """Pure: rows of (date, qty, revenue). Returns {'status': 'estimated'|'insufficient_evidence', ...}."""
    data = [(d, float(q), float(r) / float(q)) for d, q, r in rows if q and float(q) > 0]
    if len(data) < 28:
        return {"status": "insufficient_evidence", "reason": "Fewer than 28 selling days."}
    prices = np.array([p for _, _, p in data])
    levels = np.round(prices / np.median(prices), 2)
    distinct = {lv for lv in levels if np.sum(np.abs(levels - lv) < 0.015) >= 14}
    if len(distinct) < 2 or (max(distinct) - min(distinct)) < 0.03:
        return {
            "status": "insufficient_evidence",
            "reason": "Price has not varied enough (need 2+ price levels ≥3% apart, 14+ days each).",
        }
    y = np.log([q for _, q, _ in data])
    x = np.log(prices)
    dows = np.array([d.weekday() for d, _, _ in data])
    X = np.column_stack([np.ones(len(x)), x] + [(dows == k).astype(float) for k in range(1, 7)])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    dof = max(1, len(y) - X.shape[1])
    sigma2 = float(resid @ resid) / dof
    cov = sigma2 * np.linalg.pinv(X.T @ X)
    se = math.sqrt(max(cov[1, 1], 0))
    e = float(beta[1])
    t = e / se if se > 0 else 0.0
    if abs(t) < 2:
        return {
            "status": "insufficient_evidence",
            "estimate": round(e, 3),
            "std_error": round(se, 3),
            "reason": "Estimated effect is not statistically distinguishable from zero (|t| < 2).",
        }
    return {
        "status": "estimated",
        "elasticity": round(e, 3),
        "std_error": round(se, 3),
        "days": len(data),
        "note": "Observational estimate: price changes may coincide with other changes (season, promotions).",
    }


def what_if(
    db: Session,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
    new_price: Decimal,
    baseline_daily_qty: Decimal | None = None,
    horizon_days: int = 30,
) -> dict:
    p = db.scalar(select(Product).where(Product.id == product_id, Product.org_id == org_id))
    if p is None:
        raise NotFound("Product not found")
    if new_price <= 0:
        raise ValidationFailed("New price must be positive")
    cur = Decimal(p.selling_price)
    cost, cost_basis = unit_cost(db, p, store_id)
    if cost is None:
        raise ValidationFailed(
            "No purchase cost or recipe cost recorded for this product; cannot compute contribution", code="cost_missing"
        )
    net_old, rate = net_price(db, org_id, p, cur)
    net_new, _ = net_price(db, org_id, p, new_price)
    rows = daily_history(db, store_id, product_id)
    if baseline_daily_qty is None:
        recent = [float(q) for d, q, _ in rows if d >= (utcnow() - dt.timedelta(days=28)).date()]
        baseline_daily_qty = Decimal(str(sum(recent) / 28)) if recent else ZERO
        base_note = "average units/day over the last 28 days"
    else:
        base_note = "baseline provided by user"
    base_qty = baseline_daily_qty * horizon_days
    c_old, c_new = net_old - cost, net_new - cost
    current_contrib = base_qty * c_old
    el = estimate_elasticity(rows)
    scenarios = []
    elasticities = ([("estimated from your sales", el["elasticity"])] if el["status"] == "estimated" else []) + [
        ("assumption", e) for e in ASSUMED_ELASTICITIES
    ]
    ratio = float(new_price / cur) if cur > 0 else 1.0
    for label, e in elasticities:
        qty = base_qty * Decimal(str(ratio**e)) if cur > 0 else base_qty
        contrib = qty * c_new
        scenarios.append(
            {
                "basis": label,
                "elasticity": e,
                "expected_units": str(q2(qty)),
                "contribution": str(q2(contrib)),
                "change_vs_current": str(q2(contrib - current_contrib)),
            }
        )
    breakeven = None
    if c_new > 0:
        breakeven = q2((c_old / c_new - 1) * 100)  # % volume change at which total contribution is unchanged
    return {
        "product_id": str(p.id),
        "name": p.name,
        "current_price": str(cur),
        "new_price": str(new_price),
        "price_includes_tax": p.price_includes_tax,
        "gst_rate_pct": str(rate),
        "unit_cost": str(q2(cost)),
        "cost_basis": cost_basis,
        "net_price_current": str(q2(net_old)),
        "net_price_new": str(q2(net_new)),
        "unit_contribution_current": str(q2(c_old)),
        "unit_contribution_new": str(q2(c_new)),
        "margin_pct_current": str(q2(c_old / net_old * 100)) if net_old else None,
        "margin_pct_new": str(q2(c_new / net_new * 100)) if net_new else None,
        "horizon_days": horizon_days,
        "baseline_units": str(q2(base_qty)),
        "baseline_basis": base_note,
        "current_contribution": str(q2(current_contrib)),
        "elasticity": el,
        "scenarios": scenarios,
        "breakeven_volume_change_pct": str(breakeven) if breakeven is not None else None,
        "breakeven_explanation": (
            f"Total contribution stays the same if unit sales change by {breakeven}% after the price change."
            if breakeven is not None
            else "At the new price each unit loses money."
        ),
        "competitor_prices": "No verified competitor prices recorded.",
        "is_estimate": True,
        "disclaimer": "Demand response to price is uncertain. Scenarios labelled 'assumption' are not predictions.",
    }


def margin_restoring_price(net_cost: Decimal, target_margin_pct: Decimal, rate: Decimal, includes_tax: bool) -> Decimal:
    """Selling price that yields `target_margin_pct` on net price, rounded up to a whole rupee."""
    net = net_cost / (1 - target_margin_pct / 100)
    gross = net * (100 + rate) / 100 if includes_tax else net
    return Decimal(math.ceil(float(gross)))
