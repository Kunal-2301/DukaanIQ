"""Downloadable reports (CSV / Excel / PDF) built from the same service functions as the analytics API."""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import select

from app.analytics import service as an
from app.analytics.router import all_store_ids, fy_window, scope, window
from app.audit import service as audit
from app.core.deps import DB, Auth, AuthContext
from app.core.errors import Forbidden, ValidationFailed
from app.core.money import ZERO, q2
from app.expenses.models import Expense, ExpenseCategory
from app.inventory import service as inv
from app.inventory.models import WastageRecord
from app.organisations.models import Store
from app.procurement.models import GoodsReceivedNote, PurchaseInvoice
from app.products.models import Product
from app.reports.export import MEDIA, Column, Report, render
from app.suppliers.models import Supplier, SupplierPrice

router = APIRouter(prefix="/reports", tags=["reports"])

KINDS = {
    "sales-daily": "reports.sales",
    "sales-weekly": "reports.sales",
    "sales-monthly": "reports.sales",
    "products": "reports.financial",
    "categories": "reports.financial",
    "profitability": "reports.financial",
    "inventory": "inventory.view",
    "wastage": "inventory.view",
    "purchases": "procurement.view",
    "supplier-comparison": "procurement.view",
    "expenses": "expenses.view",
}
C = Column


@router.get("")
def catalogue(ctx: Auth) -> list[dict]:
    ctx.require_org()
    return [{"kind": k, "permission": p, "allowed": ctx.has(p), "formats": ["csv", "xlsx", "pdf"]} for k, p in KINDS.items()]


