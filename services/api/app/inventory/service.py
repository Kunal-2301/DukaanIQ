"""Inventory ledger.

Invariants
- Every stock change is a `StockMovement` row (append-only). `StockLevel` is a cache updated in the same transaction.
- Concurrency: the StockLevel row is locked (SELECT ... FOR UPDATE) before reading/updating, so two cashiers selling
  the same item serialise on that row; callers lock products in sorted id order to avoid deadlocks.
- Valuation: moving weighted-average cost (WAC) per store+product. Inbound costed movements update WAC; outbound
  movements are valued at the current WAC. Batch costs are kept for reference/expiry but COGS uses WAC.
- Negative stock is allowed (a busy shop must never be blocked from billing because stock was not entered), but every
  movement that drives stock below zero is visible to the data-quality layer.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Forbidden, NotFound, ValidationFailed
from app.core.money import ZERO, q2, q4, q6
from app.inventory.models import (
    InventoryBatch,
    StockAdjustment,
    StockCount,
    StockCountItem,
    StockLevel,
    StockMovement,
    StockTransfer,
    StockTransferItem,
    WastageRecord,
)
from app.organisations.models import Store
from app.organisations.service import get_store, next_document_number
from app.products.models import Category, Product
from app.products.units import to_stock_qty
from app.sync.guard import assert_store_writable

COSTED_INBOUND = {"opening", "purchase_receipt", "transfer_in", "sale_return", "adjustment", "count_correction"}


def lock_level(db: Session, org_id: uuid.UUID, store_id: uuid.UUID, product_id: uuid.UUID) -> StockLevel:
    db.execute(
        pg_insert(StockLevel)
        .values(org_id=org_id, store_id=store_id, product_id=product_id, qty_on_hand=0, reserved_qty=0, avg_cost=0)
        .on_conflict_do_nothing(index_elements=["store_id", "product_id"])
    )
    lvl = db.scalar(
        select(StockLevel)
        .where(StockLevel.store_id == store_id, StockLevel.product_id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert lvl is not None
    return lvl


def post_movement(
    db: Session,
    *,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    product: Product,
    qty: Decimal,
    movement_type: str,
    unit_cost: Decimal | None = None,
    batch_id: uuid.UUID | None = None,
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    reason: str | None = None,
    user_id: uuid.UUID | None = None,
    occurred_at: dt.datetime | None = None,
    idempotency_key: str | None = None,
) -> StockMovement:
    if not product.track_inventory:
        raise ValidationFailed(f"{product.name} is not inventory-tracked")
    assert_store_writable(db, store_id)
    qty = q4(qty)
    if qty == 0:
        raise ValidationFailed("Movement quantity cannot be zero")
    lvl = lock_level(db, org_id, store_id, product.id)
    old_qty, old_avg = Decimal(lvl.qty_on_hand), Decimal(lvl.avg_cost)
    new_qty = old_qty + qty
    if qty > 0 and unit_cost is not None and movement_type in COSTED_INBOUND:
        cost = q6(unit_cost)
        if old_qty <= 0 or new_qty <= 0:
            new_avg = cost
        else:
            new_avg = q6((old_qty * old_avg + qty * cost) / new_qty)
    else:
        cost = q6(unit_cost) if unit_cost is not None else old_avg
        if cost == 0 and product.standard_cost:
            cost = q6(product.standard_cost)  # fallback until a costed receipt exists (flagged by data quality)
        new_avg = old_avg if old_avg else cost
    now = occurred_at or utcnow()
    lvl.qty_on_hand = new_qty
    lvl.avg_cost = new_avg
    lvl.last_movement_at = now
    if movement_type in ("sale", "recipe_consumption"):
        lvl.last_sale_at = now
    if movement_type == "purchase_receipt":
        lvl.last_receipt_at = now
    mv = StockMovement(
        org_id=org_id,
        store_id=store_id,
        product_id=product.id,
        movement_type=movement_type,
        qty=qty,
        unit_cost=cost,
        value=q2(qty * cost),
        balance_after=new_qty,
        avg_cost_after=new_avg,
        batch_id=batch_id,
        reference_type=reference_type,
        reference_id=reference_id,
        reason=reason,
        created_by=user_id,
        occurred_at=now,
        idempotency_key=idempotency_key,
    )
    db.add(mv)
    return mv


def receive(
    db: Session,
    *,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    product: Product,
    qty: Decimal,
    unit_cost: Decimal,
    movement_type: str,
    batch_no: str | None = None,
    expiry_date: dt.date | None = None,
    mfg_date: dt.date | None = None,
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    reason: str | None = None,
    occurred_at: dt.datetime | None = None,
) -> tuple[StockMovement, InventoryBatch | None]:
    """Inbound stock, creating a batch when the product tracks batches/expiry."""
    batch = None
    if product.track_batches or product.track_expiry or batch_no or expiry_date:
        if product.track_expiry and not expiry_date and product.shelf_life_days:
            expiry_date = (occurred_at or utcnow()).date() + dt.timedelta(days=product.shelf_life_days)
        batch = InventoryBatch(
            org_id=org_id,
            store_id=store_id,
            product_id=product.id,
            batch_no=batch_no,
            mfg_date=mfg_date,
            expiry_date=expiry_date,
            received_qty=q4(qty),
            qty_remaining=q4(qty),
            unit_cost=q6(unit_cost),
            source_type=reference_type,
            source_id=reference_id,
            received_at=occurred_at or utcnow(),
        )
        db.add(batch)
        db.flush()
    mv = post_movement(
        db,
        org_id=org_id,
        store_id=store_id,
        product=product,
        qty=qty,
        movement_type=movement_type,
        unit_cost=unit_cost,
        batch_id=batch.id if batch else None,
        reference_type=reference_type,
        reference_id=reference_id,
        user_id=user_id,
        reason=reason,
        occurred_at=occurred_at,
    )
    return mv, batch


def consume(
    db: Session,
    *,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    product: Product,
    qty: Decimal,
    movement_type: str,
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    reason: str | None = None,
    batch_id: uuid.UUID | None = None,
    occurred_at: dt.datetime | None = None,
) -> list[StockMovement]:
    """Outbound stock. Batch-tracked products are drawn FEFO (first-expiry-first-out)."""
    qty = q4(qty)
    if qty <= 0:
        raise ValidationFailed("Quantity must be positive")
    kw: dict[str, Any] = dict(
        org_id=org_id,
        store_id=store_id,
        product=product,
        movement_type=movement_type,
        reference_type=reference_type,
        reference_id=reference_id,
        user_id=user_id,
        reason=reason,
        occurred_at=occurred_at,
    )
    if not (product.track_batches or product.track_expiry) and not batch_id:
        return [post_movement(db, qty=-qty, **kw)]
    q = select(InventoryBatch).where(
        InventoryBatch.store_id == store_id, InventoryBatch.product_id == product.id, InventoryBatch.qty_remaining > 0
    )
    if batch_id:
        q = q.where(InventoryBatch.id == batch_id)
    batches = db.scalars(
        q.order_by(InventoryBatch.expiry_date.asc().nulls_last(), InventoryBatch.received_at).with_for_update()
    ).all()
    out, remaining = [], qty
    for b in batches:
        if remaining <= 0:
            break
        take = min(remaining, Decimal(b.qty_remaining))
        b.qty_remaining = q4(Decimal(b.qty_remaining) - take)
        out.append(post_movement(db, qty=-take, batch_id=b.id, **kw))
        remaining -= take
    if remaining > 0:
        out.append(post_movement(db, qty=-remaining, **kw))
    return out


def rebuild_stock_level(db: Session, store_id: uuid.UUID, product_id: uuid.UUID) -> tuple[Decimal, Decimal]:
    """Recompute on-hand quantity from the ledger (source of truth) — used for reconciliation checks."""
    total = db.scalar(
        select(func.coalesce(func.sum(StockMovement.qty), 0)).where(
            StockMovement.store_id == store_id, StockMovement.product_id == product_id
        )
    )
    lvl = db.scalar(select(StockLevel).where(StockLevel.store_id == store_id, StockLevel.product_id == product_id))
    return Decimal(total or 0), Decimal(lvl.qty_on_hand if lvl else 0)


# ---------------------------------------------------------------- operations
def _product(db: Session, org_id: uuid.UUID, pid: uuid.UUID) -> Product:
    p = db.scalar(select(Product).where(Product.id == pid, Product.org_id == org_id))
    if not p:
        raise NotFound("Product not found")
    if not p.track_inventory:
        raise ValidationFailed(f"{p.name} does not track inventory")
    return p


def record_opening_stock(db: Session, ctx: AuthContext, store: Store, items: list[dict]) -> list[StockMovement]:
    out = []
    for it in sorted(items, key=lambda i: str(i["product_id"])):
        p = _product(db, store.org_id, it["product_id"])
        qty = to_stock_qty(db, p, it["qty"], it.get("unit_code"))
        cost = Decimal(it["unit_cost"]) / (qty / Decimal(it["qty"])) if it.get("unit_code") else Decimal(it["unit_cost"])
        mv, _ = receive(
            db,
            org_id=store.org_id,
            store_id=store.id,
            product=p,
            qty=qty,
            unit_cost=cost,
            movement_type="opening",
            batch_no=it.get("batch_no"),
            expiry_date=it.get("expiry_date"),
            reference_type="opening",
            user_id=ctx.user_id,
            reason="Opening stock",
        )
        out.append(mv)
    audit.record(db, "inventory.opening_stock", ctx=ctx, store_id=store.id, data={"lines": len(items)})
    return out


def adjust(
    db: Session,
    ctx: AuthContext,
    store: Store,
    reason_code: str,
    notes: str | None,
    items: list[dict],
    client_txn_id: str | None = None,
) -> StockAdjustment:
    if client_txn_id:
        existing = db.scalar(
            select(StockAdjustment).where(
                StockAdjustment.org_id == store.org_id, StockAdjustment.client_txn_id == client_txn_id
            )
        )
        if existing:
            return existing
    adj = StockAdjustment(
        org_id=store.org_id,
        store_id=store.id,
        reason_code=reason_code,
        notes=notes,
        created_by=ctx.user_id,
        client_txn_id=client_txn_id,
    )
    db.add(adj)
    db.flush()
    total = ZERO
    for it in sorted(items, key=lambda i: str(i["product_id"])):
        p = _product(db, store.org_id, it["product_id"])
        delta = Decimal(it["qty_delta"])
        if delta > 0:
            mv, _ = receive(
                db,
                org_id=store.org_id,
                store_id=store.id,
                product=p,
                qty=delta,
                unit_cost=Decimal(it["unit_cost"])
                if it.get("unit_cost") is not None
                else Decimal(lock_level(db, store.org_id, store.id, p.id).avg_cost),
                movement_type="adjustment",
                reference_type="stock_adjustment",
                reference_id=adj.id,
                user_id=ctx.user_id,
                reason=reason_code,
                batch_no=it.get("batch_no"),
                expiry_date=it.get("expiry_date"),
            )
            mvs = [mv]
        else:
            mvs = consume(
                db,
                org_id=store.org_id,
                store_id=store.id,
                product=p,
                qty=-delta,
                movement_type="adjustment",
                reference_type="stock_adjustment",
                reference_id=adj.id,
                user_id=ctx.user_id,
                reason=reason_code,
                batch_id=it.get("batch_id"),
            )
        total += sum((abs(m.value) for m in mvs), ZERO)
    limit = ctx.limit_decimal("inventory_adjust_max_value")
    if limit is not None and total > limit:
        raise Forbidden(
            f"Adjustment value ₹{total} exceeds your authorised limit of ₹{limit}",
            code="adjustment_limit_exceeded",
            details={"value": str(total), "limit": str(limit)},
        )
    adj.total_value = q2(total)
    audit.record(
        db,
        "inventory.adjusted",
        ctx=ctx,
        store_id=store.id,
        entity_type="stock_adjustment",
        entity_id=adj.id,
        data={"reason": reason_code, "value": str(adj.total_value), "lines": len(items)},
    )
    return adj


def record_wastage(
    db: Session,
    ctx: AuthContext,
    store: Store,
    product_id: uuid.UUID,
    qty: Decimal,
    unit_code: str | None,
    reason: str,
    notes: str | None,
    batch_id: uuid.UUID | None = None,
    client_txn_id: str | None = None,
    occurred_at: dt.datetime | None = None,
) -> WastageRecord:
    if client_txn_id:
        existing = db.scalar(
            select(WastageRecord).where(WastageRecord.org_id == store.org_id, WastageRecord.client_txn_id == client_txn_id)
        )
        if existing:
            return existing
    p = _product(db, store.org_id, product_id)
    sq = to_stock_qty(db, p, qty, unit_code)
    rec = WastageRecord(
        org_id=store.org_id,
        store_id=store.id,
        product_id=p.id,
        qty=sq,
        unit_cost=ZERO,
        value=ZERO,
        reason=reason,
        notes=notes,
        batch_id=batch_id,
        recorded_by=ctx.user_id,
        occurred_at=occurred_at or utcnow(),
        client_txn_id=client_txn_id,
    )
    db.add(rec)
    db.flush()
    mvs = consume(
        db,
        org_id=store.org_id,
        store_id=store.id,
        product=p,
        qty=sq,
        movement_type="wastage",
        reference_type="wastage",
        reference_id=rec.id,
        user_id=ctx.user_id,
        reason=reason,
        batch_id=batch_id,
        occurred_at=occurred_at,
    )
    value = sum((-m.value for m in mvs), ZERO)
    rec.value = q2(value)
    rec.unit_cost = q6(value / sq) if sq else ZERO
    limit = ctx.limit_decimal("inventory_adjust_max_value")
    if limit is not None and rec.value > limit:
        raise Forbidden(
            f"Wastage value ₹{rec.value} exceeds your authorised limit of ₹{limit}", code="adjustment_limit_exceeded"
        )
    return rec


def start_count(
    db: Session,
    ctx: AuthContext,
    store: Store,
    category_id: uuid.UUID | None,
    product_ids: list[uuid.UUID] | None,
    note: str | None,
) -> StockCount:
    q = select(Product).where(Product.org_id == store.org_id, Product.track_inventory.is_(True), Product.status == "active")
    if category_id:
        q = q.where(Product.category_id == category_id)
    if product_ids:
        q = q.where(Product.id.in_(product_ids))
    products = db.scalars(q).all()
    if not products:
        raise ValidationFailed("No stock-tracked products match this count")
    levels = {
        lv.product_id: lv
        for lv in db.scalars(
            select(StockLevel).where(StockLevel.store_id == store.id, StockLevel.product_id.in_([p.id for p in products]))
        )
    }
    sc = StockCount(org_id=store.org_id, store_id=store.id, started_by=ctx.user_id, scope_note=note)
    sc.items = [
        StockCountItem(
            org_id=store.org_id, product_id=p.id, expected_qty=levels[p.id].qty_on_hand if p.id in levels else ZERO
        )
        for p in products
    ]
    db.add(sc)
    db.flush()
    return sc


def record_counts(db: Session, store: Store, count_id: uuid.UUID, counts: dict[uuid.UUID, Decimal]) -> StockCount:
    sc = _get_count(db, store, count_id)
    if sc.status != "open":
        raise ValidationFailed("This count is already closed")
    by_product = {i.product_id: i for i in sc.items}
    for pid, qty in counts.items():
        if pid not in by_product:
            raise ValidationFailed("Product is not part of this count")
        if qty < 0:
            raise ValidationFailed("Counted quantity cannot be negative")
        by_product[pid].counted_qty = q4(qty)
    return sc


def post_count(db: Session, ctx: AuthContext, store: Store, count_id: uuid.UUID) -> StockCount:
    """Variance is measured against stock on hand at posting time (counts are assumed to reflect posting time)."""
    sc = _get_count(db, store, count_id)
    if sc.status != "open":
        raise ValidationFailed("This count is already closed")
    total = ZERO
    for item in sorted(sc.items, key=lambda i: str(i.product_id)):
        if item.counted_qty is None:
            continue
        p = _product(db, store.org_id, item.product_id)
        lvl = lock_level(db, store.org_id, store.id, p.id)
        variance = q4(Decimal(item.counted_qty) - Decimal(lvl.qty_on_hand))
        item.variance_qty = variance
        if variance == 0:
            item.variance_value = ZERO
            continue
        if variance > 0:
            mv = post_movement(
                db,
                org_id=store.org_id,
                store_id=store.id,
                product=p,
                qty=variance,
                movement_type="count_correction",
                unit_cost=Decimal(lvl.avg_cost),
                reference_type="stock_count",
                reference_id=sc.id,
                user_id=ctx.user_id,
            )
            item.variance_value = mv.value
        else:
            mvs = consume(
                db,
                org_id=store.org_id,
                store_id=store.id,
                product=p,
                qty=-variance,
                movement_type="count_correction",
                reference_type="stock_count",
                reference_id=sc.id,
                user_id=ctx.user_id,
            )
            item.variance_value = sum((m.value for m in mvs), ZERO)
        total += item.variance_value
    sc.status, sc.posted_by, sc.posted_at, sc.variance_value = "posted", ctx.user_id, utcnow(), q2(total)
    audit.record(
        db,
        "inventory.count_posted",
        ctx=ctx,
        store_id=store.id,
        entity_type="stock_count",
        entity_id=sc.id,
        data={"variance_value": str(sc.variance_value)},
    )
    return sc


def _get_count(db: Session, store: Store, count_id: uuid.UUID) -> StockCount:
    sc = db.scalar(select(StockCount).where(StockCount.id == count_id, StockCount.store_id == store.id))
    if not sc:
        raise NotFound("Stock count not found")
    return sc


def create_transfer(
    db: Session, ctx: AuthContext, from_store: Store, to_store_id: uuid.UUID, items: list[dict], notes: str | None
) -> StockTransfer:
    to_store = get_store(db, from_store.org_id, to_store_id)
    if to_store.id == from_store.id:
        raise ValidationFailed("Choose a different destination store")
    if not ctx.store_allowed(to_store.id):
        raise Forbidden("You do not have access to the destination store")
    tr = StockTransfer(
        org_id=from_store.org_id,
        from_store_id=from_store.id,
        to_store_id=to_store.id,
        notes=notes,
        created_by=ctx.user_id,
        transfer_number=next_document_number(db, from_store.org_id, from_store, "transfer", "TR"),
    )
    db.add(tr)
    db.flush()
    for it in sorted(items, key=lambda i: str(i["product_id"])):
        p = _product(db, from_store.org_id, it["product_id"])
        sq = to_stock_qty(db, p, it["qty"], it.get("unit_code"))
        mvs = consume(
            db,
            org_id=from_store.org_id,
            store_id=from_store.id,
            product=p,
            qty=sq,
            movement_type="transfer_out",
            reference_type="stock_transfer",
            reference_id=tr.id,
            user_id=ctx.user_id,
        )
        cost = q6(sum((-m.value for m in mvs), ZERO) / sq)
        tr.items.append(StockTransferItem(org_id=from_store.org_id, product_id=p.id, qty=sq, unit_cost=cost))
    audit.record(
        db, "inventory.transfer_dispatched", ctx=ctx, store_id=from_store.id, entity_type="stock_transfer", entity_id=tr.id
    )
    return tr


def receive_transfer(db: Session, ctx: AuthContext, store: Store, transfer_id: uuid.UUID) -> StockTransfer:
    tr = db.scalar(
        select(StockTransfer).where(StockTransfer.id == transfer_id, StockTransfer.org_id == store.org_id).with_for_update()
    )
    if not tr or tr.to_store_id != store.id:
        raise NotFound("Transfer not found for this store")
    if tr.status != "dispatched":
        raise ValidationFailed(f"Transfer is already {tr.status}")
    for it in sorted(tr.items, key=lambda i: str(i.product_id)):
        p = _product(db, store.org_id, it.product_id)
        receive(
            db,
            org_id=store.org_id,
            store_id=store.id,
            product=p,
            qty=Decimal(it.qty),
            unit_cost=Decimal(it.unit_cost),
            movement_type="transfer_in",
            reference_type="stock_transfer",
            reference_id=tr.id,
            user_id=ctx.user_id,
        )
    tr.status, tr.received_by, tr.received_at = "received", ctx.user_id, utcnow()
    return tr


# ---------------------------------------------------------------- queries
@dataclass
class StockRow:
    product_id: uuid.UUID
    name: str
    sku: str
    unit_code: str
    category: str | None
    product_type: str
    qty_on_hand: Decimal
    avg_cost: Decimal
    value: Decimal
    reorder_point: Decimal | None
    status: str  # ok | low | out | negative
    last_sale_at: dt.datetime | None
    last_receipt_at: dt.datetime | None


def stock_rows(
    db: Session, store: Store, *, q: str | None = None, only: str | None = None, category_id: uuid.UUID | None = None
) -> list[StockRow]:
    stmt = (
        select(Product, StockLevel, Category.name)
        .outerjoin(StockLevel, and_(StockLevel.product_id == Product.id, StockLevel.store_id == store.id))
        .outerjoin(Category, Category.id == Product.category_id)
        .where(Product.org_id == store.org_id, Product.track_inventory.is_(True), Product.status == "active")
        .order_by(Product.name)
    )
    if q:
        stmt = stmt.where(Product.name.ilike(f"%{q}%") | Product.sku.ilike(f"%{q}%"))
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    rows = []
    for p, lvl, cat in db.execute(stmt):
        qty = Decimal(lvl.qty_on_hand) if lvl else ZERO
        cost = Decimal(lvl.avg_cost) if lvl else ZERO
        rp = p.reorder_point if p.reorder_point is not None else p.min_stock
        status = "negative" if qty < 0 else "out" if qty == 0 else "low" if rp is not None and qty <= rp else "ok"
        if only and status not in only.split(","):
            continue
        rows.append(
            StockRow(
                p.id,
                p.name,
                p.sku,
                p.unit_code,
                cat,
                p.product_type,
                qty,
                cost,
                q2(max(qty, ZERO) * cost),
                rp,
                status,
                lvl.last_sale_at if lvl else None,
                lvl.last_receipt_at if lvl else None,
            )
        )
    return rows


def expiring_batches(db: Session, store: Store, within_days: int) -> list[tuple[InventoryBatch, Product]]:
    until = dt.date.today() + dt.timedelta(days=within_days)
    return list(
        db.execute(
            select(InventoryBatch, Product)
            .join(Product, Product.id == InventoryBatch.product_id)
            .where(
                InventoryBatch.store_id == store.id,
                InventoryBatch.qty_remaining > 0,
                InventoryBatch.expiry_date.is_not(None),
                InventoryBatch.expiry_date <= until,
            )
            .order_by(InventoryBatch.expiry_date)
        ).tuples()
    )


def dead_stock(db: Session, store: Store, days: int) -> list[StockRow]:
    cutoff = utcnow() - dt.timedelta(days=days)
    return [
        r
        for r in stock_rows(db, store)
        if r.qty_on_hand > 0
        and r.product_type == "standard"
        and (r.last_sale_at is None or r.last_sale_at < cutoff)
        and (r.last_receipt_at is None or r.last_receipt_at < cutoff)
    ]


def movements(
    db: Session,
    store: Store,
    *,
    product_id: uuid.UUID | None,
    movement_type: str | None,
    start: dt.datetime | None,
    end: dt.datetime | None,
    limit: int,
    offset: int,
) -> tuple[list, int]:
    q = (
        select(StockMovement, Product.name)
        .join(Product, Product.id == StockMovement.product_id)
        .where(StockMovement.store_id == store.id)
    )
    if product_id:
        q = q.where(StockMovement.product_id == product_id)
    if movement_type:
        q = q.where(StockMovement.movement_type.in_(movement_type.split(",")))
    if start:
        q = q.where(StockMovement.occurred_at >= start)
    if end:
        q = q.where(StockMovement.occurred_at < end)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.execute(
        q.order_by(StockMovement.occurred_at.desc(), StockMovement.id.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total
