import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from app.core.deps import DB, AuthContext, require_perm
from app.core.schemas import DecimalStr, Schema
from app.expenses import service

router = APIRouter(prefix="/expenses", tags=["expenses"])
View = Annotated[AuthContext, Depends(require_perm("expenses.view"))]
Manage = Annotated[AuthContext, Depends(require_perm("expenses.manage"))]


class CategoryIn(Schema):
    code: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=2, max_length=120)
    cost_behaviour: Literal["fixed", "variable"] = "fixed"


class ExpenseIn(Schema):
    category_id: uuid.UUID
    amount: DecimalStr = Field(gt=0)
    tax_amount: DecimalStr = Field(default=Decimal("0"), ge=0)
    expense_date: dt.date
    store_id: uuid.UUID | None = None
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    payment_method: str | None = None
    paid_to: str | None = None
    supplier_id: uuid.UUID | None = None
    reference: str | None = None
    notes: str | None = None
    client_txn_id: str | None = None


class VoidIn(Schema):
    reason: str = Field(min_length=3, max_length=300)


@router.get("/categories")
def categories(ctx: View, db: DB) -> list[dict]:
    return [
        {"id": str(c.id), "code": c.code, "name": c.name, "cost_behaviour": c.cost_behaviour, "is_system": c.is_system}
        for c in service.list_categories(db, ctx.require_org())
    ]


@router.post("/categories", status_code=201)
def create_category(data: CategoryIn, ctx: Manage, db: DB) -> dict:
    c = service.create_category(db, ctx.require_org(), data.code, data.name, data.cost_behaviour)
    db.commit()
    return {"id": str(c.id), "code": c.code}


@router.post("", status_code=201)
def create(data: ExpenseIn, ctx: Manage, db: DB) -> dict:
    e = service.create(db, ctx, {**data.model_dump(), "is_demo": bool(ctx.org and ctx.org.is_demo)})
    db.commit()
    return {"id": str(e.id), "amount": str(e.amount)}


@router.get("")
def list_expenses(
    ctx: View,
    db: DB,
    start: dt.date | None = None,
    end: dt.date | None = None,
    store_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    include_void: bool = False,
    limit: Annotated[int, Query(le=500)] = 100,
    offset: int = 0,
) -> dict:
    rows, total, amount = service.list_expenses(
        db,
        ctx.require_org(),
        start=start,
        end=end,
        store_id=store_id,
        category_id=category_id,
        include_void=include_void,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [
            {
                "id": str(e.id),
                "category_id": str(c.id),
                "category": c.name,
                "cost_behaviour": c.cost_behaviour,
                "amount": str(e.amount),
                "tax_amount": str(e.tax_amount),
                "expense_date": e.expense_date.isoformat(),
                "period_start": e.period_start.isoformat() if e.period_start else None,
                "period_end": e.period_end.isoformat() if e.period_end else None,
                "store_id": str(e.store_id) if e.store_id else None,
                "paid_to": e.paid_to,
                "payment_method": e.payment_method,
                "notes": e.notes,
                "status": e.status,
                "void_reason": e.void_reason,
            }
            for e, c in rows
        ],
        "total": total,
        "total_amount": str(amount),
    }


@router.post("/{eid}/void")
def void(eid: uuid.UUID, data: VoidIn, ctx: Manage, db: DB) -> dict:
    e = service.void(db, ctx, eid, data.reason)
    db.commit()
    return {"id": str(e.id), "status": e.status}
