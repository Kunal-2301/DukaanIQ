"""Data quality layer: checks that run against a store's records before analytics/ML rely on them.

Each check returns a result with status pass | warn | fail, a count, a few examples, and what it affects. Results are
persisted to `data_quality_events` (one row per non-passing check) and summarised into a 0-100 score.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.audit.models import DataQualityEvent
from app.core.db import utcnow
from app.core.ids import new_id
from app.organisations.models import Store


@dataclass
class CheckResult:
    code: str
    title: str
    status: str  # pass | warn | fail
    count: int
    affects: list[str]
    message: str
    examples: list[dict] = field(default_factory=list)


CHECKS: list[tuple[str, Callable[[Session, Store, dict], CheckResult]]] = []
WEIGHT = {"pass": 0, "warn": 5, "fail": 15}


def check(fn: Callable[[Session, Store, dict], CheckResult]) -> Callable[[Session, Store, dict], CheckResult]:
    CHECKS.append((fn.__name__, fn))
    return fn


def _rows(db: Session, sql: str, **params: object) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(text(sql), params)]


def _ex(rows: list[dict], n: int = 5) -> list[dict]:
    return [
        {k: (str(v) if v is not None and not isinstance(v, int | float | bool | str) else v) for k, v in r.items()}
        for r in rows[:n]
    ]


@check
def duplicate_bills(db: Session, store: Store, p: dict) -> CheckResult:
    # A double entry repeats the whole bill: same cashier, items and quantities, total and payment methods, within two
    # minutes. Two customers who happen to spend the same amount (common at a busy counter) are not duplicates.
    rows = _rows(
        db,
        """
        WITH bills AS (
          SELECT s.id, s.bill_number, s.grand_total, s.sold_at, coalesce(s.cashier_id::text, '') AS cashier,
                 (SELECT string_agg(i.product_id::text || ':' || i.qty::text, ',' ORDER BY i.product_id, i.qty)
                    FROM sale_items i WHERE i.sale_id = s.id) AS lines,
                 (SELECT string_agg(pm.method, ',' ORDER BY pm.method) FROM payments pm WHERE pm.sale_id = s.id) AS paid
          FROM sales s WHERE s.store_id = :sid AND s.status <> 'voided' AND s.sold_at >= :since)
        SELECT a.bill_number AS bill_a, b.bill_number AS bill_b, a.grand_total, a.sold_at
        FROM bills a JOIN bills b ON a.id < b.id AND a.grand_total = b.grand_total AND a.cashier = b.cashier
          AND a.lines = b.lines AND coalesce(a.paid, '') = coalesce(b.paid, '')
          AND abs(extract(epoch FROM a.sold_at - b.sold_at)) <= 120
        ORDER BY a.sold_at DESC LIMIT 200""",
        sid=store.id,
        since=p["since"],
    )
    return CheckResult(
        "duplicate_bills",
        "Possible duplicate bills",
        "warn" if rows else "pass",
        len(rows),
        ["sales", "forecasting"],
        f"{len(rows)} pairs of identical bills (same items, total and payment) within 2 minutes by the same cashier."
        if rows
        else "No suspicious duplicate bills.",
        _ex(rows),
    )


@check
def missing_purchase_costs(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        SELECT si.name, count(*) AS lines, sum(si.taxable_value) AS sales_value
        FROM sale_items si JOIN sales s ON s.id = si.sale_id
        WHERE s.store_id = :sid AND s.status <> 'voided' AND s.sold_at >= :since AND si.cost_total = 0
          AND si.taxable_value > 0
        GROUP BY si.name ORDER BY sum(si.taxable_value) DESC""",
        sid=store.id,
        since=p["since"],
    )
    status = "fail" if len(rows) > 5 else "warn" if rows else "pass"
    return CheckResult(
        "missing_purchase_costs",
        "Sales without a purchase cost",
        status,
        len(rows),
        ["gross profit", "margins", "pricing"],
        f"{len(rows)} products were sold with zero recorded cost, so their margin is overstated. "
        "Record purchases (GRN), opening stock cost or recipes."
        if rows
        else "All sold items have costs.",
        _ex(rows),
    )


