"""POS billing engine.

A sale is created atomically: validation -> pricing/discount -> GST -> bill number -> stock consumption (incl. recipe
explosion for menu items) -> COGS -> payments -> customer/loyalty/credit. Everything commits in one transaction.

Idempotency: the POS generates `client_txn_id` per bill. Re-submitting the same id (double tap, retry after a network
drop, offline queue replay) returns the original sale instead of creating a duplicate.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.money import ZERO, q2, q4, q6
from app.core.observability import POS_FAILURES
from app.customers import service as customers
from app.customers.models import Customer
from app.inventory import service as inventory
from app.inventory.models import StockLevel, StockMovement
from app.organisations.models import Organisation, Store
from app.organisations.service import next_document_number
from app.products.models import Product
from app.products.units import to_stock_qty, validate_fraction
from app.promotions import engine as offers
from app.promotions.models import Promotion
from app.recipes import service as recipes
from app.sales import schemas as s
from app.sales.models import (
    CashMovement,
    CashRegister,
    Payment,
    Refund,
    RegisterSession,
    Sale,
    SaleItem,
    SaleReturn,
    SaleReturnItem,
)
from app.sync.guard import assert_store_writable
from app.tax import service as tax

MAX_BACKDATE = dt.timedelta(days=30)
OFFER_GRACE = dt.timedelta(minutes=15)  # a bill started just before an offer ended keeps it


@dataclass
class _Line:
    inp: s.SaleLineIn
    product: Product
    unit_code: str
    unit_price: Decimal
    gross: Decimal
    discount: Decimal  # manual line discount, then every discount once the bill-level ones are shared out
    promo: Decimal  # the part that comes from an offer
    rate_code: str | None
    rate_pct: Decimal
    cess_pct: Decimal


def _existing(db: Session, org_id: uuid.UUID, client_txn_id: str) -> Sale | None:
    return db.scalar(select(Sale).where(Sale.org_id == org_id, Sale.client_txn_id == client_txn_id))


def _allocate(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Split `total` across lines proportionally to `weights`, exact to the paisa (remainder on the last line)."""
    s_w = sum(weights, ZERO)
    if total == 0 or s_w == 0:
        return [ZERO] * len(weights)
    out = [q2(total * w / s_w) for w in weights]
    out[-1] += total - sum(out, ZERO)
    return out


def create_sale(db: Session, ctx: AuthContext, store: Store, data: s.SaleIn) -> tuple[Sale, bool, list[str]]:
    org_id = store.org_id
    prior = _existing(db, org_id, data.client_txn_id)
    if prior:
        return prior, True, []
    assert_store_writable(db, store.id)
    try:
        return _create_sale(db, ctx, store, data)
    except IntegrityError as e:
        # Concurrent duplicate submission of the same client_txn_id: the other request won; return its sale.
        db.rollback()
        prior = _existing(db, org_id, data.client_txn_id)
        if prior:
            return prior, True, []
        POS_FAILURES.labels("integrity").inc()
        raise Conflict("The bill could not be saved because of a conflicting change") from e


