from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.deps import AuthContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.money import q2
from app.expenses.models import Expense, ExpenseCategory
from app.organisations.models import Organisation, Store
from app.organisations.service import register_org_init_hook

# cost_behaviour: "variable" costs scale with sales and reduce contribution margin; "fixed" are operating overheads.
DEFAULT_CATEGORIES = [
    ("rent", "Rent", "fixed"),
    ("salaries", "Salaries & wages", "fixed"),
    ("electricity", "Electricity", "fixed"),
    ("gas", "Gas / fuel", "variable"),
    ("internet", "Internet & phone", "fixed"),
    ("delivery_commission", "Delivery platform commission", "variable"),
    ("maintenance", "Maintenance", "fixed"),
    ("marketing", "Marketing", "fixed"),
    ("transport", "Transportation", "variable"),
    ("packaging", "Packaging (not in recipes)", "variable"),
    ("payment_fees", "Payment / card fees", "variable"),
    ("other", "Other", "fixed"),
]


@register_org_init_hook
def _seed(db: Session, org: Organisation, store: Store, data) -> None:  # type: ignore[no-untyped-def]
    for code, name, beh in DEFAULT_CATEGORIES:
        db.add(ExpenseCategory(org_id=org.id, code=code, name=name, cost_behaviour=beh, is_system=True))


def list_categories(db: Session, org_id: uuid.UUID) -> list[ExpenseCategory]:
    return list(db.scalars(select(ExpenseCategory).where(ExpenseCategory.org_id == org_id).order_by(ExpenseCategory.name)))


def create_category(db: Session, org_id: uuid.UUID, code: str, name: str, cost_behaviour: str) -> ExpenseCategory:
    if db.scalar(select(ExpenseCategory.id).where(ExpenseCategory.org_id == org_id, ExpenseCategory.code == code)):
        raise Conflict("Category code exists")
    c = ExpenseCategory(org_id=org_id, code=code, name=name, cost_behaviour=cost_behaviour)
    db.add(c)
    db.flush()
    return c


def create(db: Session, ctx: AuthContext, data: dict) -> Expense:
    org_id = ctx.require_org()
    if data.get("client_txn_id"):
        prior = db.scalar(select(Expense).where(Expense.org_id == org_id, Expense.client_txn_id == data["client_txn_id"]))
        if prior:
            return prior
    cat = db.scalar(
        select(ExpenseCategory).where(ExpenseCategory.id == data["category_id"], ExpenseCategory.org_id == org_id)
    )
    if not cat:
        raise NotFound("Expense category not found")
    if data.get("store_id"):
        from app.organisations.service import get_store

        get_store(db, org_id, data["store_id"])
        if not ctx.store_allowed(data["store_id"]):
            raise ValidationFailed("You do not have access to this store")
    ps, pe = data.get("period_start"), data.get("period_end")
    if (ps is None) != (pe is None) or (ps and pe and pe < ps):
        raise ValidationFailed("Provide both period start and end, with end on/after start")
    if Decimal(data.get("tax_amount") or 0) > Decimal(data["amount"]):
        raise ValidationFailed("Tax amount cannot exceed the expense amount")
    e = Expense(org_id=org_id, recorded_by=ctx.user_id, **data)
    db.add(e)
    db.flush()
    audit.record(
        db,
        "expense.recorded",
        ctx=ctx,
        entity_type="expense",
        entity_id=e.id,
        data={"amount": str(e.amount), "category": cat.code},
    )
    return e


def void(db: Session, ctx: AuthContext, eid: uuid.UUID, reason: str) -> Expense:
    e = db.scalar(select(Expense).where(Expense.id == eid, Expense.org_id == ctx.org_id))
    if not e:
        raise NotFound("Expense not found")
    if e.status == "void":
        raise ValidationFailed("Already voided")
    e.status, e.void_reason = "void", reason
    audit.record(
        db,
        "expense.voided",
        ctx=ctx,
        entity_type="expense",
        entity_id=e.id,
        data={"amount": str(e.amount), "reason": reason},
    )
    return e


def list_expenses(
    db: Session,
    org_id: uuid.UUID,
    *,
    start: dt.date | None,
    end: dt.date | None,
    store_id: uuid.UUID | None,
    category_id: uuid.UUID | None,
    include_void: bool,
    limit: int,
    offset: int,
) -> tuple[list[tuple[Expense, ExpenseCategory]], int, Decimal]:
    q = (
        select(Expense, ExpenseCategory)
        .join(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
        .where(Expense.org_id == org_id)
    )
    if start:
        q = q.where(Expense.expense_date >= start)
    if end:
        q = q.where(Expense.expense_date <= end)
    if store_id:
        q = q.where(Expense.store_id == store_id)
    if category_id:
        q = q.where(Expense.category_id == category_id)
    if not include_void:
        q = q.where(Expense.status == "active")
    sub = q.subquery()
    total = db.scalar(select(func.count()).select_from(sub)) or 0
    amount = db.scalar(select(func.coalesce(func.sum(sub.c.amount), 0))) or 0
    rows = list(
        db.execute(q.order_by(Expense.expense_date.desc(), Expense.created_at.desc()).limit(limit).offset(offset)).tuples()
    )
    return rows, total, q2(amount)
