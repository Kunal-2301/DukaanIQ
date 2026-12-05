"""Report rows for forecasts (forecast vs what actually happened) and recommendation impact (what was suggested,
what the owner did, and what the recorded figures show afterwards). Estimates and recorded figures are kept in
separate columns, and owner acceptance is never counted as proof that a suggestion worked."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, q2
from app.intelligence import recommendations as recs
from app.intelligence.models import ForecastPrediction, ForecastRun, Recommendation, RecommendationFeedback
from app.organisations.models import Store
from app.procurement.models import GoodsReceivedNote, PurchaseOrder
from app.products.models import Category, Product
from app.promotions import service as promotions
from app.promotions.models import Promotion
from app.sales.models import Sale, SaleItem

APPLICABLE = ("reorder", "price_change", "bundle", "clearance", "happy_hour")
KIND_LABEL = {
    "reorder": "Reorder",
    "price_change": "Price change",
    "bundle": "Combo offer",
    "clearance": "Clearance offer",
    "happy_hour": "Happy hour",
}
STATUS_LABEL = {
    "new": "New",
    "viewed": "Seen",
    "accepted": "Accepted, not applied",
    "rejected": "Rejected",
    "snoozed": "Later",
    "applied": "Applied",
    "expired": "Expired",
    "resolved": "Marked done",
}


@dataclass
class Accuracy:
    """Error totals over days that are over and had a forecast."""

    days: int = 0
    forecast: Decimal = ZERO
    actual: Decimal = ZERO
    abs_error: Decimal = ZERO
    ranged: int = 0  # days with a range
    in_range: int = 0
    stores: set = field(default_factory=set)

    def add(self, f: Decimal, a: Decimal, low: Decimal | None = None, high: Decimal | None = None) -> None:
        self.days += 1
        self.forecast += f
        self.actual += a
        self.abs_error += abs(a - f)
        if low is not None and high is not None:
            self.ranged += 1
            self.in_range += int(low <= a <= high)

    @property
    def wape_pct(self) -> Decimal | None:
        return q2(self.abs_error / self.actual * 100) if self.actual > 0 else None


def _dec(v) -> Decimal:
    return Decimal(str(v)) if v is not None else ZERO


def _runs(db: Session, org_id: uuid.UUID, store_id: uuid.UUID, start: dt.date, end: dt.date) -> dict[uuid.UUID, ForecastRun]:
    """Completed runs made before `end` whose horizon reaches `start`."""
    rows = db.scalars(
        select(ForecastRun).where(
            ForecastRun.org_id == org_id,
            ForecastRun.store_id == store_id,
            ForecastRun.status == "completed",
            ForecastRun.origin_date < end,
        )
    )
    return {r.id: r for r in rows if r.origin_date + dt.timedelta(days=r.horizon_days) >= start}


def latest_predictions(
    db: Session, org_id: uuid.UUID, store_id: uuid.UUID, targets: tuple[str, ...], start: dt.date, end: dt.date
) -> list[tuple[ForecastPrediction, ForecastRun]]:
    """For every (target, product, day) in start..end: the prediction of the most recent completed forecast that was
    made before that day (its data ended the day before or earlier)."""
    runs = _runs(db, org_id, store_id, start, end)
    if not runs:
        return []
    rows = db.execute(
        select(ForecastPrediction)
        .join(ForecastRun, ForecastRun.id == ForecastPrediction.run_id)
        .where(
            ForecastPrediction.run_id.in_(list(runs)),
            ForecastPrediction.target.in_(targets),
            ForecastPrediction.forecast_date >= start,
            ForecastPrediction.forecast_date <= end,
            ForecastRun.origin_date < ForecastPrediction.forecast_date,
        )
        .order_by(
            ForecastPrediction.target,
            ForecastPrediction.product_id,
            ForecastPrediction.forecast_date,
            ForecastRun.origin_date.desc(),
            ForecastRun.started_at.desc(),
        )
        .distinct(ForecastPrediction.target, ForecastPrediction.product_id, ForecastPrediction.forecast_date)
    ).scalars()
    return [(p, runs[p.run_id]) for p in rows]


def _bounds(start: dt.date, end: dt.date, tz: str) -> tuple[dt.datetime, dt.datetime]:
    z = ZoneInfo(tz)
    return dt.datetime.combine(start, dt.time.min, z), dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, z)


def _local_day(col, tz: str):
    return func.date(func.timezone(tz, col))


def daily_actuals(db: Session, store_id: uuid.UUID, start: dt.date, end: dt.date, tz: str) -> dict[dt.date, tuple]:
    """Net sales (taxable value, the forecast's target) and bill count per local day; voided bills excluded."""
    s, e = _bounds(start, end, tz)
    day = _local_day(Sale.sold_at, tz)
    rows = db.execute(
        select(day, func.sum(Sale.taxable_value), func.count())
        .where(Sale.store_id == store_id, Sale.status != "voided", Sale.sold_at >= s, Sale.sold_at < e)
        .group_by(day)
    ).all()
    return {d: (_dec(v), Decimal(n)) for d, v, n in rows}


def _in_range(over: bool, actual: Decimal | None, low: Decimal | None, high: Decimal | None) -> str:
    if not over:
        return "Day not over"
    if actual is None or low is None or high is None:
        return ""
    return "Yes" if low <= actual <= high else "No"


def forecast_vs_actual(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID], start: dt.date, end: dt.date, tz: str, today: dt.date
) -> tuple[list[dict], dict]:
    """One row per store and day that had a forecast: the forecast (estimate, with its range) next to the recorded
    net sales and bills. Days that are not over yet have no actual and are left out of the accuracy figures."""
    rows: list[dict] = []
    acc, bills_acc = Accuracy(), Accuracy()
    synthetic = False
    stores = {s.id: s.name for s in db.scalars(select(Store).where(Store.id.in_(store_ids)))}
    for sid in store_ids:
        by_day: dict[dt.date, dict] = {}
        for p, run in latest_predictions(db, org_id, sid, ("net_sales", "bills"), start, end):
            by_day.setdefault(p.forecast_date, {"run": run})[p.target] = p
        if not by_day:
            continue
        actual = daily_actuals(db, sid, start, min(end, today - dt.timedelta(days=1)), tz) if start < today else {}
        for day in sorted(by_day):
            d = by_day[day]
            run = d["run"]
            net: ForecastPrediction | None = d.get("net_sales")
            bills: ForecastPrediction | None = d.get("bills")
            pick = net or bills
            assert pick is not None  # a day is listed only because one of them exists
            synthetic = synthetic or run.data_source != "real"
            over = day < today
            a_net, a_bills = actual.get(day, (ZERO, ZERO)) if over else (None, None)
            low = _dec(net.lower) if net is not None and net.lower is not None else None
            high = _dec(net.upper) if net is not None and net.upper is not None else None
            row = {
                "date": day.isoformat(),
                "store": stores.get(sid, ""),
                "made_on": run.origin_date.isoformat(),
                "net_forecast": str(q2(_dec(net.predicted))) if net is not None else None,
                "net_low": str(q2(low)) if low is not None else None,
                "net_high": str(q2(high)) if high is not None else None,
                "net_actual": str(q2(a_net)) if a_net is not None else None,
                "net_difference": str(q2(a_net - _dec(net.predicted))) if a_net is not None and net is not None else None,
                "in_range": _in_range(over, a_net, low, high),
                "bills_forecast": str(q2(_dec(bills.predicted))) if bills is not None else None,
                "bills_actual": int(a_bills) if a_bills is not None else None,
                "confidence": pick.confidence,
                "method": pick.method,
                "basis": "Synthetic demo data" if run.data_source != "real" else "Your records",
            }
            rows.append(row)
            if over and net is not None and a_net is not None:
                acc.add(_dec(net.predicted), a_net, low, high)
                acc.stores.add(sid)
            if over and bills is not None and a_bills is not None:
                bills_acc.add(_dec(bills.predicted), a_bills)
    totals = {
        "date": "Total, days that are over",
        "net_forecast": str(q2(acc.forecast)),
        "net_actual": str(q2(acc.actual)),
        "net_difference": str(q2(acc.actual - acc.forecast)),
        "bills_forecast": str(q2(bills_acc.forecast)),
        "bills_actual": int(bills_acc.actual),
    }
    return rows, {"net": acc, "bills": bills_acc, "synthetic": synthetic, "totals": totals}


