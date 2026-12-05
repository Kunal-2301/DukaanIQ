"""Customers: optional profiles, visit stats, loyalty points, store credit (udhaar), consent and erasure."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.money import q2
from app.customers.models import Customer, CustomerCreditEntry, CustomerFeedback, LoyaltyEntry
from app.products.models import OrgSetting

DEFAULT_LOYALTY = {"enabled": False, "points_per_100": 1, "rupee_value_per_point": "0.25"}


def loyalty_settings(db: Session, org_id: uuid.UUID) -> dict:
    row = db.get(OrgSetting, (org_id, "loyalty"))
    return {**DEFAULT_LOYALTY, **(row.value if row else {})}


def set_loyalty_settings(db: Session, org_id: uuid.UUID, value: dict) -> dict:
    row = db.get(OrgSetting, (org_id, "loyalty"))
    merged = {**DEFAULT_LOYALTY, **(row.value if row else {}), **value}
    if row:
        row.value = merged
    else:
        db.add(OrgSetting(org_id=org_id, key="loyalty", value=merged))
    return merged


def get_customer(db: Session, org_id: uuid.UUID, cid: uuid.UUID) -> Customer:
    c = db.scalar(select(Customer).where(Customer.id == cid, Customer.org_id == org_id))
    if not c:
        raise NotFound("Customer not found")
    return c


def find_or_create(db: Session, org_id: uuid.UUID, phone: str | None, name: str | None) -> Customer | None:
    if not phone:
        return None
    c = db.scalar(select(Customer).where(Customer.org_id == org_id, Customer.phone == phone))
    if not c:
        c = Customer(org_id=org_id, phone=phone, name=name)
        db.add(c)
        db.flush()
    elif name and not c.name:
        c.name = name
    return c


def create(db: Session, ctx: AuthContext, data: dict) -> Customer:
    org_id = ctx.require_org()
    if not data.get("phone") and not data.get("name"):
        raise ValidationFailed("Enter at least a name or a phone number")
    if data.get("phone") and db.scalar(
        select(Customer.id).where(Customer.org_id == org_id, Customer.phone == data["phone"])
    ):
        raise Conflict("A customer with this phone number already exists")
    c = Customer(org_id=org_id, **data)
    if data.get("marketing_consent"):
        c.consent_recorded_at = utcnow()
    db.add(c)
    db.flush()
    return c


def update(db: Session, ctx: AuthContext, cid: uuid.UUID, data: dict) -> Customer:
    c = get_customer(db, ctx.require_org(), cid)
    if c.is_anonymised:
        raise ValidationFailed("This customer record has been anonymised")
    if "marketing_consent" in data and data["marketing_consent"] != c.marketing_consent:
        c.consent_recorded_at = utcnow()
        audit.record(
            db,
            "customer.consent_changed",
            ctx=ctx,
            entity_type="customer",
            entity_id=c.id,
            data={"marketing_consent": data["marketing_consent"]},
        )
    for k, v in data.items():
        setattr(c, k, v)
    return c


def record_visit(db: Session, c: Customer, amount: Decimal, at: dt.datetime) -> None:
    c.visit_count += 1
    c.total_spent = q2(Decimal(c.total_spent) + amount)
    c.first_visit_at = c.first_visit_at or at
    c.last_visit_at = at if not c.last_visit_at or at > c.last_visit_at else c.last_visit_at


def earn_points(db: Session, org_id: uuid.UUID, c: Customer, sale_id: uuid.UUID, amount: Decimal) -> int:
    cfg = loyalty_settings(db, org_id)
    if not cfg["enabled"]:
        return 0
    pts = int(amount // 100) * int(cfg["points_per_100"])
    if pts:
        db.add(LoyaltyEntry(org_id=org_id, customer_id=c.id, sale_id=sale_id, points=pts, reason="earn"))
        c.loyalty_points += pts
    return pts


def redeem_points(db: Session, org_id: uuid.UUID, c: Customer, sale_id: uuid.UUID, points: int) -> None:
    """Points spent on a bill (their value is a discount on that bill). Voiding the bill gives them back."""
    db.add(LoyaltyEntry(org_id=org_id, customer_id=c.id, sale_id=sale_id, points=-points, reason="redeem"))
    c.loyalty_points -= points


def reverse_points(db: Session, org_id: uuid.UUID, c: Customer, sale_id: uuid.UUID) -> None:
    earned = (
        db.scalar(
            select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(
                LoyaltyEntry.sale_id == sale_id, LoyaltyEntry.customer_id == c.id
            )
        )
        or 0
    )
    if earned:
        db.add(LoyaltyEntry(org_id=org_id, customer_id=c.id, sale_id=sale_id, points=-earned, reason="adjust"))
        c.loyalty_points -= earned


def add_credit(
    db: Session,
    org_id: uuid.UUID,
    c: Customer,
    amount: Decimal,
    *,
    sale_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    method: str | None = None,
    note: str | None = None,
) -> None:
    db.add(
        CustomerCreditEntry(
            org_id=org_id, customer_id=c.id, sale_id=sale_id, amount=q2(amount), method=method, note=note, created_by=user_id
        )
    )
    c.credit_balance = q2(Decimal(c.credit_balance) + amount)


def receive_credit_payment(
    db: Session, ctx: AuthContext, cid: uuid.UUID, amount: Decimal, method: str, note: str | None
) -> Customer:
    c = get_customer(db, ctx.require_org(), cid)
    if amount <= 0 or amount > Decimal(c.credit_balance):
        raise ValidationFailed(f"Amount must be between ₹0 and the outstanding ₹{c.credit_balance}")
    add_credit(db, c.org_id, c, -amount, sale_id=None, user_id=ctx.user_id, method=method, note=note)
    audit.record(
        db, "customer.credit_received", ctx=ctx, entity_type="customer", entity_id=c.id, data={"amount": str(amount)}
    )
    return c


def search(db: Session, org_id: uuid.UUID, q: str | None, limit: int, offset: int) -> tuple[list[Customer], int]:
    stmt = select(Customer).where(Customer.org_id == org_id, Customer.is_anonymised.is_(False))
    if q:
        stmt = stmt.where(or_(Customer.name.ilike(f"%{q}%"), Customer.phone.ilike(f"%{q}%")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(Customer.last_visit_at.desc().nulls_last()).limit(limit).offset(offset)))
    return rows, total


def export_data(db: Session, ctx: AuthContext, cid: uuid.UUID) -> dict:
    """Data-access request: everything we hold about one customer."""
    from app.sales.models import Sale

    c = get_customer(db, ctx.require_org(), cid)
    sales = db.scalars(select(Sale).where(Sale.customer_id == c.id).order_by(Sale.sold_at)).all()
    audit.record(db, "customer.data_exported", ctx=ctx, entity_type="customer", entity_id=c.id)
    return {
        "profile": {
            "name": c.name,
            "phone": c.phone,
            "email": c.email,
            "gstin": c.gstin,
            "notes": c.notes,
            "marketing_consent": c.marketing_consent,
            "loyalty_points": c.loyalty_points,
            "credit_balance": str(c.credit_balance),
        },
        "purchases": [
            {
                "bill_number": s.bill_number,
                "date": s.sold_at.isoformat(),
                "total": str(s.grand_total),
                "items": [{"name": i.name, "qty": str(i.qty), "amount": str(i.line_total)} for i in s.items],
            }
            for s in sales
        ],
    }


def anonymise(db: Session, ctx: AuthContext, cid: uuid.UUID) -> Customer:
    """Erasure request: remove personal identifiers; keep de-identified purchase history for financial records."""
    c = get_customer(db, ctx.require_org(), cid)
    if Decimal(c.credit_balance) != 0:
        raise ValidationFailed("Settle the customer's credit balance before erasing their data")
    c.name, c.phone, c.email, c.gstin, c.notes = None, None, None, None, None
    c.tags, c.marketing_consent, c.is_anonymised, c.anonymised_at = [], False, True, utcnow()
    from app.sales.models import Sale

    for s in db.scalars(select(Sale).where(Sale.customer_id == c.id)):
        s.customer_name = None
    audit.record(db, "customer.anonymised", ctx=ctx, entity_type="customer", entity_id=c.id)
    return c


def add_feedback(
    db: Session,
    org_id: uuid.UUID,
    customer_id: uuid.UUID | None,
    sale_id: uuid.UUID | None,
    rating: int,
    comment: str | None,
) -> CustomerFeedback:
    if not 1 <= rating <= 5:
        raise ValidationFailed("Rating must be 1 to 5")
    fb = CustomerFeedback(org_id=org_id, customer_id=customer_id, sale_id=sale_id, rating=rating, comment=comment)
    db.add(fb)
    return fb
