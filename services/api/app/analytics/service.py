"""Financial and operational analytics computed from source records (sales, returns, ledger, expenses).

Definitions (shown to users as disclosures):
  Gross sales          = bill totals incl. GST, excluding voided bills
  Net sales            = taxable value of bills (after discounts, excl. GST) - taxable value of returns
  COGS                 = moving-average cost of goods/ingredients consumed by sales - cost of restocked returns
  Gross profit         = net sales - COGS
  Contribution margin  = gross profit - wastage - variable expenses (commissions, packaging, fees, fuel...)
  Net operating profit = contribution margin - fixed operating expenses (rent, salaries, utilities...)
Expenses with a period (e.g. monthly rent) are spread evenly over the days of that period. For GST-registered
businesses, the GST part of expenses is excluded (assumed claimable as input tax credit).
Shared expenses (not assigned to a store) count in full for the whole business. What a single store (or a subset of
stores) is charged is the business's choice (`SHARED_EXPENSE_METHODS`).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, literal, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, pct, q2
from app.customers.models import Customer
from app.expenses.models import Expense, ExpenseCategory
from app.inventory.models import InventoryBatch, StockCount, StockLevel, WastageRecord
from app.organisations.models import Store
from app.products.models import Category, OrgSetting, Product
from app.sales.models import Payment, Sale, SaleItem, SaleReturn, SaleReturnItem
from app.tax.service import get_config

DISCLOSURES = [
    "Net sales exclude GST and are after discounts and returns.",
    "COGS uses the moving weighted-average purchase cost at the time of each sale.",
    "Contribution margin = gross profit − wastage − variable expenses.",
    "Net operating profit = contribution margin − fixed operating expenses recorded in DukaanIQ. Expenses not "
    "recorded (e.g. owner's salary, loan interest, depreciation) are not included.",
    "Periodic expenses (e.g. monthly rent) are spread evenly across their period.",
    "Bill round-off (to the nearest rupee) is shown separately and not included in net sales.",
]


class Window:
    """Calendar days start..end in the business's timezone. `until` cuts the last day off at a local time of day, so a
    day still in progress can be compared with the same hours of an earlier day."""

    def __init__(self, start: dt.date, end: dt.date, tz: str, until: dt.time | None = None):
        if end < start:
            raise ValueError("end before start")
        self.start, self.end, self.tz = start, end, tz
        z = ZoneInfo(tz)
        self.start_ts = dt.datetime.combine(start, dt.time.min, z)
        if until is None:
            self.end_ts = dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, z)
        else:
            self.end_ts = dt.datetime.combine(end, until, z)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def previous(self) -> Window:
        return Window(self.start - dt.timedelta(days=self.days), self.start - dt.timedelta(days=1), self.tz)


def _sale_filter(org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window):
    conds = [Sale.org_id == org_id, Sale.sold_at >= w.start_ts, Sale.sold_at < w.end_ts, Sale.status != "voided"]
    if store_ids:
        conds.append(Sale.store_id.in_(store_ids))
    return and_(*conds)


def _local(col, tz: str):
    return func.timezone(tz, col)


SHARED_EXPENSE_METHODS = ("equal", "by_sales", "none", "full")
SETTINGS_KEY = "analytics"
DEFAULT_SETTINGS = {"shared_expenses": "equal"}
SHARED_EXPENSE_NOTES = {
    "equal": "split equally between active outlets",
    "by_sales": "split by each store's net sales in the period (equally when there are no sales)",
    "none": "not charged to individual stores",
    "full": "charged in full to every store, so store figures do not add up to the business total",
}


def analytics_settings(db: Session, org_id: uuid.UUID) -> dict:
    row = db.get(OrgSetting, (org_id, SETTINGS_KEY))
    return {**DEFAULT_SETTINGS, **(row.value if row else {})}


def set_analytics_settings(db: Session, org_id: uuid.UUID, value: dict) -> dict:
    row = db.get(OrgSetting, (org_id, SETTINGS_KEY))
    merged = {**analytics_settings(db, org_id), **value}
    if row:
        row.value = merged
    else:
        db.add(OrgSetting(org_id=org_id, key=SETTINGS_KEY, value=merged))
    return merged


def _net_sales_by_store(db: Session, org_id: uuid.UUID, w: Window) -> dict[uuid.UUID, Decimal]:
    out: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    sales = select(Sale.store_id, func.sum(Sale.taxable_value)).where(_sale_filter(org_id, None, w))
    for sid, v in db.execute(sales.group_by(Sale.store_id)).tuples():
        out[sid] += Decimal(v or 0)
    returns = select(SaleReturn.store_id, func.sum(SaleReturn.taxable_value)).where(
        SaleReturn.org_id == org_id, SaleReturn.returned_at >= w.start_ts, SaleReturn.returned_at < w.end_ts
    )
    for sid, v in db.execute(returns.group_by(SaleReturn.store_id)).tuples():
        out[sid] -= Decimal(v or 0)
    return out


def _shared_fraction(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window, method: str
) -> tuple[Decimal, Decimal]:
    """The part of every shared expense charged to `store_ids`, as (numerator, denominator)."""
    one, nothing = (Decimal(1), Decimal(1)), (ZERO, Decimal(1))
    if not store_ids:
        return one
    stores = db.execute(select(Store.id, Store.kind, Store.is_active).where(Store.org_id == org_id)).all()
    chosen = set(store_ids)
    if all(s.id in chosen for s in stores):
        return one
    if method == "full":
        return one
    if method == "none":
        return nothing
    if method == "by_sales":
        # a store whose returns exceed its sales in the period takes no share (never a negative one)
        net = {k: max(v, ZERO) for k, v in _net_sales_by_store(db, org_id, w).items()}
        total = sum(net.values(), ZERO)
        if total > 0:
            return sum((v for k, v in net.items() if k in chosen), ZERO), total
    pool = [s.id for s in stores if s.is_active and s.kind == "outlet"] or [s.id for s in stores]
    return Decimal(sum(1 for i in pool if i in chosen)), Decimal(len(pool))


def allocate_expenses(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window, exclude_input_tax: bool
) -> tuple[dict[str, dict], dict]:
    """Expense allocation by category with even spreading over each expense's period, plus how the shared expenses
    (those not assigned to a store) were treated."""
    q = (
        select(Expense, ExpenseCategory)
        .join(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
        .where(
            Expense.org_id == org_id,
            Expense.status == "active",
            func.coalesce(Expense.period_end, Expense.expense_date) >= w.start,
            func.coalesce(Expense.period_start, Expense.expense_date) <= w.end,
        )
    )
    if store_ids:
        q = q.where((Expense.store_id.in_(store_ids)) | (Expense.store_id.is_(None)))
    method = analytics_settings(db, org_id)["shared_expenses"]
    num, den = _shared_fraction(db, org_id, store_ids, w, method)
    cats: dict[str, dict] = {}
    shared_total = shared_charged = ZERO
    for e, c in db.execute(q).tuples():
        amount = Decimal(e.amount) - (Decimal(e.tax_amount) if exclude_input_tax else ZERO)
        ps, pe = e.period_start or e.expense_date, e.period_end or e.expense_date
        total_days = (pe - ps).days + 1
        overlap = (min(pe, w.end) - max(ps, w.start)).days + 1
        if overlap <= 0:
            continue
        alloc = amount * overlap / total_days
        if e.store_id is None:
            shared_total += alloc
            alloc = alloc * num / den
            shared_charged += alloc
            if not alloc:
                continue
        row = cats.setdefault(c.code, {"category": c.name, "cost_behaviour": c.cost_behaviour, "amount": ZERO})
        row["amount"] += alloc
    for r in cats.values():
        r["amount"] = q2(r["amount"])
    shared = {
        "method": method,
        "applies": bool(store_ids) and num != den,
        "total": str(q2(shared_total)),
        "charged": str(q2(shared_charged)),
    }
    return cats, shared


def expenses_in_window(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window, exclude_input_tax: bool
) -> dict[str, dict]:
    return allocate_expenses(db, org_id, store_ids, w, exclude_input_tax)[0]


def _shared_note(shared: dict, method_changes_figures: bool) -> list[str]:
    if not method_changes_figures:
        return []
    return [
        f"Shared expenses (not assigned to a store) in this period: ₹{shared['total']}. Charged here: "
        f"₹{shared['charged']} ({SHARED_EXPENSE_NOTES[shared['method']]}). Change this under Settings > Calendar and "
        "budgets."
    ]


def _viewing_part(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, shared: dict) -> bool:
    """Worth a note: there are shared expenses and the view covers only some of the business's stores."""
    if not store_ids or not Decimal(shared["total"]):
        return False
    others = select(func.count()).select_from(Store).where(Store.org_id == org_id, Store.id.not_in(store_ids))
    return bool(db.scalar(others))


