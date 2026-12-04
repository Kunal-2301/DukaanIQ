"""Procurement: requisitions -> purchase orders (approval) -> goods receipt (inventory) -> purchase invoices -> returns."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.money import ZERO, q2, q4, q6
from app.inventory import service as inventory
from app.organisations.models import Store
from app.organisations.service import next_document_number
from app.procurement import schemas as s
from app.procurement.models import (
    GoodsReceivedNote,
    GrnItem,
    PurchaseInvoice,
    PurchaseInvoiceItem,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseRequisition,
    PurchaseRequisitionItem,
    PurchaseReturn,
    PurchaseReturnItem,
)
from app.products.models import Product
from app.products.units import factor, to_stock_qty
from app.suppliers import service as suppliers
from app.suppliers.models import SupplierProduct
from app.sync.guard import assert_store_writable

OVER_RECEIPT_TOLERANCE = Decimal("0.10")  # 10% over the ordered quantity
PRICE_VARIANCE_WARN_PCT = Decimal("5")
TOTAL_TOLERANCE = Decimal("1.00")


def _product(db: Session, org_id: uuid.UUID, pid: uuid.UUID) -> Product:
    p = db.scalar(select(Product).where(Product.id == pid, Product.org_id == org_id))
    if not p:
        raise NotFound("Product not found")
    return p


def get_po(db: Session, org_id: uuid.UUID, po_id: uuid.UUID, *, lock: bool = False) -> PurchaseOrder:
    q = select(PurchaseOrder).where(PurchaseOrder.id == po_id, PurchaseOrder.org_id == org_id)
    po = db.scalar(q.with_for_update() if lock else q)
    if not po:
        raise NotFound("Purchase order not found")
    return po


def create_po(db: Session, ctx: AuthContext, store: Store, data: s.POIn) -> PurchaseOrder:
    assert_store_writable(db, store.id)
    org_id = store.org_id
    supplier = suppliers.get_supplier(db, org_id, data.supplier_id)
    po = PurchaseOrder(
        org_id=org_id,
        store_id=store.id,
        supplier_id=supplier.id,
        order_date=dt.date.today(),
        expected_date=data.expected_date or dt.date.today() + dt.timedelta(days=supplier.lead_time_days),
        notes=data.notes,
        created_by=ctx.user_id,
        source=data.source,
        recommendation_id=data.recommendation_id,
        po_number=next_document_number(db, org_id, store, "purchase_order", "PO"),
    )
    sub = tax = ZERO
    for it in data.items:
        p = _product(db, org_id, it.product_id)
        if p.product_type in ("menu_item", "variant_parent"):
            raise ValidationFailed(f"{p.name} cannot be purchased (it is not a stock item)")
        sp = db.scalar(
            select(SupplierProduct).where(SupplierProduct.supplier_id == supplier.id, SupplierProduct.product_id == p.id)
        )
        unit = it.unit_code or (sp.purchase_unit_code if sp else p.unit_code)
        f = factor(db, p, unit)
        price = it.unit_price if it.unit_price is not None else (sp.last_price if sp and sp.last_price else None)
        if price is None:
            raise ValidationFailed(f"Enter a purchase price for {p.name}")
        line = q2(Decimal(it.qty) * Decimal(price))
        sub += line
        tax += q2(line * Decimal(it.tax_rate_pct) / 100)
        po.items.append(
            PurchaseOrderItem(
                org_id=org_id,
                product_id=p.id,
                unit_code=unit,
                factor_to_stock=f,
                qty_ordered=q4(it.qty),
                unit_price=q6(price),
                tax_rate_pct=it.tax_rate_pct,
                line_total=line,
            )
        )
    po.subtotal, po.tax_total, po.total = q2(sub), q2(tax), q2(sub + tax)
    db.add(po)
    db.flush()
    audit.record(
        db,
        "procurement.po_created",
        ctx=ctx,
        store_id=store.id,
        entity_type="purchase_order",
        entity_id=po.id,
        data={"total": str(po.total), "source": data.source},
    )
    if data.submit:
        submit_po(db, ctx, po)
    return po


def submit_po(db: Session, ctx: AuthContext, po: PurchaseOrder) -> PurchaseOrder:
    if po.status != "draft":
        raise ValidationFailed(f"Only draft orders can be submitted (current: {po.status})")
    po.status = "pending_approval"
    audit.record(db, "procurement.po_submitted", ctx=ctx, entity_type="purchase_order", entity_id=po.id)
    return po


def approve_po(db: Session, ctx: AuthContext, po: PurchaseOrder) -> PurchaseOrder:
    if not ctx.has("procurement.po.approve"):
        raise Forbidden("Approval permission required", details={"missing": ["procurement.po.approve"]})
    if po.status not in ("draft", "pending_approval"):
        raise ValidationFailed(f"Order cannot be approved from status {po.status}")
    po.status, po.approved_by, po.approved_at = "approved", ctx.user_id, utcnow()
    audit.record(
        db, "procurement.po_approved", ctx=ctx, entity_type="purchase_order", entity_id=po.id, data={"total": str(po.total)}
    )
    return po


def cancel_po(db: Session, ctx: AuthContext, po: PurchaseOrder, reason: str) -> PurchaseOrder:
    if po.status in ("received", "closed", "cancelled"):
        raise ValidationFailed(f"Order is already {po.status}")
    if any(Decimal(i.qty_received) > 0 for i in po.items):
        po.status = "closed"  # partially received: close the remainder instead of cancelling history
    else:
        po.status = "cancelled"
    po.cancelled_reason = reason
    audit.record(
        db,
        "procurement.po_cancelled",
        ctx=ctx,
        entity_type="purchase_order",
        entity_id=po.id,
        data={"reason": reason, "status": po.status},
    )
    return po


def receive_goods(db: Session, ctx: AuthContext, store: Store, data: s.GrnIn) -> tuple[GoodsReceivedNote, list[str]]:
    org_id = store.org_id
    if data.client_txn_id:
        existing = db.scalar(
            select(GoodsReceivedNote).where(
                GoodsReceivedNote.org_id == org_id, GoodsReceivedNote.client_txn_id == data.client_txn_id
            )
        )
        if existing:
            return existing, ["Duplicate submission ignored (already received)"]
    supplier = suppliers.get_supplier(db, org_id, data.supplier_id)
    po = None
    po_items: dict[uuid.UUID, PurchaseOrderItem] = {}
    if data.po_id:
        po = get_po(db, org_id, data.po_id, lock=True)
        if po.supplier_id != supplier.id:
            raise ValidationFailed("This purchase order belongs to a different supplier")
        if po.status not in ("approved", "partially_received"):
            raise ValidationFailed(f"Goods can only be received against an approved order (status: {po.status})")
        if po.store_id != store.id:
            raise ValidationFailed("This purchase order is for a different store")
        po_items = {i.id: i for i in po.items}
    received_at = data.received_at or utcnow()
    grn = GoodsReceivedNote(
        org_id=org_id,
        store_id=store.id,
        supplier_id=supplier.id,
        po_id=po.id if po else None,
        grn_number=next_document_number(db, org_id, store, "grn", "GRN"),
        received_at=received_at,
        supplier_invoice_no=data.supplier_invoice_no,
        notes=data.notes,
        received_by=ctx.user_id,
        client_txn_id=data.client_txn_id,
    )
    db.add(grn)
    db.flush()
    warnings: list[str] = []
    total = ZERO
    for it in sorted(data.items, key=lambda i: str(i.product_id)):
        p = _product(db, org_id, it.product_id)
        if not p.track_inventory:
            raise ValidationFailed(f"{p.name} is not a stock item")
        poi = None
        if it.po_item_id:
            poi = po_items.get(it.po_item_id)
            if not poi or poi.product_id != p.id:
                raise ValidationFailed("Line does not match the purchase order")
        elif po:
            poi = next((i for i in po.items if i.product_id == p.id), None)
        unit = it.unit_code or (poi.unit_code if poi else p.unit_code)
        f = poi.factor_to_stock if poi and unit == poi.unit_code else factor(db, p, unit)
        stock_qty = q4(Decimal(it.qty) * Decimal(f))
        stock_cost = q6(Decimal(it.unit_cost) / Decimal(f))
        variance = None
        if poi:
            remaining = Decimal(poi.qty_ordered) - Decimal(poi.qty_received)
            qty_in_po_unit = Decimal(it.qty) if unit == poi.unit_code else stock_qty / Decimal(poi.factor_to_stock)
            if qty_in_po_unit > remaining * (1 + OVER_RECEIPT_TOLERANCE) and not data.allow_over_receipt:
                raise ValidationFailed(
                    f"{p.name}: receiving {q4(qty_in_po_unit)} but only {q4(remaining)} {poi.unit_code} outstanding",
                    code="over_receipt",
                )
            poi.qty_received = q4(Decimal(poi.qty_received) + qty_in_po_unit)
            po_price_per_stock = Decimal(poi.unit_price) / Decimal(poi.factor_to_stock)
            variance = q2((stock_cost - po_price_per_stock) * stock_qty)
            if (
                po_price_per_stock
                and abs(stock_cost - po_price_per_stock) / po_price_per_stock * 100 > PRICE_VARIANCE_WARN_PCT
            ):
                warnings.append(
                    f"{p.name}: received cost differs from PO price by more than "
                    f"{PRICE_VARIANCE_WARN_PCT}% (variance ₹{variance})"
                )
        if p.track_expiry and not it.expiry_date and not p.shelf_life_days:
            warnings.append(f"{p.name}: no expiry date recorded for an expiry-tracked product")
        _, batch = inventory.receive(
            db,
            org_id=org_id,
            store_id=store.id,
            product=p,
            qty=stock_qty,
            unit_cost=stock_cost,
            movement_type="purchase_receipt",
            batch_no=it.batch_no,
            expiry_date=it.expiry_date,
            mfg_date=it.mfg_date,
            reference_type="grn",
            reference_id=grn.id,
            user_id=ctx.user_id,
            occurred_at=received_at,
        )
        line_value = q2(Decimal(it.qty) * Decimal(it.unit_cost))
        total += line_value
        grn.items.append(
            GrnItem(
                org_id=org_id,
                po_item_id=poi.id if poi else None,
                product_id=p.id,
                unit_code=unit,
                factor_to_stock=f,
                qty=q4(it.qty),
                stock_qty=stock_qty,
                unit_cost=q6(it.unit_cost),
                stock_unit_cost=stock_cost,
                line_value=line_value,
                po_unit_price=poi.unit_price if poi else None,
                price_variance=variance,
                batch_no=it.batch_no,
                mfg_date=it.mfg_date,
                expiry_date=it.expiry_date,
                batch_id=batch.id if batch else None,
            )
        )
        suppliers.record_price(
            db,
            org_id,
            supplier.id,
            p,
            price=Decimal(it.unit_cost),
            unit_code=unit,
            source="grn",
            source_ref=grn.grn_number,
            observed_on=received_at.date(),
            per_stock_factor=Decimal(f),
        )
        suppliers.upsert_supplier_product(
            db,
            org_id,
            supplier,
            p,
            purchase_unit_code=unit,
            units_per_purchase_unit=Decimal(f),
            price=Decimal(it.unit_cost),
            observed_on=received_at.date(),
        )
    grn.total_value = q2(total)
    if po:
        fully = all(Decimal(i.qty_received) >= Decimal(i.qty_ordered) for i in po.items)
        po.status = "received" if fully else "partially_received"
    audit.record(
        db,
        "procurement.goods_received",
        ctx=ctx,
        store_id=store.id,
        entity_type="grn",
        entity_id=grn.id,
        data={"total": str(grn.total_value), "po_id": str(po.id) if po else None},
    )
    return grn, warnings


def record_invoice(db: Session, ctx: AuthContext, store: Store, data: s.InvoiceIn) -> tuple[PurchaseInvoice, list[str]]:
    org_id = store.org_id
    supplier = suppliers.get_supplier(db, org_id, data.supplier_id)
    dup = db.scalar(
        select(PurchaseInvoice).where(
            PurchaseInvoice.org_id == org_id,
            PurchaseInvoice.supplier_id == supplier.id,
            PurchaseInvoice.invoice_no == data.invoice_no.strip(),
        )
    )
    if dup:
        raise Conflict(
            f"Invoice {data.invoice_no} from {supplier.name} is already recorded",
            code="duplicate_invoice",
            details={"invoice_id": str(dup.id)},
        )
    sub = gst = ZERO
    items = []
    for it in data.items:
        line = q2(Decimal(it.qty) * Decimal(it.rate))
        t = q2(line * Decimal(it.tax_rate_pct) / 100)
        sub += line
        gst += t
        if it.product_id:
            _product(db, org_id, it.product_id)
        items.append(
            PurchaseInvoiceItem(
                org_id=org_id,
                product_id=it.product_id,
                description=it.description,
                qty=q4(it.qty),
                unit_code=it.unit_code,
                rate=q6(it.rate),
                tax_rate_pct=it.tax_rate_pct,
                tax_amount=t,
                line_total=line + t,
            )
        )
    computed = q2(sub - Decimal(data.discount) + gst + Decimal(data.other_charges))
    warnings = []
    if abs(computed - Decimal(data.total)) > TOTAL_TOLERANCE:
        msg = f"Invoice total ₹{data.total} does not match the computed total ₹{computed}"
        if not data.accept_total_mismatch:
            raise ValidationFailed(msg, code="total_mismatch", details={"computed": str(computed)})
        warnings.append(msg + " (accepted by user)")
    cgst = sgst = igst = ZERO
    if data.inter_state:
        igst = gst
    else:
        cgst = q2(gst / 2)
        sgst = gst - cgst
    inv = PurchaseInvoice(
        org_id=org_id,
        store_id=store.id,
        supplier_id=supplier.id,
        invoice_no=data.invoice_no.strip(),
        invoice_date=data.invoice_date,
        due_date=data.due_date or data.invoice_date + dt.timedelta(days=supplier.payment_terms_days),
        grn_id=data.grn_id,
        po_id=data.po_id,
        subtotal=q2(sub),
        discount=data.discount,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        other_charges=data.other_charges,
        total=q2(data.total),
        source=data.source,
        document_id=data.document_id,
        notes=data.notes,
        recorded_by=ctx.user_id,
    )
    inv.items = items
    db.add(inv)
    db.flush()
    for it in data.items:
        if it.product_id:
            p = _product(db, org_id, it.product_id)
            unit = it.unit_code or p.unit_code
            suppliers.record_price(
                db,
                org_id,
                supplier.id,
                p,
                price=Decimal(it.rate),
                unit_code=unit,
                source="purchase_invoice" if data.source == "manual" else "document",
                source_ref=inv.invoice_no,
                observed_on=data.invoice_date,
            )
    if data.receive_stock:
        if data.grn_id:
            raise ValidationFailed("This invoice is already linked to a goods receipt")
        lines = [it for it in data.items if it.product_id]
        if not lines:
            raise ValidationFailed("No catalogue products on this invoice to receive")
        grn, w = receive_goods(
            db,
            ctx,
            store,
            s.GrnIn(
                supplier_id=supplier.id,
                po_id=data.po_id,
                supplier_invoice_no=inv.invoice_no,
                items=[
                    s.GrnItemIn(
                        product_id=it.product_id,
                        qty=it.qty,
                        unit_code=it.unit_code,
                        unit_cost=it.rate,
                        batch_no=it.batch_no,
                        expiry_date=it.expiry_date,
                    )
                    for it in lines
                ],
            ),
        )
        inv.grn_id = grn.id
        warnings += w
    audit.record(
        db,
        "procurement.invoice_recorded",
        ctx=ctx,
        store_id=store.id,
        entity_type="purchase_invoice",
        entity_id=inv.id,
        data={"total": str(inv.total), "source": data.source},
    )
    return inv, warnings


def purchase_return(db: Session, ctx: AuthContext, store: Store, data: s.PurchaseReturnIn) -> PurchaseReturn:
    org_id = store.org_id
    supplier = suppliers.get_supplier(db, org_id, data.supplier_id)
    pr = PurchaseReturn(
        org_id=org_id,
        store_id=store.id,
        supplier_id=supplier.id,
        grn_id=data.grn_id,
        reason=data.reason,
        created_by=ctx.user_id,
        return_number=next_document_number(db, org_id, store, "purchase_return", "PR"),
    )
    db.add(pr)
    db.flush()
    total = ZERO
    for it in sorted(data.items, key=lambda i: str(i.product_id)):
        p = _product(db, org_id, it.product_id)
        sq = to_stock_qty(db, p, it.qty, it.unit_code)
        mvs = inventory.consume(
            db,
            org_id=org_id,
            store_id=store.id,
            product=p,
            qty=sq,
            movement_type="purchase_return",
            reference_type="purchase_return",
            reference_id=pr.id,
            user_id=ctx.user_id,
            reason=data.reason,
            batch_id=it.batch_id,
        )
        value = sum((-m.value for m in mvs), ZERO)
        total += value
        pr.items.append(
            PurchaseReturnItem(org_id=org_id, product_id=p.id, qty=sq, unit_cost=q6(value / sq), batch_id=it.batch_id)
        )
    pr.total_value = q2(total)
    audit.record(
        db,
        "procurement.purchase_return",
        ctx=ctx,
        store_id=store.id,
        entity_type="purchase_return",
        entity_id=pr.id,
        data={"value": str(pr.total_value)},
    )
    return pr


def create_requisition(db: Session, ctx: AuthContext, store: Store, data: s.RequisitionIn) -> PurchaseRequisition:
    req = PurchaseRequisition(org_id=store.org_id, store_id=store.id, notes=data.notes, requested_by=ctx.user_id)
    for it in data.items:
        p = _product(db, store.org_id, uuid.UUID(str(it["product_id"])))
        qty = Decimal(str(it["qty"]))
        if qty <= 0:
            raise ValidationFailed("Quantity must be positive")
        req.items.append(PurchaseRequisitionItem(org_id=store.org_id, product_id=p.id, qty=q4(qty), note=it.get("note")))
    db.add(req)
    db.flush()
    return req


def convert_requisition(
    db: Session, ctx: AuthContext, store: Store, req_id: uuid.UUID, supplier_id: uuid.UUID
) -> PurchaseOrder:
    req = db.scalar(
        select(PurchaseRequisition).where(PurchaseRequisition.id == req_id, PurchaseRequisition.store_id == store.id)
    )
    if not req:
        raise NotFound("Requisition not found")
    if req.status != "open":
        raise ValidationFailed(f"Requisition is {req.status}")
    po = create_po(
        db,
        ctx,
        store,
        s.POIn(
            supplier_id=supplier_id,
            source="requisition",
            items=[
                s.POItemIn(
                    product_id=i.product_id,
                    qty=i.qty,  # stock units
                    unit_code=_product(db, store.org_id, i.product_id).unit_code,
                )
                for i in req.items
            ],
        ),
    )
    req.status, req.purchase_order_id = "converted", po.id
    return po