def _create_sale(db: Session, ctx: AuthContext, store: Store, data: s.SaleIn) -> tuple[Sale, bool, list[str]]:
    org_id = store.org_id
    org = db.get(Organisation, org_id)
    assert org is not None
    now = utcnow()
    sold_at = data.sold_at or now
    if sold_at.tzinfo is None:
        raise ValidationFailed("sold_at must include a timezone")
    if sold_at > now + dt.timedelta(minutes=10):
        raise ValidationFailed("Sale time is in the future; check the device clock")
    if data.origin == "online" and sold_at < now - MAX_BACKDATE:
        raise ValidationFailed("Sales older than 30 days must be imported, not billed")
    warnings: list[str] = []

    cfg = tax.get_config(db, org_id)
    tctx = tax.context_for_sale(cfg, store, org, data.place_of_supply_state)
    warnings += tctx.warnings

    # ---- lines: price, discount, tax rate
    lines: list[_Line] = []
    needs_override = False
    for li in data.lines:
        p = db.scalar(select(Product).where(Product.id == li.product_id, Product.org_id == org_id))
        if not p:
            raise NotFound("Product not found", details={"product_id": str(li.product_id)})
        if p.product_type not in ("standard", "menu_item"):
            raise ValidationFailed(f"{p.name} cannot be sold directly")
        if p.status != "active":
            raise ValidationFailed(f"{p.name} is not active")
        unit = li.unit_code or p.unit_code
        validate_fraction(db, unit, li.qty)
        price = Decimal(li.unit_price) if li.unit_price is not None else Decimal(p.selling_price)
        if unit != p.unit_code and li.unit_price is None:
            price = q2(price * to_stock_qty(db, p, Decimal(1), unit))  # e.g. a 12-pack priced from the unit price
        if p.min_selling_price is not None and price < Decimal(p.min_selling_price):
            needs_override = True
        gross = q2(price * Decimal(li.qty))
        if li.promotion_discount and not li.promotion_id:
            raise ValidationFailed(f"The offer discount on {p.name} does not say which offer it comes from")
        if li.discount_amount + li.promotion_discount > gross:
            raise ValidationFailed(f"Discount on {p.name} exceeds the line amount")
        rate = tax.resolve_rate(db, org_id, p.tax_rate_code, sold_at.date()) if tctx.collects_gst else None
        if tctx.collects_gst and p.tax_rate_code and rate is None:
            raise ValidationFailed(f"No GST rate '{p.tax_rate_code}' is effective on {sold_at.date()} for {p.name}")
        lines.append(
            _Line(
                li,
                p,
                unit,
                price,
                gross,
                q2(li.discount_amount + li.promotion_discount),
                q2(li.promotion_discount),
                p.tax_rate_code,
                Decimal(rate.rate_pct) if rate else ZERO,
                Decimal(rate.cess_pct) if rate else ZERO,
            )
        )

    _check_offers(db, org, store, data, lines, sold_at)
    gross_total = sum((ln.gross for ln in lines), ZERO)
    manual_total = q2(sum((Decimal(li.discount_amount) for li in data.lines), ZERO) + data.bill_discount_amount)

    # ---- customer (before the totals: points they spend come off the bill)
    cust: Customer | None = None
    if data.customer_id:
        cust = customers.get_customer(db, org_id, data.customer_id)
    elif data.customer_phone:
        cust = customers.find_or_create(db, org_id, data.customer_phone, data.customer_name)
    points_value = ZERO
    if data.loyalty_points_redeem:
        points_value = _redeem_value(db, org_id, cust, data, warnings)
        if points_value > sum((ln.gross - ln.discount for ln in lines), ZERO) - data.bill_discount_amount:
            raise ValidationFailed("The points are worth more than the bill", code="loyalty_exceeds_bill")

    # bill discount and points are shared across the lines together (the device does the same)
    bill_disc = _allocate(q2(data.bill_discount_amount) + points_value, [ln.gross - ln.discount for ln in lines])
    for ln, extra in zip(lines, bill_disc, strict=True):
        ln.discount += extra
        if ln.discount > ln.gross:
            raise ValidationFailed("Bill discount exceeds the bill amount")
    discount_total = sum((ln.discount for ln in lines), ZERO)
    limit = ctx.limit_decimal("discount_max_percent")  # offers and points are not the cashier's discount
    if gross_total and limit is not None and manual_total / gross_total * 100 > limit:
        needs_override = True
    if needs_override and not ctx.has("sales.discount.override"):
        raise Forbidden(
            "This discount/price needs manager approval",
            code="discount_override_required",
            details={"missing": ["sales.discount.override"]},
        )

    # ---- tax & totals
    sale = Sale(
        org_id=org_id,
        store_id=store.id,
        client_txn_id=data.client_txn_id,
        document_type=tctx.document_type,
        channel=data.channel,
        cashier_id=ctx.user_id,
        register_session_id=data.register_session_id,
        device_id=data.device_id,
        sold_at=sold_at,
        origin=data.origin,
        notes=data.notes,
        customer_gstin=data.customer_gstin,
        restaurant_order_id=data.restaurant_order_id,
        is_demo=org.is_demo,
        tax_snapshot={
            **tax.snapshot(cfg),
            "intra_state": tctx.intra_state,
            "place_of_supply_state": data.place_of_supply_state,
        },
        bill_number="",
    )
    totals: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    for i, ln in enumerate(lines, start=1):
        lt = tax.compute_line(
            tctx,
            amount=ln.gross - ln.discount,
            rate_pct=ln.rate_pct,
            cess_pct=ln.cess_pct,
            price_includes_tax=ln.product.price_includes_tax,
        )
        item = SaleItem(
            org_id=org_id,
            line_no=i,
            product_id=ln.product.id,
            name=ln.product.name,
            sku=ln.product.sku,
            hsn_code=ln.product.hsn_code,
            unit_code=ln.unit_code,
            qty=q4(ln.inp.qty),
            unit_price=q2(ln.unit_price),
            price_includes_tax=ln.product.price_includes_tax,
            discount_amount=ln.discount,
            promotion_id=ln.inp.promotion_id,
            promotion_discount=ln.promo,
            taxable_value=lt.taxable_value,
            tax_rate_code=ln.rate_code if tctx.collects_gst else None,
            tax_rate_pct=lt.rate_pct,
            cgst=lt.cgst,
            sgst=lt.sgst,
            igst=lt.igst,
            cess=lt.cess,
            line_total=lt.line_total,
        )
        sale.items.append(item)
        for k in ("taxable_value", "cgst", "sgst", "igst", "cess", "line_total"):
            totals[k] += getattr(lt, k)
    total = totals["line_total"]
    round_off = ZERO
    if cfg.round_off_bills:
        round_off = total.quantize(Decimal("1"), rounding=ROUND_HALF_UP) - total
    sale.gross_amount, sale.discount_total = q2(gross_total), q2(discount_total)
    sale.loyalty_points_redeemed, sale.loyalty_discount = data.loyalty_points_redeem, points_value
    sale.taxable_value, sale.cgst, sale.sgst = totals["taxable_value"], totals["cgst"], totals["sgst"]
    sale.igst, sale.cess = totals["igst"], totals["cess"]
    sale.tax_total = q2(sale.cgst + sale.sgst + sale.igst + sale.cess)
    sale.round_off, sale.grand_total = q2(round_off), q2(total + round_off)

    if cust:
        sale.customer_id, sale.customer_name = cust.id, cust.name or data.customer_name
    else:
        sale.customer_name = data.customer_name

    # ---- payments
    payments = data.payments or []
    if not payments:
        raise ValidationFailed("Add a payment to complete the bill", code="payment_required")
    paid = sum((Decimal(p.amount) for p in payments), ZERO)
    if q2(paid) != sale.grand_total:
        raise ValidationFailed(
            f"Payments ₹{q2(paid)} must equal the bill total ₹{sale.grand_total}",
            code="payment_mismatch",
            details={"grand_total": str(sale.grand_total)},
        )
    for pay in payments:
        if pay.method == "credit" and not cust:
            raise ValidationFailed("Credit (udhaar) sales need a customer phone number")
        change = None
        if pay.tendered_amount is not None:
            if pay.method != "cash":
                raise ValidationFailed("Tendered amount applies to cash payments only")
            if pay.tendered_amount < pay.amount:
                raise ValidationFailed("Cash tendered is less than the amount due")
            change = q2(Decimal(pay.tendered_amount) - Decimal(pay.amount))
        sale.payments.append(
            Payment(
                org_id=org_id,
                store_id=store.id,
                method=pay.method,
                amount=q2(pay.amount),
                tendered_amount=pay.tendered_amount,
                change_given=change,
                reference=pay.reference,
                verification_status="recorded",
                received_at=sold_at,
            )
        )

    if data.register_session_id:
        rs = db.get(RegisterSession, data.register_session_id)
        if not rs or rs.store_id != store.id or rs.status != "open":
            warnings.append("Register session is not open; bill recorded without a register session")
            sale.register_session_id = None

    # ---- number
    if data.origin == "device_offline" and data.provisional_bill_number:
        sale.bill_number = data.provisional_bill_number  # device-issued offline number (already printed)
    else:
        sale.bill_number = next_document_number(db, org_id, store, "sale", store.bill_prefix, sold_at.date())
    db.add(sale)
    db.flush()

    # ---- inventory (sorted by product id to avoid lock-order deadlocks between concurrent bills)
    consumption: list[tuple[str, Product, Decimal, SaleItem, str]] = []
    for item, ln in zip(sale.items, lines, strict=True):
        p = ln.product
        if p.product_type == "standard" and p.track_inventory:
            consumption.append((str(p.id), p, to_stock_qty(db, p, ln.inp.qty, ln.unit_code), item, "sale"))
        elif p.product_type == "menu_item":
            rec = recipes.active_recipe(db, p.id)
            if not rec:
                warnings.append(f"{p.name} has no recipe: ingredient stock not deducted, cost uses standard cost")
                item.unit_cost = q6(p.standard_cost or 0)
                item.cost_total = q2(Decimal(item.unit_cost) * Decimal(item.qty))
                continue
            for req in recipes.requirements(db, rec, q4(ln.inp.qty)):
                consumption.append((str(req.ingredient.id), req.ingredient, req.qty, item, "recipe_consumption"))
    cost_by_item: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for _, prod, qty, item, mtype in sorted(consumption, key=lambda c: c[0]):
        if qty <= 0:
            continue
        mvs = inventory.consume(
            db,
            org_id=org_id,
            store_id=store.id,
            product=prod,
            qty=qty,
            movement_type=mtype,
            reference_type="sale",
            reference_id=sale.id,
            user_id=ctx.user_id,
            occurred_at=sold_at,
        )
        cost_by_item[item.id] += sum((-m.value for m in mvs), ZERO)
        lvl = db.scalar(
            select(StockLevel.qty_on_hand).where(StockLevel.store_id == store.id, StockLevel.product_id == prod.id)
        )
        if lvl is not None and lvl < 0:
            warnings.append(
                f"Stock of {prod.name} is now negative ({q4(lvl)} {prod.unit_code}); record purchases or opening stock"
            )
    cogs = ZERO
    for item in sale.items:
        if item.id in cost_by_item:
            item.cost_total = q2(cost_by_item[item.id])
            item.unit_cost = q6(cost_by_item[item.id] / Decimal(item.qty))
        cogs += Decimal(item.cost_total)
    sale.cogs_total = q2(cogs)

    if cust:
        customers.record_visit(db, cust, sale.grand_total, sold_at)
        if data.loyalty_points_redeem:
            customers.redeem_points(db, org_id, cust, sale.id, data.loyalty_points_redeem)
        customers.earn_points(db, org_id, cust, sale.id, sale.grand_total)
        credit = sum((Decimal(p.amount) for p in payments if p.method == "credit"), ZERO)
        if credit:
            customers.add_credit(db, org_id, cust, credit, sale_id=sale.id, user_id=ctx.user_id, note="Credit sale")
    if sale.discount_total and needs_override:
        audit.record(
            db,
            "sales.discount_override",
            ctx=ctx,
            store_id=store.id,
            entity_type="sale",
            entity_id=sale.id,
            data={"discount": str(sale.discount_total), "gross": str(sale.gross_amount)},
        )
    db.flush()
    return sale, False, warnings