def pnl(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> dict:
    f = _sale_filter(org_id, store_ids, w)
    s = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(Sale.grand_total), 0),
            func.coalesce(func.sum(Sale.gross_amount), 0),
            func.coalesce(func.sum(Sale.discount_total), 0),
            func.coalesce(func.sum(Sale.taxable_value), 0),
            func.coalesce(func.sum(Sale.tax_total), 0),
            func.coalesce(func.sum(Sale.cogs_total), 0),
            func.coalesce(func.sum(Sale.round_off), 0),
        ).where(f)
    ).one()
    bills, gross_sales, gross_amount, discounts, taxable, tax, cogs, round_off = (s[0], *(Decimal(x) for x in s[1:]))
    rq = select(
        func.coalesce(func.sum(SaleReturn.taxable_value), 0),
        func.coalesce(func.sum(SaleReturn.tax_total), 0),
        func.coalesce(func.sum(SaleReturn.cost_reversal), 0),
        func.coalesce(func.sum(SaleReturn.refund_total), 0),
    ).where(SaleReturn.org_id == org_id, SaleReturn.returned_at >= w.start_ts, SaleReturn.returned_at < w.end_ts)
    if store_ids:
        rq = rq.where(SaleReturn.store_id.in_(store_ids))
    r_taxable, r_tax, r_cost, r_refund = (Decimal(x) for x in db.execute(rq).one())
    wq = select(func.coalesce(func.sum(WastageRecord.value), 0)).where(
        WastageRecord.org_id == org_id, WastageRecord.occurred_at >= w.start_ts, WastageRecord.occurred_at < w.end_ts
    )
    if store_ids:
        wq = wq.where(WastageRecord.store_id.in_(store_ids))
    wastage = Decimal(db.scalar(wq) or 0)
    cfg = get_config(db, org_id)
    exp, shared = allocate_expenses(db, org_id, store_ids, w, exclude_input_tax=cfg.gst_status == "regular")
    variable = sum((e["amount"] for e in exp.values() if e["cost_behaviour"] == "variable"), ZERO)
    fixed = sum((e["amount"] for e in exp.values() if e["cost_behaviour"] != "variable"), ZERO)
    net_sales = taxable - r_taxable
    net_cogs = cogs - r_cost
    gross_profit = net_sales - net_cogs
    contribution = gross_profit - wastage - variable
    operating = contribution - fixed
    return {
        "period": {"start": w.start.isoformat(), "end": w.end.isoformat(), "days": w.days, "timezone": w.tz},
        "bills": bills,
        "gross_sales_incl_tax": str(q2(gross_sales)),
        "gross_amount_before_discount": str(q2(gross_amount)),
        "discounts": str(q2(discounts)),
        "returns": str(q2(r_taxable)),
        "refunds_paid": str(q2(r_refund)),
        "net_sales": str(q2(net_sales)),
        "tax_collected": str(q2(tax - r_tax)),
        "round_off": str(q2(round_off)),
        "cogs": str(q2(net_cogs)),
        "gross_profit": str(q2(gross_profit)),
        "gross_margin_pct": _s(pct(gross_profit, net_sales)),
        "wastage": str(q2(wastage)),
        "variable_expenses": str(q2(variable)),
        "contribution_margin": str(q2(contribution)),
        "contribution_margin_pct": _s(pct(contribution, net_sales)),
        "fixed_expenses": str(q2(fixed)),
        "net_operating_profit": str(q2(operating)),
        "net_operating_margin_pct": _s(pct(operating, net_sales)),
        "avg_bill_value": str(q2(gross_sales / bills)) if bills else "0.00",
        "expenses_by_category": [
            {"code": k, **v, "amount": str(v["amount"])} for k, v in sorted(exp.items(), key=lambda kv: -kv[1]["amount"])
        ],
        "shared_expenses": shared,
        "disclosures": DISCLOSURES + _shared_note(shared, _viewing_part(db, org_id, store_ids, shared)),
        "is_estimate": False,
    }


