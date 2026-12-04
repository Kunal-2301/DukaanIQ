"""Business risk & opportunity detection. Each detector returns recommendation dicts with evidence; thresholds are
deliberately conservative to avoid alert fatigue (the engine further caps new alerts per run)."""

from __future__ import annotations

import datetime as dt
import statistics
import uuid
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics import service as analytics
from app.core.db import utcnow
from app.core.money import ZERO, q2
from app.expenses.models import Expense, ExpenseCategory
from app.intelligence import pipeline
from app.inventory import service as inventory
from app.inventory.models import StockCount, StockCountItem
from app.organisations.models import Organisation, Store
from app.procurement.models import GoodsReceivedNote, PurchaseOrder
from app.products.models import Product
from app.suppliers import service as suppliers
from app.suppliers.models import Supplier


def _w(org: Organisation, start: dt.date, end: dt.date) -> analytics.Window:
    return analytics.Window(start, end, org.timezone)


def _alert(
    kind: str,
    title: str,
    explanation: str,
    evidence: dict,
    severity: str,
    priority: int,
    fp: str,
    store: Store,
    **kw: Any,
) -> dict:
    return {
        "kind": kind,
        "category": "risk",
        "source": "risk",
        "store_id": store.id,
        "title": title,
        "explanation": explanation,
        "evidence": evidence,
        "assumptions": kw.pop("assumptions", []),
        "impact": kw.pop("impact", {}),
        "proposal": {},
        "severity": severity,
        "priority": priority,
        "confidence": kw.pop("confidence", "medium"),
        "fingerprint": fp,
        "valid_until": utcnow() + dt.timedelta(days=int(kw.pop("valid_days", 7))),
        **kw,
    }


def detect(db: Session, org: Organisation, store: Store, today: dt.date | None = None) -> list[dict]:
    today = today or dt.datetime.now(ZoneInfo(org.timezone)).date()
    out: list[dict] = []
    for fn in (
        declining_revenue,
        margin_reduction,
        unexpected_sales,
        purchase_cost_increases,
        unusual_expenses,
        stock_discrepancies,
        excessive_wastage,
        slow_moving,
        frequent_stockouts,
        supplier_delays,
    ):
        out += fn(db, org, store, today)
    return out


