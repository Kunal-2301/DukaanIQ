"""Smart replenishment: inventory-aware reorder suggestions with a written explanation per item.

  order_up_to = demand over (lead time + review period) + safety stock
  suggested   = order_up_to - on hand - open purchase orders        (never negative)
  then: round up to supplier MOQ / pack size; cap by shelf life (sell before expiry) and max stock; allocate a
  purchasing budget by urgency (lowest days of cover first).
Demand comes from the latest forecast (recipe-exploded for ingredients); without a forecast it falls back to the
last 28 days' average, and says so.
"""

from __future__ import annotations

import datetime as dt
import math
import uuid
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.money import ZERO, q2, q4
from app.intelligence import pipeline
from app.inventory.models import StockLevel
from app.organisations.models import OrgBudget
from app.procurement.models import PurchaseOrder, PurchaseOrderItem
from app.products.models import Product
from app.recipes import service as recipes
from app.sales.models import Sale, SaleItem
from app.suppliers.models import Supplier, SupplierProduct

Z_SERVICE = {0.90: 1.28, 0.95: 1.65, 0.98: 2.05}


@dataclass
class Demand:
    daily: list[float]
    method: str
    confidence: str
    sigma_daily: float


@dataclass
class Suggestion:
    product_id: uuid.UUID
    name: str
    unit_code: str
    on_hand: Decimal
    on_order: Decimal
    avg_daily_demand: Decimal
    days_of_cover: Decimal | None
    lead_time_days: int
    review_days: int
    demand_lead_review: Decimal
    safety_stock: Decimal
    raw_qty: Decimal
    suggested_qty: Decimal
    supplier_id: uuid.UUID | None
    supplier_name: str | None
    unit_price: Decimal | None
    est_cost: Decimal | None
    urgency: str  # order_now | order_soon | ok
    demand_method: str
    confidence: str
    explanation: list[str] = field(default_factory=list)
    budget_status: str = "within_budget"


def _history_demand(db: Session, store_id: uuid.UUID, days: int = 28) -> dict[uuid.UUID, Demand]:
    """Fallback: average and std of daily units sold over the last `days` days (direct sales + recipe usage)."""
    since = utcnow() - dt.timedelta(days=days)
    out: dict[uuid.UUID, list[float]] = {}
    rows = db.execute(
        select(SaleItem.product_id, func.date(Sale.sold_at), func.sum(SaleItem.qty))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(Sale.store_id == store_id, Sale.status != "voided", Sale.sold_at >= since)
        .group_by(SaleItem.product_id, func.date(Sale.sold_at))
    ).all()
    per: dict[uuid.UUID, dict[dt.date, float]] = {}
    for pid, d, q in rows:
        per.setdefault(pid, {})[d] = float(q)
    for pid, m in per.items():
        out[pid] = [m.get((utcnow() - dt.timedelta(days=i)).date(), 0.0) for i in range(days)]
    res = {}
    for pid, series in out.items():
        mean = sum(series) / len(series)
        var = sum((x - mean) ** 2 for x in series) / max(1, len(series) - 1)
        res[pid] = Demand([mean] * 60, f"average of last {days} days", "low", math.sqrt(var))
    return res


def _explode(db: Session, demand: dict[uuid.UUID, Demand]) -> dict[uuid.UUID, Demand]:
    """Add ingredient demand implied by menu-item demand through active recipes."""
    out = dict(demand)
    for pid, d in list(demand.items()):
        prod = db.get(Product, pid)
        if prod is None or prod.product_type != "menu_item":
            continue
        recipe = recipes.active_recipe(db, pid)
        if recipe is None:
            continue
        for req in recipes.requirements(db, recipe, Decimal(1)):
            per_portion = float(req.qty)
            ing = out.get(req.ingredient.id)
            daily = [x * per_portion for x in d.daily]
            sigma = d.sigma_daily * per_portion
            if ing is None or ing.method.startswith("recipe"):
                base = ing.daily if ing else [0.0] * len(daily)
                n = max(len(base), len(daily))
                merged = [(base[i] if i < len(base) else 0.0) + (daily[i] if i < len(daily) else 0.0) for i in range(n)]
                out[req.ingredient.id] = Demand(
                    merged,
                    f"recipe usage from {d.method}",
                    d.confidence,
                    math.sqrt((ing.sigma_daily if ing else 0.0) ** 2 + sigma**2),
                )
    return out