def _check_offers(
    db: Session, org: Organisation, store: Store, data: s.SaleIn, lines: list[_Line], sold_at: dt.datetime
) -> None:
    """Offer discounts come from the device (it prices bills offline too). Each offer may take off at most what its
    rules give on this bill; a bill made online must also fall while the offer runs at this store. A bill made offline
    keeps the offer it was printed with, even if the offer has been paused since."""
    claimed: defaultdict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for ln in lines:
        if ln.promo and ln.inp.promotion_id:
            claimed[ln.inp.promotion_id] += ln.promo
    if not claimed:
        return
    promos = {p.id: p for p in db.scalars(select(Promotion).where(Promotion.org_id == org.id, Promotion.id.in_(claimed)))}
    items = [
        offers.Item(str(ln.product.id), str(ln.product.category_id or ""), ln.unit_price, Decimal(ln.inp.qty))
        for ln in lines
    ]
    local = sold_at.astimezone(ZoneInfo(org.timezone or "Asia/Kolkata"))
    for pid, amount in claimed.items():
        p = promos.get(pid)
        if not p:
            raise NotFound("Offer not found", details={"promotion_id": str(pid)})
        if data.origin == "online" and not any(
            offers.is_running(
                status=p.status,
                store_id=str(p.store_id) if p.store_id else None,
                starts_on=p.starts_on,
                ends_on=p.ends_on,
                days_of_week=p.days_of_week,
                start_hour=p.start_hour,
                end_hour=p.end_hour,
                at_store=str(store.id),
                local=t,
            )
            for t in (local, local - OFFER_GRACE)
        ):
            raise ValidationFailed(f"The offer {p.name} is not running now", code="promotion_not_running")
        allowed = sum(offers.line_discounts(offers.Offer(str(p.id), p.kind, p.rules), items).values(), ZERO)
        if amount > allowed:
            raise ValidationFailed(
                f"The discount for {p.name} is more than the offer gives (₹{q2(allowed)})",
                code="promotion_discount_too_large",
                details={"promotion_id": str(pid), "allowed": str(q2(allowed))},
            )