def product_accuracy(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID], start: dt.date, end: dt.date, tz: str, today: dt.date
) -> tuple[list[dict], dict]:
    """Per store and product, over the days that are over and had a forecast: forecast units against units sold."""
    last = min(end, today - dt.timedelta(days=1))
    rows: list[dict] = []
    total, synthetic = Accuracy(), False
    if last < start:
        return rows, {"acc": total, "synthetic": False}
    stores = {s.id: s.name for s in db.scalars(select(Store).where(Store.id.in_(store_ids)))}
    for sid in store_ids:
        preds = latest_predictions(db, org_id, sid, ("product_qty",), start, last)
        if not preds:
            continue
        s, e = _bounds(start, last, tz)
        day = _local_day(Sale.sold_at, tz)
        sold = {
            (pid, d): _dec(q)
            for pid, d, q in db.execute(
                select(SaleItem.product_id, day, func.sum(SaleItem.qty))
                .join(Sale, Sale.id == SaleItem.sale_id)
                .where(Sale.store_id == sid, Sale.status != "voided", Sale.sold_at >= s, Sale.sold_at < e)
                .group_by(SaleItem.product_id, day)
            ).all()
        }
        per: dict[uuid.UUID, Accuracy] = {}
        for p, run in preds:
            if p.product_id is None:
                continue
            synthetic = synthetic or run.data_source != "real"
            units = sold.get((p.product_id, p.forecast_date), ZERO)
            per.setdefault(p.product_id, Accuracy()).add(_dec(p.predicted), units)
            total.add(_dec(p.predicted), units)
        names = {
            pid: (name, cat, unit)
            for pid, name, cat, unit in db.execute(
                select(Product.id, Product.name, Category.name, Product.unit_code)
                .outerjoin(Category, Category.id == Product.category_id)
                .where(Product.id.in_(list(per)))
            ).all()
        }
        for pid, a in per.items():
            name, cat, unit = names.get(pid, ("(deleted product)", None, None))
            rows.append(
                {
                    "store": stores.get(sid, ""),
                    "product": name,
                    "category": cat,
                    "unit": unit,
                    "days": a.days,
                    "forecast_qty": str(q2(a.forecast)),
                    "actual_qty": str(q2(a.actual)),
                    "difference": str(q2(a.actual - a.forecast)),
                    "abs_error": str(q2(a.abs_error)),
                    "wape_pct": str(a.wape_pct) if a.wape_pct is not None else None,
                }
            )
    rows.sort(key=lambda r: (-Decimal(r["abs_error"]), r["product"]))
    return rows, {"acc": total, "synthetic": synthetic}


