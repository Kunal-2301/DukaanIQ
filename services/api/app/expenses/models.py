from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Money, TenantMixin, TimestampMixin


class ExpenseCategory(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "expense_categories"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    # variable costs reduce contribution margin; fixed costs are operating expenses below contribution
    cost_behaviour: Mapped[str] = mapped_column(String(10), default="fixed")  # fixed | variable
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Expense(IdMixin, TenantMixin, TimestampMixin, Base):
    """Expenses are never deleted; mistakes are voided (status) with a reason and re-entered."""

    __tablename__ = "expenses"
    __table_args__ = (Index("ix_expenses_org_date", "org_id", "expense_date"), UniqueConstraint("org_id", "client_txn_id"))
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"), index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("expense_categories.id"))
    amount: Mapped[Decimal] = mapped_column(Money)  # total paid incl. any tax
    tax_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    expense_date: Mapped[dt.date]
    period_start: Mapped[dt.date | None]  # e.g. rent for a month: spread across the period in reports
    period_end: Mapped[dt.date | None]
    payment_method: Mapped[str | None] = mapped_column(String(20))
    paid_to: Mapped[str | None] = mapped_column(String(200))
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("suppliers.id"))
    reference: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | void
    void_reason: Mapped[str | None] = mapped_column(String(300))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    document_id: Mapped[uuid.UUID | None]
    client_txn_id: Mapped[str | None] = mapped_column(String(100))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