def _redeem_value(db: Session, org_id: uuid.UUID, cust: Customer | None, data: s.SaleIn, warnings: list[str]) -> Decimal:
    """Rupee value of the points spent on this bill. Online, the customer must have them (the row is locked so two
    counters cannot spend the same points); a bill made offline is kept even if the balance goes below zero."""
    if not cust:
        raise ValidationFailed("Spending points needs the customer's phone number", code="loyalty_customer_required")
    cfg = customers.loyalty_settings(db, org_id)
    offline = data.origin != "online"
    if not cfg["enabled"]:
        if not offline:
            raise ValidationFailed("Loyalty points are switched off for this business", code="loyalty_disabled")
        warnings.append("Points were spent on a bill made offline after loyalty was switched off")
    db.refresh(cust, with_for_update=True)
    if data.loyalty_points_redeem > cust.loyalty_points:
        if not offline:
            raise ValidationFailed(
                f"The customer has {cust.loyalty_points} points",
                code="loyalty_insufficient_points",
                details={"balance": cust.loyalty_points},
            )
        warnings.append("The customer spent more points than they had; their balance is now below zero")
    return q2(Decimal(data.loyalty_points_redeem) * Decimal(str(cfg["rupee_value_per_point"])))


def get_sale(db: Session, org_id: uuid.UUID, sale_id: uuid.UUID) -> Sale:
    sale = db.scalar(select(Sale).where(Sale.id == sale_id, Sale.org_id == org_id))
    if not sale:
        raise NotFound("Bill not found")
    return sale


