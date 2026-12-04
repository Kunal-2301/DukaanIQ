"""Offer & promotion suggestions with explicit economics. Rule-based and data-driven; every number that depends on
customer response is a labelled assumption with a break-even, not a prediction.

  bundle      : from basket rules with lift >= 1.2 and known margins
  clearance   : stock that will expire before forecast demand can sell it, or dead stock
  happy_hour  : consistently weak hours for food businesses (needs 8+ weeks of data)
"""

from __future__ import annotations

import datetime as dt
import math
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics import service as analytics
from app.core.db import utcnow
from app.core.money import ZERO, q2
from app.intelligence import basket, pipeline
from app.inventory import service as inventory
from app.inventory.models import InventoryBatch
from app.organisations.models import Organisation, Store
from app.products.models import Product
from app.sales.models import Sale

UPLIFT_SCENARIOS = [0.10, 0.25]


def bundle_offers(db: Session, org: Organisation, store: Store, rules: list[dict] | None = None) -> list[dict]:
    rules = rules if rules is not None else basket.analyse(db, org.id, store.id, org.timezone, persist=False)["rules"]
    out = []
    seen: set[frozenset] = set()
    for r in rules:
        items = frozenset(r["antecedent"] + r["consequent"])
        if items in seen or len(items) != 2 or r["lift"] < 1.2 or r["count"] < 10 or r["combined_unit_margin"] is None:
            continue
        seen.add(items)
        prods = [db.get(Product, uuid.UUID(i)) for i in sorted(items)]
        if any(p is None for p in prods):
            continue
        price = sum((Decimal(p.selling_price) for p in prods), ZERO)  # type: ignore[union-attr]
        margin = Decimal(r["combined_unit_margin"])
        if price <= 0 or margin <= 0:
            continue
        discount = min(q2(price * Decimal("0.05")), q2(margin * Decimal("0.4")))  # ≤5% of price, ≤40% of margin
        if discount < 1:
            continue
        pairs_month = Decimal(r["count"]) / 90 * 30
        margin_after = margin - discount
        cannibal = q2(pairs_month * discount)  # buyers who already buy both now get the discount
        breakeven_extra = math.ceil(float(cannibal / margin_after)) if margin_after > 0 else None
        scen = []
        for u in UPLIFT_SCENARIOS:
            extra = pairs_month * Decimal(str(u))
            incr = extra * margin_after - cannibal
            cost = (pairs_month + extra) * discount
            scen.append(
                {
                    "assumed_uplift_pct": int(u * 100),
                    "additional_pairs": str(q2(extra)),
                    "discount_cost": str(q2(cost)),
                    "incremental_contribution": str(q2(incr)),
                    "roi": str(q2(incr / cost)) if cost > 0 else None,
                }
            )
        names = " + ".join(p.name for p in prods)  # type: ignore[union-attr]
        be_pct = q2(Decimal(breakeven_extra) / pairs_month * 100) if breakeven_extra and pairs_month > 0 else None
        if be_pct is None or be_pct > 40:
            continue  # would need an implausible response to pay off: don't recommend
        out.append(
            {
                "kind": "bundle",
                "category": "opportunity",
                "source": "offers",
                "store_id": store.id,
                "title": f"Combo: {names} for ₹{q2(price - discount)} (save ₹{discount})",
                "explanation": (
                    f"{names} are bought together {r['count']} times in 90 days ({q2(Decimal(r['lift']))}× more "
                    f"often than chance). The combo costs about ₹{cannibal}/month in discounts to customers who "
                    f"already buy both, so it pays off only if it brings at least {breakeven_extra} extra combo "
                    f"orders a month (+{be_pct}%)."
                ),
                "evidence": {
                    "support": r["support"],
                    "confidence": r["confidence"],
                    "lift": r["lift"],
                    "count": r["count"],
                    "avg_basket_value": r["avg_basket_value"],
                    "combined_unit_margin": str(margin),
                },
                "assumptions": [
                    "Additional orders from the combo are unknown; scenarios assume +10% and +25%.",
                    "Margins use current costs.",
                    "Association does not prove one item drives the other.",
                ],
                "impact": {
                    "baseline_pairs_per_month": str(q2(pairs_month)),
                    "discount_per_combo": str(discount),
                    "cannibalisation_cost_per_month": str(cannibal),
                    "breakeven_extra_orders": breakeven_extra,
                    "breakeven_uplift_pct": str(be_pct),
                    "scenarios": scen,
                    "is_estimate": True,
                },
                "proposal": {
                    "name": f"Combo {names}",
                    "promotion_kind": "combo",
                    "rules": {
                        "product_ids": sorted(items),
                        "combo_price": str(q2(price - discount)),
                        "discount": str(discount),
                    },
                },
                "priority": 45,
                "severity": "info",
                "confidence": "low",
                "fingerprint": f"bundle:{store.id}:{'|'.join(sorted(items))}",
                "valid_until": utcnow() + dt.timedelta(days=30),
            }
        )
        if len(out) >= 3:
            break
    return out


