import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import Field

from app.core.deps import DB, StoreContext, store_perm
from app.core.money import q2
from app.core.schemas import DecimalStr, Schema
from app.restaurant import service
from app.restaurant.models import RestaurantOrder
from app.sales import schemas as sales_schemas

router = APIRouter(prefix="/restaurant", tags=["restaurant"])
Orders = Annotated[StoreContext, Depends(store_perm("restaurant.orders"))]
Manage = Annotated[StoreContext, Depends(store_perm("stores.manage"))]
Bill = Annotated[StoreContext, Depends(store_perm("sales.create"))]


class TableIn(Schema):
    name: str = Field(min_length=1, max_length=40)
    area: str | None = None
    seats: int = Field(default=4, ge=1, le=50)


class OrderIn(Schema):
    table_id: uuid.UUID | None = None
    channel: Literal["dine_in", "takeaway", "delivery"] = "dine_in"
    covers: int = Field(default=1, ge=1, le=100)
    customer_id: uuid.UUID | None = None
    notes: str | None = None
    client_txn_id: str | None = None


class OrderItemIn(Schema):
    product_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    notes: str | None = None


class AddItemsIn(Schema):
    items: list[OrderItemIn] = Field(min_length=1)


class KotStatusIn(Schema):
    status: Literal["preparing", "ready", "served", "cancelled"]


class CancelItemIn(Schema):
    reason: str = Field(min_length=2, max_length=200)


class BillIn(Schema):
    payments: list[sales_schemas.PaymentIn] = Field(min_length=1)
    discount: DecimalStr = Field(default=Decimal("0"), ge=0)
    customer_phone: str | None = None
    customer_name: str | None = None


def _order(o: RestaurantOrder) -> dict:
    return {
        "id": str(o.id),
        "order_number": o.order_number,
        "table_id": str(o.table_id) if o.table_id else None,
        "channel": o.channel,
        "status": o.status,
        "covers": o.covers,
        "opened_at": o.opened_at.isoformat(),
        "sale_id": str(o.sale_id) if o.sale_id else None,
        "notes": o.notes,
        "items": [
            {
                "id": str(i.id),
                "product_id": str(i.product_id),
                "name": i.name,
                "qty": str(i.qty),
                "unit_price": str(i.unit_price),
                "notes": i.notes,
                "status": i.status,
                "kot_id": str(i.kot_id) if i.kot_id else None,
            }
            for i in o.items
        ],
        "running_total": str(
            q2(sum((Decimal(i.unit_price) * Decimal(i.qty) for i in o.items if i.status != "cancelled"), Decimal(0)))
        ),
    }


@router.get("/tables")
def tables(sc: Orders, db: DB) -> list[dict]:
    return service.tables_overview(db, sc.store)


@router.post("/tables", status_code=201)
def create_table(data: TableIn, sc: Manage, db: DB) -> dict:
    t = service.create_table(db, sc.store, data.name, data.area, data.seats)
    db.commit()
    return {"id": str(t.id), "name": t.name}


@router.post("/orders", status_code=201)
def open_order(data: OrderIn, sc: Orders, db: DB) -> dict:
    o = service.open_order(
        db,
        sc.auth,
        sc.store,
        table_id=data.table_id,
        channel=data.channel,
        covers=data.covers,
        customer_id=data.customer_id,
        notes=data.notes,
        client_txn_id=data.client_txn_id,
    )
    db.commit()
    return _order(o)


@router.get("/orders")
def list_open_orders(sc: Orders, db: DB) -> list[dict]:
    """Open orders at this store (dine-in, takeaway and delivery), oldest first."""
    return [{**_order(o), "table": t.name if t else None} for o, t in service.open_orders(db, sc.store)]


@router.get("/orders/{order_id}")
def get_order(order_id: uuid.UUID, sc: Orders, db: DB) -> dict:
    return _order(service.get_order(db, sc.store, order_id))


@router.post("/orders/{order_id}/items")
def add_items(order_id: uuid.UUID, data: AddItemsIn, sc: Orders, db: DB) -> dict:
    o = service.add_items(db, sc.store, order_id, [i.model_dump() for i in data.items])
    db.commit()
    return _order(o)


@router.post("/orders/{order_id}/kot", status_code=201)
def send_kot(order_id: uuid.UUID, sc: Orders, db: DB) -> dict:
    k = service.send_kot(db, sc.auth, sc.store, order_id)
    db.commit()
    return {"id": str(k.id), "kot_number": k.kot_number, "status": k.status}


@router.post("/orders/{order_id}/items/{item_id}/cancel")
def cancel_item(order_id: uuid.UUID, item_id: uuid.UUID, data: CancelItemIn, sc: Orders, db: DB) -> dict:
    o = service.cancel_item(db, sc.auth, sc.store, order_id, item_id, data.reason)
    db.commit()
    return _order(o)


@router.get("/kitchen")
def kitchen(sc: Orders, db: DB) -> list[dict]:
    return service.kitchen_queue(db, sc.store)


@router.post("/kots/{kot_id}/status")
def kot_status(kot_id: uuid.UUID, data: KotStatusIn, sc: Orders, db: DB) -> dict:
    k = service.update_kot_status(db, sc.store, kot_id, data.status)
    db.commit()
    return {"id": str(k.id), "status": k.status}


@router.post("/orders/{order_id}/bill", response_model=sales_schemas.SaleCreatedOut)
def bill(order_id: uuid.UUID, data: BillIn, sc: Bill, db: DB, response: Response) -> sales_schemas.SaleCreatedOut:
    sale, replayed, warnings = service.bill_order(
        db,
        sc.auth,
        sc.store,
        order_id,
        [p.model_dump() for p in data.payments],
        data.discount,
        data.customer_phone,
        data.customer_name,
    )
    db.commit()
    response.status_code = 200 if replayed else 201
    out = sales_schemas.SaleCreatedOut.model_validate(sale)
    out.replayed, out.warnings = replayed, warnings
    return out