def declining_revenue(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    y = today - dt.timedelta(days=1)
    recent = analytics.pnl(db, org.id, [store.id], _w(org, y - dt.timedelta(days=13), y))
    prior = analytics.pnl(db, org.id, [store.id], _w(org, y - dt.timedelta(days=41), y - dt.timedelta(days=14)))
    r_avg, p_avg = Decimal(recent["net_sales"]) / 14, Decimal(prior["net_sales"]) / 28
    if prior["bills"] < 56 or p_avg <= 0:
        return []
    change = (r_avg - p_avg) / p_avg * 100
    if change > -15:
        return []
    sev = "critical" if change <= -30 else "warning"
    return [
        _alert(
            "declining_revenue",
            f"Sales down {abs(q2(change))}% in the last 2 weeks",
            f"Average daily net sales were ₹{q2(r_avg)} over the last 14 days versus ₹{q2(p_avg)} in the 4 weeks "
            "before. Check for closures, stockouts of popular items, competition or a seasonal dip.",
            {"recent_daily_avg": str(q2(r_avg)), "prior_daily_avg": str(q2(p_avg)), "change_pct": str(q2(change))},
            sev,
            85 if sev == "critical" else 70,
            f"declining_revenue:{store.id}",
            store,
            impact={"lost_net_sales_per_day": str(q2(p_avg - r_avg)), "is_estimate": False},
        )
    ]


def margin_reduction(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    y = today - dt.timedelta(days=1)
    recent = analytics.pnl(db, org.id, [store.id], _w(org, y - dt.timedelta(days=13), y))
    prior = analytics.pnl(db, org.id, [store.id], _w(org, y - dt.timedelta(days=41), y - dt.timedelta(days=14)))
    if not recent["gross_margin_pct"] or not prior["gross_margin_pct"] or prior["bills"] < 56:
        return []
    drop = Decimal(prior["gross_margin_pct"]) - Decimal(recent["gross_margin_pct"])
    if drop < 3:
        return []
    return [
        _alert(
            "margin_reduction",
            f"Gross margin fell {q2(drop)} points",
            f"Gross margin was {recent['gross_margin_pct']}% in the last 14 days versus {prior['gross_margin_pct']}% "
            "before. Usual causes: purchase cost increases not passed on, more discounts, or a shift towards "
            "low-margin items. See Profit > Products.",
            {
                "recent_margin_pct": recent["gross_margin_pct"],
                "prior_margin_pct": prior["gross_margin_pct"],
                "recent_discounts": recent["discounts"],
            },
            "warning",
            72,
            f"margin_reduction:{store.id}",
            store,
        )
    ]


def unexpected_sales(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    y = today - dt.timedelta(days=1)
    run = pipeline.latest_run(db, org.id, store.id)
    if run is None or run.origin_date >= y:
        return []
    pred = next((p for p in pipeline.predictions(db, run, "net_sales") if p.forecast_date == y), None)
    if pred is None or pred.lower is None or pred.upper is None:
        return []
    actual = Decimal(analytics.pnl(db, org.id, [store.id], _w(org, y, y))["net_sales"])
    if Decimal(pred.lower) <= actual <= Decimal(pred.upper):
        return []
    direction = "lower" if actual < Decimal(pred.lower) else "higher"
    return [
        _alert(
            "unexpected_sales",
            f"Yesterday's sales were {direction} than expected",
            f"Net sales were ₹{q2(actual)} against a forecast of ₹{q2(Decimal(pred.predicted))} (80% range "
            f"₹{q2(Decimal(pred.lower))}–₹{q2(Decimal(pred.upper))}).",
            {"actual": str(q2(actual)), "forecast": str(q2(Decimal(pred.predicted))), "date": y.isoformat()},
            "info" if direction == "higher" else "warning",
            50,
            f"unexpected_sales:{store.id}:{y}",
            store,
            valid_days=3,
        )
    ]


def purchase_cost_increases(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    rows = suppliers.price_increases(db, org.id, days=14, min_pct=Decimal(8))
    return [
        _alert(
            "purchase_cost_increase",
            f"{r['product_name']} cost up {r['change_pct']}% from {r['supplier_name']}",
            f"Price per unit went from ₹{r['previous']} ({r['previous_on']}) to ₹{r['current']} ({r['current_on']}). "
            "Compare other suppliers or review the selling price.",
            r,
            "warning",
            60,
            f"cost_increase:{r['supplier_id']}:{r['product_id']}:{r['current_on']}",
            store,
            entity_type="product",
            entity_id=uuid.UUID(r["product_id"]),
            confidence="high",
        )
        for r in rows[:5]
    ]


def unusual_expenses(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    out = []
    recent = db.execute(
        select(Expense, ExpenseCategory)
        .join(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
        .where(Expense.org_id == org.id, Expense.status == "active", Expense.expense_date >= today - dt.timedelta(days=14))
    ).all()
    for e, c in recent:
        hist = [
            Decimal(a)
            for a in db.scalars(
                select(Expense.amount).where(
                    Expense.org_id == org.id,
                    Expense.category_id == c.id,
                    Expense.status == "active",
                    Expense.id != e.id,
                    Expense.expense_date >= today - dt.timedelta(days=180),
                    Expense.expense_date < e.expense_date,
                )
            )
        ]
        if len(hist) < 3:
            continue
        med = Decimal(statistics.median(hist))
        if med > 0 and Decimal(e.amount) > 2 * med:
            out.append(
                _alert(
                    "unusual_expense",
                    f"{c.name} expense of ₹{q2(Decimal(e.amount))} is unusually high",
                    f"It is {q2(Decimal(e.amount) / med)}× the usual {c.name.lower()} amount (median ₹{q2(med)} "
                    "over 6 months). Check the bill for errors or a rate change.",
                    {"expense_id": str(e.id), "amount": str(e.amount), "median": str(q2(med)), "history_count": len(hist)},
                    "warning",
                    55,
                    f"unusual_expense:{e.id}",
                    store,
                    entity_type="expense",
                    entity_id=e.id,
                    confidence="high",
                    valid_days=14,
                )
            )
    return out


def stock_discrepancies(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    rows = db.execute(
        select(StockCountItem.product_id, Product.name, func.count(), func.sum(StockCountItem.variance_value))
        .join(StockCount, StockCount.id == StockCountItem.count_id)
        .join(Product, Product.id == StockCountItem.product_id)
        .where(
            StockCount.store_id == store.id,
            StockCount.status == "posted",
            StockCount.posted_at >= utcnow() - dt.timedelta(days=90),
            StockCountItem.variance_value < 0,
        )
        .group_by(StockCountItem.product_id, Product.name)
        .having(func.count() >= 2)
    ).all()
    return [
        _alert(
            "stock_discrepancy",
            f"{name}: stock short in {n} counts",
            f"Physical counts found less stock than the system {n} times in 90 days (₹{q2(abs(Decimal(v or 0)))} "
            "total). Possible unrecorded wastage, wrong recipe quantities, or theft.",
            {"product_id": str(pid), "counts": n, "variance_value": str(q2(Decimal(v or 0)))},
            "warning",
            65,
            f"stock_discrepancy:{pid}",
            store,
            entity_type="product",
            entity_id=pid,
            confidence="high",
        )
        for pid, name, n, v in rows
    ]


def excessive_wastage(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    y = today - dt.timedelta(days=1)
    p = analytics.pnl(db, org.id, [store.id], _w(org, y - dt.timedelta(days=13), y))
    cogs, waste = Decimal(p["cogs"]), Decimal(p["wastage"])
    limit = Decimal("0.05") if org.business_type in ("qsr", "restaurant") else Decimal("0.02")
    if cogs <= 0 or waste <= cogs * limit or waste < 200:
        return []
    return [
        _alert(
            "excessive_wastage",
            f"Wastage is {q2(waste / cogs * 100)}% of cost of goods",
            f"₹{q2(waste)} was wasted in the last 14 days against ₹{q2(cogs)} of goods sold. Review prep "
            "quantities, storage and expiry rotation (FEFO).",
            {"wastage": str(q2(waste)), "cogs": str(q2(cogs))},
            "warning",
            62,
            f"excessive_wastage:{store.id}",
            store,
            impact={"wastage_per_month_estimate": str(q2(waste / 14 * 30)), "is_estimate": True},
        )
    ]


def slow_moving(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    rows = inventory.dead_stock(db, store, 45)
    total = sum((r.value for r in rows), ZERO)
    if total < 1000:
        return []
    return [
        _alert(
            "slow_moving_stock",
            f"₹{q2(total)} of stock has not sold in 45 days",
            f"{len(rows)} items have not sold for 45+ days. See Inventory > Dead stock for clearance options.",
            {
                "items": len(rows),
                "value": str(q2(total)),
                "top": [{"name": r.name, "value": str(r.value)} for r in sorted(rows, key=lambda r: -r.value)[:5]],
            },
            "info",
            40,
            f"slow_moving:{store.id}",
            store,
            confidence="high",
            valid_days=14,
        )
    ]


def frequent_stockouts(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    y = today - dt.timedelta(days=1)
    panel, _ = pipeline.load_product_panel(db, store, y - dt.timedelta(days=27), y, org.timezone)
    if panel.empty:
        return []
    counts = panel[panel["stockout"]].groupby("series").size()
    out = []
    for pid, n in counts[counts >= 3].sort_values(ascending=False).head(5).items():
        prod = db.get(Product, uuid.UUID(pid))
        if prod is None:
            continue
        out.append(
            _alert(
                "frequent_stockout",
                f"{prod.name} ran out on {n} days in 4 weeks",
                "Each stockout day is lost sales. Raise the reorder point or safety stock, or order earlier.",
                {"product_id": pid, "stockout_days": int(n)},
                "warning",
                68,
                f"stockout:{pid}",
                store,
                entity_type="product",
                entity_id=prod.id,
                confidence="high",
            )
        )
    return out


def supplier_delays(db: Session, org: Organisation, store: Store, today: dt.date) -> list[dict]:
    rows = db.execute(
        select(Supplier.id, Supplier.name, PurchaseOrder.expected_date, GoodsReceivedNote.received_at)
        .join(PurchaseOrder, PurchaseOrder.supplier_id == Supplier.id)
        .join(GoodsReceivedNote, GoodsReceivedNote.po_id == PurchaseOrder.id)
        .where(
            PurchaseOrder.store_id == store.id,
            PurchaseOrder.expected_date.is_not(None),
            GoodsReceivedNote.received_at >= utcnow() - dt.timedelta(days=60),
        )
    ).all()
    late: dict = {}
    for sid, name, exp, rec in rows:
        if exp is None:
            continue
        delay = (rec.astimezone(ZoneInfo(org.timezone)).date() - exp).days
        if delay > 0:
            late.setdefault((sid, name), []).append(delay)
    return [
        _alert(
            "supplier_delay",
            f"{name} delivered late {len(d)} times in 60 days",
            f"Average delay {q2(Decimal(sum(d)) / len(d))} days. Plan with a longer lead time or a backup supplier.",
            {"supplier_id": str(sid), "late_deliveries": len(d), "avg_delay_days": str(q2(Decimal(sum(d)) / len(d)))},
            "info",
            45,
            f"supplier_delay:{sid}",
            store,
            entity_type="supplier",
            entity_id=sid,
            confidence="high",
        )
        for (sid, name), d in late.items()
        if len(d) >= 2
    ]
