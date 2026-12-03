from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, Money, Qty, TenantMixin, TimestampMixin, UnitCost, utcnow


class Unit(Base):
    """Global unit catalogue. Fixed conversions within a dimension (kg->g, l->ml, dozen->pcs).
    Packaging units (pack/box/carton) have no fixed factor; they are defined per product in ProductUnitConversion."""

    __tablename__ = "units"
    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    dimension: Mapped[str] = mapped_column(String(10))  # mass | volume | count | package
    factor_to_base: Mapped[Decimal | None] = mapped_column(Qty)  # base: g, ml, pcs
    allows_fraction: Mapped[bool] = mapped_column(Boolean, default=True)


class Category(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "product_categories"
    __table_args__ = (UniqueConstraint("org_id", "parent_id", "name"),)
    name: Mapped[str] = mapped_column(String(120))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("product_categories.id"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Product(IdMixin, TenantMixin, TimestampMixin, Base):
    """A sellable and/or stockable item. Variants are child products (parent_id) with their own SKU, price, stock.

    product_type:
      standard        stocked + sold (kirana/retail items)
      ingredient      stocked, not sold (QSR/restaurant raw material, packaging)
      menu_item       sold, not stocked; consumes ingredients through its active recipe (BOM)
      variant_parent  catalogue grouping for variants; not sold or stocked itself
    """

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("org_id", "sku"),
        Index("ix_products_org_name", "org_id", "name"),
    )
    name: Mapped[str] = mapped_column(String(200))
    local_name: Mapped[str | None] = mapped_column(String(200))  # e.g. Hindi name
    sku: Mapped[str] = mapped_column(String(64))
    product_type: Mapped[str] = mapped_column(String(20), default="standard")
    category_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("product_categories.id"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id"), index=True)
    variant_attributes: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {"size": "M", "colour": "Red"}
    brand: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"), default="pcs")  # stock & default sale unit
    selling_price: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    mrp: Mapped[Decimal | None] = mapped_column(Money)
    wholesale_price: Mapped[Decimal | None] = mapped_column(Money)
    min_selling_price: Mapped[Decimal | None] = mapped_column(Money)
    standard_cost: Mapped[Decimal | None] = mapped_column(UnitCost)  # reference cost; COGS uses WAC from ledger
    price_includes_tax: Mapped[bool] = mapped_column(Boolean, default=True)
    tax_rate_code: Mapped[str | None] = mapped_column(String(30))  # resolved via tax_rates effective at sale date
    hsn_code: Mapped[str | None] = mapped_column(String(10))
    track_inventory: Mapped[bool] = mapped_column(Boolean, default=True)
    track_batches: Mapped[bool] = mapped_column(Boolean, default=False)
    track_expiry: Mapped[bool] = mapped_column(Boolean, default=False)
    shelf_life_days: Mapped[int | None] = mapped_column(Integer)
    is_perishable: Mapped[bool] = mapped_column(Boolean, default=False)
    is_weighed: Mapped[bool] = mapped_column(Boolean, default=False)
    reorder_point: Mapped[Decimal | None] = mapped_column(Qty)
    min_stock: Mapped[Decimal | None] = mapped_column(Qty)
    safety_stock: Mapped[Decimal | None] = mapped_column(Qty)
    max_stock: Mapped[Decimal | None] = mapped_column(Qty)
    preferred_supplier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("suppliers.id"))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | inactive | discontinued
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    barcodes: Mapped[list[ProductBarcode]] = relationship(lazy="selectin", cascade="all, delete-orphan")
    conversions: Mapped[list[ProductUnitConversion]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class ProductBarcode(IdMixin, TenantMixin, Base):
    __tablename__ = "product_barcodes"
    __table_args__ = (UniqueConstraint("org_id", "barcode"),)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    barcode: Mapped[str] = mapped_column(String(64))
    unit_code: Mapped[str | None] = mapped_column(ForeignKey("units.code"))  # e.g. a carton barcode
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | generated | manufacturer


class ProductUnitConversion(TenantMixin, Base):
    """How many stock units are in one `unit_code` for this product (e.g. 1 box = 12 pcs)."""

    __tablename__ = "product_unit_conversions"
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"), primary_key=True)
    factor: Mapped[Decimal] = mapped_column(Qty)


class PriceHistory(IdMixin, TenantMixin, Base):
    """Append-only record of every price change (selling, MRP, wholesale, min, standard cost)."""

    __tablename__ = "price_history"
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), index=True)
    price_type: Mapped[str] = mapped_column(String(20))
    old_value: Mapped[Decimal | None] = mapped_column(UnitCost)
    new_value: Mapped[Decimal | None] = mapped_column(UnitCost)
    reason: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(30), default="manual")  # manual | import | recommendation
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class OrgSetting(Base):
    """Small key/value settings validated by the owning service (receipt footer, loyalty rules, rounding...)."""

    __tablename__ = "org_settings"
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