def _forecast_demand(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> tuple[dict[uuid.UUID, Demand], str | None]:
    run = pipeline.latest_run(db, org_id, store_id)
    if run is None:
        return {}, None
    out: dict[uuid.UUID, Demand] = {}
    by: dict[uuid.UUID, list] = {}
    for p in pipeline.predictions(db, run, "product_qty"):
        if p.product_id and p.forecast_date > utcnow().date() - dt.timedelta(days=1):
            by.setdefault(p.product_id, []).append(p)
    for pid, preds in by.items():
        daily = [float(p.predicted) for p in preds]
        widths = [(float(p.upper) - float(p.lower)) / 2.56 for p in preds if p.upper is not None and p.lower is not None]
        sigma = sum(widths) / len(widths) if widths else (sum(daily) / len(daily)) * 0.5
        out[pid] = Demand(daily, f"forecast ({preds[0].method})", preds[0].confidence, sigma)
    return out, str(run.id)


def open_po_qty(db: Session, store_id: uuid.UUID) -> dict[uuid.UUID, Decimal]:
    rows = db.execute(
        select(
            PurchaseOrderItem.product_id,
            func.sum((PurchaseOrderItem.qty_ordered - PurchaseOrderItem.qty_received) * PurchaseOrderItem.factor_to_stock),
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.po_id)
        .where(
            PurchaseOrder.store_id == store_id,
            PurchaseOrder.status.in_(["pending_approval", "approved", "partially_received"]),
        )
        .group_by(PurchaseOrderItem.product_id)
    ).all()
    return {pid: Decimal(q) for pid, q in rows if q and q > 0}


def saved_budget(db: Session, org_id: uuid.UUID, store_id: uuid.UUID, review_days: int) -> tuple[Decimal | None, str | None]:
    """The owner's saved purchasing budget for one review period: the branch's own budget beats the business-wide one,
    weekly beats monthly. Scaled to the period (weekly x days/7, monthly x days/30)."""
    rows = db.scalars(
        select(OrgBudget).where(
            OrgBudget.org_id == org_id,
            OrgBudget.kind.in_(("purchasing_weekly", "purchasing_monthly")),
            or_(OrgBudget.store_id == store_id, OrgBudget.store_id.is_(None)),
        )
    ).all()
    if not rows:
        return None, None
    b = min(rows, key=lambda r: (r.store_id is None, r.kind != "purchasing_weekly"))
    per = 7 if b.kind == "purchasing_weekly" else 30
    return q2(Decimal(b.amount) * review_days / per), b.kind


def suggest(
    db: Session,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    *,
    review_days: int = 7,
    service_level: float = 0.95,
    budget: Decimal | None = None,
    use_saved_budget: bool = True,
    only_needed: bool = True,
) -> dict:
    budget_source = "given" if budget is not None else None
    if budget is None and use_saved_budget:
        budget, budget_source = saved_budget(db, org_id, store_id, review_days)
    z = Z_SERVICE.get(service_level, 1.65)
    fdem, run_id = _forecast_demand(db, org_id, store_id)
    hdem = _history_demand(db, store_id)
    demand = _explode(db, {**hdem, **fdem})
    levels = {lv.product_id: lv for lv in db.scalars(select(StockLevel).where(StockLevel.store_id == store_id))}
    on_order = open_po_qty(db, store_id)
    products = db.scalars(
        select(Product).where(Product.org_id == org_id, Product.track_inventory.is_(True), Product.status == "active")
    ).all()
    sp_rows = db.execute(
        select(SupplierProduct, Supplier)
        .join(Supplier, Supplier.id == SupplierProduct.supplier_id)
        .where(SupplierProduct.org_id == org_id)
    ).all()
    sup_by_product: dict[uuid.UUID, list[tuple[SupplierProduct, Supplier]]] = {}
    for sp_row, sup_row in sp_rows:
        sup_by_product.setdefault(sp_row.product_id, []).append((sp_row, sup_row))
    suggestions: list[Suggestion] = []
    for p in products:
        d = demand.get(p.id)
        lv = levels.get(p.id)
        on_hand = Decimal(lv.qty_on_hand) if lv else ZERO
        if d is None or sum(d.daily) <= 0:
            if p.reorder_point is not None and on_hand <= Decimal(p.reorder_point):
                d = Demand([0.0] * 30, "no recent demand; reorder point reached", "low", 0.0)
            else:
                continue
        opts = sup_by_product.get(p.id, [])
        chosen = (
            next((o for o in opts if o[1].id == p.preferred_supplier_id), None)
            or next((o for o in opts if o[0].is_preferred), None)
            or (opts[0] if opts else None)
        )
        sp: SupplierProduct | None = chosen[0] if chosen else None
        sup: Supplier | None = chosen[1] if chosen else None
        lead = int((sp.lead_time_days if sp and sp.lead_time_days is not None else sup.lead_time_days if sup else 2) or 1)
        horizon = lead + review_days
        daily = d.daily + [d.daily[-1] if d.daily else 0.0] * max(0, horizon - len(d.daily))
        dlr = Decimal(str(sum(daily[:horizon])))
        avg = Decimal(str(sum(daily[:horizon]) / horizon))
        safety = Decimal(str(z * d.sigma_daily * math.sqrt(lead)))
        if p.safety_stock is not None and Decimal(p.safety_stock) > safety:
            safety = Decimal(p.safety_stock)  # owner-set minimum
        oo = on_order.get(p.id, ZERO)
        raw = dlr + safety - max(on_hand, ZERO) - oo
        expl = [
            f"Expected demand over lead time ({lead} d) + review period ({review_days} d): {q2(dlr)} {p.unit_code} "
            f"from {d.method} (confidence {d.confidence}).",
            f"Safety stock {q2(safety)} {p.unit_code} for a {int(service_level * 100)}% service level.",
            f"On hand {q2(on_hand)}{' (negative stock treated as 0)' if on_hand < 0 else ''}, already on order {q2(oo)}.",
        ]
        qty = max(raw, ZERO)
        if p.reorder_point is not None and on_hand <= Decimal(p.reorder_point) and qty == 0 and oo == 0:
            qty = max(Decimal(p.reorder_point) + safety - max(on_hand, ZERO), ZERO)
            expl.append(f"Reorder point {p.reorder_point} reached: ordering back up to reorder point + safety stock.")
        if qty > 0 and p.shelf_life_days and avg > 0:
            cap = avg * Decimal(p.shelf_life_days) * Decimal("0.8") - max(on_hand, ZERO)
            if qty > cap:
                qty = max(cap, ZERO)
                expl.append(f"Capped at {q2(qty)} so stock can sell within its {p.shelf_life_days}-day shelf life.")
        if qty > 0 and p.max_stock is not None and max(on_hand, ZERO) + oo + qty > Decimal(p.max_stock):
            qty = max(Decimal(p.max_stock) - max(on_hand, ZERO) - oo, ZERO)
            expl.append(f"Capped by maximum stock / storage capacity {p.max_stock}.")
        unit_price = None
        if qty > 0 and sp is not None:
            pack = Decimal(sp.units_per_purchase_unit or 1)
            packs = (qty / pack).to_integral_value(rounding=ROUND_CEILING)
            packs = max(packs, Decimal(sp.moq or 1))
            if packs * pack != qty:
                expl.append(f"Rounded to {packs} × {sp.purchase_unit_code} ({pack} {p.unit_code} each, MOQ {sp.moq}).")
            qty = packs * pack
            unit_price = Decimal(sp.last_price) / pack if sp.last_price else None
        if unit_price is None and lv and lv.avg_cost:
            unit_price = Decimal(lv.avg_cost)
        cover = q2(max(on_hand, ZERO) / avg) if avg > 0 else None
        urgency = (
            "order_now"
            if cover is not None and cover <= lead
            else "order_soon"
            if cover is not None and cover <= lead + 3
            else "ok"
        )
        if only_needed and qty <= 0:
            continue
        suggestions.append(
            Suggestion(
                product_id=p.id,
                name=p.name,
                unit_code=p.unit_code,
                on_hand=q4(on_hand),
                on_order=q4(oo),
                avg_daily_demand=q4(avg),
                days_of_cover=cover,
                lead_time_days=lead,
                review_days=review_days,
                demand_lead_review=q4(dlr),
                safety_stock=q4(safety),
                raw_qty=q4(raw),
                suggested_qty=q4(qty),
                supplier_id=sup.id if sup else None,
                supplier_name=sup.name if sup else None,
                unit_price=q4(unit_price) if unit_price is not None else None,
                est_cost=q2(unit_price * qty) if unit_price is not None else None,
                urgency=urgency,
                demand_method=d.method,
                confidence=d.confidence,
                explanation=expl,
            )
        )
    rank = {"order_now": 0, "order_soon": 1, "ok": 2}
    suggestions.sort(key=lambda s: (rank[s.urgency], s.days_of_cover if s.days_of_cover is not None else Decimal(0)))
    if budget is not None:
        left = budget
        for sg in suggestions:
            cost = sg.est_cost or ZERO
            if cost <= left:
                left -= cost
            else:
                sg.budget_status = "deferred_budget"
                sg.explanation.append("Deferred: purchasing budget used by more urgent items.")
    return {
        "forecast_run_id": run_id,
        "service_level": service_level,
        "review_days": review_days,
        "budget": str(budget) if budget is not None else None,
        "budget_source": budget_source,
        "total_cost": str(q2(sum((s.est_cost or ZERO for s in suggestions if s.budget_status == "within_budget"), ZERO))),
        "items": suggestions,
        "note": None
        if run_id
        else "No forecast run yet: demand is the recent average. Run a forecast for better suggestions.",
    }


def serialise(s: Suggestion) -> dict:
    out = {}
    for k, v in s.__dict__.items():
        out[k] = str(v) if isinstance(v, Decimal | uuid.UUID) else v
    return out
