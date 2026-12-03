import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, model_validator

from app.core.deps import DB, AuthContext, OrgAuth, require_perm
from app.core.schemas import DecimalStr, Schema
from app.tax import service
from app.tax.models import TaxRate

router = APIRouter(prefix="/tax", tags=["tax"])
Configure = Annotated[AuthContext, Depends(require_perm("tax.configure"))]

GSTIN = r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"


class TaxConfigIn(Schema):
    gst_status: Literal["unregistered", "regular", "composition", "unknown"] | None = None
    gstin: str | None = Field(default=None, pattern=GSTIN)
    legal_name: str | None = None
    composition_category: Literal["trader", "manufacturer", "restaurant"] | None = None
    prices_include_tax: bool | None = None
    round_off_bills: bool | None = None
    effective_from: dt.date | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def consistency(self) -> "TaxConfigIn":
        if self.gst_status in ("regular", "composition") and not self.gstin:
            raise ValueError("A GSTIN is required for GST-registered businesses")
        if self.gst_status == "unregistered" and self.gstin:
            raise ValueError("Unregistered businesses do not have a GSTIN")
        if self.gst_status == "composition" and not self.composition_category:
            raise ValueError("Select the composition category (trader, manufacturer or restaurant)")
        return self


class TaxConfigOut(Schema):
    gst_status: str
    gstin: str | None
    legal_name: str | None
    registration_state_code: str | None
    composition_category: str | None
    prices_include_tax: bool
    round_off_bills: bool
    verification_status: str
    verified_at: dt.datetime | None
    effective_from: dt.date
    notes: str | None
    document_type: str
    document_title: str
    guidance: list[str] = []


class RateIn(Schema):
    code: str = Field(min_length=2, max_length=30, pattern=r"^[A-Z0-9_]+$")
    name: str
    rate_pct: DecimalStr = Field(ge=0, le=100)
    cess_pct: DecimalStr = Field(default=Decimal("0"), ge=0, le=300)
    effective_from: dt.date
    notes: str | None = None


def _out(cfg) -> TaxConfigOut:  # type: ignore[no-untyped-def]
    doc = service.DOC_TYPE[cfg.gst_status]
    guidance = {
        "unregistered": [
            "Bills are issued as plain cash memos. Do not show or collect GST on them.",
            "If your turnover may cross the GST registration threshold, check the GST portal "
            "(https://www.gst.gov.in/) or consult a tax professional.",
        ],
        "composition": [
            "Composition dealers issue a Bill of Supply and must not collect tax from customers.",
            "Composition tax is paid by the business from its own funds; it is reported separately.",
        ],
        "regular": [
            "Tax invoices show CGST+SGST for intra-state and IGST for inter-state supplies.",
            "Assign the correct GST rate and HSN code to each product.",
        ],
        "unknown": [
            "Your GST status is not confirmed. Bills are issued as cash memos without GST until you update this setting."
        ],
    }[cfg.gst_status]
    return TaxConfigOut(
        **{k: getattr(cfg, k) for k in TaxConfigOut.model_fields if hasattr(cfg, k)},
        document_type=doc,
        document_title=service.DOC_TITLE[doc],
        guidance=guidance,
    )


@router.get("/config", response_model=TaxConfigOut)
def get_config(ctx: OrgAuth, db: DB) -> TaxConfigOut:
    cfg = service.get_config(db, ctx.require_org())
    db.commit()
    return _out(cfg)


@router.put("/config", response_model=TaxConfigOut)
def update_config(data: TaxConfigIn, ctx: Configure, db: DB, request: Request) -> TaxConfigOut:
    changes = data.model_dump(exclude_unset=True)
    if data.gstin:
        changes["registration_state_code"] = data.gstin[:2]
    cfg = service.update_config(db, ctx.require_org(), ctx.user_id, changes, ctx.ip)
    db.commit()
    return _out(cfg)


@router.get("/rates")
def rates(ctx: OrgAuth, db: DB, on: dt.date | None = None) -> list[dict]:
    return [
        {
            "id": str(r.id),
            "code": r.code,
            "name": r.name,
            "rate_pct": str(r.rate_pct),
            "cess_pct": str(r.cess_pct),
            "effective_from": r.effective_from.isoformat(),
            "effective_to": r.effective_to.isoformat() if r.effective_to else None,
            "platform": r.org_id is None,
            "source_url": r.source_url,
            "verified_on": r.verified_on.isoformat() if r.verified_on else None,
            "notes": r.notes,
        }
        for r in service.list_rates(db, ctx.require_org(), on or dt.date.today())
    ]


@router.post("/rates", status_code=201)
def add_rate(data: RateIn, ctx: Configure, db: DB) -> dict:
    """Org-specific rate version (overrides the platform row with the same code from `effective_from`)."""
    r = TaxRate(org_id=ctx.require_org(), **data.model_dump())
    db.add(r)
    db.commit()
    return {"id": str(r.id)}


@router.get("/history")
def history(ctx: Configure, db: DB) -> list[dict]:
    from sqlalchemy import select

    from app.tax.models import TaxConfigurationHistory

    rows = db.scalars(
        select(TaxConfigurationHistory)
        .where(TaxConfigurationHistory.org_id == ctx.org_id)
        .order_by(TaxConfigurationHistory.created_at.desc())
    )
    return [
        {
            "snapshot": r.snapshot,
            "changed_by": str(r.changed_by) if r.changed_by else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