@check
def missing_opening_inventory(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        SELECT pr.name, first.movement_type, first.occurred_at FROM (
          SELECT DISTINCT ON (product_id) product_id, movement_type, occurred_at FROM stock_movements
          WHERE store_id = :sid ORDER BY product_id, occurred_at, id) first
        JOIN products pr ON pr.id = first.product_id
        WHERE first.movement_type IN ('sale', 'recipe_consumption')""",
        sid=store.id,
    )
    return CheckResult(
        "missing_opening_inventory",
        "Stock sold before any opening stock or purchase",
        "warn" if rows else "pass",
        len(rows),
        ["stock levels", "valuation", "stockout detection"],
        f"{len(rows)} items were sold before opening stock or a purchase was recorded."
        if rows
        else "Every stocked item has opening stock or a purchase before its first sale.",
        _ex(rows),
    )


@check
def negative_stock(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """SELECT pr.name, sl.qty_on_hand FROM stock_levels sl JOIN products pr ON pr.id = sl.product_id
                        WHERE sl.store_id = :sid AND sl.qty_on_hand < 0 ORDER BY sl.qty_on_hand""",
        sid=store.id,
    )
    return CheckResult(
        "negative_stock",
        "Negative stock",
        "warn" if rows else "pass",
        len(rows),
        ["stock levels", "replenishment"],
        f"{len(rows)} items show negative stock: sales were billed without the stock being recorded."
        if rows
        else "No negative stock.",
        _ex(rows),
    )


@check
def stock_reconciliation(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        SELECT pr.name, sl.qty_on_hand AS cached, coalesce(m.total, 0) AS ledger
        FROM stock_levels sl JOIN products pr ON pr.id = sl.product_id
        LEFT JOIN (SELECT product_id, sum(qty) AS total FROM stock_movements WHERE store_id = :sid GROUP BY product_id) m
          ON m.product_id = sl.product_id
        WHERE sl.store_id = :sid AND sl.qty_on_hand <> coalesce(m.total, 0)""",
        sid=store.id,
    )
    return CheckResult(
        "stock_reconciliation",
        "Stock ledger vs stock level mismatch",
        "fail" if rows else "pass",
        len(rows),
        ["stock levels"],
        f"{len(rows)} items where cached stock differs from the movement ledger."
        if rows
        else "Stock levels match the movement ledger.",
        _ex(rows),
    )


@check
def invalid_units(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        SELECT si.name, si.qty, si.unit_code FROM sale_items si JOIN sales s ON s.id = si.sale_id
        JOIN units u ON u.code = si.unit_code
        WHERE s.store_id = :sid AND s.sold_at >= :since AND u.allows_fraction = false AND si.qty <> trunc(si.qty)
        LIMIT 200""",
        sid=store.id,
        since=p["since"],
    )
    return CheckResult(
        "invalid_units",
        "Fractional quantities for whole-unit items",
        "warn" if rows else "pass",
        len(rows),
        ["stock levels", "forecasting"],
        f"{len(rows)} sale lines sell a fraction of a whole unit." if rows else "Units are consistent.",
        _ex(rows),
    )


@check
def timestamp_anomalies(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        SELECT bill_number, sold_at, created_at, origin FROM sales
        WHERE store_id = :sid AND (sold_at > created_at + interval '10 minutes'
          OR (origin = 'online' AND created_at - sold_at > interval '2 days'))
        ORDER BY created_at DESC LIMIT 200""",
        sid=store.id,
    )
    return CheckResult(
        "timestamp_anomalies",
        "Suspicious sale timestamps",
        "warn" if rows else "pass",
        len(rows),
        ["hourly analytics", "forecasting"],
        f"{len(rows)} bills have a sale time far from when they were recorded (device clock?)."
        if rows
        else "Sale timestamps look consistent.",
        _ex(rows),
    )