def clearance_offers(db: Session, org: Organisation, store: Store) -> list[dict]:
    out = []
    run = pipeline.latest_run(db, org.id, store.id)
    demand = pipeline.product_demand(db, run, 14) if run else {}
    soon = dt.date.today() + dt.timedelta(days=7)
    batches = db.execute(
        select(InventoryBatch, Product)
        .join(Product, Product.id == InventoryBatch.product_id)
        .where(
            InventoryBatch.store_id == store.id,
            InventoryBatch.qty_remaining > 0,
            InventoryBatch.expiry_date.is_not(None),
            InventoryBatch.expiry_date <= soon,
            InventoryBatch.expiry_date >= dt.date.today(),
        )
    ).all()
    for b, p in batches:
        expiry = b.expiry_date
        if expiry is None:
            continue
        days_left = (expiry - dt.date.today()).days + 1
        d = demand.get(p.id)
        exp_sales = (d["qty"] / 14 * days_left) if d else None
        excess = Decimal(b.qty_remaining) - (exp_sales or ZERO)
        if excess <= 0:
            continue
        price, cost = Decimal(p.selling_price), Decimal(b.unit_cost)
        max_disc_pct = min(Decimal(30), q2((price - cost) / price * 100)) if price > cost else Decimal(10)
        at_risk = q2(excess * cost)
        if at_risk < 100:
            continue
        out.append(
            {
                "kind": "clearance",
                "category": "opportunity",
                "source": "offers",
                "store_id": store.id,
                "entity_type": "product",
                "entity_id": p.id,
                "title": f"Clear {q2(excess)} {p.unit_code} of {p.name} before it expires on {b.expiry_date}",
                "explanation": (
                    f"Batch {b.batch_no or ''} has {b.qty_remaining} {p.unit_code} expiring in {days_left} day(s); "
                    + (
                        f"forecast sales until then are about {q2(exp_sales)}. "
                        if exp_sales is not None
                        else "no forecast is available. "
                    )
                    + f"₹{at_risk} of stock (at cost) is at risk of being written off. A discount of up to "
                    f"{max_disc_pct}% still recovers at least the purchase cost."
                ),
                "evidence": {
                    "batch_id": str(b.id),
                    "expiry_date": expiry.isoformat(),
                    "qty": str(b.qty_remaining),
                    "forecast_until_expiry": str(q2(exp_sales)) if exp_sales is not None else None,
                },
                "assumptions": ["Discounted units would otherwise not sell before expiry."],
                "impact": {"value_at_risk": str(at_risk), "max_discount_pct": str(max_disc_pct), "is_estimate": True},
                "proposal": {
                    "name": f"Clearance {p.name}",
                    "promotion_kind": "clearance",
                    "rules": {"product_ids": [str(p.id)], "discount_pct": str(max_disc_pct), "batch_id": str(b.id)},
                },
                "priority": 70 if days_left <= 3 else 55,
                "severity": "warning",
                "confidence": "medium",
                "fingerprint": f"clearance:{b.id}",
                "valid_until": dt.datetime.combine(expiry, dt.time.max, dt.UTC),
            }
        )
    dead = inventory.dead_stock(db, store, 60)
    for r in sorted(dead, key=lambda r: -r.value)[:3]:
        if r.value < 500:
            continue
        out.append(
            {
                "kind": "clearance",
                "category": "opportunity",
                "source": "offers",
                "store_id": store.id,
                "entity_type": "product",
                "entity_id": r.product_id,
                "title": f"{r.name}: ₹{q2(r.value)} of stock has not sold in 60 days",
                "explanation": "Slow-moving stock ties up cash and shelf space. Consider a discount, a bundle with a "
                "popular item, or returning it to the supplier.",
                "evidence": {
                    "qty_on_hand": str(r.qty_on_hand),
                    "value": str(r.value),
                    "last_sale_at": r.last_sale_at.isoformat() if r.last_sale_at else None,
                },
                "assumptions": [],
                "impact": {"value_tied_up": str(q2(r.value)), "is_estimate": False},
                "proposal": {
                    "name": f"Clearance {r.name}",
                    "promotion_kind": "clearance",
                    "rules": {"product_ids": [str(r.product_id)], "discount_pct": "15"},
                },
                "priority": 35,
                "severity": "info",
                "confidence": "high",
                "fingerprint": f"dead:{r.product_id}",
                "valid_until": utcnow() + dt.timedelta(days=30),
            }
        )
    return out