def void_sale(db: Session, ctx: AuthContext, store: Store, sale_id: uuid.UUID, reason: str) -> Sale:
    """Cancellation: keeps the original record, marks it voided and reverses stock at the original cost."""
    assert_store_writable(db, store.id)
    sale = db.scalar(select(Sale).where(Sale.id == sale_id, Sale.store_id == store.id).with_for_update())
    if not sale:
        raise NotFound("Bill not found")
    if sale.status != "completed":
        raise ValidationFailed(f"Only completed bills can be voided (status: {sale.status})")
    if ctx.role_code != "owner" and utcnow() - sale.sold_at > dt.timedelta(hours=24):
        raise Forbidden("Bills older than 24 hours can only be voided by the owner; use a return instead")
    for mv in db.scalars(
        select(StockMovement)
        .where(StockMovement.reference_type == "sale", StockMovement.reference_id == sale.id)
        .order_by(StockMovement.product_id)
    ):
        prod = db.get(Product, mv.product_id)
        assert prod is not None
        inventory.post_movement(
            db,
            org_id=sale.org_id,
            store_id=store.id,
            product=prod,
            qty=-Decimal(mv.qty),
            movement_type="sale_void",
            unit_cost=Decimal(mv.unit_cost),
            batch_id=mv.batch_id,
            reference_type="sale_void",
            reference_id=sale.id,
            user_id=ctx.user_id,
            reason=reason,
        )
        if mv.batch_id:
            from app.inventory.models import InventoryBatch

            b = db.get(InventoryBatch, mv.batch_id)
            if b:
                b.qty_remaining = q4(Decimal(b.qty_remaining) - Decimal(mv.qty))
    if sale.customer_id:
        cust = customers.get_customer(db, sale.org_id, sale.customer_id)
        customers.reverse_points(db, sale.org_id, cust, sale.id)
        credit = sum((Decimal(p.amount) for p in sale.payments if p.method == "credit"), ZERO)
        if credit:
            customers.add_credit(db, sale.org_id, cust, -credit, sale_id=sale.id, user_id=ctx.user_id, note="Bill voided")
        cust.visit_count = max(0, cust.visit_count - 1)
        cust.total_spent = q2(Decimal(cust.total_spent) - Decimal(sale.grand_total))
    sale.status, sale.voided_at, sale.voided_by, sale.void_reason = "voided", utcnow(), ctx.user_id, reason
    audit.record(
        db,
        "sales.voided",
        ctx=ctx,
        store_id=store.id,
        entity_type="sale",
        entity_id=sale.id,
        data={"bill_number": sale.bill_number, "amount": str(sale.grand_total), "reason": reason},
    )
    return sale


def process_return(db: Session, ctx: AuthContext, store: Store, sale_id: uuid.UUID, data: s.ReturnIn) -> SaleReturn:
    assert_store_writable(db, store.id)
    prior = db.scalar(
        select(SaleReturn).where(SaleReturn.org_id == store.org_id, SaleReturn.client_txn_id == data.client_txn_id)
    )
    if prior:
        return prior
    sale = db.scalar(select(Sale).where(Sale.id == sale_id, Sale.store_id == store.id).with_for_update())
    if not sale:
        raise NotFound("Bill not found")
    if sale.status not in ("completed", "partially_returned"):
        raise ValidationFailed(f"Bill cannot be returned (status: {sale.status})")
    items = {i.id: i for i in sale.items}
    prefix = "CN" if sale.document_type == "tax_invoice" else "R"
    ret = SaleReturn(
        org_id=sale.org_id,
        store_id=store.id,
        sale_id=sale.id,
        client_txn_id=data.client_txn_id,
        reason=data.reason,
        restock=data.restock,
        created_by=ctx.user_id,
        return_number=next_document_number(db, sale.org_id, store, "sale_return", prefix),
    )
    db.add(ret)
    db.flush()
    taxable = tax_total = refund = cost_rev = ZERO
    for ln in sorted(data.lines, key=lambda x: str(x.sale_item_id)):
        it = items.get(ln.sale_item_id)
        if not it:
            raise ValidationFailed("Item is not on this bill")
        available = Decimal(it.qty) - Decimal(it.returned_qty)
        if Decimal(ln.qty) > available:
            raise ValidationFailed(f"Only {q4(available)} of {it.name} can still be returned")
        frac = Decimal(ln.qty) / Decimal(it.qty)
        r_taxable = q2(Decimal(it.taxable_value) * frac)
        r_tax = q2((Decimal(it.cgst) + Decimal(it.sgst) + Decimal(it.igst) + Decimal(it.cess)) * frac)
        r_amount = q2(Decimal(it.line_total) * frac)
        prod = db.get(Product, it.product_id)
        assert prod is not None
        restocked = bool(data.restock and prod.product_type == "standard" and prod.track_inventory)
        unit_cost = Decimal(it.unit_cost)
        if restocked:
            inventory.receive(
                db,
                org_id=sale.org_id,
                store_id=store.id,
                product=prod,
                qty=to_stock_qty(db, prod, Decimal(ln.qty), it.unit_code),
                unit_cost=unit_cost / to_stock_qty(db, prod, Decimal(1), it.unit_code),
                movement_type="sale_return",
                reference_type="sale_return",
                reference_id=ret.id,
                user_id=ctx.user_id,
                reason=data.reason,
            )
            cost_rev += q2(unit_cost * Decimal(ln.qty))
        it.returned_qty = q4(Decimal(it.returned_qty) + Decimal(ln.qty))
        ret.items.append(
            SaleReturnItem(
                org_id=sale.org_id,
                sale_item_id=it.id,
                product_id=it.product_id,
                qty=q4(ln.qty),
                taxable_value=r_taxable,
                tax_amount=r_tax,
                refund_amount=r_amount,
                unit_cost=q6(unit_cost),
                restocked=restocked,
            )
        )
        taxable += r_taxable
        tax_total += r_tax
        refund += r_amount
    ret.taxable_value, ret.tax_total, ret.refund_total, ret.cost_reversal = taxable, tax_total, q2(refund), cost_rev
    refunds = data.refunds or [s.RefundIn(method="cash", amount=ret.refund_total)]
    if q2(sum((Decimal(r.amount) for r in refunds), ZERO)) != ret.refund_total:
        raise ValidationFailed(
            f"Refunds must total ₹{ret.refund_total}",
            code="refund_mismatch",
            details={"refund_total": str(ret.refund_total)},
        )
    for r in refunds:
        if r.method == "credit":
            if not sale.customer_id:
                raise ValidationFailed("Credit refunds need a customer on the bill")
            cust = customers.get_customer(db, sale.org_id, sale.customer_id)
            customers.add_credit(
                db,
                sale.org_id,
                cust,
                -Decimal(r.amount),
                sale_id=sale.id,
                user_id=ctx.user_id,
                note=f"Return {ret.return_number}",
            )
        ret.refunds.append(Refund(org_id=sale.org_id, method=r.method, amount=q2(r.amount), reference=r.reference))
    fully = all(Decimal(i.returned_qty) >= Decimal(i.qty) for i in sale.items)
    sale.status = "returned" if fully else "partially_returned"
    audit.record(
        db,
        "sales.returned",
        ctx=ctx,
        store_id=store.id,
        entity_type="sale_return",
        entity_id=ret.id,
        data={"bill_number": sale.bill_number, "refund": str(ret.refund_total)},
    )
    return ret


