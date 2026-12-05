"""GST engine: configuration, rate resolution by effective date, and per-line tax computation.

Document type at sale time:
  regular      -> tax_invoice (GST charged, CGST+SGST intra-state / IGST inter-state)
  composition  -> bill_of_supply (no tax may be collected from the customer; composition tax is the seller's cost)
  unregistered -> cash_memo (plain commercial bill, no GST)
  unknown      -> cash_memo (+ compliance warning to verify registration status)
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.money import q2
from app.organisations.models import Organisation, Store
from app.organisations.service import register_org_init_hook
from app.tax.models import TaxConfiguration, TaxConfigurationHistory, TaxRate

COLLECTS_GST = {"regular"}
DOC_TYPE = {"regular": "tax_invoice", "composition": "bill_of_supply", "unregistered": "cash_memo", "unknown": "cash_memo"}
DOC_TITLE = {"tax_invoice": "Tax Invoice", "bill_of_supply": "Bill of Supply", "cash_memo": "Bill / Cash Memo"}


def get_config(db: Session, org_id: uuid.UUID) -> TaxConfiguration:
    cfg = db.scalar(select(TaxConfiguration).where(TaxConfiguration.org_id == org_id))
    if cfg is None:
        cfg = TaxConfiguration(org_id=org_id, gst_status="unknown", effective_from=dt.date.today())
        db.add(cfg)
        db.flush()
    return cfg


def snapshot(cfg: TaxConfiguration) -> dict:
    return {
        "gst_status": cfg.gst_status,
        "gstin": cfg.gstin,
        "legal_name": cfg.legal_name,
        "registration_state_code": cfg.registration_state_code,
        "composition_category": cfg.composition_category,
        "prices_include_tax": cfg.prices_include_tax,
        "verification_status": cfg.verification_status,
        "effective_from": cfg.effective_from.isoformat(),
    }


def update_config(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None, changes: dict, ip: str | None = None
) -> TaxConfiguration:
    cfg = get_config(db, org_id)
    db.add(
        TaxConfigurationHistory(org_id=org_id, snapshot=snapshot(cfg), changed_by=user_id, effective_from=cfg.effective_from)
    )
    status_changed = "gst_status" in changes and changes["gst_status"] != cfg.gst_status
    gstin_changed = "gstin" in changes and changes["gstin"] != cfg.gstin
    for k, v in changes.items():
        setattr(cfg, k, v)
    if cfg.gst_status == "unregistered":
        cfg.gstin = None
    if status_changed or gstin_changed:
        # Anything the business enters is self-declared until verified by an official check.
        cfg.verification_status = "self_declared"
        cfg.verified_at = None
        cfg.effective_from = changes.get("effective_from") or dt.date.today()
    db.flush()
    audit.record(
        db,
        "tax.config_changed",
        org_id=org_id,
        user_id=user_id,
        ip=ip,
        entity_type="tax_configuration",
        entity_id=cfg.id,
        data={"gst_status": cfg.gst_status, "fields": ",".join(sorted(changes))},
    )
    return cfg


def resolve_rate(db: Session, org_id: uuid.UUID, code: str | None, on: dt.date) -> TaxRate | None:
    """Org-specific rate rows override platform rows with the same code; picks the version effective on `on`."""
    if not code:
        return None
    rows = db.scalars(
        select(TaxRate).where(
            TaxRate.code == code,
            or_(TaxRate.org_id == org_id, TaxRate.org_id.is_(None)),
            TaxRate.effective_from <= on,
            or_(TaxRate.effective_to.is_(None), TaxRate.effective_to >= on),
        )
    ).all()
    rows = list(rows)
    if not rows:
        return None
    rows.sort(key=lambda r: (r.org_id is not None, r.effective_from), reverse=True)
    return rows[0]


def list_rates(db: Session, org_id: uuid.UUID, on: dt.date | None = None) -> list[TaxRate]:
    q = select(TaxRate).where(or_(TaxRate.org_id == org_id, TaxRate.org_id.is_(None)))
    if on:
        q = q.where(TaxRate.effective_from <= on, or_(TaxRate.effective_to.is_(None), TaxRate.effective_to >= on))
    return list(db.scalars(q.order_by(TaxRate.rate_pct, TaxRate.code)))


@dataclass
class LineTax:
    taxable_value: Decimal
    rate_pct: Decimal
    cgst: Decimal = Decimal("0.00")
    sgst: Decimal = Decimal("0.00")
    igst: Decimal = Decimal("0.00")
    cess: Decimal = Decimal("0.00")
    line_total: Decimal = Decimal("0.00")

    @property
    def tax_total(self) -> Decimal:
        return self.cgst + self.sgst + self.igst + self.cess


@dataclass
class TaxContext:
    gst_status: str
    intra_state: bool
    document_type: str
    warnings: list[str] = field(default_factory=list)

    @property
    def collects_gst(self) -> bool:
        return self.gst_status in COLLECTS_GST


def context_for_sale(
    cfg: TaxConfiguration, store: Store, org: Organisation, place_of_supply_state: str | None = None
) -> TaxContext:
    seller_state = cfg.registration_state_code or store.state_code or org.state_code
    intra = place_of_supply_state is None or seller_state is None or place_of_supply_state == seller_state
    warnings: list[str] = []
    if cfg.gst_status == "unknown":
        warnings.append(
            "GST registration status not confirmed: bill issued as a cash memo without GST. "
            "Confirm your GST status in Settings > Tax."
        )
    if cfg.gst_status == "regular" and not cfg.gstin:
        warnings.append("GST status is 'regular' but no GSTIN is recorded; tax invoices require a GSTIN.")
    return TaxContext(
        gst_status=cfg.gst_status, intra_state=intra, document_type=DOC_TYPE[cfg.gst_status], warnings=warnings
    )


def compute_line(
    ctx: TaxContext, *, amount: Decimal, rate_pct: Decimal, cess_pct: Decimal, price_includes_tax: bool
) -> LineTax:
    """`amount` = price*qty - discount, as charged. Rounds each component to paise; CGST/SGST split so that
    cgst + sgst == total GST exactly."""
    amount = q2(amount)
    if not ctx.collects_gst or (rate_pct == 0 and cess_pct == 0):
        return LineTax(
            taxable_value=amount, rate_pct=Decimal("0.0000") if not ctx.collects_gst else rate_pct, line_total=amount
        )
    total_rate = rate_pct + cess_pct
    if price_includes_tax:
        taxable = q2(amount * 100 / (100 + total_rate))
        tax_all = amount - taxable
        cess = q2(taxable * cess_pct / 100)
        gst = tax_all - cess
        line_total = amount
    else:
        taxable = amount
        gst = q2(taxable * rate_pct / 100)
        cess = q2(taxable * cess_pct / 100)
        line_total = taxable + gst + cess
    lt = LineTax(taxable_value=taxable, rate_pct=rate_pct, cess=cess, line_total=line_total)
    if ctx.intra_state:
        lt.cgst = q2(gst / 2)
        lt.sgst = gst - lt.cgst
    else:
        lt.igst = gst
    return lt


@register_org_init_hook
def _init_tax(db: Session, org: Organisation, store: Store, data) -> None:
    db.add(
        TaxConfiguration(
            org_id=org.id,
            gst_status=data.gst_status,
            gstin=data.gstin,
            legal_name=data.legal_name,
            registration_state_code=(data.gstin[:2] if data.gstin else data.state_code),
            effective_from=dt.date.today(),
            verification_status="self_declared",
        )
    )
