"""Suppliers, supplier catalogues, price observations (with provenance), comparison and outstanding balances."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import AuthContext
from app.core.errors import NotFound, ValidationFailed
from app.core.money import ZERO, q2, q6
from app.procurement.models import GoodsReceivedNote, PurchaseInvoice, PurchaseOrder, PurchaseReturn
from app.products.models import Product
from app.products.units import factor
from app.suppliers.models import Supplier, SupplierPayment, SupplierPrice, SupplierProduct


def get_supplier(db: Session, org_id: uuid.UUID, sid: uuid.UUID) -> Supplier:
    s = db.scalar(select(Supplier).where(Supplier.id == sid, Supplier.org_id == org_id))
    if not s:
        raise NotFound("Supplier not found")
    return s


def upsert_supplier_product(
    db: Session,
    org_id: uuid.UUID,
    supplier: Supplier,
    product: Product,
    *,
    purchase_unit_code: str | None = None,
    units_per_purchase_unit: Decimal | None = None,
    price: Decimal | None = None,
    moq: Decimal | None = None,
    lead_time_days: int | None = None,
    supplier_sku: str | None = None,
    is_preferred: bool | None = None,
    observed_on: dt.date | None = None,
) -> SupplierProduct:
    sp = db.scalar(
        select(SupplierProduct).where(SupplierProduct.supplier_id == supplier.id, SupplierProduct.product_id == product.id)
    )
    unit = purchase_unit_code or (sp.purchase_unit_code if sp else product.unit_code)
    if units_per_purchase_unit is None:
        try:
            units_per_purchase_unit = factor(db, product, unit)
        except ValidationFailed:
            units_per_purchase_unit = sp.units_per_purchase_unit if sp else Decimal("1")
    if not sp:
        sp = SupplierProduct(
            org_id=org_id,
            supplier_id=supplier.id,
            product_id=product.id,
            purchase_unit_code=unit,
            units_per_purchase_unit=units_per_purchase_unit,
        )
        db.add(sp)
    sp.purchase_unit_code, sp.units_per_purchase_unit = unit, units_per_purchase_unit
    if price is not None:
        sp.last_price, sp.last_price_on = q6(price), observed_on or dt.date.today()
    for k, v in (
        ("moq", moq),
        ("lead_time_days", lead_time_days),
        ("supplier_sku", supplier_sku),
        ("is_preferred", is_preferred),
    ):
        if v is not None:
            setattr(sp, k, v)
    db.flush()
    return sp


def record_price(
    db: Session,
    org_id: uuid.UUID,
    supplier_id: uuid.UUID,
    product: Product,
    *,
    price: Decimal,
    unit_code: str,
    source: str,
    observed_on: dt.date,
    source_ref: str | None = None,
    valid_until: dt.date | None = None,
    min_qty: Decimal | None = None,
    conditions: str | None = None,
    verification_status: str = "verified",
    per_stock_factor: Decimal | None = None,
) -> SupplierPrice:
    f = per_stock_factor if per_stock_factor is not None else factor(db, product, unit_code)
    row = SupplierPrice(
        org_id=org_id,
        supplier_id=supplier_id,
        product_id=product.id,
        price=q6(price),
        unit_code=unit_code,
        price_per_stock_unit=q6(Decimal(price) / f),
        source=source,
        source_ref=source_ref,
        observed_on=observed_on,
        valid_until=valid_until,
        min_qty=min_qty,
        conditions=conditions,
        verification_status=verification_status,
    )
    db.add(row)
    return row


def price_history(
    db: Session,
    org_id: uuid.UUID,
    *,
    product_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    limit: int = 200,
) -> list[tuple[SupplierPrice, str, str]]:
    q = (
        select(SupplierPrice, Supplier.name, Product.name)
        .join(Supplier, Supplier.id == SupplierPrice.supplier_id)
        .join(Product, Product.id == SupplierPrice.product_id)
        .where(SupplierPrice.org_id == org_id)
    )
    if product_id:
        q = q.where(SupplierPrice.product_id == product_id)
    if supplier_id:
        q = q.where(SupplierPrice.supplier_id == supplier_id)
    return list(
        db.execute(q.order_by(SupplierPrice.observed_on.desc(), SupplierPrice.created_at.desc()).limit(limit)).tuples()
    )


def compare(db: Session, org_id: uuid.UUID, product_id: uuid.UUID, as_of: dt.date | None = None) -> dict:
    """Effective price per stock unit by supplier: latest observation per supplier, with age and provenance.
    'Effective' = price excl. tax per stock unit; MOQ and lead time shown so the owner can weigh them."""
    as_of = as_of or dt.date.today()
    product = db.scalar(select(Product).where(Product.id == product_id, Product.org_id == org_id))
    if not product:
        raise NotFound("Product not found")
    latest: dict[uuid.UUID, SupplierPrice] = {}
    for row in db.scalars(
        select(SupplierPrice)
        .where(SupplierPrice.org_id == org_id, SupplierPrice.product_id == product_id, SupplierPrice.observed_on <= as_of)
        .order_by(SupplierPrice.observed_on.desc(), SupplierPrice.created_at.desc())
    ):
        latest.setdefault(row.supplier_id, row)
    catalogue = {
        sp.supplier_id: sp for sp in db.scalars(select(SupplierProduct).where(SupplierProduct.product_id == product_id))
    }
    names = {s.id: s for s in db.scalars(select(Supplier).where(Supplier.id.in_(list(latest) or [uuid.uuid4()])))}
    options = []
    for sid, row in latest.items():
        sup, sp = names[sid], catalogue.get(sid)
        age = (as_of - row.observed_on).days
        options.append(
            {
                "supplier_id": str(sid),
                "supplier_name": sup.name,
                "price": str(row.price),
                "unit_code": row.unit_code,
                "price_per_stock_unit": str(row.price_per_stock_unit),
                "stock_unit": product.unit_code,
                "observed_on": row.observed_on.isoformat(),
                "age_days": age,
                "source": row.source,
                "verification_status": row.verification_status,
                "is_expired": bool(row.valid_until and row.valid_until < as_of),
                "moq": str(sp.moq) if sp else None,
                "lead_time_days": (sp.lead_time_days if sp and sp.lead_time_days is not None else sup.lead_time_days),
                "stale": age > 60,
            }
        )
    options.sort(key=lambda o: Decimal(str(o["price_per_stock_unit"])))
    best = options[0] if options else None
    return {
        "product_id": str(product_id),
        "product_name": product.name,
        "options": options,
        "cheapest_supplier_id": best["supplier_id"] if best else None,
        "note": "Prices are the latest recorded observation per supplier (excl. tax). Observations older than 60 "
        "days are marked stale and may not reflect today's rates.",
    }


def price_increases(db: Session, org_id: uuid.UUID, *, days: int = 30, min_pct: Decimal = Decimal("5")) -> list[dict]:
    """Supplier price rises: compares each supplier+product's latest observation in the window with the previous one."""
    since = dt.date.today() - dt.timedelta(days=days)
    rows = db.execute(
        select(SupplierPrice, Supplier.name, Product.name)
        .join(Supplier, Supplier.id == SupplierPrice.supplier_id)
        .join(Product, Product.id == SupplierPrice.product_id)
        .where(SupplierPrice.org_id == org_id)
        .order_by(SupplierPrice.supplier_id, SupplierPrice.product_id, SupplierPrice.observed_on, SupplierPrice.created_at)
    ).all()
    series: dict[tuple, list] = {}
    for sp, sname, pname in rows:
        series.setdefault((sp.supplier_id, sp.product_id), []).append((sp, sname, pname))
    out = []
    for seq in series.values():
        if len(seq) < 2:
            continue
        (cur, sname, pname), (prev, _, _) = seq[-1], seq[-2]
        if cur.observed_on < since or not prev.price_per_stock_unit:
            continue
        change = (
            (Decimal(cur.price_per_stock_unit) - Decimal(prev.price_per_stock_unit))
            / Decimal(prev.price_per_stock_unit)
            * 100
        )
        if change >= min_pct:
            out.append(
                {
                    "supplier_id": str(cur.supplier_id),
                    "supplier_name": sname,
                    "product_id": str(cur.product_id),
                    "product_name": pname,
                    "previous": str(prev.price_per_stock_unit),
                    "previous_on": prev.observed_on.isoformat(),
                    "current": str(cur.price_per_stock_unit),
                    "current_on": cur.observed_on.isoformat(),
                    "change_pct": str(q2(change)),
                    "source": cur.source,
                }
            )
    return sorted(out, key=lambda o: -Decimal(o["change_pct"]))