def list_sales(
    db: Session,
    store: Store,
    *,
    start: dt.datetime | None,
    end: dt.datetime | None,
    status: str | None,
    q: str | None,
    limit: int,
    offset: int,
) -> tuple[list[Sale], int]:
    stmt = select(Sale).where(Sale.store_id == store.id)
    if start:
        stmt = stmt.where(Sale.sold_at >= start)
    if end:
        stmt = stmt.where(Sale.sold_at < end)
    if status:
        stmt = stmt.where(Sale.status.in_(status.split(",")))
    if q:
        stmt = stmt.where(Sale.bill_number.ilike(f"%{q}%") | Sale.customer_name.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    return list(db.scalars(stmt.order_by(Sale.sold_at.desc()).limit(limit).offset(offset))), total


# ---------------------------------------------------------------- registers
def create_register(db: Session, store: Store, name: str) -> CashRegister:
    if db.scalar(select(CashRegister.id).where(CashRegister.store_id == store.id, CashRegister.name == name)):
        raise Conflict("A register with this name exists")
    from app.commercial import entitlements

    active = (
        db.scalar(
            select(func.count())
            .select_from(CashRegister)
            .where(CashRegister.org_id == store.org_id, CashRegister.is_active.is_(True))
        )
        or 0
    )
    entitlements.check_limit(db, store.org_id, "pos_devices", active)
    r = CashRegister(org_id=store.org_id, store_id=store.id, name=name)
    db.add(r)
    db.flush()
    return r


def list_registers(db: Session, store: Store) -> list[s.RegisterOut]:
    regs = db.scalars(select(CashRegister).where(CashRegister.store_id == store.id, CashRegister.is_active)).all()
    open_s = {
        rs.register_id: rs.id
        for rs in db.scalars(
            select(RegisterSession).where(RegisterSession.store_id == store.id, RegisterSession.status == "open")
        )
    }
    return [s.RegisterOut(id=r.id, name=r.name, is_active=r.is_active, open_session_id=open_s.get(r.id)) for r in regs]


def open_session(
    db: Session, ctx: AuthContext, store: Store, register_id: uuid.UUID, opening_float: Decimal
) -> RegisterSession:
    reg = db.scalar(
        select(CashRegister).where(CashRegister.id == register_id, CashRegister.store_id == store.id).with_for_update()
    )
    if not reg:
        raise NotFound("Register not found")
    if db.scalar(select(RegisterSession.id).where(RegisterSession.register_id == reg.id, RegisterSession.status == "open")):
        raise Conflict("This register already has an open session")
    rs = RegisterSession(
        org_id=store.org_id, store_id=store.id, register_id=reg.id, opened_by=ctx.user_id, opening_float=q2(opening_float)
    )
    db.add(rs)
    db.flush()
    audit.record(db, "register.opened", ctx=ctx, store_id=store.id, entity_type="register_session", entity_id=rs.id)
    return rs


def session_totals(db: Session, rs: RegisterSession, until: dt.datetime | None = None) -> dict:
    until = until or utcnow()
    rows = db.execute(
        select(Payment.method, func.count(), func.sum(Payment.amount))
        .join(Sale, Sale.id == Payment.sale_id)
        .where(Sale.register_session_id == rs.id, Sale.status != "voided")
        .group_by(Payment.method)
    ).all()
    by_method = {m: {"count": c, "amount": str(q2(a or 0))} for m, c, a in rows}
    cash_refunds = (
        db.scalar(
            select(func.coalesce(func.sum(Refund.amount), 0))
            .join(SaleReturn, SaleReturn.id == Refund.return_id)
            .where(
                SaleReturn.store_id == rs.store_id,
                Refund.method == "cash",
                SaleReturn.returned_at >= rs.opened_at,
                SaleReturn.returned_at <= until,
            )
        )
        or ZERO
    )
    moves = db.execute(
        select(CashMovement.direction, func.coalesce(func.sum(CashMovement.amount), 0))
        .where(CashMovement.register_session_id == rs.id)
        .group_by(CashMovement.direction)
    ).all()
    mv = {d: Decimal(a) for d, a in moves}
    voided = (
        db.scalar(select(func.count()).select_from(Sale).where(Sale.register_session_id == rs.id, Sale.status == "voided"))
        or 0
    )
    bills = (
        db.scalar(select(func.count()).select_from(Sale).where(Sale.register_session_id == rs.id, Sale.status != "voided"))
        or 0
    )
    cash_sales = Decimal(str(by_method.get("cash", {}).get("amount", "0")))
    expected = q2(Decimal(rs.opening_float) + cash_sales - Decimal(cash_refunds) + mv.get("in", ZERO) - mv.get("out", ZERO))
    return {
        "by_method": by_method,
        "bills": bills,
        "voided_bills": voided,
        "cash_refunds": str(q2(cash_refunds)),
        "cash_in": str(q2(mv.get("in", ZERO))),
        "cash_out": str(q2(mv.get("out", ZERO))),
        "expected_cash": str(expected),
        "basis": "Expected cash = opening float + cash sales - cash refunds + pay-ins - pay-outs. UPI/card "
        "amounts are as recorded by the cashier, not verified with the bank.",
    }


def _get_session(db: Session, store: Store, sid: uuid.UUID, lock: bool = False) -> RegisterSession:
    q = select(RegisterSession).where(RegisterSession.id == sid, RegisterSession.store_id == store.id)
    rs = db.scalar(q.with_for_update() if lock else q)
    if not rs:
        raise NotFound("Register session not found")
    return rs


def cash_move(db: Session, ctx: AuthContext, store: Store, sid: uuid.UUID, data: s.CashMoveIn) -> CashMovement:
    rs = _get_session(db, store, sid)
    if rs.status != "open":
        raise ValidationFailed("Session is closed")
    cm = CashMovement(
        org_id=store.org_id,
        store_id=store.id,
        register_session_id=rs.id,
        direction=data.direction,
        amount=q2(data.amount),
        reason=data.reason,
        created_by=ctx.user_id,
    )
    db.add(cm)
    audit.record(
        db,
        "register.cash_movement",
        ctx=ctx,
        store_id=store.id,
        entity_type="register_session",
        entity_id=rs.id,
        data={"direction": data.direction, "amount": str(data.amount)},
    )
    return cm


def close_session(
    db: Session, ctx: AuthContext, store: Store, sid: uuid.UUID, counted: Decimal, notes: str | None
) -> RegisterSession:
    rs = _get_session(db, store, sid, lock=True)
    if rs.status != "open":
        raise ValidationFailed("Session already closed")
    now = utcnow()
    totals = session_totals(db, rs, now)
    rs.totals = totals
    rs.expected_cash = Decimal(totals["expected_cash"])
    rs.counted_cash = q2(counted)
    rs.variance = q2(Decimal(counted) - Decimal(rs.expected_cash))
    rs.status, rs.closed_by, rs.closed_at, rs.notes = "closed", ctx.user_id, now, notes
    audit.record(
        db,
        "register.closed",
        ctx=ctx,
        store_id=store.id,
        entity_type="register_session",
        entity_id=rs.id,
        data={"expected": str(rs.expected_cash), "counted": str(rs.counted_cash), "variance": str(rs.variance)},
    )
    return rs


# ---------------------------------------------------------------- summaries & POS catalogue
def daily_summary(db: Session, store: Store, day: dt.date, tz: str) -> dict:
    from zoneinfo import ZoneInfo

    z = ZoneInfo(tz)
    start = dt.datetime.combine(day, dt.time.min, z)
    end = start + dt.timedelta(days=1)
    base = and_(Sale.store_id == store.id, Sale.sold_at >= start, Sale.sold_at < end)
    agg = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(Sale.gross_amount), 0),
            func.coalesce(func.sum(Sale.discount_total), 0),
            func.coalesce(func.sum(Sale.taxable_value), 0),
            func.coalesce(func.sum(Sale.tax_total), 0),
            func.coalesce(func.sum(Sale.grand_total), 0),
            func.coalesce(func.sum(Sale.cogs_total), 0),
            func.coalesce(func.sum(Sale.round_off), 0),
        ).where(base, Sale.status != "voided")
    ).one()
    count, gross, disc, taxable, taxt, grand, cogs, rnd = agg
    voids = db.execute(
        select(func.count(), func.coalesce(func.sum(Sale.grand_total), 0)).where(base, Sale.status == "voided")
    ).one()
    pm = db.execute(
        select(Payment.method, func.sum(Payment.amount))
        .join(Sale, Sale.id == Payment.sale_id)
        .where(base, Sale.status != "voided")
        .group_by(Payment.method)
    ).all()
    rets = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(SaleReturn.refund_total), 0),
            func.coalesce(func.sum(SaleReturn.taxable_value), 0),
            func.coalesce(func.sum(SaleReturn.cost_reversal), 0),
        ).where(SaleReturn.store_id == store.id, SaleReturn.returned_at >= start, SaleReturn.returned_at < end)
    ).one()
    net_sales = Decimal(taxable) - Decimal(rets[2])
    net_cogs = Decimal(cogs) - Decimal(rets[3])
    return {
        "date": day.isoformat(),
        "bills": count,
        "gross_amount": str(q2(gross)),
        "discounts": str(q2(disc)),
        "returns_refunded": str(q2(rets[1])),
        "returns_count": rets[0],
        "net_sales_excl_tax": str(q2(net_sales)),
        "tax_collected": str(q2(taxt)),
        "round_off": str(q2(rnd)),
        "collections_total": str(q2(grand)),
        "cogs": str(q2(net_cogs)),
        "gross_profit": str(q2(net_sales - net_cogs)),
        "avg_bill_value": str(q2(Decimal(grand) / count)) if count else "0.00",
        "voided_bills": voids[0],
        "voided_amount": str(q2(voids[1])),
        "by_payment_method": {m: str(q2(a)) for m, a in pm},
        "basis": "Net sales = taxable value of bills (after discounts, excl. GST) minus returns. Gross profit = "
        "net sales - cost of goods (moving average cost). Operating expenses are not included here.",
    }