# ------------------------------------------------------------------------------------- recommendation impact
def _money(v) -> str:
    return f"Rs {q2(_dec(v))}"  # the PDF's built-in font has no rupee sign


def estimate_text(r: Recommendation) -> str:
    """The suggestion's own estimate at the time, in words (empty when it made none)."""
    i = r.impact or {}
    if "estimated_cost" in i:
        return f"Order cost about {_money(i['estimated_cost'])}"
    if "unit_contribution_restored" in i:
        return f"{_money(i['unit_contribution_restored'])} more contribution per unit sold"
    if "breakeven_extra_orders" in i:
        out = f"Pays for itself at {i['breakeven_extra_orders']} extra combo orders a month"
        if i.get("breakeven_uplift_pct") is not None:
            out += f" ({i['breakeven_uplift_pct']}% more)"
        return out
    if "value_at_risk" in i:
        return f"Stock worth {_money(i['value_at_risk'])} at risk of expiring"
    if "value_tied_up" in i:
        return f"{_money(i['value_tied_up'])} tied up in slow-moving stock (recorded value)"
    return str(i.get("note") or "")


def action_text(r: Recommendation) -> str:
    ref = r.applied_ref or {}
    if r.status != "applied":
        return ""
    if r.kind == "reorder":
        return f"Purchase order {ref.get('po_number', '')} created as a draft"
    if r.kind == "price_change":
        return f"Price changed from {_money(ref.get('old_price'))} to {_money(ref.get('new_price'))}"
    return "Offer created as a draft"


