import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import func, select

from app.core.deps import DB, StoreContext, store_perm
from app.core.schemas import Schema
from app.procurement import schemas as s
from app.procurement import service
from app.procurement.models import GoodsReceivedNote, PurchaseInvoice, PurchaseOrder, PurchaseRequisition
from app.suppliers.models import Supplier

router = APIRouter(prefix="/procurement", tags=["procurement"])
View = Annotated[StoreContext, Depends(store_perm("procurement.view"))]
Create = Annotated[StoreContext, Depends(store_perm("procurement.po.create"))]
Approve = Annotated[StoreContext, Depends(store_perm("procurement.po.approve"))]
Receive = Annotated[StoreContext, Depends(store_perm("procurement.receive"))]
Invoice = Annotated[StoreContext, Depends(store_perm("procurement.invoice"))]


class CancelIn(Schema):
    reason: str = Field(min_length=2, max_length=300)


def _po_out(db, po: PurchaseOrder) -> s.POOut:  # type: ignore[no-untyped-def]
    out = s.POOut.model_validate(po)
    sup = db.get(Supplier, po.supplier_id)
    out.supplier_name = sup.name if sup else None
    return out


@router.get("/orders")
def list_orders(
    sc: View,
    db: DB,
    status: str | None = None,
    supplier_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(le=200)] = 50,
    offset: int = 0,
) -> dict:
    q = select(PurchaseOrder).where(PurchaseOrder.store_id == sc.store_id)
    if status:
        q = q.where(PurchaseOrder.status.in_(status.split(",")))
    if supplier_id:
        q = q.where(PurchaseOrder.supplier_id == supplier_id)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(PurchaseOrder.created_at.desc()).limit(limit).offset(offset))
    return {"items": [_po_out(db, po) for po in rows], "total": total}


@router.post("/orders", response_model=s.POOut, status_code=201)
def create_order(data: s.POIn, sc: Create, db: DB) -> s.POOut:
    po = service.create_po(db, sc.auth, sc.store, data)
    db.commit()
    return _po_out(db, po)


@router.get("/orders/{po_id}", response_model=s.POOut)
def get_order(po_id: uuid.UUID, sc: View, db: DB) -> s.POOut:
    return _po_out(db, service.get_po(db, sc.org_id, po_id))


@router.post("/orders/{po_id}/submit", response_model=s.POOut)
def submit(po_id: uuid.UUID, sc: Create, db: DB) -> s.POOut:
    po = service.submit_po(db, sc.auth, service.get_po(db, sc.org_id, po_id, lock=True))
    db.commit()
    return _po_out(db, po)


@router.post("/orders/{po_id}/approve", response_model=s.POOut)
def approve(po_id: uuid.UUID, sc: Approve, db: DB) -> s.POOut:
    po = service.approve_po(db, sc.auth, service.get_po(db, sc.org_id, po_id, lock=True))
    db.commit()
    return _po_out(db, po)


@router.post("/orders/{po_id}/cancel", response_model=s.POOut)
def cancel(po_id: uuid.UUID, data: CancelIn, sc: Create, db: DB) -> s.POOut:
    po = service.cancel_po(db, sc.auth, service.get_po(db, sc.org_id, po_id, lock=True), data.reason)
    db.commit()
    return _po_out(db, po)


@router.post("/grns", response_model=s.GrnOut, status_code=201)
def receive(data: s.GrnIn, sc: Receive, db: DB) -> s.GrnOut:
    grn, warnings = service.receive_goods(db, sc.auth, sc.store, data)
    db.commit()
    out = s.GrnOut.model_validate(grn)
    out.warnings = warnings
    return out


@router.get("/grns")
def list_grns(sc: View, db: DB, limit: Annotated[int, Query(le=200)] = 50, offset: int = 0) -> list[s.GrnOut]:
    rows = db.scalars(
        select(GoodsReceivedNote)
        .where(GoodsReceivedNote.store_id == sc.store_id)
        .order_by(GoodsReceivedNote.received_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [s.GrnOut.model_validate(g) for g in rows]


@router.post("/invoices", status_code=201)
def record_invoice(data: s.InvoiceIn, sc: Invoice, db: DB) -> dict:
    if data.receive_stock:
        sc.auth.require("procurement.receive")
    inv, warnings = service.record_invoice(db, sc.auth, sc.store, data)
    db.commit()
    return {"invoice": s.InvoiceOut.model_validate(inv), "warnings": warnings}


@router.get("/invoices", response_model=list[s.InvoiceOut])
def list_invoices(
    sc: View,
    db: DB,
    supplier_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(le=200)] = 50,
    offset: int = 0,
) -> list[s.InvoiceOut]:
    q = select(PurchaseInvoice).where(PurchaseInvoice.store_id == sc.store_id)
    if supplier_id:
        q = q.where(PurchaseInvoice.supplier_id == supplier_id)
    if status:
        q = q.where(PurchaseInvoice.status.in_(status.split(",")))
    rows = db.scalars(q.order_by(PurchaseInvoice.invoice_date.desc()).limit(limit).offset(offset))
    return [s.InvoiceOut.model_validate(r) for r in rows]


@router.post("/returns", status_code=201)
def purchase_return(data: s.PurchaseReturnIn, sc: Receive, db: DB) -> dict:
    pr = service.purchase_return(db, sc.auth, sc.store, data)
    db.commit()
    return {"id": str(pr.id), "return_number": pr.return_number, "total_value": str(pr.total_value)}


@router.post("/requisitions", status_code=201)
def create_requisition(data: s.RequisitionIn, sc: View, db: DB) -> dict:
    req = service.create_requisition(db, sc.auth, sc.store, data)
    db.commit()
    return {"id": str(req.id), "status": req.status}


@router.get("/requisitions")
def list_requisitions(sc: View, db: DB, status: str = "open") -> list[dict]:
    rows = db.scalars(
        select(PurchaseRequisition).where(PurchaseRequisition.store_id == sc.store_id, PurchaseRequisition.status == status)
    )
    return [
        {
            "id": str(r.id),
            "status": r.status,
            "notes": r.notes,
            "created_at": r.created_at.isoformat(),
            "items": [{"product_id": str(i.product_id), "qty": str(i.qty), "note": i.note} for i in r.items],
        }
        for r in rows
    ]


@router.post("/requisitions/{req_id}/convert", response_model=s.POOut)
def convert(req_id: uuid.UUID, data: s.ConvertRequisitionIn, sc: Create, db: DB) -> s.POOut:
    po = service.convert_requisition(db, sc.auth, sc.store, req_id, data.supplier_id)
    db.commit()
    return _po_out(db, po)