def pos_offers(db: Session, store: Store) -> s.PosOffersOut:
    """Active offers for this store that have not ended (the device checks days and hours itself), and the loyalty
    rules. Cached on the device so offers and points are priced the same way offline."""
    org = db.get(Organisation, store.org_id)
    assert org is not None
    tz = org.timezone or "Asia/Kolkata"
    today = dt.datetime.now(ZoneInfo(tz)).date()
    rows = db.scalars(
        select(Promotion)
        .where(
            Promotion.org_id == store.org_id,
            Promotion.status == "active",
            (Promotion.store_id.is_(None)) | (Promotion.store_id == store.id),
            (Promotion.ends_on.is_(None)) | (Promotion.ends_on >= today),
        )
        .order_by(Promotion.id)
    ).all()
    cfg = customers.loyalty_settings(db, store.org_id)
    return s.PosOffersOut(
        offers=[s.PosOfferOut.model_validate(p) for p in rows],
        loyalty=s.PosLoyaltyOut(
            enabled=bool(cfg["enabled"]),
            points_per_100=int(cfg["points_per_100"]),
            rupee_value_per_point=Decimal(str(cfg["rupee_value_per_point"])),
        ),
        timezone=tz,
    )


def pos_customer(db: Session, store: Store, phone: str) -> Customer:
    c = db.scalar(select(Customer).where(Customer.org_id == store.org_id, Customer.phone == phone))
    if not c:
        raise NotFound("No customer with this phone number", code="customer_not_found")
    return c


