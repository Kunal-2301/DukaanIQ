import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import EmailStr, Field
from sqlalchemy import func, select

from app.core.deps import DB, AuthContext, require_perm
from app.core.schemas import DecimalStr, Page, PageParams, Schema
from app.products.service import get_product
from app.suppliers import service
from app.suppliers.models import Supplier, SupplierProduct, SupplierQuotation

router = APIRouter(prefix="/suppliers", tags=["suppliers"])
View = Annotated[AuthContext, Depends(require_perm("suppliers.view"))]
Manage = Annotated[AuthContext, Depends(require_perm("suppliers.manage"))]
Pay = Annotated[AuthContext, Depends(require_perm("procurement.invoice"))]


class SupplierIn(Schema):
    name: str = Field(min_length=2, max_length=200)
    contact_person: str | None = None
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    email: EmailStr | None = None
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    pincode: str | None = Field(default=None, pattern=r"^[1-9]\d{5}$")
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    payment_terms_days: int = Field(default=0, ge=0, le=365)
    lead_time_days: int = Field(default=1, ge=0, le=180)
    opening_balance: DecimalStr = Decimal("0")
    notes: str | None = None
    is_active: bool = True


class SupplierOut(SupplierIn):
    id: uuid.UUID
    email: str | None = None


class CatalogueIn(Schema):
    product_id: uuid.UUID
    purchase_unit_code: str | None = None
    units_per_purchase_unit: DecimalStr | None = Field(default=None, gt=0)
    price: DecimalStr | None = Field(default=None, ge=0)
    moq: DecimalStr | None = Field(default=None, gt=0)
    lead_time_days: int | None = None
    supplier_sku: str | None = None
    is_preferred: bool | None = None


class QuoteLine(Schema):
    product_id: uuid.UUID
    price: DecimalStr = Field(gt=0)
    unit_code: str
    min_qty: DecimalStr | None = None


class QuotationIn(Schema):
    quote_ref: str | None = None
    quote_date: dt.date
    valid_until: dt.date | None = None
    notes: str | None = None
    lines: list[QuoteLine] = Field(min_length=1)


class PaymentIn(Schema):
    amount: DecimalStr = Field(gt=0)
    method: Literal["cash", "upi", "bank_transfer", "cheque", "card"]
    paid_on: dt.date
    reference: str | None = None
    purchase_invoice_id: uuid.UUID | None = None
    notes: str | None = None


@router.get("", response_model=Page[SupplierOut])
def list_suppliers(ctx: View, db: DB, page: Annotated[PageParams, Depends()], active_only: bool = True) -> Page[SupplierOut]:
    q = select(Supplier).where(Supplier.org_id == ctx.require_org())
    if active_only:
        q = q.where(Supplier.is_active.is_(True))
    if page.q:
        q = q.where(Supplier.name.ilike(f"%{page.q}%") | Supplier.phone.ilike(f"%{page.q}%"))
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(Supplier.name).limit(page.limit).offset(page.offset))
    return Page(items=[SupplierOut.model_validate(r) for r in rows], total=total, limit=page.limit, offset=page.offset)


@router.post("", response_model=SupplierOut, status_code=201)
def create(data: SupplierIn, ctx: Manage, db: DB) -> SupplierOut:
    sup = Supplier(org_id=ctx.require_org(), is_demo=bool(ctx.org and ctx.org.is_demo), **data.model_dump())
    db.add(sup)
    db.commit()
    return SupplierOut.model_validate(sup)


@router.get("/price-increases")
def price_increases(ctx: View, db: DB, days: int = 30, min_pct: Decimal = Decimal("5")) -> list[dict]:
    return service.price_increases(db, ctx.require_org(), days=days, min_pct=min_pct)


@router.get("/compare/{product_id}")
def compare(product_id: uuid.UUID, ctx: View, db: DB) -> dict:
    return service.compare(db, ctx.require_org(), product_id)


@router.get("/prices")
def prices(ctx: View, db: DB, product_id: uuid.UUID | None = None, supplier_id: uuid.UUID | None = None) -> list[dict]:
    return [
        {
            "id": str(p.id),
            "supplier_id": str(p.supplier_id),
            "supplier_name": sn,
            "product_id": str(p.product_id),
            "product_name": pn,
            "price": str(p.price),
            "unit_code": p.unit_code,
            "price_per_stock_unit": str(p.price_per_stock_unit),
            "source": p.source,
            "source_ref": p.source_ref,
            "observed_on": p.observed_on.isoformat(),
            "valid_until": p.valid_until.isoformat() if p.valid_until else None,
            "verification_status": p.verification_status,
        }
        for p, sn, pn in service.price_history(db, ctx.require_org(), product_id=product_id, supplier_id=supplier_id)
    ]


