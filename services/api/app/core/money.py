"""Decimal helpers. Never use float for money or stock quantities."""

from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
CENT = Decimal("0.01")
QTY = Decimal("0.0001")
COST = Decimal("0.000001")


def D(value: object) -> Decimal:  # noqa: N802 - short constructor used everywhere
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(str(value))


def q2(value: object) -> Decimal:
    """Round to paise (money)."""
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


def q4(value: object) -> Decimal:
    """Round to stock-quantity precision."""
    return D(value).quantize(QTY, rounding=ROUND_HALF_UP)


def q6(value: object) -> Decimal:
    """Round to unit-cost precision."""
    return D(value).quantize(COST, rounding=ROUND_HALF_UP)


def pct(part: object, whole: object) -> Decimal | None:
    w = D(whole)
    if w == 0:
        return None
    return (D(part) / w * 100).quantize(CENT, rounding=ROUND_HALF_UP)