def _s(v: Decimal | None) -> str | None:
    return str(v) if v is not None else None


def _delta(cur: str, prev: str) -> str | None:
    c, p = Decimal(cur), Decimal(prev)
    if p == 0:
        return None
    return str(q2((c - p) / abs(p) * 100))


def overview(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, tz: str, today: dt.date | None = None
) -> dict:
    now = dt.datetime.now(ZoneInfo(tz))
    today = today or now.date()
    # While today is still running, its figures cover only the hours so far: compare them with the same hours of the
    # earlier periods, not with whole days (a morning would otherwise always look like a collapse).
    cut = now.time().replace(microsecond=0) if today == now.date() else None
    day = pnl(db, org_id, store_ids, Window(today, today, tz))
    same_day_last_week = pnl(
        db, org_id, store_ids, Window(today - dt.timedelta(days=7), today - dt.timedelta(days=7), tz, until=cut)
    )
    yesterday = pnl(db, org_id, store_ids, Window(today - dt.timedelta(days=1), today - dt.timedelta(days=1), tz))
    week = pnl(db, org_id, store_ids, Window(today - dt.timedelta(days=6), today, tz))
    prev_week = pnl(
        db, org_id, store_ids, Window(today - dt.timedelta(days=13), today - dt.timedelta(days=7), tz, until=cut)
    )
    mtd_start = today.replace(day=1)
    mtd = pnl(db, org_id, store_ids, Window(mtd_start, today, tz))
    lm_end = mtd_start - dt.timedelta(days=1)
    lm_start = lm_end.replace(day=1)
    lm_same_end = lm_start + dt.timedelta(days=today.day - 1)
    lm_same = pnl(
        db,
        org_id,
        store_ids,
        # a shorter previous month (31 March vs February) ends at its last whole day
        Window(lm_start, min(lm_same_end, lm_end), tz, until=cut if lm_same_end <= lm_end else None),
    )

    def pick(p: dict) -> dict:
        return {
            k: p[k]
            for k in (
                "bills",
                "gross_sales_incl_tax",
                "net_sales",
                "gross_profit",
                "contribution_margin",
                "net_operating_profit",
                "avg_bill_value",
                "discounts",
                "wastage",
            )
        }

    return {
        "date": today.isoformat(),
        "compared_until": cut.strftime("%H:%M") if cut else None,
        "today": pick(day),
        "yesterday": pick(yesterday),
        "same_day_last_week": pick(same_day_last_week),
        "today_vs_last_week_pct": _delta(day["net_sales"], same_day_last_week["net_sales"]),
        "last_7_days": pick(week),
        "previous_7_days": pick(prev_week),
        "week_on_week_pct": _delta(week["net_sales"], prev_week["net_sales"]),
        "month_to_date": pick(mtd),
        "last_month_same_period": pick(lm_same),
        "month_on_month_pct": _delta(mtd["net_sales"], lm_same["net_sales"]),
        "estimated_operating_profit_note": "Today's operating profit spreads monthly fixed costs (rent, salaries) "
        "evenly per day, so it is an estimate.",
        "disclosures": DISCLOSURES
        + (
            [
                f"Today is still running: same day last week, the previous 7 days and last month count bills up to "
                f"{cut:%H:%M} on their last day, so the comparisons are like for like."
            ]
            if cut
            else []
        ),
    }


