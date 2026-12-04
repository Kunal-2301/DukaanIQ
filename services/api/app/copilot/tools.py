"""Copilot tools: typed, tenant-scoped wrappers around deterministic backend services.

Rules enforced here (not in the prompt):
* every tool declares the permission it needs and is checked against the caller's role before running;
* tools run inside the caller's tenant session (Postgres RLS) and store scope; the model never sees SQL or the DB;
* inputs are validated with Pydantic; outputs are JSON with `source` metadata (what, period, freshness, method);
* all tools are read-only except `propose_action`, which only creates a *suggestion* the user must approve.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rapidfuzz import fuzz, process, utils
from sqlalchemy import func, select

from app.analytics import service as analytics
from app.core.db import utcnow
from app.core.deps import StoreContext
from app.core.money import q2
from app.intelligence import pipeline, pricing, recommendations, replenishment
from app.inventory import service as inventory
from app.procurement.models import GoodsReceivedNote
from app.products.models import Product
from app.promotions.models import Promotion
from app.sales.models import Sale, SaleItem
from app.suppliers import service as suppliers
from app.suppliers.models import Supplier


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Period(ToolInput):
    start_date: dt.date | None = Field(default=None, description="First day (YYYY-MM-DD). Default: 7 days ago.")
    end_date: dt.date | None = Field(default=None, description="Last day (YYYY-MM-DD). Default: yesterday.")


class Empty(ToolInput):
    pass


class ProductQuery(ToolInput):
    name: str = Field(description="Product name as the user said it, any language/spelling", max_length=100)


class ProfitIn(Period):
    limit: int = Field(default=10, ge=1, le=50)
    order: Literal["most_profitable", "least_profitable", "loss_making"] = "most_profitable"


class InventoryIn(ToolInput):
    focus: Literal["low_or_out", "expiring", "dead_stock", "all"] = "low_or_out"
    product_name: str | None = Field(default=None, max_length=100)


class PurchaseIn(ToolInput):
    days: int = Field(default=30, ge=1, le=365)
    supplier_name: str | None = Field(default=None, max_length=100)


class SupplierIn(ToolInput):
    product_name: str | None = Field(default=None, max_length=100, description="Compare suppliers for one product")
    days: int = Field(default=60, ge=7, le=365, description="Window for detecting price increases")


class ForecastIn(ToolInput):
    days: int = Field(default=7, ge=1, le=30)
    product_name: str | None = Field(default=None, max_length=100)


class PurchaseRecIn(ToolInput):
    budget: Decimal | None = Field(default=None, ge=0, description="Purchasing budget in rupees, if the user gave one")


class ReportIn(ToolInput):
    month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$", description="YYYY-MM; default last full month")


class PriceScenarioIn(ToolInput):
    product_name: str = Field(max_length=100)
    new_price: Decimal = Field(gt=0, description="Proposed selling price in rupees (as shown on the menu/shelf)")


class ProposeIn(ToolInput):
    kind: Literal["reorder", "price_change"]
    product_name: str | None = Field(default=None, max_length=100)
    new_price: Decimal | None = Field(default=None, gt=0)
    reason: str = Field(max_length=500, description="Why this is proposed, citing the tool results used")


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[ToolInput]
    permission: str
    handler: Callable[[Any, StoreContext, Any], dict]
    read_only: bool = True

    def schema(self) -> dict:
        """JSON schema for strict tool use. Constraints the API's strict mode does not support (min/max, lengths,
        patterns) are removed from the schema and moved into the description; Pydantic still enforces them when the
        tool runs (`run_tool`)."""
        return _strict(self.input_model.model_json_schema())


_UNSUPPORTED = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
)


def _strict(node: Any) -> Any:
    if isinstance(node, list):
        return [_strict(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {k: _strict(v) for k, v in node.items() if k not in ("title", "default", *_UNSUPPORTED)}
    notes = [f"{k}={node[k]}" for k in _UNSUPPORTED if k in node]
    if "default" in node and node["default"] is not None:
        notes.append(f"default={node['default']}")
    if notes:
        out["description"] = (node.get("description", "") + f" ({', '.join(notes)})").strip()
    if out.get("type") == "object" or "properties" in out:
        out["additionalProperties"] = False
    return out


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, input_model: type[ToolInput], permission: str, read_only: bool = True):  # type: ignore[no-untyped-def]
    def deco(fn: Callable) -> Callable:
        TOOLS[name] = Tool(name, description, input_model, permission, fn, read_only)
        return fn

    return deco


def _tz(sc: StoreContext) -> str:
    return sc.auth.org.timezone if sc.auth.org else "Asia/Kolkata"


def _window(sc: StoreContext, p: Period, default_days: int = 7) -> analytics.Window:
    today = dt.datetime.now(ZoneInfo(_tz(sc))).date()
    end = p.end_date or today - dt.timedelta(days=1)
    start = p.start_date or end - dt.timedelta(days=default_days - 1)
    if end < start:
        start, end = end, start
    if (end - start).days > 400:
        start = end - dt.timedelta(days=400)
    return analytics.Window(start, end, _tz(sc))


def _src(what: str, **kw: Any) -> dict:
    return {"source": {"data": what, "computed_at": utcnow().isoformat(timespec="seconds"), **kw}}


def resolve_product(db, sc: StoreContext, name: str) -> tuple[Product | None, list[str]]:  # type: ignore[no-untyped-def]
    prods = db.scalars(select(Product).where(Product.org_id == sc.org_id, Product.status == "active")).all()
    if not prods:
        return None, []
    choices = {p.id: f"{p.name} {p.sku or ''}" for p in prods}
    matches = process.extract(name, choices, scorer=fuzz.WRatio, processor=utils.default_process, limit=3)
    by_id = {p.id: p for p in prods}
    if matches and matches[0][1] >= 80 and (len(matches) == 1 or matches[0][1] - matches[1][1] >= 5):
        return by_id[matches[0][2]], []
    return None, [by_id[m[2]].name for m in matches if m[1] >= 50]


def _need_product(db, sc: StoreContext, name: str) -> Product | dict:  # type: ignore[no-untyped-def]
    p, alts = resolve_product(db, sc, name)
    if p is None:
        return {"error": "product_not_found", "query": name, "did_you_mean": alts}
    return p


# ------------------------------------------------------------------------------------------------- tools
@tool(
    "find_product",
    "Look up a product by (approximate) name; returns id, price, stock and cost.",
    ProductQuery,
    "products.view",
)
def find_product(db, sc: StoreContext, a: ProductQuery) -> dict:  # type: ignore[no-untyped-def]
    p = _need_product(db, sc, a.name)
    if isinstance(p, dict):
        return p
    rows = [r for r in inventory.stock_rows(db, sc.store, q=p.name) if r.product_id == p.id]
    return {
        "product_id": str(p.id),
        "name": p.name,
        "sku": p.sku,
        "selling_price": str(p.selling_price),
        "unit": p.unit_code,
        "type": p.product_type,
        "stock_on_hand": str(rows[0].qty_on_hand) if rows else None,
        "avg_cost": str(rows[0].avg_cost) if rows else None,
        **_src("product catalogue + stock levels"),
    }


@tool(
    "get_sales_summary",
    "Sales and profit summary for a period with comparison to the previous period of the same "
    "length. Use for questions like 'why did sales drop last week'.",
    Period,
    "reports.sales",
)
def get_sales_summary(db, sc: StoreContext, a: Period) -> dict:  # type: ignore[no-untyped-def]
    w = _window(sc, a)
    cur = analytics.pnl(db, sc.org_id, [sc.store_id], w)
    prev = analytics.pnl(db, sc.org_id, [sc.store_id], w.previous())
    keys = ["bills", "gross_sales_incl_tax", "net_sales", "discounts", "returns", "avg_bill_value", "wastage"]
    if sc.auth.has("reports.financial"):
        keys += ["cogs", "gross_profit", "gross_margin_pct", "contribution_margin", "net_operating_profit"]
    daily = analytics.sales_series(db, sc.org_id, [sc.store_id], w, "day")
    top = analytics.product_performance(db, sc.org_id, [sc.store_id], w, limit=200)
    ptop = {r["name"]: r for r in analytics.product_performance(db, sc.org_id, [sc.store_id], w.previous(), limit=200)}
    movers = sorted(
        (
            {
                "name": r["name"],
                "net_sales": r["net_sales"],
                "previous": ptop.get(r["name"], {}).get("net_sales", "0.00"),
                "change": str(q2(Decimal(r["net_sales"]) - Decimal(ptop.get(r["name"], {}).get("net_sales", "0")))),
            }
            for r in top
        ),
        key=lambda r: Decimal(r["change"]),
    )
    return {
        "period": cur["period"],
        "current": {k: cur[k] for k in keys},
        "previous_period": {"period": prev["period"], **{k: prev[k] for k in keys}},
        "daily": [{"date": d["bucket"], "bills": d["bills"], "net_sales": d["net_sales"]} for d in daily],
        "biggest_decreases": movers[:5],
        "biggest_increases": movers[-5:][::-1],
        "definitions": cur["disclosures"],
        **_src("sales ledger", timezone=w.tz),
    }


@tool("get_product_profitability", "Products ranked by gross profit/margin for a period.", ProfitIn, "reports.financial")
def get_product_profitability(db, sc: StoreContext, a: ProfitIn) -> dict:  # type: ignore[no-untyped-def]
    w = _window(sc, a, 30)
    rows = analytics.product_performance(db, sc.org_id, [sc.store_id], w, limit=1000)
    if a.order == "least_profitable":
        rows = sorted(rows, key=lambda r: Decimal(r["gross_profit"]))
    elif a.order == "loss_making":
        rows = [r for r in rows if r["flag"] in ("loss_making", "low_margin")]
    return {
        "period": {"start": w.start.isoformat(), "end": w.end.isoformat()},
        "items": [
            {
                k: r[k]
                for k in (
                    "name",
                    "category",
                    "qty",
                    "net_sales",
                    "cogs",
                    "gross_profit",
                    "margin_pct",
                    "flag",
                    "cost_missing",
                )
            }
            for r in rows[: a.limit]
        ],
        **_src("sales items with moving-average cost", method="gross profit = net sales excl. GST - COGS"),
    }


@tool(
    "get_inventory_status",
    "Current stock: low/out of stock, expiring soon, or slow-moving items.",
    InventoryIn,
    "inventory.view",
)
def get_inventory_status(db, sc: StoreContext, a: InventoryIn) -> dict:  # type: ignore[no-untyped-def]
    out: dict[str, Any] = {}
    if a.product_name:
        p = _need_product(db, sc, a.product_name)
        if isinstance(p, dict):
            return p
        rows = [r for r in inventory.stock_rows(db, sc.store, q=p.name) if r.product_id == p.id]
        out["items"] = [
            {
                "name": r.name,
                "qty_on_hand": str(r.qty_on_hand),
                "unit": r.unit_code,
                "status": r.status,
                "value": str(r.value),
            }
            for r in rows
        ]
    if a.focus in ("low_or_out", "all") and not a.product_name:
        rows = [r for r in inventory.stock_rows(db, sc.store) if r.status in ("low", "out", "negative")]
        out["low_or_out"] = [
            {
                "name": r.name,
                "qty_on_hand": str(r.qty_on_hand),
                "unit": r.unit_code,
                "reorder_point": str(r.reorder_point) if r.reorder_point is not None else None,
                "status": r.status,
            }
            for r in rows[:30]
        ]
    if a.focus in ("expiring", "all"):
        out["expiring_7_days"] = [
            {"name": p.name, "batch": b.batch_no, "expiry": b.expiry_date.isoformat(), "qty": str(b.qty_remaining)}
            for b, p in inventory.expiring_batches(db, sc.store, 7)
        ][:30]
    if a.focus in ("dead_stock", "all"):
        out["no_sale_45_days"] = [
            {"name": r.name, "qty": str(r.qty_on_hand), "value": str(r.value)}
            for r in inventory.dead_stock(db, sc.store, 45)
        ][:30]
    return {**out, **_src("stock levels (live)", store=sc.store.name)}


@tool("get_purchase_history", "Goods received from suppliers in the last N days.", PurchaseIn, "procurement.view")
def get_purchase_history(db, sc: StoreContext, a: PurchaseIn) -> dict:  # type: ignore[no-untyped-def]
    q = (
        select(GoodsReceivedNote, Supplier.name)
        .join(Supplier, Supplier.id == GoodsReceivedNote.supplier_id)
        .where(
            GoodsReceivedNote.store_id == sc.store_id, GoodsReceivedNote.received_at >= utcnow() - dt.timedelta(days=a.days)
        )
        .order_by(GoodsReceivedNote.received_at.desc())
        .limit(50)
    )
    rows = db.execute(q).tuples().all()
    if a.supplier_name:
        rows = [(g, n) for g, n in rows if fuzz.WRatio(a.supplier_name, n) >= 80]
    return {
        "receipts": [
            {"date": g.received_at.date().isoformat(), "grn": g.grn_number, "supplier": n, "value": str(g.total_value)}
            for g, n in rows
        ],
        "total_value": str(q2(sum((Decimal(g.total_value) for g, _ in rows), Decimal(0)))),
        **_src("goods received notes", days=a.days),
    }


@tool(
    "get_supplier_comparison",
    "Supplier price increases, or a price comparison between suppliers for one product.",
    SupplierIn,
    "suppliers.view",
)
def get_supplier_comparison(db, sc: StoreContext, a: SupplierIn) -> dict:  # type: ignore[no-untyped-def]
    if a.product_name:
        p = _need_product(db, sc, a.product_name)
        if isinstance(p, dict):
            return p
        return {
            "product": p.name,
            **suppliers.compare(db, sc.org_id, p.id),
            **_src("recorded supplier prices (with source and date)"),
        }
    return {
        "price_increases": suppliers.price_increases(db, sc.org_id, days=a.days)[:20],
        **_src("recorded supplier prices", days=a.days),
    }


@tool(
    "get_demand_forecast",
    "Forecast for the next N days: daily net sales with ranges, and per-product units. Includes"
    " the model used, its backtest accuracy and confidence.",
    ForecastIn,
    "forecasting.view",
)
def get_demand_forecast(db, sc: StoreContext, a: ForecastIn) -> dict:  # type: ignore[no-untyped-def]
    run = pipeline.latest_run(db, sc.org_id, sc.store_id)
    if run is None:
        return {"error": "no_forecast", "message": "No forecast has been run yet for this store."}
    meta = {
        "forecast_run_id": str(run.id),
        "made_on": run.finished_at.isoformat() if run.finished_at else None,
        "data_up_to": run.origin_date.isoformat(),
        "history_days": run.history_days,
        "data_sufficiency": run.data_sufficiency,
        "models": run.selected_models,
        "data_source": run.data_source,
    }
    out: dict[str, Any] = {"meta": meta}
    if a.product_name:
        p = _need_product(db, sc, a.product_name)
        if isinstance(p, dict):
            return p
        preds = pipeline.predictions(db, run, "product_qty", p.id, days=a.days)
        out["product"] = {
            "name": p.name,
            "unit": p.unit_code,
            "daily": [
                {
                    "date": x.forecast_date.isoformat(),
                    "units": str(q2(x.predicted)),
                    "range": [str(q2(x.lower)), str(q2(x.upper))] if x.lower is not None else None,
                    "confidence": x.confidence,
                }
                for x in preds
            ],
        }
    else:
        out["net_sales"] = [
            {
                "date": x.forecast_date.isoformat(),
                "predicted": str(q2(x.predicted)),
                "range": [str(q2(x.lower)), str(q2(x.upper))] if x.lower is not None else None,
                "method": x.method,
                "confidence": x.confidence,
            }
            for x in pipeline.predictions(db, run, "net_sales", days=a.days)
        ]
        demand = pipeline.product_demand(db, run, a.days)
        names = {p.id: p.name for p in db.scalars(select(Product).where(Product.id.in_(list(demand) or [None])))}
        out["top_products"] = sorted(
            ({"name": names.get(k), "units": str(q2(v["qty"]))} for k, v in demand.items()),
            key=lambda r: -Decimal(r["units"]),
        )[:15]
    return {**out, **_src("forecast run", label="estimate")}


@tool("get_business_expenses", "Expenses for a period by category (fixed vs variable).", Period, "expenses.view")
def get_business_expenses(db, sc: StoreContext, a: Period) -> dict:  # type: ignore[no-untyped-def]
    w = _window(sc, a, 30)
    exp = analytics.expenses_in_window(db, sc.org_id, [sc.store_id], w, exclude_input_tax=False)
    return {
        "period": {"start": w.start.isoformat(), "end": w.end.isoformat()},
        "by_category": [
            {"category": v["category"], "behaviour": v["cost_behaviour"], "amount": str(v["amount"])} for v in exp.values()
        ],
        "total": str(q2(sum((v["amount"] for v in exp.values()), Decimal(0)))),
        **_src("expense records", method="periodic expenses spread evenly over their period"),
    }


@tool(
    "get_promotion_performance", "Promotions with observed bills, discount given and contribution.", Empty, "reports.sales"
)
def get_promotion_performance(db, sc: StoreContext, a: Empty) -> dict:  # type: ignore[no-untyped-def]
    out = []
    for p in db.scalars(
        select(Promotion).where(Promotion.org_id == sc.org_id).order_by(Promotion.created_at.desc()).limit(20)
    ):
        bills, disc, net, cost = db.execute(
            select(
                func.count(func.distinct(SaleItem.sale_id)),
                func.coalesce(func.sum(SaleItem.discount_amount), 0),
                func.coalesce(func.sum(SaleItem.taxable_value), 0),
                func.coalesce(func.sum(SaleItem.cost_total), 0),
            )
            .join(Sale, Sale.id == SaleItem.sale_id)
            .where(SaleItem.promotion_id == p.id, Sale.status != "voided")
        ).one()
        out.append(
            {
                "name": p.name,
                "status": p.status,
                "bills": bills,
                "discount_given": str(q2(disc)),
                "net_sales": str(q2(net)),
                "contribution": str(q2(Decimal(net) - Decimal(cost))),
            }
        )
    return {
        "promotions": out,
        "note": "Observed results; incremental effect vs no promotion is not measured.",
        **_src("sales lines tagged with a promotion"),
    }


@tool(
    "generate_purchase_recommendation",
    "What to buy now: reorder quantities with full calculation (stock, expected "
    "demand, lead time, safety stock, method, model version). Optional budget. Read-only.",
    PurchaseRecIn,
    "procurement.view",
)
def generate_purchase_recommendation(db, sc: StoreContext, a: PurchaseRecIn) -> dict:  # type: ignore[no-untyped-def]
    res = replenishment.suggest(db, sc.org_id, sc.store_id, budget=a.budget)
    run = pipeline.latest_run(db, sc.org_id, sc.store_id)
    items = [
        {
            "name": s.name,
            "order_qty": str(s.suggested_qty),
            "unit": s.unit_code,
            "supplier": s.supplier_name,
            "est_cost": str(s.est_cost) if s.est_cost is not None else None,
            "urgency": s.urgency,
            "on_hand": str(s.on_hand),
            "on_order": str(s.on_order),
            "expected_demand_lead_plus_review": str(s.demand_lead_review),
            "lead_time_days": s.lead_time_days,
            "safety_stock": str(s.safety_stock),
            "method": s.demand_method,
            "confidence": s.confidence,
            "within_budget": s.budget_status == "within_budget",
            "calculation": s.explanation,
        }
        for s in res["items"]
    ]
    return {
        "items": items,
        "total_cost_within_budget": res["total_cost"],
        "budget": res["budget"],
        "formula": "order = demand over (lead time + review days) + safety stock − on hand − on order, then MOQ/pack "
        "rounding and shelf-life cap",
        "forecast_model": {
            "run_id": res["forecast_run_id"],
            "models": run.selected_models if run else None,
            "data_up_to": run.origin_date.isoformat() if run else None,
        },
        "note": res["note"],
        **_src("replenishment engine", data_freshness="live stock levels"),
    }


@tool(
    "generate_business_report",
    "Monthly business report: P&L, top/bottom products, expenses, comparison with the previous month.",
    ReportIn,
    "reports.financial",
)
def generate_business_report(db, sc: StoreContext, a: ReportIn) -> dict:  # type: ignore[no-untyped-def]
    today = dt.datetime.now(ZoneInfo(_tz(sc))).date()
    if a.month:
        y, m = map(int, a.month.split("-"))
        start = dt.date(y, m, 1)
    else:
        start = (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
    end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    w = analytics.Window(start, min(end, today), _tz(sc))
    cur = analytics.pnl(db, sc.org_id, [sc.store_id], w)
    prev_end = start - dt.timedelta(days=1)
    prev = analytics.pnl(db, sc.org_id, [sc.store_id], analytics.Window(prev_end.replace(day=1), prev_end, _tz(sc)))
    prods = analytics.product_performance(db, sc.org_id, [sc.store_id], w, limit=1000)
    return {
        "month": start.strftime("%Y-%m"),
        "partial_month": end > today,
        "pnl": {k: v for k, v in cur.items() if k != "disclosures"},
        "previous_month": {
            k: prev[k] for k in ("net_sales", "gross_profit", "contribution_margin", "net_operating_profit", "bills")
        },
        "top_products": [{k: r[k] for k in ("name", "net_sales", "gross_profit", "margin_pct")} for r in prods[:5]],
        "weakest_products": [
            {k: r[k] for k in ("name", "net_sales", "gross_profit", "margin_pct")}
            for r in sorted(prods, key=lambda r: Decimal(r["gross_profit"]))[:5]
        ],
        "definitions": cur["disclosures"],
        **_src("sales, expenses, inventory ledger"),
    }


@tool(
    "run_price_scenario",
    "What-if for changing a product's selling price: contribution under elasticity scenarios "
    "and the break-even volume change. Never changes the price.",
    PriceScenarioIn,
    "reports.financial",
)
def run_price_scenario(db, sc: StoreContext, a: PriceScenarioIn) -> dict:  # type: ignore[no-untyped-def]
    p = _need_product(db, sc, a.product_name)
    if isinstance(p, dict):
        return p
    return {**pricing.what_if(db, sc.org_id, sc.store_id, p.id, a.new_price), **_src("pricing what-if engine")}


@tool(
    "propose_action",
    "Create a suggestion for the owner to review and approve in the app (reorder or price change). "
    "Does NOT place orders or change prices.",
    ProposeIn,
    "recommendations.act",
    read_only=False,
)
def propose_action(db, sc: StoreContext, a: ProposeIn) -> dict:  # type: ignore[no-untyped-def]
    if a.kind == "price_change":
        if not a.product_name or a.new_price is None:
            return {"error": "missing_fields", "message": "product_name and new_price are required"}
        p = _need_product(db, sc, a.product_name)
        if isinstance(p, dict):
            return p
        rec = recommendations.upsert(
            db,
            sc.org_id,
            {
                "kind": "price_change",
                "category": "action",
                "source": "copilot",
                "store_id": sc.store_id,
                "entity_type": "product",
                "entity_id": p.id,
                "title": f"Change {p.name} price from ₹{p.selling_price} to ₹{a.new_price}",
                "explanation": a.reason,
                "evidence": {"requested_via": "copilot"},
                "assumptions": [],
                "impact": {"is_estimate": True},
                "proposal": {"product_id": str(p.id), "new_price": str(a.new_price), "old_price": str(p.selling_price)},
                "severity": "info",
                "priority": 50,
                "confidence": "medium",
                "fingerprint": f"copilot:price:{p.id}:{a.new_price}",
                "valid_until": utcnow() + dt.timedelta(days=7),
            },
        )
    else:
        from app.intelligence.engine import reorder_recs

        recs = reorder_recs(db, sc.auth.org, sc.store)
        rec = None
        for r in recs:
            r["source"] = "copilot"
            rec = recommendations.upsert(db, sc.org_id, r) or rec
        if not recs:
            return {"created": False, "message": "Nothing needs reordering right now."}
    return {
        "created": rec is not None,
        "status": "awaiting_approval",
        "recommendation_id": str(rec.id) if rec else None,
        "message": "Saved as a suggestion. The owner must review and approve it in Recommendations."
        if rec
        else "An equivalent suggestion is already open.",
    }


def run_tool(db, sc: StoreContext, name: str, raw_input: dict) -> tuple[dict, str]:  # type: ignore[no-untyped-def]
    """Returns (output, status) where status is ok | denied | invalid | error | unknown."""
    t = TOOLS.get(name)
    if t is None:
        return {"error": "unknown_tool"}, "unknown"
    if not sc.auth.has(t.permission):
        return {"error": "permission_denied", "message": f"Your role cannot use {name} (needs {t.permission})."}, "denied"
    try:
        args = t.input_model.model_validate(raw_input)
    except ValidationError as e:
        return {"error": "invalid_input", "details": json.loads(e.json(include_url=False))[:5]}, "invalid"
    try:
        with db.begin_nested():
            out = t.handler(db, sc, args)
    except Exception as e:
        return {"error": "tool_failed", "message": str(e)[:300]}, "error"
    return out, "error" if isinstance(out, dict) and "error" in out else "ok"


def to_json(v: Any) -> Any:
    """json.dumps default: tool outputs may contain Decimal / UUID / dates."""
    if isinstance(v, uuid.UUID | Decimal):
        return str(v)
    if isinstance(v, dt.date | dt.datetime):
        return v.isoformat()
    raise TypeError(f"not JSON serialisable: {type(v).__name__}")


def tool_specs(sc: StoreContext) -> list:
    """Tools offered to the model = tools this user's role may call (deterministic order for prompt caching)."""
    from app.copilot.providers.base import ToolSpec

    return [
        ToolSpec(t.name, t.description, t.schema())
        for t in sorted(TOOLS.values(), key=lambda x: x.name)
        if sc.auth.has(t.permission)
    ]
