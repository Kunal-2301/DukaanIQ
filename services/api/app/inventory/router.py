import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from app.core.deps import DB, StoreContext, store_perm
from app.core.schemas import DecimalStr, Schema
from app.inventory import service

router = APIRouter(prefix="/inventory", tags=["inventory"])
View = Annotated[StoreContext, Depends(store_perm("inventory.view"))]
Adjust = Annotated[StoreContext, Depends(store_perm("inventory.adjust"))]
Transfer = Annotated[StoreContext, Depends(store_perm("inventory.transfer"))]
Count = Annotated[StoreContext, Depends(store_perm("inventory.count"))]


class OpeningLine(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    unit_cost: DecimalStr = Field(ge=0)
    batch_no: str | None = None
    expiry_date: dt.date | None = None


class OpeningIn(Schema):
    items: list[OpeningLine] = Field(min_length=1)


class AdjustLine(Schema):
    product_id: uuid.UUID
    qty_delta: DecimalStr
    unit_cost: DecimalStr | None = Field(default=None, ge=0)
    batch_id: uuid.UUID | None = None
    batch_no: str | None = None
    expiry_date: dt.date | None = None


class AdjustIn(Schema):
    reason_code: Literal["damage", "theft", "correction", "found", "expired", "internal_use", "other"]
    notes: str | None = None
    items: list[AdjustLine] = Field(min_length=1)
    client_txn_id: str | None = None


class WastageIn(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None
    reason: Literal["expired", "damaged", "spoiled", "preparation", "overproduction", "other"]
    notes: str | None = None
    batch_id: uuid.UUID | None = None
    client_txn_id: str | None = None


class CountStartIn(Schema):
    category_id: uuid.UUID | None = None
    product_ids: list[uuid.UUID] | None = None
    note: str | None = None


class CountLinesIn(Schema):
    counts: dict[uuid.UUID, DecimalStr]


class TransferLine(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str | None = None


class TransferIn(Schema):
    to_store_id: uuid.UUID
    items: list[TransferLine] = Field(min_length=1)
    notes: str | None = None


def _mv(m) -> dict:  # type: ignore[no-untyped-def]
    return {
        "id": str(m.id),
        "product_id": str(m.product_id),
        "movement_type": m.movement_type,
        "qty": str(m.qty),
        "unit_cost": str(m.unit_cost),
        "value": str(m.value),
        "balance_after": str(m.balance_after),
        "batch_id": str(m.batch_id) if m.batch_id else None,
        "reference_type": m.reference_type,
        "reference_id": str(m.reference_id) if m.reference_id else None,
        "reason": m.reason,
        "occurred_at": m.occurred_at.isoformat(),
    }


@router.get("/stock")
def stock(sc: View, db: DB, q: str | None = None, only: str | None = None, category_id: uuid.UUID | None = None) -> dict:
    rows = service.stock_rows(db, sc.store, q=q, only=only, category_id=category_id)
    total = sum((r.value for r in rows), Decimal(0))
    return {
        "items": [
            {
                **r.__dict__,
                "product_id": str(r.product_id),
                "qty_on_hand": str(r.qty_on_hand),
                "avg_cost": str(r.avg_cost),
                "value": str(r.value),
                "reorder_point": str(r.reorder_point) if r.reorder_point is not None else None,
                "last_sale_at": r.last_sale_at.isoformat() if r.last_sale_at else None,
                "last_receipt_at": r.last_receipt_at.isoformat() if r.last_receipt_at else None,
            }
            for r in rows
        ],
        "total_value": str(total),
        "valuation_method": "Moving weighted-average cost per store; negative stock valued at zero.",
    }


@router.get("/movements")
def movements(
    sc: View,
    db: DB,
    product_id: uuid.UUID | None = None,
    movement_type: str | None = None,
    start: dt.datetime | None = None,
    end: dt.datetime | None = None,
    limit: Annotated[int, Query(le=500)] = 100,
    offset: int = 0,
) -> dict:
    rows, total = service.movements(
        db, sc.store, product_id=product_id, movement_type=movement_type, start=start, end=end, limit=limit, offset=offset
    )
    return {"items": [{**_mv(m), "product_name": name} for m, name in rows], "total": total}


@router.get("/expiring")
def expiring(sc: View, db: DB, days: Annotated[int, Query(ge=0, le=1095)] = 7) -> list[dict]:
    today = dt.date.today()
    return [
        {
            "batch_id": str(b.id),
            "product_id": str(p.id),
            "product_name": p.name,
            "batch_no": b.batch_no,
            "expiry_date": b.expiry_date.isoformat() if b.expiry_date else None,
            "days_left": (b.expiry_date - today).days if b.expiry_date else None,
            "qty_remaining": str(b.qty_remaining),
            "unit_code": p.unit_code,
            "value_at_cost": str(round(Decimal(b.qty_remaining) * Decimal(b.unit_cost), 2)),
        }
        for b, p in service.expiring_batches(db, sc.store, days)
    ]


@router.get("/dead-stock")
def dead_stock(sc: View, db: DB, days: Annotated[int, Query(ge=7, le=365)] = 45) -> dict:
    rows = service.dead_stock(db, sc.store, days)
    return {
        "days": days,
        "items": [
            {
                "product_id": str(r.product_id),
                "name": r.name,
                "qty_on_hand": str(r.qty_on_hand),
                "value": str(r.value),
                "last_sale_at": r.last_sale_at.isoformat() if r.last_sale_at else None,
            }
            for r in rows
        ],
        "total_value": str(sum((r.value for r in rows), Decimal(0))),
    }


@router.post("/opening", status_code=201)
def opening(data: OpeningIn, sc: Adjust, db: DB) -> dict:
    mvs = service.record_opening_stock(db, sc.auth, sc.store, [i.model_dump() for i in data.items])
    db.commit()
    return {"movements": [_mv(m) for m in mvs]}


@router.post("/adjustments", status_code=201)
def adjust(data: AdjustIn, sc: Adjust, db: DB) -> dict:
    adj = service.adjust(
        db, sc.auth, sc.store, data.reason_code, data.notes, [i.model_dump() for i in data.items], data.client_txn_id
    )
    db.commit()
    return {"id": str(adj.id), "total_value": str(adj.total_value)}


@router.post("/wastage", status_code=201)
def wastage(data: WastageIn, sc: Adjust, db: DB) -> dict:
    rec = service.record_wastage(
        db,
        sc.auth,
        sc.store,
        data.product_id,
        data.qty,
        data.unit_code,
        data.reason,
        data.notes,
        data.batch_id,
        data.client_txn_id,
    )
    db.commit()
    return {"id": str(rec.id), "qty": str(rec.qty), "value": str(rec.value), "unit_cost": str(rec.unit_cost)}


@router.post("/counts", status_code=201)
def start_count(data: CountStartIn, sc: Count, db: DB) -> dict:
    c = service.start_count(db, sc.auth, sc.store, data.category_id, data.product_ids, data.note)
    db.commit()
    return {"id": str(c.id), "items": len(c.items)}


@router.put("/counts/{count_id}")
def record_counts(count_id: uuid.UUID, data: CountLinesIn, sc: Count, db: DB) -> dict:
    c = service.record_counts(db, sc.store, count_id, data.counts)
    db.commit()
    return {"id": str(c.id), "counted": sum(1 for i in c.items if i.counted_qty is not None)}


@router.post("/counts/{count_id}/post")
def post_count(count_id: uuid.UUID, sc: Count, db: DB) -> dict:
    c = service.post_count(db, sc.auth, sc.store, count_id)
    db.commit()
    return {
        "id": str(c.id),
        "status": c.status,
        "variance_value": str(c.variance_value),
        "items": [
            {
                "product_id": str(i.product_id),
                "counted_qty": str(i.counted_qty),
                "variance_qty": str(i.variance_qty),
                "variance_value": str(i.variance_value),
            }
            for i in c.items
            if i.counted_qty is not None
        ],
    }


@router.post("/transfers", status_code=201)
def transfer(data: TransferIn, sc: Transfer, db: DB) -> dict:
    tr = service.create_transfer(db, sc.auth, sc.store, data.to_store_id, [i.model_dump() for i in data.items], data.notes)
    db.commit()
    return {"id": str(tr.id), "transfer_number": tr.transfer_number, "status": tr.status}


@router.post("/transfers/{tid}/receive")
def receive_transfer(tid: uuid.UUID, sc: Transfer, db: DB) -> dict:
    tr = service.receive_transfer(db, sc.auth, sc.store, tid)
    db.commit()
    return {"id": str(tr.id), "status": tr.status}


@router.get("/reconcile/{product_id}")
def reconcile(product_id: uuid.UUID, sc: View, db: DB) -> dict:
    ledger, cached = service.rebuild_stock_level(db, sc.store_id, product_id)
    return {"ledger_qty": str(ledger), "cached_qty": str(cached), "consistent": ledger == cached}
