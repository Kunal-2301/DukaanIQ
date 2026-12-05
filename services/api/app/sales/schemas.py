from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.schemas import DecimalStr, Schema

PaymentMethod = Literal["cash", "upi", "card", "credit", "wallet", "other"]


class SaleLineIn(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    unit_price: DecimalStr | None = Field(default=None, ge=0)  # override (validated against min price)
    discount_amount: DecimalStr = Field(default=Decimal("0"), ge=0)  # manual: counts against the discount limit
    promotion_id: uuid.UUID | None = None
    promotion_discount: DecimalStr = Field(default=Decimal("0"), ge=0)  # from the offer, at most what it gives


class PaymentIn(Schema):
    method: PaymentMethod
    amount: DecimalStr = Field(gt=0)
    reference: str | None = Field(default=None, max_length=100)
    tendered_amount: DecimalStr | None = Field(default=None, gt=0)

    @field_validator("reference")
    @classmethod
    def no_card_numbers(cls, v: str | None) -> str | None:
        # Never store full card numbers (PCI): reject long digit runs that look like a PAN.
        if v and sum(c.isdigit() for c in v) >= 12 and v.replace(" ", "").replace("-", "").isdigit():
            raise ValueError("Do not enter full card numbers; record only the last 4 digits or terminal reference")
        return v


class SaleIn(Schema):
    client_txn_id: str = Field(min_length=8, max_length=100)
    lines: list[SaleLineIn] = Field(min_length=1, max_length=500)
    payments: list[PaymentIn] = Field(default_factory=list)
    customer_id: uuid.UUID | None = None
    customer_phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    customer_name: str | None = Field(default=None, max_length=200)
    customer_gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    place_of_supply_state: str | None = Field(default=None, pattern=r"^\d{2}$")
    channel: Literal["counter", "dine_in", "takeaway", "delivery"] = "counter"
    bill_discount_amount: DecimalStr = Field(default=Decimal("0"), ge=0)
    loyalty_points_redeem: int = Field(default=0, ge=0, le=10_000_000)
    register_session_id: uuid.UUID | None = None
    device_id: str | None = Field(default=None, max_length=64)
    sold_at: dt.datetime | None = None
    origin: Literal["online", "edge_offline", "device_offline"] = "online"
    provisional_bill_number: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=500)
    restaurant_order_id: uuid.UUID | None = None


class SaleItemOut(Schema):
    id: uuid.UUID
    line_no: int
    product_id: uuid.UUID
    name: str
    sku: str | None
    hsn_code: str | None
    unit_code: str
    qty: DecimalStr
    unit_price: DecimalStr
    discount_amount: DecimalStr
    promotion_id: uuid.UUID | None = None
    promotion_discount: DecimalStr = Decimal("0")
    taxable_value: DecimalStr
    tax_rate_pct: DecimalStr
    cgst: DecimalStr
    sgst: DecimalStr
    igst: DecimalStr
    cess: DecimalStr
    line_total: DecimalStr
    unit_cost: DecimalStr
    cost_total: DecimalStr
    returned_qty: DecimalStr


class PaymentOut(Schema):
    id: uuid.UUID
    method: str
    amount: DecimalStr
    tendered_amount: DecimalStr | None
    change_given: DecimalStr | None
    reference: str | None
    verification_status: str
    received_at: dt.datetime


class SaleOut(Schema):
    id: uuid.UUID
    store_id: uuid.UUID
    client_txn_id: str
    bill_number: str
    document_type: str
    channel: str
    status: str
    customer_id: uuid.UUID | None
    customer_name: str | None
    cashier_id: uuid.UUID | None
    sold_at: dt.datetime
    gross_amount: DecimalStr
    discount_total: DecimalStr
    loyalty_points_redeemed: int = 0
    loyalty_discount: DecimalStr = Decimal("0")
    taxable_value: DecimalStr
    cgst: DecimalStr
    sgst: DecimalStr
    igst: DecimalStr
    cess: DecimalStr
    tax_total: DecimalStr
    round_off: DecimalStr
    grand_total: DecimalStr
    cogs_total: DecimalStr
    origin: str
    notes: str | None
    void_reason: str | None
    is_demo: bool
    items: list[SaleItemOut]
    payments: list[PaymentOut]