@check
def missing_sales_days(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        WITH days AS (SELECT generate_series(:start, :end, interval '1 day')::date AS d),
        daily AS (SELECT date(timezone(:tz, sold_at)) AS d, count(*) AS n FROM sales
                  WHERE store_id = :sid AND status <> 'voided' AND sold_at >= :since GROUP BY 1)
        SELECT days.d AS day FROM days LEFT JOIN daily ON daily.d = days.d
        WHERE coalesce(daily.n, 0) = 0
          AND (SELECT count(*) FROM daily d2 WHERE d2.d IN (days.d - 7, days.d - 14, days.d + 7, days.d + 14)) >= 3
        ORDER BY days.d""",
        sid=store.id,
        since=p["since"],
        tz=p["tz"],
        start=p["since"].date(),
        end=p["today"],
    )
    return CheckResult(
        "missing_sales_days",
        "Days with no sales recorded",
        "warn" if rows else "pass",
        len(rows),
        ["forecasting", "reports"],
        f"{len(rows)} days have no sales although the same weekday is usually busy: were bills recorded "
        "elsewhere, or was the shop closed? Add closures to the event calendar."
        if rows
        else "No unexplained gaps.",
        _ex(rows, 10),
    )


@check
def supplier_invoice_mismatch(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        SELECT pi.invoice_no, pi.subtotal, g.total_value AS grn_value, g.grn_number
        FROM purchase_invoices pi JOIN goods_received_notes g ON g.id = pi.grn_id
        WHERE pi.store_id = :sid AND abs(pi.subtotal - pi.discount - g.total_value) > greatest(1, g.total_value * 0.02)
        LIMIT 200""",
        sid=store.id,
    )
    rows2 = _rows(
        db,
        """
        SELECT g.grn_number, g.supplier_invoice_no, g.received_at FROM goods_received_notes g
        WHERE g.store_id = :sid AND g.received_at < :week_ago AND g.supplier_invoice_no IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM purchase_invoices pi WHERE pi.grn_id = g.id
                          OR (pi.supplier_id = g.supplier_id AND pi.invoice_no = g.supplier_invoice_no))
        LIMIT 200""",
        sid=store.id,
        week_ago=utcnow() - dt.timedelta(days=7),
    )
    n = len(rows) + len(rows2)
    return CheckResult(
        "supplier_invoice_mismatch",
        "Supplier invoices inconsistent with goods received",
        "warn" if n else "pass",
        n,
        ["purchase costs", "supplier balances"],
        f"{len(rows)} invoices differ from their GRN by more than 2%; {len(rows2)} receipts have no "
        "invoice recorded after 7 days."
        if n
        else "Invoices match receipts.",
        _ex(rows + rows2),
    )


@check
def unusual_values(db: Session, store: Store, p: dict) -> CheckResult:
    rows = _rows(
        db,
        """
        WITH stats AS (
          SELECT si.product_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY si.unit_price) AS med_price,
                 percentile_cont(0.5) WITHIN GROUP (ORDER BY si.qty) AS med_qty, count(*) AS n
          FROM sale_items si JOIN sales s ON s.id = si.sale_id
          WHERE s.store_id = :sid AND s.sold_at >= :since GROUP BY si.product_id HAVING count(*) >= 10)
        SELECT si.name, si.unit_price, si.qty, st.med_price, st.med_qty, s.bill_number
        FROM sale_items si JOIN sales s ON s.id = si.sale_id JOIN stats st ON st.product_id = si.product_id
        WHERE s.store_id = :sid AND s.sold_at >= :since AND s.status <> 'voided'
          AND (si.unit_price > 5 * st.med_price OR si.unit_price * 5 < st.med_price OR si.qty > 20 * greatest(st.med_qty, 1))
        LIMIT 200""",
        sid=store.id,
        since=p["since"],
    )
    return CheckResult(
        "unusual_values",
        "Unusual prices or quantities",
        "warn" if rows else "pass",
        len(rows),
        ["forecasting", "margins"],
        f"{len(rows)} sale lines have a price or quantity far from the item's usual values."
        if rows
        else "No unusual values detected.",
        _ex(rows),
    )


def run_checks(
    db: Session, store: Store, *, tz: str, days: int = 90, persist: bool = True, today: dt.date | None = None
) -> dict:
    today = today or dt.date.today()
    since = utcnow() - dt.timedelta(days=days)
    params = {"since": since, "tz": tz, "today": today}
    results = [fn(db, store, params) for _, fn in CHECKS]
    score = max(0, 100 - sum(WEIGHT[r.status] for r in results))
    run_id = new_id()
    if persist:
        for r in results:
            if r.status != "pass":
                db.add(
                    DataQualityEvent(
                        org_id=store.org_id,
                        store_id=store.id,
                        check_code=r.code,
                        severity="error" if r.status == "fail" else "warning",
                        message=r.message[:500],
                        details={"count": r.count, "examples": r.examples, "affects": r.affects},
                        run_id=run_id,
                    )
                )
        db.flush()
    return {
        "run_id": str(run_id),
        "store_id": str(store.id),
        "score": score,
        "window_days": days,
        "checked_at": utcnow().isoformat(),
        "checks": [asdict(r) for r in results],
        "not_checked": ["Missing timestamps: sale/movement timestamps are mandatory in the database schema."],
    }


def latest_events(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> list[DataQualityEvent]:
    from sqlalchemy import select

    last = db.scalar(
        select(DataQualityEvent.run_id)
        .where(DataQualityEvent.org_id == org_id, DataQualityEvent.store_id == store_id)
        .order_by(DataQualityEvent.created_at.desc())
        .limit(1)
    )
    if not last:
        return []
    return list(db.scalars(select(DataQualityEvent).where(DataQualityEvent.run_id == last)))
