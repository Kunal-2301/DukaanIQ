"""Restaurant operations: tables, dine-in/takeaway orders, Kitchen Order Tickets and final billing.

Flow: open order (table) -> add items (pending) -> send KOT (pending items become a ticket) -> kitchen updates status
-> add more items / more KOTs -> bill: non-cancelled items become one Sale (stock consumed via recipes at billing).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.money import q2, q4
from app.organisations.models import Store
from app.organisations.service import next_document_number
from app.products.models import Product
from app.restaurant.models import DiningTable, Kot, RestaurantOrder, RestaurantOrderItem
from app.sales import schemas as sales_schemas
from app.sales import service as sales

KOT_FLOW = {
    "new": {"preparing", "ready", "cancelled"},
    "preparing": {"ready", "cancelled"},
    "ready": {"served"},
    "served": set(),
    "cancelled": set(),
}


def create_table(db: Session, store: Store, name: str, area: str | None, seats: int) -> DiningTable:
    if db.scalar(select(DiningTable.id).where(DiningTable.store_id == store.id, DiningTable.name == name)):
        raise Conflict("A table with this name exists")
    t = DiningTable(org_id=store.org_id, store_id=store.id, name=name, area=area, seats=seats)
    db.add(t)
    db.flush()
    return t


def tables_overview(db: Session, store: Store) -> list[dict]:
    tables = db.scalars(
        select(DiningTable)
        .where(DiningTable.store_id == store.id, DiningTable.is_active)
        .order_by(DiningTable.area, DiningTable.name)
    ).all()
    open_orders = {
        o.table_id: o
        for o in db.scalars(
            select(RestaurantOrder).where(RestaurantOrder.store_id == store.id, RestaurantOrder.status == "open")
        )
    }
    out = []
    for t in tables:
        o = open_orders.get(t.id)
        amount = (
            sum((Decimal(i.unit_price) * Decimal(i.qty) for i in o.items if i.status != "cancelled"), Decimal(0))
            if o
            else Decimal(0)
        )
        out.append(
            {
                "id": str(t.id),
                "name": t.name,
                "area": t.area,
                "seats": t.seats,
                "status": "occupied" if o else "free",
                "order_id": str(o.id) if o else None,
                "order_number": o.order_number if o else None,
                "covers": o.covers if o else None,
                "opened_at": o.opened_at.isoformat() if o else None,
                "running_total": str(q2(amount)),
                "pending_items": sum(1 for i in o.items if i.status == "pending") if o else 0,
            }
        )
    return out


def open_orders(db: Session, store: Store) -> list[tuple[RestaurantOrder, DiningTable | None]]:
    """Orders still open at this store (every channel), oldest first, with their table."""
    rows = db.execute(
        select(RestaurantOrder, DiningTable)
        .outerjoin(DiningTable, DiningTable.id == RestaurantOrder.table_id)
        .where(RestaurantOrder.store_id == store.id, RestaurantOrder.status == "open")
        .order_by(RestaurantOrder.opened_at)
    ).all()
    return [(o, t) for o, t in rows]


def get_order(db: Session, store: Store, order_id: uuid.UUID, lock: bool = False) -> RestaurantOrder:
    q = select(RestaurantOrder).where(RestaurantOrder.id == order_id, RestaurantOrder.store_id == store.id)
    o = db.scalar(q.with_for_update() if lock else q)
    if not o:
        raise NotFound("Order not found")
    return o


def open_order(
    db: Session,
    ctx: AuthContext,
    store: Store,
    *,
    table_id: uuid.UUID | None,
    channel: str,
    covers: int,
    customer_id: uuid.UUID | None,
    notes: str | None,
    client_txn_id: str | None,
) -> RestaurantOrder:
    if client_txn_id:
        prior = db.scalar(
            select(RestaurantOrder).where(
                RestaurantOrder.org_id == store.org_id, RestaurantOrder.client_txn_id == client_txn_id
            )
        )
        if prior:
            return prior
    if channel == "dine_in":
        if not table_id:
            raise ValidationFailed("Choose a table for dine-in orders")
        table = db.scalar(
            select(DiningTable).where(DiningTable.id == table_id, DiningTable.store_id == store.id).with_for_update()
        )
        if not table:
            raise NotFound("Table not found")
        if db.scalar(
            select(RestaurantOrder.id).where(RestaurantOrder.table_id == table_id, RestaurantOrder.status == "open")
        ):
            raise Conflict("This table already has an open order", code="table_occupied")
    o = RestaurantOrder(
        org_id=store.org_id,
        store_id=store.id,
        table_id=table_id if channel == "dine_in" else None,
        channel=channel,
        covers=covers,
        customer_id=customer_id,
        notes=notes,
        waiter_id=ctx.user_id,
        client_txn_id=client_txn_id,
        order_number=next_document_number(db, store.org_id, store, "restaurant_order", "ORD"),
    )
    db.add(o)
    db.flush()
    return o


def add_items(db: Session, store: Store, order_id: uuid.UUID, items: list[dict]) -> RestaurantOrder:
    o = get_order(db, store, order_id, lock=True)
    if o.status != "open":
        raise ValidationFailed(f"Order is {o.status}")
    for it in items:
        p = db.scalar(select(Product).where(Product.id == it["product_id"], Product.org_id == store.org_id))
        if not p or p.product_type not in ("menu_item", "standard") or p.status != "active":
            raise ValidationFailed("Item is not available on the menu")
        qty = Decimal(str(it["qty"]))
        if qty <= 0:
            raise ValidationFailed("Quantity must be positive")
        o.items.append(
            RestaurantOrderItem(
                org_id=store.org_id,
                product_id=p.id,
                name=p.name,
                qty=q4(qty),
                unit_price=p.selling_price,
                notes=it.get("notes"),
                status="pending",
            )
        )
    db.flush()
    return o


def send_kot(db: Session, ctx: AuthContext, store: Store, order_id: uuid.UUID) -> Kot:
    o = get_order(db, store, order_id, lock=True)
    pending = [i for i in o.items if i.status == "pending"]
    if not pending:
        raise ValidationFailed("No new items to send to the kitchen")
    kot = Kot(
        org_id=store.org_id,
        store_id=store.id,
        order_id=o.id,
        created_by=ctx.user_id,
        kot_number=next_document_number(db, store.org_id, store, "kot", "KOT"),
    )
    db.add(kot)
    db.flush()
    for i in pending:
        i.kot_id, i.status = kot.id, "sent"
    return kot


def update_kot_status(db: Session, store: Store, kot_id: uuid.UUID, status: str) -> Kot:
    kot = db.scalar(select(Kot).where(Kot.id == kot_id, Kot.store_id == store.id).with_for_update())
    if not kot:
        raise NotFound("KOT not found")
    if status not in KOT_FLOW.get(kot.status, set()):
        raise ValidationFailed(f"Cannot move KOT from {kot.status} to {status}")
    kot.status, kot.updated_at = status, utcnow()
    item_status = {"preparing": "preparing", "ready": "ready", "served": "served", "cancelled": "cancelled"}[status]
    for i in db.scalars(select(RestaurantOrderItem).where(RestaurantOrderItem.kot_id == kot.id)):
        if i.status != "cancelled":
            i.status = item_status
            if status == "cancelled":
                i.cancelled_reason = "KOT cancelled"
    return kot


def cancel_item(
    db: Session, ctx: AuthContext, store: Store, order_id: uuid.UUID, item_id: uuid.UUID, reason: str
) -> RestaurantOrder:
    o = get_order(db, store, order_id, lock=True)
    item = next((i for i in o.items if i.id == item_id), None)
    if not item:
        raise NotFound("Item not found on this order")
    if item.status in ("served", "cancelled"):
        raise ValidationFailed(f"Item is already {item.status}")
    was_prepared = item.status in ("preparing", "ready")
    item.status, item.cancelled_reason = "cancelled", reason
    audit.record(
        db,
        "restaurant.item_cancelled",
        ctx=ctx,
        store_id=store.id,
        entity_type="restaurant_order",
        entity_id=o.id,
        data={"item": item.name, "reason": reason, "after_preparation": was_prepared},
    )
    return o


def kitchen_queue(db: Session, store: Store) -> list[dict]:
    kots = db.scalars(
        select(Kot).where(Kot.store_id == store.id, Kot.status.in_(("new", "preparing", "ready"))).order_by(Kot.created_at)
    ).all()
    out = []
    for k in kots:
        o = db.get(RestaurantOrder, k.order_id)
        assert o is not None
        table = db.get(DiningTable, o.table_id) if o.table_id else None
        out.append(
            {
                "id": str(k.id),
                "kot_number": k.kot_number,
                "status": k.status,
                "created_at": k.created_at.isoformat(),
                "order_number": o.order_number,
                "channel": o.channel,
                "table": table.name if table else None,
                "items": [
                    {"name": i.name, "qty": str(i.qty), "notes": i.notes, "status": i.status}
                    for i in o.items
                    if i.kot_id == k.id
                ],
            }
        )
    return out


def bill_order(
    db: Session,
    ctx: AuthContext,
    store: Store,
    order_id: uuid.UUID,
    payments: list[dict],
    discount: Decimal,
    customer_phone: str | None,
    customer_name: str | None,
):
    o = get_order(db, store, order_id, lock=True)
    if o.status == "billed" and o.sale_id:
        return sales.get_sale(db, store.org_id, o.sale_id), True, []
    if o.status != "open":
        raise ValidationFailed(f"Order is {o.status}")
    billable = [i for i in o.items if i.status != "cancelled"]
    if not billable:
        raise ValidationFailed("Order has no items to bill")
    unsent = [i.name for i in billable if i.status == "pending"]
    data = sales_schemas.SaleIn(
        client_txn_id=f"rorder-{o.id}",
        lines=[sales_schemas.SaleLineIn(product_id=i.product_id, qty=i.qty, unit_price=i.unit_price) for i in billable],
        payments=[sales_schemas.PaymentIn(**p) for p in payments],
        channel=o.channel,
        bill_discount_amount=discount,
        customer_id=o.customer_id,
        customer_phone=customer_phone,
        customer_name=customer_name,
        restaurant_order_id=o.id,
    )
    sale, replay, warnings = sales.create_sale(db, ctx, store, data)
    if unsent:
        warnings.append(f"Billed items never sent to kitchen: {', '.join(unsent)}")
    o.status, o.sale_id, o.closed_at = "billed", sale.id, utcnow()
    for i in billable:
        if i.status != "served":
            i.status = "served"
    return sale, replay, warnings