class SaleCreatedOut(SaleOut):
    replayed: bool = False
    warnings: list[str] = []


class SaleListOut(Schema):
    id: uuid.UUID
    bill_number: str
    status: str
    channel: str
    sold_at: dt.datetime
    grand_total: DecimalStr
    customer_name: str | None
    document_type: str
    payment_methods: list[str] = []


class VoidIn(Schema):
    reason: str = Field(min_length=3, max_length=300)


class ReturnLineIn(Schema):
    sale_item_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)


class RefundIn(Schema):
    method: PaymentMethod
    amount: DecimalStr = Field(gt=0)
    reference: str | None = None


class ReturnIn(Schema):
    client_txn_id: str = Field(min_length=8, max_length=100)
    reason: str = Field(min_length=2, max_length=300)
    restock: bool = True
    lines: list[ReturnLineIn] = Field(min_length=1)
    refunds: list[RefundIn] | None = None


class ReturnOut(Schema):
    id: uuid.UUID
    sale_id: uuid.UUID
    return_number: str
    reason: str
    restock: bool
    taxable_value: DecimalStr
    tax_total: DecimalStr
    refund_total: DecimalStr
    cost_reversal: DecimalStr
    returned_at: dt.datetime


class RegisterIn(Schema):
    name: str = Field(min_length=1, max_length=60)


class RegisterOut(Schema):
    id: uuid.UUID
    name: str
    is_active: bool
    open_session_id: uuid.UUID | None = None


class OpenSessionIn(Schema):
    register_id: uuid.UUID
    opening_float: DecimalStr = Field(default=Decimal("0"), ge=0)


class CloseSessionIn(Schema):
    counted_cash: DecimalStr = Field(ge=0)
    notes: str | None = None


class CashMoveIn(Schema):
    direction: Literal["in", "out"]
    amount: DecimalStr = Field(gt=0)
    reason: str = Field(min_length=2, max_length=200)


class SessionOut(Schema):
    id: uuid.UUID
    register_id: uuid.UUID
    status: str
    opened_by: uuid.UUID | None
    opened_at: dt.datetime
    opening_float: DecimalStr
    closed_at: dt.datetime | None
    expected_cash: DecimalStr | None
    counted_cash: DecimalStr | None
    variance: DecimalStr | None
    totals: dict[str, Any]


class PosProductOut(Schema):
    id: uuid.UUID
    name: str
    local_name: str | None
    sku: str
    product_type: str
    category_id: uuid.UUID | None
    unit_code: str
    selling_price: DecimalStr
    mrp: DecimalStr | None
    min_selling_price: DecimalStr | None
    price_includes_tax: bool
    tax_rate_code: str | None
    tax_rate_pct: DecimalStr  # GST + cess, 0 unless the business is GST-registered (regular)
    cess_pct: DecimalStr = Decimal("0")  # the cess part of tax_rate_pct (devices need it to compute totals exactly)
    barcodes: list[str]
    is_weighed: bool
    stock_qty: DecimalStr | None
    variant_attributes: dict[str, Any]


class PosOfferOut(Schema):
    id: uuid.UUID
    name: str
    kind: str
    rules: dict[str, Any]
    store_id: uuid.UUID | None
    starts_on: dt.date | None
    ends_on: dt.date | None
    days_of_week: list[int] | None
    start_hour: int | None
    end_hour: int | None


class PosLoyaltyOut(Schema):
    enabled: bool
    points_per_100: int
    rupee_value_per_point: DecimalStr


class PosOffersOut(Schema):
    """What the counter needs to price offers and points offline: running and scheduled offers for this store."""

    offers: list[PosOfferOut]
    loyalty: PosLoyaltyOut
    timezone: str


class PosCustomerOut(Schema):
    id: uuid.UUID
    name: str | None
    phone: str | None
    loyalty_points: int