def balance(db: Session, org_id: uuid.UUID, supplier: Supplier) -> dict:
    invoiced = (
        db.scalar(
            select(func.coalesce(func.sum(PurchaseInvoice.total), 0)).where(PurchaseInvoice.supplier_id == supplier.id)
        )
        or ZERO
    )
    paid = (
        db.scalar(
            select(func.coalesce(func.sum(SupplierPayment.amount), 0)).where(SupplierPayment.supplier_id == supplier.id)
        )
        or ZERO
    )
    returns = (
        db.scalar(
            select(func.coalesce(func.sum(PurchaseReturn.total_value), 0)).where(PurchaseReturn.supplier_id == supplier.id)
        )
        or ZERO
    )
    outstanding = Decimal(supplier.opening_balance) + Decimal(invoiced) - Decimal(paid) - Decimal(returns)
    return {
        "opening_balance": str(supplier.opening_balance),
        "invoiced": str(q2(invoiced)),
        "paid": str(q2(paid)),
        "returns_credit": str(q2(returns)),
        "outstanding": str(q2(outstanding)),
        "basis": "Outstanding = opening balance + purchase invoices - payments - purchase returns.",
    }


def performance(db: Session, org_id: uuid.UUID, supplier: Supplier) -> dict:
    """Lead time and fill-rate from actual POs and GRNs."""
    pos = db.scalars(
        select(PurchaseOrder).where(
            PurchaseOrder.supplier_id == supplier.id, PurchaseOrder.status.in_(("partially_received", "received", "closed"))
        )
    ).all()
    lead_days, ordered, received = [], ZERO, ZERO
    for po in pos:
        first_grn = db.scalar(select(func.min(GoodsReceivedNote.received_at)).where(GoodsReceivedNote.po_id == po.id))
        if first_grn:
            lead_days.append((first_grn.date() - po.order_date).days)
        for it in po.items:
            ordered += Decimal(it.qty_ordered)
            received += Decimal(it.qty_received)
    on_time = None
    if pos:
        late = 0
        for po in pos:
            g = db.scalar(select(func.min(GoodsReceivedNote.received_at)).where(GoodsReceivedNote.po_id == po.id))
            if po.expected_date and g and g.date() > po.expected_date:
                late += 1
        on_time = str(q2(Decimal(len(pos) - late) / len(pos) * 100))
    return {
        "completed_orders": len(pos),
        "avg_lead_time_days": str(q2(Decimal(sum(lead_days)) / len(lead_days))) if lead_days else None,
        "configured_lead_time_days": supplier.lead_time_days,
        "fill_rate_pct": str(q2(received / ordered * 100)) if ordered else None,
        "on_time_pct": on_time,
    }


