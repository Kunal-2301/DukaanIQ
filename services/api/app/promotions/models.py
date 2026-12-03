from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, Money, TenantMixin, TimestampMixin


class Promotion(IdMixin, TenantMixin, TimestampMixin, Base):
    """An owner-approved offer. Suggested promotions from the intelligence engine start as `draft` and are only
    activated by an explicit owner action (status change audited).

    kind/rules:
      percent_off   {"percent": "10", "product_ids": [...]|null, "category_ids": [...]|null}
      flat_off      {"amount": "20", "product_ids": [...]}
      combo_price   {"product_ids": [a, b], "combo_price": "149"}
      bogo          {"product_id": x, "free_product_id": y}
    Schedule: days_of_week [0..6] (Mon=0) and start_hour/end_hour (happy hours)."""

    __tablename__ = "promotions"
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    rules: Mapped[dict[str, Any]] = mapped_column(default=dict)
    starts_on: Mapped[dt.date | None]
    ends_on: Mapped[dt.date | None]
    days_of_week: Mapped[list[Any] | None] = mapped_column(default=None)
    start_hour: Mapped[int | None]
    end_hour: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | active | paused | ended
    recommendation_id: Mapped[uuid.UUID | None]
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[dt.datetime | None]
    budget_note: Mapped[str | None] = mapped_column(Text)
    expected_impact: Mapped[dict[str, Any]] = mapped_column(default=dict)  # from recommendation, labelled estimate
    discount_given: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))  # cache, recomputed by reports
