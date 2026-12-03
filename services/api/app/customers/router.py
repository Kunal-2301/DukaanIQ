import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import EmailStr, Field

from app.core.deps import DB, AuthContext, require_perm
from app.core.schemas import DecimalStr, Page, PageParams, Schema
from app.customers import service

router = APIRouter(prefix="/customers", tags=["customers"])
View = Annotated[AuthContext, Depends(require_perm("customers.view"))]
Manage = Annotated[AuthContext, Depends(require_perm("customers.manage"))]


class CustomerIn(Schema):
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,13}$")
    email: EmailStr | None = None
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    notes: str | None = None
    tags: list[str] = Field(default_factory=list)
    marketing_consent: bool = False


class CustomerUpdateIn(Schema):
    name: str | None = None
    email: EmailStr | None = None
    gstin: str | None = None
    notes: str | None = None
    tags: list[str] | None = None
    marketing_consent: bool | None = None


class CustomerOut(Schema):
    id: uuid.UUID
    name: str | None
    phone: str | None
    email: str | None
    gstin: str | None
    notes: str | None
    tags: list[Any]
    marketing_consent: bool
    consent_recorded_at: dt.datetime | None
    loyalty_points: int
    credit_balance: DecimalStr
    visit_count: int
    total_spent: DecimalStr
    first_visit_at: dt.datetime | None
    last_visit_at: dt.datetime | None


class CreditPaymentIn(Schema):
    amount: DecimalStr = Field(gt=0)
    method: str = "cash"
    note: str | None = None


class LoyaltyIn(Schema):
    enabled: bool
    points_per_100: int = Field(default=1, ge=0, le=100)
    rupee_value_per_point: DecimalStr = Field(default=Decimal("0.25"), ge=0)


class FeedbackIn(Schema):
    customer_id: uuid.UUID | None = None
    sale_id: uuid.UUID | None = None
    rating: int = Field(ge=1, le=5)
    comment: str | None = None


@router.get("", response_model=Page[CustomerOut])
def search(ctx: View, db: DB, page: Annotated[PageParams, Depends()]) -> Page[CustomerOut]:
    rows, total = service.search(db, ctx.require_org(), page.q, page.limit, page.offset)
    return Page(items=[CustomerOut.model_validate(r) for r in rows], total=total, limit=page.limit,
                offset=page.offset)


@router.post("", response_model=CustomerOut, status_code=201)
def create(data: CustomerIn, ctx: Manage, db: DB) -> CustomerOut:
    c = service.create(db, ctx, data.model_dump())
    db.commit()
    return CustomerOut.model_validate(c)


@router.get("/loyalty-settings")
def loyalty_settings(ctx: View, db: DB) -> dict:
    return service.loyalty_settings(db, ctx.require_org())


@router.put("/loyalty-settings")
def set_loyalty(data: LoyaltyIn, ctx: Annotated[AuthContext, Depends(require_perm("org.manage"))], db: DB) -> dict:
    v = service.set_loyalty_settings(db, ctx.require_org(), data.model_dump(mode="json"))
    db.commit()
    return v


@router.post("/feedback", status_code=201)
def feedback(data: FeedbackIn, ctx: Manage, db: DB) -> dict:
    fb = service.add_feedback(db, ctx.require_org(), data.customer_id, data.sale_id, data.rating, data.comment)
    db.commit()
    return {"id": str(fb.id)}


@router.get("/{cid}", response_model=CustomerOut)
def get(cid: uuid.UUID, ctx: View, db: DB) -> CustomerOut:
    return CustomerOut.model_validate(service.get_customer(db, ctx.require_org(), cid))


@router.patch("/{cid}", response_model=CustomerOut)
def update(cid: uuid.UUID, data: CustomerUpdateIn, ctx: Manage, db: DB) -> CustomerOut:
    c = service.update(db, ctx, cid, data.model_dump(exclude_unset=True))
    db.commit()
    return CustomerOut.model_validate(c)


@router.post("/{cid}/credit-payments", response_model=CustomerOut)
def credit_payment(cid: uuid.UUID, data: CreditPaymentIn, ctx: Manage, db: DB) -> CustomerOut:
    c = service.receive_credit_payment(db, ctx, cid, data.amount, data.method, data.note)
    db.commit()
    return CustomerOut.model_validate(c)


@router.get("/{cid}/export")
def export(cid: uuid.UUID, ctx: Manage, db: DB) -> dict:
    out = service.export_data(db, ctx, cid)
    db.commit()
    return out


@router.post("/{cid}/anonymise", response_model=CustomerOut)
def anonymise(cid: uuid.UUID, ctx: Annotated[AuthContext, Depends(require_perm("org.manage"))], db: DB
              ) -> CustomerOut:
    c = service.anonymise(db, ctx, cid)
    db.commit()
    return CustomerOut.model_validate(c)
