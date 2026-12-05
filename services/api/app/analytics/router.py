import datetime as dt
import uuid
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.analytics import service
from app.audit import service as audit
from app.core.deps import DB, AuthContext, require_perm
from app.core.errors import Forbidden, NotFound, ValidationFailed
from app.organisations.models import Store
from app.suppliers import service as suppliers

router = APIRouter(prefix="/analytics", tags=["analytics"])
SalesRep = Annotated[AuthContext, Depends(require_perm("reports.sales"))]
FinRep = Annotated[AuthContext, Depends(require_perm("reports.financial"))]
InvView = Annotated[AuthContext, Depends(require_perm("inventory.view"))]
CustView = Annotated[AuthContext, Depends(require_perm("customers.view"))]
OrgManage = Annotated[AuthContext, Depends(require_perm("org.manage"))]

MAX_DAYS = 3 * 366


def scope(db, ctx: AuthContext, store_id: uuid.UUID | None) -> list[uuid.UUID] | None:
    """Stores the caller may see. None = whole organisation (unrestricted user, no filter requested)."""
    if store_id:
        if not db.scalar(select(Store.id).where(Store.id == store_id, Store.org_id == ctx.tenant_id)):
            raise NotFound("Store not found")
        if not ctx.store_allowed(store_id):
            raise Forbidden("You do not have access to this store")
        return [store_id]
    if ctx.membership and ctx.membership.store_ids is not None:
        return [uuid.UUID(str(s)) for s in ctx.membership.store_ids]
    return None


def all_store_ids(db, ctx: AuthContext, ids: list[uuid.UUID] | None) -> list[uuid.UUID]:
    if ids is not None:
        return ids
    return list(db.scalars(select(Store.id).where(Store.org_id == ctx.tenant_id)))


def window(ctx: AuthContext, start: dt.date | None, end: dt.date | None, default_days: int = 30) -> service.Window:
    tz = ctx.tenant.timezone if ctx.tenant else "Asia/Kolkata"
    today = dt.datetime.now(ZoneInfo(tz)).date()
    end = end or today
    start = start or end - dt.timedelta(days=default_days - 1)
    if end < start:
        raise ValidationFailed("end must be on or after start")
    if (end - start).days > MAX_DAYS:
        raise ValidationFailed("Date range too long (max 3 years)")
    return service.Window(start, end, tz)


def fy_window(ctx: AuthContext, fy_start_year: int) -> service.Window:
    m = ctx.tenant.financial_year_start_month if ctx.tenant else 4
    start = dt.date(fy_start_year, m, 1)
    end = dt.date(fy_start_year + 1, m, 1) - dt.timedelta(days=1)
    return service.Window(start, end, ctx.tenant.timezone if ctx.tenant else "Asia/Kolkata")


Start = Annotated[dt.date | None, Query()]
End = Annotated[dt.date | None, Query()]


class AnalyticsSettings(BaseModel):
    shared_expenses: Literal["equal", "by_sales", "none", "full"]


@router.get("/settings")
def get_settings(ctx: FinRep, db: DB) -> dict:
    return service.analytics_settings(db, ctx.tenant_id)


@router.put("/settings")
def put_settings(data: AnalyticsSettings, ctx: OrgManage, db: DB) -> dict:
    before = service.analytics_settings(db, ctx.tenant_id)
    value = service.set_analytics_settings(db, ctx.tenant_id, data.model_dump())
    audit.record(db, "analytics.settings_updated", ctx=ctx, data={"before": before, "after": value})
    db.commit()
    return value


@router.get("/overview")
def overview(ctx: SalesRep, db: DB, store_id: uuid.UUID | None = None, on: dt.date | None = None) -> dict:
    out = service.overview(db, ctx.tenant_id, scope(db, ctx, store_id), ctx.tenant.timezone, today=on)
    if not ctx.has("reports.financial"):
        for k in (
            "today",
            "yesterday",
            "same_day_last_week",
            "last_7_days",
            "previous_7_days",
            "month_to_date",
            "last_month_same_period",
        ):
            for f in ("gross_profit", "contribution_margin", "net_operating_profit"):
                out[k].pop(f, None)
        out["profit_hidden"] = True
    return out