def sales_series(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window, granularity: str
) -> list[dict]:
    unit = {"hour": "hour", "day": "day", "week": "week", "month": "month"}[granularity]
    bucket = func.date_trunc(unit, _local(Sale.sold_at, w.tz)).label("bucket")
    rows = db.execute(
        select(
            bucket,
            func.count(),
            func.coalesce(func.sum(Sale.taxable_value), 0),
            func.coalesce(func.sum(Sale.cogs_total), 0),
            func.coalesce(func.sum(Sale.grand_total), 0),
            func.coalesce(func.sum(Sale.discount_total), 0),
        )
        .where(_sale_filter(org_id, store_ids, w))
        .group_by(bucket)
        .order_by(bucket)
    ).all()
    data = {r[0]: r for r in rows}
    out = []
    if granularity == "day":
        d = w.start
        while d <= w.end:
            key = dt.datetime.combine(d, dt.time.min)
            r = data.get(key)
            out.append(_series_row(d.isoformat(), r))
            d += dt.timedelta(days=1)
        return out
    return [_series_row(k.isoformat(), r) for k, r in data.items()]


def _series_row(label: str, r) -> dict:
    if r is None:
        return {
            "bucket": label,
            "bills": 0,
            "net_sales": "0.00",
            "cogs": "0.00",
            "gross_profit": "0.00",
            "gross_sales": "0.00",
            "discounts": "0.00",
        }
    return {
        "bucket": label,
        "bills": r[1],
        "net_sales": str(q2(r[2])),
        "cogs": str(q2(r[3])),
        "gross_profit": str(q2(Decimal(r[2]) - Decimal(r[3]))),
        "gross_sales": str(q2(r[4])),
        "discounts": str(q2(r[5])),
    }


