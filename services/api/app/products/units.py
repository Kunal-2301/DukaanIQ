"""Unit conversion. Quantities are converted to the product's stock unit before touching the ledger.

Rules:
1. Same unit -> factor 1.
2. Product-specific conversion (e.g. box = 12 pcs, bag = 25 kg) wins.
3. Same physical dimension (mass/volume/count) -> ratio of global base factors (kg->g = 1000).
4. Otherwise the conversion is undefined and we refuse rather than guess.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.core.money import q4
from app.products.models import Product, Unit

_UNITS: dict[str, Unit] = {}


def units(db: Session) -> dict[str, Unit]:
    if not _UNITS:
        for u in db.scalars(select(Unit)):
            db.expunge(u)
            _UNITS[u.code] = u
    return _UNITS


def factor(db: Session, product: Product, from_unit: str, to_unit: str | None = None) -> Decimal:
    """Multiplier that converts a quantity in `from_unit` into `to_unit` (default: product stock unit)."""
    to_unit = to_unit or product.unit_code
    if from_unit == to_unit:
        return Decimal("1")
    conv = {c.unit_code: Decimal(c.factor) for c in product.conversions}
    # product-specific: from_unit -> stock unit
    if to_unit == product.unit_code and from_unit in conv:
        return conv[from_unit]
    if from_unit == product.unit_code and to_unit in conv:
        return Decimal("1") / conv[to_unit]
    us = units(db)
    fu, tu = us.get(from_unit), us.get(to_unit)
    if not fu or not tu:
        raise ValidationFailed(f"Unknown unit '{from_unit if not fu else to_unit}'")
    if fu.dimension == tu.dimension and fu.dimension != "package" and fu.factor_to_base and tu.factor_to_base:
        return Decimal(fu.factor_to_base) / Decimal(tu.factor_to_base)
    # via stock unit: from -> stock (dimension) -> to (product-specific)
    if to_unit in conv:
        return factor(db, product, from_unit, product.unit_code) / conv[to_unit]
    if from_unit in conv:
        return conv[from_unit] * factor(db, product, product.unit_code, to_unit)
    raise ValidationFailed(
        f"No conversion from '{from_unit}' to '{to_unit}' for {product.name}. Add a unit conversion for this product.",
        code="unit_conversion_missing",
    )


def to_stock_qty(db: Session, product: Product, qty: Decimal, unit_code: str | None) -> Decimal:
    if not unit_code or unit_code == product.unit_code:
        return q4(qty)
    return q4(Decimal(qty) * factor(db, product, unit_code))


def validate_fraction(db: Session, unit_code: str, qty: Decimal) -> None:
    u = units(db).get(unit_code)
    if u and not u.allows_fraction and Decimal(qty) != Decimal(qty).to_integral_value():
        raise ValidationFailed(f"Quantity for unit '{unit_code}' must be a whole number")