@router.get("/pnl")
def pnl(
    ctx: FinRep,
    db: DB,
    start: Start = None,
    end: End = None,
    store_id: uuid.UUID | None = None,
    fy: Annotated[int | None, Query(ge=2000, le=2100, description="Indian FY start year, e.g. 2026 = FY 2026-27")] = None,
    compare: bool = True,
) -> dict:
    w = fy_window(ctx, fy) if fy else window(ctx, start, end)
    ids = scope(db, ctx, store_id)
    cur = service.pnl(db, ctx.tenant_id, ids, w)
    if compare:
        prev = service.pnl(db, ctx.tenant_id, ids, w.previous())
        cur["previous_period"] = {
            k: prev[k]
            for k in ("period", "net_sales", "gross_profit", "contribution_margin", "net_operating_profit", "bills")
        }
        cur["change_pct"] = {
            k: service._delta(cur[k], prev[k])
            for k in ("net_sales", "gross_profit", "contribution_margin", "net_operating_profit")
        }
    return cur


@router.get("/sales/series")
def sales_series(
    ctx: SalesRep,
    db: DB,
    start: Start = None,
    end: End = None,
    store_id: uuid.UUID | None = None,
    granularity: Literal["hour", "day", "week", "month"] = "day",
) -> dict:
    w = window(ctx, start, end)
    if granularity == "hour" and w.days > 62:
        raise ValidationFailed("Hourly series is limited to 62 days")
    rows = service.sales_series(db, ctx.tenant_id, scope(db, ctx, store_id), w, granularity)
    if not ctx.has("reports.financial"):
        for r in rows:
            r.pop("cogs"), r.pop("gross_profit")
    return {"granularity": granularity, "start": w.start.isoformat(), "end": w.end.isoformat(), "items": rows}


@router.get("/sales/hourly-pattern")
def hourly_pattern(ctx: SalesRep, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    w = window(ctx, start, end, default_days=56)
    return {
        "start": w.start.isoformat(),
        "end": w.end.isoformat(),
        "items": service.hourly_pattern(db, ctx.tenant_id, scope(db, ctx, store_id), w),
        "note": "Average per week over the selected range; weekday 0 = Monday.",
    }


@router.get("/sales/payments")
def payments(ctx: SalesRep, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    w = window(ctx, start, end)
    return {
        "items": service.payment_breakdown(db, ctx.tenant_id, scope(db, ctx, store_id), w),
        "note": "UPI shown as 'recorded' was entered by the cashier and has not been verified against a bank "
        "statement or payment gateway.",
    }


@router.get("/sales/discounts")
def discounts(ctx: SalesRep, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    return service.discount_analysis(db, ctx.tenant_id, scope(db, ctx, store_id), window(ctx, start, end))


@router.get("/sales/returns")
def returns(ctx: SalesRep, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    return service.returns_and_cancellations(db, ctx.tenant_id, scope(db, ctx, store_id), window(ctx, start, end))


@router.get("/products")
def products(
    ctx: FinRep,
    db: DB,
    start: Start = None,
    end: End = None,
    store_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict:
    w = window(ctx, start, end)
    return {
        "start": w.start.isoformat(),
        "end": w.end.isoformat(),
        "items": service.product_performance(db, ctx.tenant_id, scope(db, ctx, store_id), w, limit),
        "note": "Returns are netted against the sale they came from. 'cost_missing' means no purchase cost was "
        "recorded, so margin is overstated.",
    }


@router.get("/categories")
def categories(ctx: FinRep, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    return {"items": service.category_performance(db, ctx.tenant_id, scope(db, ctx, store_id), window(ctx, start, end))}


@router.get("/inventory")
def inventory(ctx: InvView, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    ids = all_store_ids(db, ctx, scope(db, ctx, store_id))
    return service.inventory_analytics(db, ctx.tenant_id, ids, window(ctx, start, end))


@router.get("/customers")
def customers(ctx: CustView, db: DB, start: Start = None, end: End = None, store_id: uuid.UUID | None = None) -> dict:
    ids = scope(db, ctx, store_id)
    w = window(ctx, start, end)
    out = service.customer_analytics(db, ctx.tenant_id, ids, w)
    out["retention"] = service.retention(db, ctx.tenant_id, ids, window(ctx, None, end, default_days=365))
    return out


@router.get("/purchase-costs")
def purchase_costs(ctx: FinRep, db: DB, days: Annotated[int, Query(ge=7, le=365)] = 60) -> dict:
    return {"items": suppliers.price_increases(db, ctx.tenant_id, days=days)}
