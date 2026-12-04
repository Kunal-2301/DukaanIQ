"""Compliance Centre logic. Guidance, never legal conclusions:
* Requirements are a configurable catalogue with official links and verification dates.
* Whether something applies is decided by the business (with an `applicability_note`), not inferred from turnover.
* FSSAI details are optional for using DukaanIQ; a food business without them sees guidance and a reminder, and its
  bills still work. A recorded 14-digit number is printed on bills (FSSAI order on cash receipts/invoices).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.compliance.models import BusinessCompliance, ComplianceAlert, ComplianceRequirement, FoodLicenceRecord
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import NotFound, ValidationFailed
from app.organisations.models import Organisation, Store
from app.products.models import OrgSetting
from app.tax.models import RegulatoryParameter

FOOD_TYPES_DEFAULT = {"qsr", "restaurant", "kirana"}  # default only; the business can change it
FSSAI_RE = re.compile(r"^\d{14}$")
FOOD_STATUSES = ("recorded", "pending", "not_provided", "needs_verification", "deemed_category", "not_applicable")
ITEM_STATUSES = ("not_started", "in_progress", "recorded", "not_applicable", "needs_verification")
DEFAULT_REMINDER_DAYS = 60
FOSCOS_URL = "https://foscos.fssai.gov.in"


# ------------------------------------------------------------------------------------------------ settings
def settings_of(db: Session, org: Organisation) -> dict[str, Any]:
    row = db.get(OrgSetting, (org.id, "compliance"))
    v = dict(row.value) if row else {}
    return {
        "food_business": v.get("food_business", org.business_type in FOOD_TYPES_DEFAULT),
        "food_business_source": "business" if "food_business" in v else "default_for_business_type",
        "reminder_days": int(v.get("reminder_days", DEFAULT_REMINDER_DAYS)),
    }


def update_settings(db: Session, ctx: AuthContext, food_business: bool | None, reminder_days: int | None) -> dict:
    org = ctx.org
    assert org is not None
    row = db.get(OrgSetting, (org.id, "compliance"))
    if row is None:
        row = OrgSetting(org_id=org.id, key="compliance", value={})
        db.add(row)
    v = dict(row.value or {})
    if food_business is not None:
        v["food_business"] = food_business
    if reminder_days is not None:
        if not 1 <= reminder_days <= 365:
            raise ValidationFailed("reminder_days must be between 1 and 365", code="bad_reminder_days")
        v["reminder_days"] = reminder_days
    row.value = v
    db.flush()
    audit.record(db, "compliance.settings_updated", ctx=ctx, entity_type="org_setting", entity_id="compliance", data=v)
    refresh_alerts(db, org)
    return settings_of(db, org)


# ------------------------------------------------------------------------------------------------ reference data
def regulatory(db: Session, key: str, on: dt.date | None = None) -> dict[str, Any] | None:
    on = on or dt.date.today()
    r = db.scalar(
        select(RegulatoryParameter)
        .where(
            RegulatoryParameter.key == key,
            RegulatoryParameter.effective_from <= on,
            or_(RegulatoryParameter.effective_to.is_(None), RegulatoryParameter.effective_to >= on),
        )
        .order_by(RegulatoryParameter.effective_from.desc())
        .limit(1)
    )
    if r is None:
        return None
    return {
        "key": r.key,
        "value": r.value,
        "jurisdiction": r.jurisdiction,
        "effective_from": r.effective_from.isoformat(),
        "source_url": r.source_url,
        "verified_on": r.verified_on.isoformat(),
        "rule_version": r.rule_version,
        "notes": r.notes,
    }


def fssai_guidance(db: Session) -> dict[str, Any]:
    return {
        "summary": (
            "Food businesses in India generally need an FSSAI registration or licence. Which one depends on the "
            "kind of business as well as turnover, so check eligibility on FoSCoS. DukaanIQ does not decide "
            "this for you, and you can keep billing while you sort it out."
        ),
        "links": [
            {"label": "FoSCoS (apply, renew, check status)", "url": FOSCOS_URL},
            {
                "label": "Eligibility by kind of business (FSSAI)",
                "url": "https://foscos.fssai.gov.in/assets/docs/KindofBusinessEligibilityLatest.pdf",
            },
        ],
        "reference": [
            x
            for x in (
                regulatory(db, "fssai.turnover_thresholds"),
                regulatory(db, "fssai.validity"),
                regulatory(db, "fssai.number_on_bills"),
            )
            if x
        ],
        "disclaimer": "Reference information with sources and verification dates; not legal advice.",
    }


# ------------------------------------------------------------------------------------------------ requirements
def requirement_dict(r: ComplianceRequirement) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "code": r.code,
        "category": r.category,
        "title": r.title,
        "guidance": r.guidance,
        "business_types": r.business_types,
        "food_only": r.food_only,
        "jurisdiction": r.jurisdiction,
        "per_store": r.per_store,
        "tracks_expiry": r.tracks_expiry,
        "links": r.links,
        "source_url": r.source_url,
        "verified_on": r.verified_on.isoformat() if r.verified_on else None,
        "rule_version": r.rule_version,
        "custom": r.org_id is not None,
        "is_active": r.is_active,
    }


def applicable_requirements(db: Session, org: Organisation) -> list[ComplianceRequirement]:
    food = settings_of(db, org)["food_business"]
    rows = db.scalars(
        select(ComplianceRequirement)
        .where(
            or_(ComplianceRequirement.org_id.is_(None), ComplianceRequirement.org_id == org.id),
            ComplianceRequirement.is_active.is_(True),
        )
        .order_by(ComplianceRequirement.sort_order, ComplianceRequirement.code)
    )
    out = []
    for r in rows:
        if r.food_only and not food:
            continue
        if r.business_types and org.business_type not in r.business_types:
            continue
        if r.jurisdiction not in ("IN", org.state_code):
            continue
        out.append(r)
    return out


def _requirement(db: Session, org_id: uuid.UUID, rid: uuid.UUID) -> ComplianceRequirement:
    r = db.scalar(
        select(ComplianceRequirement).where(
            ComplianceRequirement.id == rid,
            or_(ComplianceRequirement.org_id.is_(None), ComplianceRequirement.org_id == org_id),
        )
    )
    if r is None:
        raise NotFound("Checklist item not found")
    return r


def create_custom_requirement(db: Session, ctx: AuthContext, data: dict[str, Any]) -> ComplianceRequirement:
    org_id = ctx.require_org()
    code = "custom_" + re.sub(r"[^a-z0-9]+", "_", data["title"].lower()).strip("_")[:50]
    if db.scalar(
        select(ComplianceRequirement.id).where(ComplianceRequirement.org_id == org_id, ComplianceRequirement.code == code)
    ):
        code = f"{code[:45]}_{uuid.uuid4().hex[:4]}"
    r = ComplianceRequirement(
        org_id=org_id,
        code=code,
        category=data.get("category") or "other",
        title=data["title"],
        guidance=data.get("guidance") or "Added by the business.",
        per_store=data.get("per_store", True),
        tracks_expiry=data.get("tracks_expiry", False),
        links=data.get("links") or [],
    )
    db.add(r)
    db.flush()
    audit.record(
        db,
        "compliance.requirement_added",
        ctx=ctx,
        entity_type="compliance_requirement",
        entity_id=r.id,
        data={"title": r.title},
    )
    return r


def item_dict(i: BusinessCompliance | None) -> dict[str, Any] | None:
    if i is None:
        return None
    return {
        "id": str(i.id),
        "store_id": str(i.store_id) if i.store_id else None,
        "status": i.status,
        "reference_number": i.reference_number,
        "issuing_authority": i.issuing_authority,
        "issued_on": i.issued_on.isoformat() if i.issued_on else None,
        "valid_until": i.valid_until.isoformat() if i.valid_until else None,
        "applicability_note": i.applicability_note,
        "notes": i.notes,
        "document_id": str(i.document_id) if i.document_id else None,
        "verification_status": i.verification_status,
        "updated_at": i.updated_at.isoformat() if i.updated_at else None,
    }


def _check_document(db: Session, org_id: uuid.UUID, document_id: uuid.UUID | None) -> None:
    if document_id is None:
        return
    from app.documents.models import DocumentUpload

    if db.scalar(select(DocumentUpload.id).where(DocumentUpload.id == document_id, DocumentUpload.org_id == org_id)) is None:
        raise ValidationFailed("Attached document not found", code="document_not_found")


def set_item(
    db: Session, ctx: AuthContext, requirement_id: uuid.UUID, store_id: uuid.UUID | None, data: dict[str, Any]
) -> BusinessCompliance:
    org_id = ctx.require_org()
    _check_document(db, org_id, data.get("document_id"))
    req = _requirement(db, org_id, requirement_id)
    if req.per_store and store_id is None:
        raise ValidationFailed("This item is tracked per store; pass store_id", code="store_required")
    if not req.per_store:
        store_id = None
    if store_id is not None:
        _store(db, org_id, store_id)
    if data.get("status") not in ITEM_STATUSES:
        raise ValidationFailed(f"status must be one of {ITEM_STATUSES}", code="bad_status")
    if data["status"] == "not_applicable" and not (data.get("applicability_note") or "").strip():
        raise ValidationFailed("Say briefly why this does not apply (kept as your own note)", code="note_required")
    item = db.scalar(
        select(BusinessCompliance).where(
            BusinessCompliance.org_id == org_id,
            BusinessCompliance.requirement_id == req.id,
            BusinessCompliance.store_id.is_(None) if store_id is None else BusinessCompliance.store_id == store_id,
        )
    )
    if item is None:
        item = BusinessCompliance(org_id=org_id, requirement_id=req.id, store_id=store_id)
        db.add(item)
    before = item_dict(item) if item.id else None
    for k in (
        "status",
        "reference_number",
        "issuing_authority",
        "issued_on",
        "valid_until",
        "applicability_note",
        "notes",
        "document_id",
    ):
        if k in data:
            setattr(item, k, data[k])
    item.verification_status, item.verified_by, item.verified_at = "self_declared", None, None
    item.updated_by = ctx.user_id
    db.flush()
    audit.record(
        db,
        "compliance.item_updated",
        ctx=ctx,
        store_id=store_id,
        entity_type="business_compliance",
        entity_id=item.id,
        data={"requirement": req.code, "before": before, "after": item_dict(item)},
    )
    refresh_alerts(db, ctx.org)  # type: ignore[arg-type]
    return item


# ------------------------------------------------------------------------------------------------ FSSAI
def _store(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> Store:
    st = db.scalar(select(Store).where(Store.id == store_id, Store.org_id == org_id))
    if st is None:
        raise NotFound("Store not found")
    return st


def food_dict(r: FoodLicenceRecord | None, store: Store) -> dict[str, Any]:
    base = {"store_id": str(store.id), "store_name": store.name}
    if r is None:
        return {**base, "status": "not_provided", "recorded": False}
    return {
        **base,
        "id": str(r.id),
        "recorded": True,
        "status": r.status,
        "licence_kind": r.licence_kind,
        "number": r.number,
        "issued_on": r.issued_on.isoformat() if r.issued_on else None,
        "valid_until": r.valid_until.isoformat() if r.valid_until else None,
        "kind_of_business": r.kind_of_business,
        "premises_address": r.premises_address,
        "application_reference": r.application_reference,
        "status_note": r.status_note,
        "print_on_bills": r.print_on_bills,
        "document_id": str(r.document_id) if r.document_id else None,
        "verification_status": r.verification_status,
        "verified_at": r.verified_at.isoformat() if r.verified_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def check_fssai(data: dict[str, Any]) -> list[str]:
    """Validation errors raise; plausibility issues come back as warnings (never block saving)."""
    status, number, kind = data.get("status"), data.get("number"), data.get("licence_kind", "unknown")
    if status not in FOOD_STATUSES:
        raise ValidationFailed(f"status must be one of {FOOD_STATUSES}", code="bad_status")
    if number is not None:
        number = re.sub(r"\s+", "", number)
        if not FSSAI_RE.match(number):
            raise ValidationFailed("An FSSAI licence/registration number has 14 digits", code="bad_fssai_number")
        data["number"] = number
    if status == "recorded" and not data.get("number"):
        raise ValidationFailed("Enter the 14-digit number to mark the record as recorded", code="number_required")
    if status in ("deemed_category", "not_applicable") and not (data.get("status_note") or "").strip():
        raise ValidationFailed("Describe the basis in your own words (kept as a self-declared note)", code="note_required")
    warnings = []
    n = data.get("number")
    if n and kind != "unknown":
        # FSSAI FAQ: licence numbers start with 1, registration numbers with 2
        if kind == "registration" and n[0] != "2":
            warnings.append("Registration numbers usually start with 2. Please check the certificate.")
        if kind in ("state_licence", "central_licence") and n[0] != "1":
            warnings.append("Licence numbers usually start with 1. Please check the certificate.")
    if data.get("valid_until") and data.get("issued_on") and data["valid_until"] < data["issued_on"]:
        raise ValidationFailed("Valid-until is before the issue date", code="bad_dates")
    return warnings


def list_food_licences(db: Session, org_id: uuid.UUID) -> list[dict[str, Any]]:
    stores = list(db.scalars(select(Store).where(Store.org_id == org_id).order_by(Store.created_at)))
    recs = {r.store_id: r for r in db.scalars(select(FoodLicenceRecord).where(FoodLicenceRecord.org_id == org_id))}
    return [food_dict(recs.get(s.id), s) for s in stores]


def set_food_licence(db: Session, ctx: AuthContext, store_id: uuid.UUID, data: dict[str, Any]) -> tuple[dict, list]:
    org_id = ctx.require_org()
    store = _store(db, org_id, store_id)
    _check_document(db, org_id, data.get("document_id"))
    warnings = check_fssai(data)
    rec = db.scalar(select(FoodLicenceRecord).where(FoodLicenceRecord.store_id == store_id))
    before = food_dict(rec, store) if rec else None
    if rec is None:
        rec = FoodLicenceRecord(org_id=org_id, store_id=store_id)
        db.add(rec)
    for k in (
        "status",
        "licence_kind",
        "number",
        "issued_on",
        "valid_until",
        "kind_of_business",
        "premises_address",
        "application_reference",
        "status_note",
        "print_on_bills",
        "document_id",
    ):
        if k in data:
            setattr(rec, k, data[k])
    # anything the business edits is self-declared until the platform verifies it again
    rec.verification_status, rec.verified_by, rec.verified_at = "self_declared", None, None
    rec.updated_by = ctx.user_id
    db.flush()
    out = food_dict(rec, store)
    audit.record(
        db,
        "compliance.fssai_updated",
        ctx=ctx,
        store_id=store_id,
        entity_type="food_licence_record",
        entity_id=rec.id,
        data={"before": before, "after": out},
    )
    refresh_alerts(db, ctx.org)  # type: ignore[arg-type]
    return out, warnings


def mark_verified(db: Session, actor_id: uuid.UUID, record_type: str, record_id: uuid.UUID, note: str | None) -> dict:
    """Platform staff confirm a record against the official register (e.g. FoSCoS licence search)."""
    models: dict[str, type[FoodLicenceRecord] | type[BusinessCompliance]] = {
        "food_licence": FoodLicenceRecord,
        "business_compliance": BusinessCompliance,
    }
    model = models.get(record_type)
    if model is None:
        raise ValidationFailed("record_type must be food_licence or business_compliance", code="bad_record_type")
    rec: FoodLicenceRecord | BusinessCompliance | None = (
        db.get(FoodLicenceRecord, record_id) if model is FoodLicenceRecord else db.get(BusinessCompliance, record_id)
    )
    if rec is None:
        raise NotFound("Record not found")
    rec.verification_status, rec.verified_by, rec.verified_at = "verified", actor_id, utcnow()
    audit.record(
        db,
        "compliance.verified",
        org_id=rec.org_id,
        user_id=actor_id,
        entity_type=model.__tablename__,
        entity_id=rec.id,
        data={"note": (note or "")[:300]},
    )
    return {"id": str(rec.id), "verification_status": rec.verification_status}


def fssai_for_receipt(db: Session, org: Organisation, store_id: uuid.UUID) -> str | None:
    rec = db.scalar(
        select(FoodLicenceRecord).where(FoodLicenceRecord.store_id == store_id, FoodLicenceRecord.org_id == org.id)
    )
    if rec and rec.number and rec.print_on_bills and rec.status in ("recorded", "needs_verification"):
        return rec.number
    return None


# ------------------------------------------------------------------------------------------------ alerts
def _desired_alerts(db: Session, org: Organisation, today: dt.date) -> dict[str, dict[str, Any]]:
    cfg = settings_of(db, org)
    window = cfg["reminder_days"]
    out: dict[str, dict[str, Any]] = {}

    def expiry(key: str, store_id: uuid.UUID | None, source: str, sid: uuid.UUID, title: str, until: dt.date) -> None:
        days = (until - today).days
        if days < 0:
            out[f"{key}:expired:{until.isoformat()}"] = dict(
                store_id=store_id,
                kind="expired",
                severity="critical",
                source_type=source,
                source_id=sid,
                title=f"{title} expired",
                due_on=until,
                message=f"{title} expired on {until.isoformat()} according to your records. Renew it, or update the "
                "record if it has already been renewed.",
            )
        elif days <= window:
            out[f"{key}:expiring:{until.isoformat()}"] = dict(
                store_id=store_id,
                kind="expiring",
                severity="warning" if days <= 15 else "info",
                source_type=source,
                source_id=sid,
                title=f"{title} expires in {days} day(s)",
                due_on=until,
                message=f"{title} is valid until {until.isoformat()}. Start the renewal in time.",
            )

    stores = list(db.scalars(select(Store).where(Store.org_id == org.id, Store.is_active.is_(True))))
    if cfg["food_business"]:
        recs = {r.store_id: r for r in db.scalars(select(FoodLicenceRecord).where(FoodLicenceRecord.org_id == org.id))}
        for st in stores:
            r = recs.get(st.id)
            key = f"fssai:{st.id}"
            label = f"FSSAI ({st.name})"
            if r is None or r.status == "not_provided":
                out[f"{key}:missing"] = dict(
                    store_id=st.id,
                    kind="missing",
                    severity="warning",
                    source_type="food_licence",
                    source_id=r.id if r else None,
                    title=f"FSSAI details not recorded for {st.name}",
                    due_on=None,
                    message="Billing works without them. Food businesses generally need an FSSAI registration or "
                    "licence; check eligibility for your kind of business on FoSCoS, then record the number "
                    "so it prints on bills.",
                )
            elif r.status == "pending":
                out[f"{key}:pending"] = dict(
                    store_id=st.id,
                    kind="pending",
                    severity="info",
                    source_type="food_licence",
                    source_id=r.id,
                    title=f"FSSAI application pending for {st.name}",
                    due_on=None,
                    message="Record the 14-digit number once it is issued so it prints on bills.",
                )
            elif r.status == "needs_verification":
                out[f"{key}:verify"] = dict(
                    store_id=st.id,
                    kind="needs_verification",
                    severity="warning",
                    source_type="food_licence",
                    source_id=r.id,
                    title=f"Check FSSAI details for {st.name}",
                    due_on=None,
                    message="The recorded details are marked for checking. Compare them with the certificate or "
                    "the FoSCoS licence search.",
                )
            if r is not None and r.valid_until and r.status in ("recorded", "needs_verification"):
                expiry(key, st.id, "food_licence", r.id, label, r.valid_until)
    reqs = {r.id: r for r in applicable_requirements(db, org)}
    for item in db.scalars(select(BusinessCompliance).where(BusinessCompliance.org_id == org.id)):
        req = reqs.get(item.requirement_id)
        if req is None or not req.tracks_expiry or item.valid_until is None or item.status != "recorded":
            continue
        expiry(f"item:{item.id}", item.store_id, "business_compliance", item.id, req.title, item.valid_until)
    return out


def refresh_alerts(db: Session, org: Organisation, today: dt.date | None = None) -> dict[str, int]:
    today = today or dt.date.today()
    desired = _desired_alerts(db, org, today)
    existing = {a.dedupe_key: a for a in db.scalars(select(ComplianceAlert).where(ComplianceAlert.org_id == org.id))}
    created = resolved = 0
    for key, fields in desired.items():
        a = existing.get(key)
        if a is None:
            db.add(ComplianceAlert(org_id=org.id, dedupe_key=key, **fields))
            created += 1
        else:
            for k, v in fields.items():
                setattr(a, k, v)
            if a.status == "resolved":
                a.status, a.resolved_at = "open", None
    for key, a in existing.items():
        if key not in desired and a.status != "resolved":
            a.status, a.resolved_at = "resolved", utcnow()
            resolved += 1
    db.flush()
    return {"open": len(desired), "created": created, "resolved": resolved}


def alert_dict(a: ComplianceAlert) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "store_id": str(a.store_id) if a.store_id else None,
        "kind": a.kind,
        "severity": a.severity,
        "title": a.title,
        "message": a.message,
        "due_on": a.due_on.isoformat() if a.due_on else None,
        "status": a.status,
        "source_type": a.source_type,
        "source_id": str(a.source_id) if a.source_id else None,
    }


def list_alerts(db: Session, org_id: uuid.UUID, include_resolved: bool = False) -> list[dict[str, Any]]:
    q = select(ComplianceAlert).where(ComplianceAlert.org_id == org_id)
    if not include_resolved:
        q = q.where(ComplianceAlert.status != "resolved")
    order = {"critical": 0, "warning": 1, "info": 2}
    rows = sorted(db.scalars(q), key=lambda a: (order.get(a.severity, 3), a.due_on or dt.date.max))
    return [alert_dict(a) for a in rows]


def acknowledge(db: Session, ctx: AuthContext, alert_id: uuid.UUID) -> dict[str, Any]:
    a = db.scalar(select(ComplianceAlert).where(ComplianceAlert.id == alert_id, ComplianceAlert.org_id == ctx.require_org()))
    if a is None:
        raise NotFound("Alert not found")
    if a.status == "open":
        a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", ctx.user_id, utcnow()
    return alert_dict(a)


# ------------------------------------------------------------------------------------------------ overview
def overview(db: Session, ctx: AuthContext) -> dict[str, Any]:
    org = ctx.org
    assert org is not None
    refresh_alerts(db, org)
    stores = list(
        db.scalars(select(Store).where(Store.org_id == org.id, Store.is_active.is_(True)).order_by(Store.created_at))
    )
    items = list(db.scalars(select(BusinessCompliance).where(BusinessCompliance.org_id == org.id)))
    by_req: dict[uuid.UUID, list[BusinessCompliance]] = {}
    for i in items:
        by_req.setdefault(i.requirement_id, []).append(i)
    checklist = []
    for r in applicable_requirements(db, org):
        recs = by_req.get(r.id, [])
        if r.per_store:
            rows = [
                {
                    "store_id": str(st.id),
                    "store_name": st.name,
                    **(item_dict(next((i for i in recs if i.store_id == st.id), None)) or {"status": "not_started"}),
                }
                for st in stores
            ]
        else:
            rows = [(item_dict(recs[0]) if recs else None) or {"status": "not_started"}]
        checklist.append({**requirement_dict(r), "records": rows})
    cfg = settings_of(db, org)
    return {
        "settings": cfg,
        "fssai": {
            "applicable_by_settings": cfg["food_business"],
            "records": list_food_licences(db, org.id),
            "guidance": fssai_guidance(db),
        },
        "checklist": checklist,
        "alerts": list_alerts(db, org.id),
        "disclaimer": (
            "DukaanIQ is not a legal authority. Requirements vary by state, city and activity; use the "
            "official links and confirm with the issuing department."
        ),
    }