def list_payments(db: Session, supplier: Supplier) -> list[SupplierPayment]:
    return list(
        db.scalars(
            select(SupplierPayment)
            .where(SupplierPayment.supplier_id == supplier.id)
            .order_by(SupplierPayment.paid_on.desc())
        )
    )


def record_payment(
    db: Session,
    ctx: AuthContext,
    supplier: Supplier,
    amount: Decimal,
    method: str,
    paid_on: dt.date,
    reference: str | None,
    invoice_id: uuid.UUID | None,
    notes: str | None,
) -> SupplierPayment:
    if amount <= 0:
        raise ValidationFailed("Payment amount must be positive")
    inv = None
    if invoice_id:
        inv = db.scalar(
            select(PurchaseInvoice)
            .where(PurchaseInvoice.id == invoice_id, PurchaseInvoice.supplier_id == supplier.id)
            .with_for_update()
        )
        if not inv:
            raise NotFound("Invoice not found for this supplier")
        due = Decimal(inv.total) - Decimal(inv.amount_paid)
        if amount > due:
            raise ValidationFailed(f"Payment exceeds the invoice balance of ₹{q2(due)}")
        inv.amount_paid = q2(Decimal(inv.amount_paid) + amount)
        inv.status = "paid" if inv.amount_paid >= inv.total else "partially_paid"
    pay = SupplierPayment(
        org_id=supplier.org_id,
        supplier_id=supplier.id,
        purchase_invoice_id=invoice_id,
        amount=q2(amount),
        method=method,
        reference=reference,
        paid_on=paid_on,
        notes=notes,
        recorded_by=ctx.user_id,
    )
    db.add(pay)
    db.flush()
    from app.audit import service as audit

    audit.record(
        db,
        "supplier.payment_recorded",
        ctx=ctx,
        entity_type="supplier_payment",
        entity_id=pay.id,
        data={"amount": str(pay.amount), "supplier_id": str(supplier.id)},
    )
    return pay