def hourly_pattern(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> list[dict]:
    """Average net sales by weekday x hour (0=Monday) across the window — peak/off-peak analysis."""
    local = _local(Sale.sold_at, w.tz)
    dow = (func.extract("isodow", local) - 1).label("dow")
    hour = func.extract("hour", local).label("hour")
    rows = db.execute(
        select(dow, hour, func.count(), func.coalesce(func.sum(Sale.taxable_value), 0))
        .where(_sale_filter(org_id, store_ids, w))
        .group_by(dow, hour)
    ).all()
    weeks = max(Decimal(w.days) / 7, Decimal(1))
    return [
        {
            "weekday": int(d),
            "hour": int(h),
            "avg_bills": str(q2(Decimal(c) / weeks)),
            "avg_net_sales": str(q2(Decimal(v) / weeks)),
        }
        for d, h, c, v in rows
    ]


def product_performance(
    db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window, limit: int = 200
) -> list[dict]:
    ret = (
        select(
            SaleReturnItem.sale_item_id,
            func.sum(SaleReturnItem.taxable_value).label("rt"),
            func.sum(SaleReturnItem.qty).label("rq"),
            func.sum(
                case((SaleReturnItem.restocked, SaleReturnItem.qty * SaleReturnItem.unit_cost), else_=literal(0))
            ).label("rc"),
        )
        .group_by(SaleReturnItem.sale_item_id)
        .subquery()
    )
    rows = db.execute(
        select(
            SaleItem.product_id,
            Product.name,
            Category.name,
            Product.product_type,
            func.sum(SaleItem.qty - func.coalesce(ret.c.rq, 0)),
            func.sum(SaleItem.taxable_value - func.coalesce(ret.c.rt, 0)),
            func.sum(SaleItem.cost_total - func.coalesce(ret.c.rc, 0)),
            func.sum(SaleItem.discount_amount),
            func.count(func.distinct(SaleItem.sale_id)),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(Product, Product.id == SaleItem.product_id)
        .outerjoin(Category, Category.id == Product.category_id)
        .outerjoin(ret, ret.c.sale_item_id == SaleItem.id)
        .where(_sale_filter(org_id, store_ids, w))
        .group_by(SaleItem.product_id, Product.name, Category.name, Product.product_type)
    ).all()
    total_gp = sum((Decimal(r[5]) - Decimal(r[6]) for r in rows), ZERO)
    out = []
    for pid, name, cat, ptype, qty, net, cost, disc, bills in rows:
        net, cost = Decimal(net), Decimal(cost)
        gp = net - cost
        margin = pct(gp, net)
        flag = "loss_making" if gp < 0 else "low_margin" if margin is not None and margin < 15 else None
        out.append(
            {
                "product_id": str(pid),
                "name": name,
                "category": cat,
                "product_type": ptype,
                "qty": str(qty),
                "net_sales": str(q2(net)),
                "cogs": str(q2(cost)),
                "gross_profit": str(q2(gp)),
                "margin_pct": _s(margin),
                "discounts": str(q2(disc)),
                "bills": bills,
                "profit_share_pct": _s(pct(gp, total_gp)),
                "flag": flag,
                "cost_missing": cost == 0 and net > 0,
            }
        )
    out.sort(key=lambda r: -Decimal(str(r["gross_profit"])))
    return out[:limit]


def category_performance(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> list[dict]:
    agg: dict[str, dict] = defaultdict(lambda: {"net_sales": ZERO, "cogs": ZERO, "qty": ZERO})
    for r in product_performance(db, org_id, store_ids, w, limit=100000):
        a = agg[r["category"] or "Uncategorised"]
        a["net_sales"] += Decimal(r["net_sales"])
        a["cogs"] += Decimal(r["cogs"])
        a["qty"] += Decimal(r["qty"])
    return sorted(
        [
            {
                "category": k,
                "net_sales": str(q2(v["net_sales"])),
                "cogs": str(q2(v["cogs"])),
                "gross_profit": str(q2(v["net_sales"] - v["cogs"])),
                "margin_pct": _s(pct(v["net_sales"] - v["cogs"], v["net_sales"])),
            }
            for k, v in agg.items()
        ],
        key=lambda r: -Decimal(r["net_sales"]),
    )


def payment_breakdown(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> list[dict]:
    rows = db.execute(
        select(Payment.method, Payment.verification_status, func.count(), func.sum(Payment.amount))
        .join(Sale, Sale.id == Payment.sale_id)
        .where(_sale_filter(org_id, store_ids, w))
        .group_by(Payment.method, Payment.verification_status)
    ).all()
    return [{"method": m, "verification_status": v, "count": c, "amount": str(q2(a))} for m, v, c, a in rows]


def inventory_analytics(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID], w: Window) -> dict:
    lv = db.execute(
        select(
            func.coalesce(
                func.sum(case((StockLevel.qty_on_hand > 0, StockLevel.qty_on_hand * StockLevel.avg_cost), else_=0)), 0
            ),
            func.count().filter(StockLevel.qty_on_hand <= 0),
            func.count().filter(StockLevel.qty_on_hand < 0),
        ).where(StockLevel.store_id.in_(store_ids))
    ).one()
    low = (
        db.scalar(
            select(func.count())
            .select_from(StockLevel)
            .join(Product, Product.id == StockLevel.product_id)
            .where(
                StockLevel.store_id.in_(store_ids),
                Product.reorder_point.is_not(None),
                StockLevel.qty_on_hand <= Product.reorder_point,
                StockLevel.qty_on_hand > 0,
            )
        )
        or 0
    )
    soon = dt.date.today() + dt.timedelta(days=7)
    exp_val = (
        db.scalar(
            select(func.coalesce(func.sum(InventoryBatch.qty_remaining * InventoryBatch.unit_cost), 0)).where(
                InventoryBatch.store_id.in_(store_ids),
                InventoryBatch.qty_remaining > 0,
                InventoryBatch.expiry_date.is_not(None),
                InventoryBatch.expiry_date <= soon,
            )
        )
        or 0
    )
    wastage = (
        db.scalar(
            select(func.coalesce(func.sum(WastageRecord.value), 0)).where(
                WastageRecord.store_id.in_(store_ids),
                WastageRecord.occurred_at >= w.start_ts,
                WastageRecord.occurred_at < w.end_ts,
            )
        )
        or 0
    )
    discrepancy = (
        db.scalar(
            select(func.coalesce(func.sum(StockCount.variance_value), 0)).where(
                StockCount.store_id.in_(store_ids),
                StockCount.status == "posted",
                StockCount.posted_at >= w.start_ts,
                StockCount.posted_at < w.end_ts,
            )
        )
        or 0
    )
    p = pnl(db, org_id, store_ids, w)
    value = Decimal(lv[0])
    cogs = Decimal(p["cogs"])
    turnover = q2(cogs / value * Decimal(365) / w.days) if value > 0 else None
    return {
        "stock_value": str(q2(value)),
        "out_of_stock_items": lv[1],
        "negative_stock_items": lv[2],
        "low_stock_items": low,
        "expiring_7d_value": str(q2(exp_val)),
        "wastage_value": str(q2(wastage)),
        "count_discrepancy_value": str(q2(discrepancy)),
        "annualised_turnover": str(turnover) if turnover is not None else None,
        "days_of_inventory": str(q2(Decimal(365) / turnover)) if turnover else None,
        "turnover_note": "Turnover = COGS in the period (annualised) ÷ current stock value at cost. Uses current "
        "stock as a proxy for average inventory.",
    }


def customer_analytics(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> dict:
    f = _sale_filter(org_id, store_ids, w)
    total_bills = db.scalar(select(func.count()).select_from(Sale).where(f)) or 0
    tagged = db.execute(
        select(Sale.customer_id, func.count(), func.sum(Sale.grand_total))
        .where(f, Sale.customer_id.is_not(None))
        .group_by(Sale.customer_id)
    ).all()
    customers = len(tagged)
    repeat = sum(1 for _, c, _ in tagged if c > 1)
    new = (
        db.scalar(
            select(func.count())
            .select_from(Customer)
            .where(Customer.org_id == org_id, Customer.first_visit_at >= w.start_ts, Customer.first_visit_at < w.end_ts)
        )
        or 0
    )
    top = sorted(tagged, key=lambda r: -Decimal(r[2]))[:10]
    names = {c.id: c.name for c in db.scalars(select(Customer).where(Customer.id.in_([t[0] for t in top] or [None])))}
    return {
        "bills": total_bills,
        "bills_with_customer": sum(c for _, c, _ in tagged),
        "customer_capture_pct": _s(pct(sum(c for _, c, _ in tagged), total_bills)),
        "unique_customers": customers,
        "repeat_customers": repeat,
        "repeat_rate_pct": _s(pct(repeat, customers)),
        "new_customers": new,
        "avg_visits_per_customer": str(q2(Decimal(sum(c for _, c, _ in tagged)) / customers)) if customers else None,
        "top_customers": [
            {"customer_id": str(cid), "name": names.get(cid) if cid else None, "bills": c, "spent": str(q2(a))}
            for cid, c, a in top
        ],
        "note": "Only bills where a customer was recorded are included; most walk-in bills are anonymous.",
    }


def discount_analysis(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> dict:
    f = _sale_filter(org_id, store_ids, w)
    tot = db.execute(
        select(
            func.coalesce(func.sum(Sale.gross_amount), 0),
            func.coalesce(func.sum(Sale.discount_total), 0),
            func.count().filter(Sale.discount_total > 0),
            func.count(),
        ).where(f)
    ).one()
    by_cashier = db.execute(
        select(
            Sale.cashier_id,
            func.count().filter(Sale.discount_total > 0),
            func.coalesce(func.sum(Sale.discount_total), 0),
            func.coalesce(func.sum(Sale.gross_amount), 0),
        )
        .where(f)
        .group_by(Sale.cashier_id)
    ).all()
    from app.identity.models import User

    cashier_ids = [r[0] for r in by_cashier if r[0]]
    names: dict[uuid.UUID | None, str] = {
        u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(cashier_ids)))
    }
    by_product = db.execute(
        select(SaleItem.name, func.sum(SaleItem.discount_amount), func.count())
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(f, SaleItem.discount_amount > 0)
        .group_by(SaleItem.name)
        .order_by(func.sum(SaleItem.discount_amount).desc())
        .limit(20)
    ).all()
    gross, disc = Decimal(tot[0]), Decimal(tot[1])
    return {
        "gross_before_discount": str(q2(gross)),
        "discount_total": str(q2(disc)),
        "discount_pct_of_gross": _s(pct(disc, gross)),
        "discounted_bills": tot[2],
        "bills": tot[3],
        "by_cashier": [
            {
                "cashier_id": str(c) if c else None,
                "name": names.get(c),
                "discounted_bills": n,
                "discount": str(q2(d)),
                "discount_pct": _s(pct(d, g)),
            }
            for c, n, d, g in by_cashier
        ],
        "by_product": [{"name": n, "discount": str(q2(d)), "lines": c} for n, d, c in by_product],
    }


def returns_and_cancellations(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> dict:
    vq = select(func.count(), func.coalesce(func.sum(Sale.grand_total), 0)).where(
        Sale.org_id == org_id, Sale.status == "voided", Sale.voided_at >= w.start_ts, Sale.voided_at < w.end_ts
    )
    rq = select(SaleReturn).where(
        SaleReturn.org_id == org_id, SaleReturn.returned_at >= w.start_ts, SaleReturn.returned_at < w.end_ts
    )
    if store_ids:
        vq = vq.where(Sale.store_id.in_(store_ids))
        rq = rq.where(SaleReturn.store_id.in_(store_ids))
    voids = db.execute(vq).one()
    returns = list(db.scalars(rq))
    reasons: dict[str, int] = defaultdict(int)
    products: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for r in returns:
        reasons[r.reason] += 1
        for i in r.items:
            products[i.product_id] += Decimal(i.qty)
    pnames = {p.id: p.name for p in db.scalars(select(Product).where(Product.id.in_(list(products) or [None])))}
    return {
        "voided_bills": voids[0],
        "voided_value": str(q2(voids[1])),
        "returns": len(returns),
        "returned_value": str(q2(sum((Decimal(r.refund_total) for r in returns), ZERO))),
        "reasons": [{"reason": k, "count": v} for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])],
        "top_returned_products": [
            {"product_id": str(k), "name": pnames.get(k), "qty": str(v)}
            for k, v in sorted(products.items(), key=lambda kv: -kv[1])[:10]
        ],
    }


def retention(db: Session, org_id: uuid.UUID, store_ids: list[uuid.UUID] | None, w: Window) -> list[dict]:
    """Per month: identified customers who bought, split into new (first visit that month) and returning."""
    month = func.date_trunc("month", _local(Sale.sold_at, w.tz))
    first = (
        select(Sale.customer_id, func.min(_local(Sale.sold_at, w.tz)).label("first_at"))
        .where(Sale.org_id == org_id, Sale.status != "voided", Sale.customer_id.is_not(None))
        .group_by(Sale.customer_id)
        .subquery()
    )
    rows = db.execute(
        select(
            month.label("m"),
            func.count(func.distinct(Sale.customer_id)),
            func.count(func.distinct(Sale.customer_id)).filter(func.date_trunc("month", first.c.first_at) == month),
        )
        .join(first, first.c.customer_id == Sale.customer_id)
        .where(_sale_filter(org_id, store_ids, w))
        .group_by("m")
        .order_by("m")
    ).all()
    return [
        {
            "month": m.date().isoformat()[:7],
            "active_customers": a,
            "new_customers": n,
            "returning_customers": a - n,
            "returning_pct": _s(pct(a - n, a)),
        }
        for m, a, n in rows
    ]