@router.get("/{kind}")
def download(
    kind: str,
    ctx: Auth,
    db: DB,
    fmt: Annotated[Literal["csv", "xlsx", "pdf"], Query(alias="format")] = "csv",
    start: dt.date | None = None,
    end: dt.date | None = None,
    store_id: uuid.UUID | None = None,
    fy: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    ctx.require_org()
    if kind not in KINDS:
        raise ValidationFailed(f"Unknown report '{kind}'", code="unknown_report")
    ctx.require(KINDS[kind])
    w = fy_window(ctx, fy) if fy else window(ctx, start, end)
    ids = scope(db, ctx, store_id)
    rep = build(kind, ctx, db, w, ids)
    rep.subtitle = f"{ctx.org.name} · {w.start.isoformat()} to {w.end.isoformat()} ({w.tz})"
    body = render(rep, fmt)
    audit.record(
        db,
        "report.exported",
        ctx=ctx,
        entity_type="report",
        data={"kind": kind, "format": fmt, "start": w.start.isoformat(), "end": w.end.isoformat()},
    )
    db.commit()
    fname = f"dukaaniq-{kind}-{w.start.isoformat()}-{w.end.isoformat()}.{fmt}"
    return Response(body, media_type=MEDIA[fmt], headers={"Content-Disposition": f'attachment; filename="{fname}"'})


def build(kind: str, ctx: AuthContext, db, w: an.Window, ids: list[uuid.UUID] | None) -> Report:  # type: ignore[no-untyped-def]
    org = ctx.org_id
    fin = ctx.has("reports.financial")
    if kind.startswith("sales-"):
        gran = {"sales-daily": "day", "sales-weekly": "week", "sales-monthly": "month"}[kind]
        rows = an.sales_series(db, org, ids, w, gran)
        cols = [
            C("bucket", "Period"),
            C("bills", "Bills", True),
            C("gross_sales", "Gross sales (incl. GST)", True),
            C("discounts", "Discounts", True),
            C("net_sales", "Net sales (excl. GST)", True),
        ]
        if fin:
            cols += [C("cogs", "COGS", True), C("gross_profit", "Gross profit", True)]
        return Report(
            f"Sales report ({gran})",
            cols,
            rows,
            totals=_totals(rows, cols),
            notes=["Voided bills are excluded. Returns are reported separately (see profitability)."],
        )
    if kind == "products":
        rows = an.product_performance(db, org, ids, w, limit=100000)
        cols = [
            C("name", "Product"),
            C("category", "Category"),
            C("qty", "Qty", True),
            C("net_sales", "Net sales", True),
            C("cogs", "COGS", True),
            C("gross_profit", "Gross profit", True),
            C("margin_pct", "Margin %", True),
            C("profit_share_pct", "Share of profit %", True),
            C("discounts", "Discounts", True),
            C("flag", "Flag"),
            C("cost_missing", "Cost missing"),
        ]
        return Report(
            "Product-wise profitability",
            cols,
            rows,
            totals=_totals(rows, cols, ["qty", "net_sales", "cogs", "gross_profit", "discounts"]),
            notes=an.DISCLOSURES[:2],
        )
    if kind == "categories":
        rows = an.category_performance(db, org, ids, w)
        cols = [
            C("category", "Category"),
            C("net_sales", "Net sales", True),
            C("cogs", "COGS", True),
            C("gross_profit", "Gross profit", True),
            C("margin_pct", "Margin %", True),
        ]
        return Report(
            "Category report",
            cols,
            rows,
            totals=_totals(rows, cols, ["net_sales", "cogs", "gross_profit"]),
            notes=an.DISCLOSURES[:2],
        )
    if kind == "profitability":
        p = an.pnl(db, org, ids, w)
        lines = [
            ("Gross sales (incl. GST)", "gross_sales_incl_tax"),
            ("Discounts", "discounts"),
            ("Returns (taxable value)", "returns"),
            ("Net sales (excl. GST)", "net_sales"),
            ("GST collected (liability, not income)", "tax_collected"),
            ("Cost of goods sold", "cogs"),
            ("Gross profit", "gross_profit"),
            ("Gross margin %", "gross_margin_pct"),
            ("Wastage", "wastage"),
            ("Variable expenses", "variable_expenses"),
            ("Contribution margin", "contribution_margin"),
            ("Fixed operating expenses", "fixed_expenses"),
            ("Net operating profit", "net_operating_profit"),
            ("Net operating margin %", "net_operating_margin_pct"),
        ]
        rows = [{"metric": label, "value": p[key]} for label, key in lines]
        rows += [
            {"metric": f"  Expense: {e['category']} ({e['cost_behaviour']})", "value": e["amount"]}
            for e in p["expenses_by_category"]
        ]
        return Report(
            "Profitability statement", [C("metric", "Metric"), C("value", "Amount (INR)", True)], rows, notes=an.DISCLOSURES
        )
    if kind == "inventory":
        rows = []
        stores = {s.id: s for s in db.scalars(select(Store).where(Store.id.in_(all_store_ids(db, ctx, ids))))}
        for s in stores.values():
            for r in inv.stock_rows(db, s):
                rows.append(
                    {
                        "store": s.name,
                        "name": r.name,
                        "sku": r.sku,
                        "category": r.category,
                        "unit": r.unit_code,
                        "qty": str(r.qty_on_hand),
                        "avg_cost": str(r.avg_cost),
                        "value": str(r.value),
                        "status": r.status,
                    }
                )
        cols = [
            C("store", "Store"),
            C("name", "Product"),
            C("sku", "SKU"),
            C("category", "Category"),
            C("unit", "Unit"),
            C("qty", "Qty on hand", True),
            C("avg_cost", "Avg cost", True),
            C("value", "Value at cost", True),
            C("status", "Status"),
        ]
        return Report(
            "Inventory valuation (current)",
            cols,
            rows,
            totals=_totals(rows, cols, ["value"]),
            notes=[
                "Current stock, not as of the end date. Valued at moving weighted-average cost; "
                "negative stock valued at zero."
            ],
        )
    if kind == "wastage":
        q = (
            select(WastageRecord, Product.name)
            .join(Product, Product.id == WastageRecord.product_id)
            .where(
                WastageRecord.org_id == org, WastageRecord.occurred_at >= w.start_ts, WastageRecord.occurred_at < w.end_ts
            )
            .order_by(WastageRecord.occurred_at)
        )
        if ids:
            q = q.where(WastageRecord.store_id.in_(ids))
        rows = [
            {
                "date": r.occurred_at.astimezone(_tz(w)).date().isoformat(),
                "product": n,
                "qty": str(r.qty),
                "reason": r.reason,
                "unit_cost": str(r.unit_cost),
                "value": str(r.value),
                "notes": r.notes,
            }
            for r, n in db.execute(q).tuples()
        ]
        cols = [
            C("date", "Date"),
            C("product", "Product"),
            C("qty", "Qty", True),
            C("reason", "Reason"),
            C("unit_cost", "Unit cost", True),
            C("value", "Value", True),
            C("notes", "Notes"),
        ]
        return Report("Wastage report", cols, rows, totals=_totals(rows, cols, ["value"]))
    if kind == "purchases":
        q = (
            select(GoodsReceivedNote, Supplier.name)
            .join(Supplier, Supplier.id == GoodsReceivedNote.supplier_id)
            .where(
                GoodsReceivedNote.org_id == org,
                GoodsReceivedNote.received_at >= w.start_ts,
                GoodsReceivedNote.received_at < w.end_ts,
            )
            .order_by(GoodsReceivedNote.received_at)
        )
        if ids:
            q = q.where(GoodsReceivedNote.store_id.in_(ids))
        rows = [
            {
                "date": g.received_at.astimezone(_tz(w)).date().isoformat(),
                "grn": g.grn_number,
                "supplier": n,
                "invoice_no": g.supplier_invoice_no,
                "value": str(g.total_value),
            }
            for g, n in db.execute(q).tuples()
        ]
        iq = (
            select(PurchaseInvoice, Supplier.name)
            .join(Supplier, Supplier.id == PurchaseInvoice.supplier_id)
            .where(
                PurchaseInvoice.org_id == org, PurchaseInvoice.invoice_date >= w.start, PurchaseInvoice.invoice_date <= w.end
            )
        )
        if ids:
            iq = iq.where(PurchaseInvoice.store_id.in_(ids))
        inv_total = sum((Decimal(i.total) for i, _ in db.execute(iq).tuples()), ZERO)
        cols = [
            C("date", "Received"),
            C("grn", "GRN"),
            C("supplier", "Supplier"),
            C("invoice_no", "Supplier invoice"),
            C("value", "Goods value (excl. tax)", True),
        ]
        return Report(
            "Purchases (goods received)",
            cols,
            rows,
            totals=_totals(rows, cols, ["value"]),
            notes=[f"Supplier invoices dated in this period total {q2(inv_total)} (incl. tax)."],
        )
    if kind == "supplier-comparison":
        rows = []
        latest: dict[tuple, tuple] = {}
        for sp, sname, pname, unit in db.execute(
            select(SupplierPrice, Supplier.name, Product.name, Product.unit_code)
            .join(Supplier, Supplier.id == SupplierPrice.supplier_id)
            .join(Product, Product.id == SupplierPrice.product_id)
            .where(SupplierPrice.org_id == org)
            .order_by(SupplierPrice.observed_on, SupplierPrice.created_at)
        ).tuples():
            latest[(sp.product_id, sp.supplier_id)] = (sp, sname, pname, unit)
        by_product: dict[uuid.UUID, list] = {}
        for (pid, _), v in latest.items():
            by_product.setdefault(pid, []).append(v)
        for offers in by_product.values():
            best = min(Decimal(o[0].price_per_stock_unit) for o in offers)
            for sp, sname, pname, unit in sorted(offers, key=lambda o: o[0].price_per_stock_unit):
                p = Decimal(sp.price_per_stock_unit)
                rows.append(
                    {
                        "product": pname,
                        "supplier": sname,
                        "price": str(q2(p)),
                        "unit": unit,
                        "vs_best_pct": str(q2((p - best) / best * 100)) if best else None,
                        "observed_on": sp.observed_on.isoformat(),
                        "source": sp.source,
                        "stale": (dt.date.today() - sp.observed_on).days > 60,
                    }
                )
        cols = [
            C("product", "Product"),
            C("supplier", "Supplier"),
            C("price", "Price per stock unit", True),
            C("unit", "Unit"),
            C("vs_best_pct", "% above best", True),
            C("observed_on", "Observed"),
            C("source", "Source"),
            C("stale", "Older than 60 days"),
        ]
        return Report(
            "Supplier price comparison",
            cols,
            rows,
            notes=[
                "Latest recorded price per supplier; excludes tax and delivery terms. Prices older than "
                "60 days may no longer be valid."
            ],
        )
    if kind == "expenses":
        q = (
            select(Expense, ExpenseCategory)
            .join(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
            .where(Expense.org_id == org, Expense.expense_date >= w.start, Expense.expense_date <= w.end)
            .order_by(Expense.expense_date)
        )
        if ids:
            q = q.where(Expense.store_id.in_(ids) | Expense.store_id.is_(None))
        rows = [
            {
                "date": e.expense_date.isoformat(),
                "category": c.name,
                "behaviour": c.cost_behaviour,
                "amount": str(e.amount),
                "tax": str(e.tax_amount),
                "paid_to": e.paid_to,
                "period": f"{e.period_start} to {e.period_end}" if e.period_start else None,
                "status": e.status,
            }
            for e, c in db.execute(q).tuples()
        ]
        active = [r for r in rows if r["status"] == "active"]
        cols = [
            C("date", "Date"),
            C("category", "Category"),
            C("behaviour", "Fixed/variable"),
            C("amount", "Amount", True),
            C("tax", "Tax included", True),
            C("paid_to", "Paid to"),
            C("period", "Covers period"),
            C("status", "Status"),
        ]
        return Report(
            "Expense report",
            cols,
            rows,
            totals=_totals(active, cols, ["amount", "tax"]),
            notes=[
                "Listed by payment date. Totals exclude voided expenses. In the profitability report, "
                "expenses covering a period are spread across that period."
            ],
        )
    raise Forbidden("Report not available")  # pragma: no cover


def _tz(w: an.Window):  # type: ignore[no-untyped-def]
    from zoneinfo import ZoneInfo

    return ZoneInfo(w.tz)


def _totals(rows: list[dict], cols: list[Column], keys: list[str] | None = None) -> dict:
    keys = keys or [c.key for c in cols if c.numeric]
    out: dict = {cols[0].key: "Total"}
    for k in keys:
        if any(isinstance(r.get(k), int) for r in rows):
            out[k] = sum(int(r.get(k) or 0) for r in rows)
        else:
            out[k] = str(q2(sum((Decimal(r[k]) for r in rows if r.get(k) not in (None, "")), ZERO)))
    return out