def happy_hour_offers(db: Session, org: Organisation, store: Store) -> list[dict]:
    if org.business_type not in ("qsr", "restaurant"):
        return []
    tz = org.timezone
    today = dt.datetime.now().date()
    w = analytics.Window(today - dt.timedelta(days=56), today - dt.timedelta(days=1), tz)
    first = db.scalar(select(func.min(Sale.sold_at)).where(Sale.store_id == store.id))
    if first is None or (utcnow() - first).days < 56:
        return []
    pattern = analytics.hourly_pattern(db, org.id, [store.id], w)
    by_dow: dict[int, list[dict]] = {}
    for r in pattern:
        by_dow.setdefault(r["weekday"], []).append(r)
    weak: dict[int, list[int]] = {}
    for dow, rows in by_dow.items():
        vals = [Decimal(r["avg_net_sales"]) for r in rows]
        mean = sum(vals, ZERO) / len(vals)
        for r in rows:
            if Decimal(r["avg_net_sales"]) < mean * Decimal("0.4") and Decimal(r["avg_bills"]) >= 1:
                weak.setdefault(r["hour"], []).append(dow)
    hours = sorted(h for h, d in weak.items() if len(d) >= 4)  # weak on 4+ weekdays: a structural lull
    if not hours:
        return []
    start, end = hours[0], hours[0] + 1
    while end in hours:
        end += 1
    return [
        {
            "kind": "happy_hour",
            "category": "opportunity",
            "source": "offers",
            "store_id": store.id,
            "title": f"Low-demand period {start}:00–{end}:00 — consider a happy-hour offer",
            "explanation": (
                f"Over the last 8 weeks, sales between {start}:00 and {end}:00 were under 40% of the average "
                f"hour on most weekdays. A time-limited offer may bring in customers when staff and kitchen "
                f"capacity are idle. Its effect is unknown until tried: start small and compare with these weeks."
            ),
            "evidence": {"weak_hours": hours, "weekdays": sorted({d for h in hours for d in weak[h]})},
            "assumptions": [
                "Fixed costs (rent, staff) are already paid during these hours.",
                "Any discount applies only inside the time window.",
            ],
            "impact": {"is_estimate": True, "note": "Not estimated: no past experiment to learn from."},
            "proposal": {
                "name": f"Happy hour {start}-{end}",
                "promotion_kind": "happy_hour",
                "start_hour": start,
                "end_hour": end,
                "rules": {"discount_pct": "10"},
            },
            "priority": 25,
            "severity": "info",
            "confidence": "low",
            "fingerprint": f"happy_hour:{store.id}:{start}-{end}",
            "valid_until": utcnow() + dt.timedelta(days=30),
        }
    ]
