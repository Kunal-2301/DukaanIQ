from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from pydantic import Field

from app.core.schemas import DecimalStr, Schema


class POItemIn(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    unit_price: DecimalStr | None = Field(default=None, ge=0)
    tax_rate_pct: DecimalStr = Field(default=Decimal("0"), ge=0, le=100)


class POIn(Schema):
    supplier_id: uuid.UUID
    expected_date: dt.date | None = None
    notes: str | None = None
    items: list[POItemIn] = Field(min_length=1)
    submit: bool = False
    source: str = "manual"
    recommendation_id: uuid.UUID | None = None


class POItemOut(Schema):
    id: uuid.UUID
    product_id: uuid.UUID
    unit_code: str
    factor_to_stock: DecimalStr
    qty_ordered: DecimalStr
    qty_received: DecimalStr
    unit_price: DecimalStr
    tax_rate_pct: DecimalStr
    line_total: DecimalStr


class POOut(Schema):
    id: uuid.UUID
    store_id: uuid.UUID
    supplier_id: uuid.UUID
    po_number: str
    status: str
    order_date: dt.date
    expected_date: dt.date | None
    notes: str | None
    subtotal: DecimalStr
    tax_total: DecimalStr
    total: DecimalStr
    source: str
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: dt.datetime | None
    items: list[POItemOut]
    supplier_name: str | None = None


class GrnItemIn(Schema):
    product_id: uuid.UUID
    po_item_id: uuid.UUID | None = None
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    unit_cost: DecimalStr = Field(ge=0)
    batch_no: str | None = None
    mfg_date: dt.date | None = None
    expiry_date: dt.date | None = None


class GrnIn(Schema):
    supplier_id: uuid.UUID
    po_id: uuid.UUID | None = None
    supplier_invoice_no: str | None = None
    received_at: dt.datetime | None = None
    notes: str | None = None
    items: list[GrnItemIn] = Field(min_length=1)
    client_txn_id: str | None = Field(default=None, max_length=100)
    allow_over_receipt: bool = False


class GrnItemOut(Schema):
    id: uuid.UUID
    product_id: uuid.UUID
    unit_code: str
    qty: DecimalStr
    stock_qty: DecimalStr
    unit_cost: DecimalStr
    stock_unit_cost: DecimalStr
    line_value: DecimalStr
    po_unit_price: DecimalStr | None
    price_variance: DecimalStr | None
    batch_no: str | None
    expiry_date: dt.date | None


class GrnOut(Schema):
    id: uuid.UUID
    grn_number: str
    supplier_id: uuid.UUID
    po_id: uuid.UUID | None
    received_at: dt.datetime
    supplier_invoice_no: str | None
    total_value: DecimalStr
    items: list[GrnItemOut]
    warnings: list[str] = []


class InvoiceItemIn(Schema):
    product_id: uuid.UUID | None = None
    description: str = Field(min_length=1, max_length=300)
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    rate: DecimalStr = Field(ge=0)
    tax_rate_pct: DecimalStr = Field(default=Decimal("0"), ge=0, le=100)
    batch_no: str | None = None
    expiry_date: dt.date | None = None


class InvoiceIn(Schema):
    supplier_id: uuid.UUID
    invoice_no: str = Field(min_length=1, max_length=64)
    invoice_date: dt.date
    due_date: dt.date | None = None
    grn_id: uuid.UUID | None = None
    po_id: uuid.UUID | None = None
    discount: DecimalStr = Field(default=Decimal("0"), ge=0)
    other_charges: DecimalStr = Field(default=Decimal("0"), ge=0)
    inter_state: bool = False
    total: DecimalStr = Field(ge=0)
    items: list[InvoiceItemIn] = Field(min_length=1)
    receive_stock: bool = False
    accept_total_mismatch: bool = False
    notes: str | None = None
    document_id: uuid.UUID | None = None
    source: str = "manual"


class InvoiceOut(Schema):
    id: uuid.UUID
    supplier_id: uuid.UUID
    invoice_no: str
    invoice_date: dt.date
    due_date: dt.date | None
    grn_id: uuid.UUID | None
    subtotal: DecimalStr
    discount: DecimalStr
    cgst: DecimalStr
    sgst: DecimalStr
    igst: DecimalStr
    other_charges: DecimalStr
    total: DecimalStr
    amount_paid: DecimalStr
    status: str
    source: str


class ReturnItemIn(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    batch_id: uuid.UUID | None = None


class PurchaseReturnIn(Schema):
    supplier_id: uuid.UUID
    grn_id: uuid.UUID | None = None
    reason: str = Field(min_length=2, max_length=300)
    items: list[ReturnItemIn] = Field(min_length=1)


class RequisitionItemIn(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    note: str | None = Field(default=None, max_length=500)


class RequisitionIn(Schema):
    notes: str | None = Field(default=None, max_length=2000)
    items: list[RequisitionItemIn] = Field(min_length=1, max_length=500)


class ConvertRequisitionIn(Schema):
    supplier_id: uuid.UUID