def _feedback_reasons(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    out: dict[uuid.UUID, str] = {}
    for f in db.scalars(
        select(RecommendationFeedback)
        .where(
            RecommendationFeedback.recommendation_id.in_(ids),
            or_(RecommendationFeedback.reason.is_not(None), RecommendationFeedback.comment.is_not(None)),
        )
        .order_by(RecommendationFeedback.created_at)
    ):
        out[f.recommendation_id] = "; ".join(x for x in (f.reason, f.comment) if x)
    return out


def _price_outcome_text(o: dict) -> str:
    units = f"units a day {o.get('units_per_day_before')} before, {o.get('units_per_day_after')} after"
    contrib = (
        f"contribution a day {_money(o.get('contribution_per_day_before'))} before, "
        f"{_money(o.get('contribution_per_day_after'))} after"
    )
    span = f"{o.get('window_days')} days each side"
    return f"{units.capitalize()}; {contrib} ({span}; not proof the price caused it)"


def recommendation_impact(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w, today: dt.date
) -> tuple[list[dict], dict]:
    """Suggestions that propose a change (reorder, price, offers) created in the window, with the owner's decision and,
    for applied ones, what the records show afterwards."""
    q = select(Recommendation).where(
        Recommendation.org_id == org_id,
        Recommendation.created_at >= w.start_ts,
        Recommendation.created_at < w.end_ts,
    )
    if store_ids is not None:
        q = q.where(or_(Recommendation.store_id.in_(store_ids), Recommendation.store_id.is_(None)))
    all_recs = list(db.scalars(q.order_by(Recommendation.created_at)))
    items = [r for r in all_recs if r.kind in APPLICABLE]
    alerts = sum(1 for r in all_recs if r.kind not in APPLICABLE and r.category != "data_quality")
    ids = [r.id for r in items]
    z = ZoneInfo(w.tz)
    stores = {s.id: s.name for s in db.scalars(select(Store).where(Store.org_id == org_id))}
    reasons = _feedback_reasons(db, ids) if ids else {}
    pos = {p.recommendation_id: p for p in db.scalars(select(PurchaseOrder).where(PurchaseOrder.recommendation_id.in_(ids)))}
    received: dict[uuid.UUID | None, tuple[Decimal, dt.datetime]] = {}
    if pos:
        for po_id, value, last in db.execute(
            select(GoodsReceivedNote.po_id, func.sum(GoodsReceivedNote.total_value), func.max(GoodsReceivedNote.received_at))
            .where(GoodsReceivedNote.po_id.in_([p.id for p in pos.values()]))
            .group_by(GoodsReceivedNote.po_id)
        ).all():
            received[po_id] = (_dec(value), last)
    promos = {p.recommendation_id: p for p in db.scalars(select(Promotion).where(Promotion.recommendation_id.in_(ids)))}

    rows, counts = [], {"applied": 0, "accepted": 0, "rejected": 0, "open": 0, "other": 0, "measured": 0}
    for r in items:
        outcome = ""
        if r.status == "applied":
            counts["applied"] += 1
            if r.kind == "reorder":
                po = pos.get(r.id)
                if po is None:
                    outcome = "Purchase order not found"
                else:
                    outcome = f"Purchase order {po.po_number}: {po.status.replace('_', ' ')}"
                    if po.id in received:
                        value, last = received[po.id]
                        outcome += f"; goods received {last.astimezone(z).date().isoformat()}, value {_money(value)}"
            elif r.kind == "price_change":
                o = r.outcome if r.outcome.get("measured") else recs.price_change_outcome(db, r, w.tz, today)
                if o:
                    counts["measured"] += 1
                    outcome = _price_outcome_text(o)
                else:
                    ready = recs.change_day(r, w.tz) + dt.timedelta(days=recs.OUTCOME_WINDOW_DAYS + 1)
                    outcome = f"Measuring: sales before and after the change can be compared from {ready.isoformat()}"
            else:
                promo = promos.get(r.id)
                if promo is None:
                    outcome = "Offer not found"
                elif promo.status == "draft":
                    outcome = "Offer still a draft (not offered to customers)"
                else:
                    perf = promotions.observed_performance(db, promo)
                    outcome = (
                        f"Offer {promo.status}: {perf['bills']} bills, {q2(_dec(perf['units']))} units, discount "
                        f"{_money(perf['discount_given'])}, contribution {_money(perf['contribution'])} "
                        "(sales with the offer; not compared with no offer)"
                    )
        elif r.status == "accepted":
            counts["accepted"] += 1
        elif r.status == "rejected":
            counts["rejected"] += 1
        elif r.status in recs.OPEN:
            counts["open"] += 1
        else:
            counts["other"] += 1
        rows.append(
            {
                "created": r.created_at.astimezone(z).date().isoformat(),
                "store": stores.get(r.store_id, "") if r.store_id else "All stores",
                "kind": KIND_LABEL.get(r.kind, r.kind),
                "title": r.title,
                "confidence": r.confidence,
                "estimate": estimate_text(r),
                "status": STATUS_LABEL.get(r.status, r.status),
                "decided_on": r.acted_at.astimezone(z).date().isoformat() if r.acted_at else None,
                "owner_note": reasons.get(r.id),
                "action": action_text(r),
                "outcome": outcome,
                "basis": "Synthetic demo data" if r.data_source != "real" else "Your records",
            }
        )
    return rows, {"counts": counts, "total": len(items), "alerts": alerts}