def pos_catalogue(db: Session, store: Store) -> list[s.PosProductOut]:
    """Everything a POS device needs to bill offline: sellable products, prices, barcodes, current GST rate %."""
    org_id = store.org_id
    cfg = tax.get_config(db, org_id)
    today = dt.date.today()
    rates = {r.code: r for r in tax.list_rates(db, org_id, today)}
    products = db.scalars(
        select(Product)
        .where(Product.org_id == org_id, Product.status == "active", Product.product_type.in_(("standard", "menu_item")))
        .order_by(Product.name)
    ).all()
    levels = {lv.product_id: lv.qty_on_hand for lv in db.scalars(select(StockLevel).where(StockLevel.store_id == store.id))}
    out = []
    for p in products:
        r = rates.get(p.tax_rate_code or "")
        out.append(
            s.PosProductOut(
                id=p.id,
                name=p.name,
                local_name=p.local_name,
                sku=p.sku,
                product_type=p.product_type,
                category_id=p.category_id,
                unit_code=p.unit_code,
                selling_price=p.selling_price,
                mrp=p.mrp,
                min_selling_price=p.min_selling_price,
                price_includes_tax=p.price_includes_tax,
                tax_rate_code=p.tax_rate_code,
                tax_rate_pct=(Decimal(r.rate_pct) + Decimal(r.cess_pct)) if r and cfg.gst_status == "regular" else ZERO,
                cess_pct=Decimal(r.cess_pct) if r and cfg.gst_status == "regular" else ZERO,
                barcodes=[b.barcode for b in p.barcodes],
                is_weighed=p.is_weighed,
                stock_qty=levels.get(p.id) if p.track_inventory else None,
                variant_attributes=p.variant_attributes,
            )
        )
    return out
