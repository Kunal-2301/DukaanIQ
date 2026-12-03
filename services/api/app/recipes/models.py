from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, Qty, TenantMixin, TimestampMixin


class Recipe(IdMixin, TenantMixin, TimestampMixin, Base):
    """Bill of materials for a menu item. Versions are immutable once used; edits create a new version."""

    __tablename__ = "recipes"
    __table_args__ = (UniqueConstraint("product_id", "version"),)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    yield_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))  # portions produced by this BOM
    notes: Mapped[str | None] = mapped_column(Text)
    effective_from: Mapped[dt.datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    items: Mapped[list[RecipeItem]] = relationship(lazy="selectin", cascade="all, delete-orphan",
                                                   order_by="RecipeItem.sort_order")


class RecipeItem(IdMixin, TenantMixin, Base):
    __tablename__ = "recipe_items"
    recipe_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recipes.id", ondelete="CASCADE"), index=True)
    ingredient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    wastage_pct: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))  # expected preparation loss
    is_packaging: Mapped[bool] = mapped_column(Boolean, default=False)
    substitutes: Mapped[list[Any]] = mapped_column(default=list)  # allowed substitute ingredient ids
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str | None] = mapped_column(String(200))
