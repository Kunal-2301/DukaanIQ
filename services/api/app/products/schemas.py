from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, model_validator

from app.core.schemas import DecimalStr, Schema

ProductType = Literal["standard", "ingredient", "menu_item", "variant_parent"]


class CategoryIn(Schema):
    name: str = Field(min_length=1, max_length=120)
    parent_id: uuid.UUID | None = None
    sort_order: int = 0


class CategoryOut(Schema):
    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    sort_order: int
    is_active: bool


class ConversionIn(Schema):
    unit_code: str
    factor: DecimalStr = Field(gt=0)


class ConversionOut(Schema):
    unit_code: str
    factor: DecimalStr


class BarcodeOut(Schema):
    barcode: str
    unit_code: str | None
    is_primary: bool
    source: str


class ProductBase(Schema):
    name: str = Field(min_length=1, max_length=200)
    local_name: str | None = Field(default=None, max_length=200)
    category_id: uuid.UUID | None = None
    brand: str | None = None
    description: str | None = None
    unit_code: str = "pcs"
    selling_price: DecimalStr = Field(default=Decimal("0"), ge=0)
    mrp: DecimalStr | None = Field(default=None, ge=0)
    wholesale_price: DecimalStr | None = Field(default=None, ge=0)
    min_selling_price: DecimalStr | None = Field(default=None, ge=0)
    standard_cost: DecimalStr | None = Field(default=None, ge=0)
    price_includes_tax: bool = True
    tax_rate_code: str | None = None
    hsn_code: str | None = Field(default=None, pattern=r"^\d{4,8}$")
    track_batches: bool = False
    track_expiry: bool = False
    shelf_life_days: int | None = Field(default=None, ge=0)
    is_perishable: bool = False
    is_weighed: bool = False
    reorder_point: DecimalStr | None = Field(default=None, ge=0)
    min_stock: DecimalStr | None = Field(default=None, ge=0)
    safety_stock: DecimalStr | None = Field(default=None, ge=0)
    max_stock: DecimalStr | None = Field(default=None, ge=0)
    preferred_supplier_id: uuid.UUID | None = None


class ProductIn(ProductBase):
    sku: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._/-]+$")
    product_type: ProductType = "standard"
    track_inventory: bool | None = None
    barcodes: list[str] = Field(default_factory=list)
    generate_barcode: bool = False
    conversions: list[ConversionIn] = Field(default_factory=list)
    variant_attributes: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def prices(self) -> ProductIn:
        if self.min_selling_price is not None and self.selling_price < self.min_selling_price:
            raise ValueError("Selling price is below the minimum selling price")
        if self.mrp is not None and self.selling_price > self.mrp:
            raise ValueError("Selling price cannot exceed MRP")
        return self


class ProductUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    local_name: str | None = None
    category_id: uuid.UUID | None = None
    brand: str | None = None
    description: str | None = None
    selling_price: DecimalStr | None = Field(default=None, ge=0)
    mrp: DecimalStr | None = Field(default=None, ge=0)
    wholesale_price: DecimalStr | None = Field(default=None, ge=0)
    min_selling_price: DecimalStr | None = Field(default=None, ge=0)
    standard_cost: DecimalStr | None = Field(default=None, ge=0)
    price_includes_tax: bool | None = None
    tax_rate_code: str | None = None
    hsn_code: str | None = None
    track_batches: bool | None = None
    track_expiry: bool | None = None
    shelf_life_days: int | None = None
    is_perishable: bool | None = None
    reorder_point: DecimalStr | None = None
    min_stock: DecimalStr | None = None
    safety_stock: DecimalStr | None = None
    max_stock: DecimalStr | None = None
    preferred_supplier_id: uuid.UUID | None = None
    status: Literal["active", "inactive", "discontinued"] | None = None
    price_change_reason: str | None = Field(default=None, max_length=300)
    conversions: list[ConversionIn] | None = None


class ProductOut(Schema):
    id: uuid.UUID
    name: str
    local_name: str | None
    sku: str
    product_type: str
    category_id: uuid.UUID | None
    parent_id: uuid.UUID | None
    variant_attributes: dict[str, Any]
    brand: str | None
    description: str | None
    unit_code: str
    selling_price: DecimalStr
    mrp: DecimalStr | None
    wholesale_price: DecimalStr | None
    min_selling_price: DecimalStr | None
    standard_cost: DecimalStr | None
    price_includes_tax: bool
    tax_rate_code: str | None
    hsn_code: str | None
    track_inventory: bool
    track_batches: bool
    track_expiry: bool
    shelf_life_days: int | None
    is_perishable: bool
    is_weighed: bool
    reorder_point: DecimalStr | None
    min_stock: DecimalStr | None
    safety_stock: DecimalStr | None
    max_stock: DecimalStr | None
    preferred_supplier_id: uuid.UUID | None
    status: str
    is_demo: bool
    barcodes: list[BarcodeOut]
    conversions: list[ConversionOut]
    stock_qty: DecimalStr | None = None
    avg_cost: DecimalStr | None = None


class VariantGenerateIn(Schema):
    attributes: dict[str, list[str]] = Field(min_length=1)
    selling_price: DecimalStr | None = Field(default=None, ge=0)
    generate_barcodes: bool = True


class PriceHistoryOut(Schema):
    id: uuid.UUID
    price_type: str
    old_value: DecimalStr | None
    new_value: DecimalStr | None
    reason: str | None
    source: str
    changed_by: uuid.UUID | None
    changed_at: dt.datetime


class BarcodeIn(Schema):
    barcode: str | None = Field(default=None, pattern=r"^[0-9A-Za-z-]{4,64}$")
    unit_code: str | None = None
    generate: bool = False


class UnitOut(Schema):
    code: str
    name: str
    dimension: str
    factor_to_base: DecimalStr | None
    allows_fraction: bool