@router.get("/{sid}", response_model=SupplierOut)
def get(sid: uuid.UUID, ctx: View, db: DB) -> SupplierOut:
    return SupplierOut.model_validate(service.get_supplier(db, ctx.require_org(), sid))


@router.put("/{sid}", response_model=SupplierOut)
def update(sid: uuid.UUID, data: SupplierIn, ctx: Manage, db: DB) -> SupplierOut:
    sup = service.get_supplier(db, ctx.require_org(), sid)
    for k, v in data.model_dump().items():
        setattr(sup, k, v)
    db.commit()
    return SupplierOut.model_validate(sup)


@router.get("/{sid}/summary")
def summary(sid: uuid.UUID, ctx: View, db: DB) -> dict:
    sup = service.get_supplier(db, ctx.require_org(), sid)
    return {
        "balance": service.balance(db, ctx.require_org(), sup),
        "performance": service.performance(db, ctx.require_org(), sup),
    }


@router.get("/{sid}/catalogue")
def catalogue(sid: uuid.UUID, ctx: View, db: DB) -> list[dict]:
    service.get_supplier(db, ctx.require_org(), sid)
    rows = db.scalars(select(SupplierProduct).where(SupplierProduct.supplier_id == sid))
    return [
        {
            "product_id": str(r.product_id),
            "purchase_unit_code": r.purchase_unit_code,
            "units_per_purchase_unit": str(r.units_per_purchase_unit),
            "last_price": str(r.last_price) if r.last_price is not None else None,
            "last_price_on": r.last_price_on.isoformat() if r.last_price_on else None,
            "moq": str(r.moq),
            "lead_time_days": r.lead_time_days,
            "is_preferred": r.is_preferred,
            "supplier_sku": r.supplier_sku,
        }
        for r in rows
    ]


@router.put("/{sid}/catalogue")
def upsert_catalogue(sid: uuid.UUID, data: CatalogueIn, ctx: Manage, db: DB) -> dict:
    org_id = ctx.require_org()
    sup = service.get_supplier(db, org_id, sid)
    p = get_product(db, org_id, data.product_id)
    sp = service.upsert_supplier_product(
        db,
        org_id,
        sup,
        p,
        purchase_unit_code=data.purchase_unit_code,
        units_per_purchase_unit=data.units_per_purchase_unit,
        price=data.price,
        moq=data.moq,
        lead_time_days=data.lead_time_days,
        supplier_sku=data.supplier_sku,
        is_preferred=data.is_preferred,
    )
    if data.price is not None:
        service.record_price(
            db,
            org_id,
            sup.id,
            p,
            price=data.price,
            unit_code=sp.purchase_unit_code,
            source="manual",
            observed_on=dt.date.today(),
            per_stock_factor=sp.units_per_purchase_unit,
            verification_status="unverified",
        )
    db.commit()
    return {"product_id": str(p.id), "purchase_unit_code": sp.purchase_unit_code}


@router.post("/{sid}/quotations", status_code=201)
def quotation(sid: uuid.UUID, data: QuotationIn, ctx: Manage, db: DB) -> dict:
    org_id = ctx.require_org()
    sup = service.get_supplier(db, org_id, sid)
    q = SupplierQuotation(
        org_id=org_id,
        supplier_id=sup.id,
        quote_ref=data.quote_ref,
        quote_date=data.quote_date,
        valid_until=data.valid_until,
        notes=data.notes,
    )
    db.add(q)
    db.flush()
    for ln in data.lines:
        p = get_product(db, org_id, ln.product_id)
        service.record_price(
            db,
            org_id,
            sup.id,
            p,
            price=ln.price,
            unit_code=ln.unit_code,
            source="quotation",
            source_ref=str(q.id),
            observed_on=data.quote_date,
            valid_until=data.valid_until,
            min_qty=ln.min_qty,
            verification_status="unverified",
        )
    db.commit()
    return {"id": str(q.id), "lines": len(data.lines)}


@router.get("/{sid}/payments")
def payments(sid: uuid.UUID, ctx: View, db: DB) -> list[dict]:
    sup = service.get_supplier(db, ctx.require_org(), sid)
    return [
        {
            "id": str(p.id),
            "amount": str(p.amount),
            "method": p.method,
            "paid_on": p.paid_on.isoformat(),
            "reference": p.reference,
            "purchase_invoice_id": str(p.purchase_invoice_id) if p.purchase_invoice_id else None,
        }
        for p in service.list_payments(db, sup)
    ]


@router.post("/{sid}/payments", status_code=201)
def pay(sid: uuid.UUID, data: PaymentIn, ctx: Pay, db: DB) -> dict:
    sup = service.get_supplier(db, ctx.require_org(), sid)
    p = service.record_payment(
        db, ctx, sup, data.amount, data.method, data.paid_on, data.reference, data.purchase_invoice_id, data.notes
    )
    db.commit()
    return {"id": str(p.id), "amount": str(p.amount)}
