"""Document workflow: upload -> extract -> normalise -> validate -> (correct) -> approve | reject.

* The original file is stored unchanged (object storage, server-generated key) and its SHA-256 is used for duplicate
  detection. Content type is checked against the file's magic bytes, not the client's claim.
* Extraction never writes purchase, price or stock records. Approval (documents.approve + procurement.invoice, or
  suppliers.manage for quotations) creates them through the normal procurement/supplier services, so every business
  rule (duplicate invoice numbers, total checks, WAC stock receipt) applies exactly as for manual entry.
* Every extracted price keeps its source (document / quotation) and date via `supplier_prices`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import time
import uuid
from decimal import Decimal
from typing import Any

import structlog
from pydantic import Field
from rapidfuzz import fuzz, utils
from rapidfuzz import process as rf
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.copilot import usage
from app.copilot.providers import ProviderError, get_provider
from app.copilot.providers.base import Usage
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.deps import AuthContext, StoreContext
from app.core.errors import Conflict, DomainError, Forbidden, NotFound, ValidationFailed
from app.core.money import q2
from app.core.schemas import DecimalStr, Schema
from app.core.storage import get_storage, safe_filename
from app.documents import extraction as ex
from app.documents.models import DocumentProcessingJob, DocumentUpload, ExtractedDocumentField
from app.procurement import schemas as ps
from app.procurement import service as procurement
from app.procurement.models import PurchaseInvoice
from app.products.models import Product
from app.products.units import factor
from app.suppliers import service as suppliers
from app.suppliers.models import Supplier, SupplierProduct, SupplierQuotation

log = structlog.get_logger(__name__)
TOL = procurement.TOTAL_TOLERANCE

KINDS = {  # file kind -> (allowed content types, magic check)
    "pdf": ({"application/pdf"}, lambda b: b.startswith(b"%PDF-")),
    "image": (
        {"image/jpeg", "image/png", "image/webp"},
        lambda b: b.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (b[:4] == b"RIFF" and b[8:12] == b"WEBP"),
    ),
    "xlsx": ({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}, lambda b: b.startswith(b"PK\x03\x04")),
    "csv": ({"text/csv", "text/plain", "application/vnd.ms-excel", "application/csv"}, lambda b: b"\x00" not in b[:4096]),
}
EXT = {".pdf": "pdf", ".jpg": "image", ".jpeg": "image", ".png": "image", ".webp": "image", ".xlsx": "xlsx", ".csv": "csv"}
IMAGE_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png"}

UNIT_SYNONYMS = {
    "kg": ("kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"),
    "g": ("g", "gm", "gms", "gram", "grams", "grm"),
    "l": ("l", "ltr", "ltrs", "lt", "litre", "litres", "liter", "liters"),
    "ml": ("ml", "mls", "millilitre", "milliliter"),
    "pcs": ("pcs", "pc", "piece", "pieces", "nos", "no", "no.", "nos.", "unit", "units", "ea", "each"),
    "dozen": ("dozen", "dz", "doz"),
    "pack": ("pack", "packs", "pkt", "pkts", "packet", "packets"),
    "box": ("box", "boxes", "bx"),
    "carton": ("carton", "cartons", "ctn", "ctns"),
    "bag": ("bag", "bags"),
    "bottle": ("bottle", "bottles", "btl"),
    "can": ("can", "cans", "tin", "tins"),
    "jar": ("jar", "jars"),
    "tray": ("tray", "trays"),
    "strip": ("strip", "strips"),
}
_UNIT_LOOKUP = {s: code for code, syns in UNIT_SYNONYMS.items() for s in syns}


# ------------------------------------------------------------------------------------------------ schemas
class DocLine(Schema):
    description: str = Field(min_length=1, max_length=300)
    qty: DecimalStr | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=30)
    unit_code: str | None = Field(default=None, max_length=12)
    rate: DecimalStr | None = Field(default=None, ge=0)
    tax_rate_pct: DecimalStr | None = Field(default=None, ge=0, le=100)
    amount: DecimalStr | None = None
    product_id: uuid.UUID | None = None


class DocData(Schema):
    supplier_id: uuid.UUID | None = None
    supplier_name: str | None = Field(default=None, max_length=200)
    supplier_gstin: str | None = Field(default=None, max_length=15)
    invoice_no: str | None = Field(default=None, max_length=64)
    invoice_date: dt.date | None = None
    valid_until: dt.date | None = None
    subtotal: DecimalStr | None = None
    discount: DecimalStr | None = Field(default=None, ge=0)
    tax_total: DecimalStr | None = Field(default=None, ge=0)
    other_charges: DecimalStr | None = Field(default=None, ge=0)
    total: DecimalStr | None = Field(default=None, ge=0)
    inter_state: bool | None = None
    lines: list[DocLine] = Field(default_factory=list, max_length=500)


class ApproveIn(Schema):
    receive_stock: bool = False  # also post a goods receipt (stock in at the invoice rate)
    accept_total_mismatch: bool = False


# ------------------------------------------------------------------------------------------------ helpers
def _d(v: Any) -> Decimal | None:
    return ex.parse_decimal(v)


def get_doc(db: Session, sc: StoreContext, doc_id: uuid.UUID) -> DocumentUpload:
    d = db.scalar(
        select(DocumentUpload).where(
            DocumentUpload.id == doc_id, DocumentUpload.org_id == sc.org_id, DocumentUpload.store_id == sc.store_id
        )
    )
    if d is None:
        raise NotFound("Document not found")
    return d


def detect_kind(raw: bytes, filename: str, content_type: str | None) -> tuple[str, str]:
    """Return (file_kind, content_type) after checking magic bytes. Client-declared type is only a hint."""
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    kind = EXT.get(ext)
    if kind is None:
        raise ValidationFailed("Unsupported file type. Upload PDF, JPG/PNG/WEBP, XLSX or CSV.", code="unsupported_type")
    allowed, magic = KINDS[kind]
    if not magic(raw):
        raise ValidationFailed("The file content does not match its extension.", code="content_mismatch")
    if kind == "image":
        ct = next((t for sig, t in IMAGE_TYPES.items() if raw.startswith(sig)), "image/webp")
    elif kind == "csv":
        ct = "text/csv"
    else:
        ct = next(iter(allowed))
    return kind, ct


# ------------------------------------------------------------------------------------------------ upload
def upload(
    db: Session, sc: StoreContext, raw: bytes, filename: str, content_type: str | None, doc_type: str
) -> DocumentUpload:
    settings = get_settings()
    if not raw:
        raise ValidationFailed("The file is empty", code="empty_file")
    if len(raw) > settings.max_upload_mb * 1024 * 1024:
        raise ValidationFailed(f"File too large (max {settings.max_upload_mb} MB)", code="file_too_large")
    from app.commercial import entitlements

    e = entitlements.resolve(db, sc.org_id)
    if not e.unrestricted:
        used = (
            db.scalar(
                select(func.coalesce(func.sum(DocumentUpload.size_bytes), 0)).where(DocumentUpload.org_id == sc.org_id)
            )
            or 0
        )
        entitlements.check_limit(
            db, sc.org_id, "storage_mb", -(-int(used) // (1024 * 1024)), adding=-(-len(raw) // (1024 * 1024))
        )
    name = safe_filename(filename, "document")
    kind, ct = detect_kind(raw, name, content_type)
    sha = hashlib.sha256(raw).hexdigest()
    dup = db.scalar(
        select(DocumentUpload)
        .where(DocumentUpload.org_id == sc.org_id, DocumentUpload.sha256 == sha, DocumentUpload.status != "rejected")
        .order_by(DocumentUpload.created_at)
        .limit(1)
    )
    doc = DocumentUpload(
        org_id=sc.org_id,
        store_id=sc.store_id,
        uploaded_by=sc.auth.user_id,
        doc_type=doc_type,
        filename=name,
        content_type=ct,
        file_kind=kind,
        size_bytes=len(raw),
        sha256=sha,
        storage_key="",
        duplicate_of=dup.id if dup else None,
        status="uploaded",
    )
    db.add(doc)
    db.flush()
    ext = name.rsplit(".", 1)[-1].lower()
    doc.storage_key = f"{sc.org_id}/documents/{doc.id}/original.{ext}"
    get_storage().put(doc.storage_key, raw, ct)
    db.add(DocumentProcessingJob(org_id=sc.org_id, document_id=doc.id, status="queued"))
    audit.record(
        db,
        "document.uploaded",
        ctx=sc.auth,
        store_id=sc.store_id,
        entity_type="document",
        entity_id=doc.id,
        data={"doc_type": doc_type, "kind": kind, "size": len(raw), "duplicate_of": str(dup.id) if dup else None},
    )
    db.flush()
    return doc


# ------------------------------------------------------------------------------------------------ extraction
def _extract(
    db: Session, doc: DocumentUpload, raw: bytes, user_id: uuid.UUID | None, tz: str, job: DocumentProcessingJob
) -> ex.Extraction:
    if doc.file_kind == "csv":
        return ex.parse_rows(ex.read_csv(raw), "csv")
    if doc.file_kind == "xlsx":
        return ex.parse_rows(ex.read_xlsx(raw), "xlsx")
    provider = get_provider()
    notes: list[str] = []
    if provider.is_ai:
        try:
            usage.check_budget(db, doc.org_id, tz, feature="document_ai")
        except DomainError as e:
            notes.append(e.message)
        else:
            job.provider, job.model = provider.name, provider.model
            t0 = time.perf_counter()
            try:
                result, u, model = provider.extract_json(
                    ex.AI_SYSTEM, ex.content_blocks(raw, doc.file_kind, doc.content_type, doc.doc_type), ex.AI_SCHEMA
                )
            except ProviderError as e:
                usage.record(
                    db,
                    doc.org_id,
                    user_id=user_id,
                    feature="document",
                    provider=provider.name,
                    model=provider.model,
                    usage=Usage(),
                    outcome="error",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    ref_id=doc.id,
                )
                notes.append(f"AI extraction failed: {e}")
            else:
                usage.record(
                    db,
                    doc.org_id,
                    user_id=user_id,
                    feature="document",
                    provider=provider.name,
                    model=model,
                    usage=u,
                    outcome="ok",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    ref_id=doc.id,
                )
                job.model = model
                return ex.from_ai(result, "ai_pdf" if doc.file_kind == "pdf" else "ai_image", model)
    if doc.file_kind == "pdf":
        try:
            text = ex.pdf_text(raw)
        except Exception:
            text = ""
        if text.strip():
            r = ex.heuristic_from_text(text)
            r.notes = notes + r.notes
            return r
        notes.append("This PDF has no text layer (scanned). Reading it needs an AI provider; enter the values manually.")
    else:
        notes.append("Reading photos needs an AI provider (none configured). Enter the values from the image manually.")
    return ex.Extraction("manual", ex.empty(), {}, notes, source="user")


def process(
    db: Session, org_id: uuid.UUID, doc_id: uuid.UUID, *, user_id: uuid.UUID | None = None, tz: str = "Asia/Kolkata"
) -> DocumentUpload:
    doc = db.scalar(select(DocumentUpload).where(DocumentUpload.id == doc_id, DocumentUpload.org_id == org_id))
    if doc is None:
        raise NotFound("Document not found")
    if doc.status not in ("uploaded", "failed", "needs_review"):
        raise Conflict(f"Document is {doc.status}", code="invalid_state")
    job = db.scalar(
        select(DocumentProcessingJob)
        .where(DocumentProcessingJob.document_id == doc.id)
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(1)
    )
    if job is None or job.status in ("completed", "failed"):
        job = DocumentProcessingJob(org_id=org_id, document_id=doc.id)
        db.add(job)
    job.status, job.started_at, job.attempts = "running", utcnow(), (job.attempts or 0) + 1
    doc.status = "processing"
    db.flush()
    try:
        raw = get_storage().get(doc.storage_key)
        result = _extract(db, doc, raw, user_id, tz, job)
    except Exception as e:
        log.warning("document.extract_failed", doc_id=str(doc.id), error=str(e)[:200])
        job.status, job.error, job.finished_at = "failed", str(e)[:500], utcnow()
        doc.status, doc.notes = "failed", [f"Extraction failed: {str(e)[:200]}. Enter the values manually."]
        db.flush()
        return doc
    data = normalise(db, org_id, result.data)
    doc.extraction_method, doc.extraction_model = result.method, result.model
    doc.extracted_original = data
    doc.extracted = data
    doc.notes = result.notes
    for path, value in _flatten(result.data).items():
        db.add(
            ExtractedDocumentField(
                org_id=org_id,
                document_id=doc.id,
                path=path[:80],
                value=value,
                confidence=Decimal(str(round(result.confidence.get(path, 0.0), 3))),
                source=result.source,
            )
        )
    _revalidate(db, doc, result.confidence)
    doc.status = "needs_review"
    job.status, job.method, job.finished_at = "completed", result.method, utcnow()
    db.flush()
    return doc


def _flatten(data: dict[str, Any], *, ids: bool = False) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for k in (*ex.HEADER_FIELDS, "inter_state", *(("supplier_id",) if ids else ())):
        if data.get(k) is not None:
            out[k] = str(data[k])
    for i, ln in enumerate(data.get("lines") or []):
        for k in (*ex.LINE_FIELDS, *(("product_id", "unit_code") if ids else ())):
            if ln.get(k) is not None:
                out[f"lines.{i}.{k}"] = str(ln[k])
    return out


# ------------------------------------------------------------------------------------------------ normalisation
def map_unit(text: str | None) -> str | None:
    if not text:
        return None
    return _UNIT_LOOKUP.get(str(text).strip().lower().rstrip("."))


def _aliases(db: Session, org_id: uuid.UUID, supplier_id: uuid.UUID) -> dict[str, str]:
    """Descriptions this supplier used on previously approved documents -> the product the owner confirmed."""
    out: dict[str, str] = {}
    for ext_data in db.scalars(
        select(DocumentUpload.extracted)
        .where(DocumentUpload.org_id == org_id, DocumentUpload.status == "approved")
        .order_by(DocumentUpload.approved_at.desc())
        .limit(200)
    ):
        if str(ext_data.get("supplier_id")) != str(supplier_id):
            continue
        for ln in ext_data.get("lines") or []:
            if ln.get("product_id") and ln.get("description"):
                out.setdefault(ln["description"].strip().lower(), ln["product_id"])
    return out


def match_supplier(db: Session, org_id: uuid.UUID, name: str | None, gstin: str | None) -> tuple[Supplier | None, dict]:
    sups = db.scalars(select(Supplier).where(Supplier.org_id == org_id, Supplier.is_active.is_(True))).all()
    if gstin:
        for s in sups:
            if s.gstin and s.gstin.upper() == gstin.upper():
                return s, {"method": "gstin", "score": 100}
    if not name or not sups:
        return None, {"method": None, "candidates": []}
    res = rf.extract(name, {s.id: s.name for s in sups}, scorer=fuzz.WRatio, processor=utils.default_process, limit=3)
    by_id = {s.id: s for s in sups}
    cands = [{"supplier_id": str(r[2]), "name": by_id[r[2]].name, "score": round(r[1])} for r in res if r[1] >= 50]
    if res and res[0][1] >= 88 and (len(res) == 1 or res[0][1] - res[1][1] >= 5):
        return by_id[res[0][2]], {"method": "name", "score": round(res[0][1]), "candidates": cands}
    return None, {"method": None, "candidates": cands}


def normalise(db: Session, org_id: uuid.UUID, data: dict[str, Any], *, keep_ids: bool = False) -> dict[str, Any]:
    """Map supplier/products/units onto the catalogue. With keep_ids, ids chosen by the user are kept as-is."""
    out = {**data, "lines": [dict(ln) for ln in data.get("lines") or []]}
    sup: Supplier | None = None
    if keep_ids and out.get("supplier_id"):
        sup = db.scalar(select(Supplier).where(Supplier.org_id == org_id, Supplier.id == uuid.UUID(str(out["supplier_id"]))))
        out["supplier_match"] = {"method": "user", "score": 100}
    else:
        sup, info = match_supplier(db, org_id, out.get("supplier_name"), out.get("supplier_gstin"))
        out["supplier_match"] = info
    out["supplier_id"] = str(sup.id) if sup else None
    products = db.scalars(select(Product).where(Product.org_id == org_id, Product.status == "active")).all()
    by_id = {str(p.id): p for p in products}
    catalogue: dict[str, SupplierProduct] = {}
    aliases: dict[str, str] = {}
    if sup:
        catalogue = {
            str(sp.product_id): sp
            for sp in db.scalars(
                select(SupplierProduct).where(SupplierProduct.org_id == org_id, SupplierProduct.supplier_id == sup.id)
            )
        }
        aliases = _aliases(db, org_id, sup.id)
    choices = {str(p.id): p.name for p in products}
    sup_choices = {pid: by_id[pid].name for pid in catalogue if pid in by_id}
    for ln in out["lines"]:
        desc = (ln.get("description") or "").strip()
        pid = str(ln["product_id"]) if keep_ids and ln.get("product_id") else None
        cands: list[dict] = []
        how, score = ("user", 100) if pid else (None, None)
        if pid is None and desc:
            if desc.lower() in aliases and aliases[desc.lower()] in by_id:
                pid, how, score = aliases[desc.lower()], "previous_approval", 100
            else:
                for pool, min_score, label in ((sup_choices, 80, "supplier_catalogue"), (choices, 88, "catalogue")):
                    if not pool:
                        continue
                    res = rf.extract(desc, pool, scorer=fuzz.WRatio, processor=utils.default_process, limit=3)
                    cands = cands or [
                        {"product_id": r[2], "name": by_id[r[2]].name, "score": round(r[1])} for r in res if r[1] >= 50
                    ]
                    if res and res[0][1] >= min_score and (len(res) == 1 or res[0][1] - res[1][1] >= 5):
                        pid, how, score = res[0][2], label, round(res[0][1])
                        break
        ln["product_id"] = pid if pid in by_id else None
        ln["match"] = {"method": how, "score": score, "candidates": cands if ln["product_id"] is None else []}
        unit_code = ln.get("unit_code") if keep_ids and ln.get("unit_code") else map_unit(ln.get("unit"))
        ln["unit_assumed"] = False
        if unit_code is None and ln["product_id"]:
            sp = catalogue.get(ln["product_id"])
            unit_code = sp.purchase_unit_code if sp else by_id[ln["product_id"]].unit_code
            ln["unit_assumed"] = True
        ln["unit_code"] = unit_code
    return out


# ------------------------------------------------------------------------------------------------ validation
def validate(db: Session, doc: DocumentUpload, data: dict[str, Any]) -> dict[str, Any]:
    issues: list[dict] = []

    def add(code: str, severity: str, message: str, path: str | None = None, **extra: Any) -> None:
        issues.append({"code": code, "severity": severity, "message": message, "path": path, **extra})

    is_invoice = doc.doc_type == "purchase_invoice"
    sub = tax = Decimal(0)
    lines = data.get("lines") or []
    if not lines:
        add("no_lines", "error", "Add at least one line item.", "lines")
    products = {
        str(p.id): p
        for p in db.scalars(
            select(Product).where(
                Product.org_id == doc.org_id,
                Product.id.in_([uuid.UUID(ln["product_id"]) for ln in lines if ln.get("product_id")]),
            )
        )
    }
    for i, ln in enumerate(lines):
        qty, rate, amt, pct = _d(ln.get("qty")), _d(ln.get("rate")), _d(ln.get("amount")), _d(ln.get("tax_rate_pct"))
        if qty is None or qty <= 0:
            add("line_qty_missing", "error", f"Line {i + 1}: quantity is missing.", f"lines.{i}.qty")
        if rate is None:
            add("line_rate_missing", "error", f"Line {i + 1}: rate is missing.", f"lines.{i}.rate")
        if qty is not None and rate is not None:
            value = q2(qty * rate)
            sub += value
            t = q2(value * (pct or 0) / 100)
            tax += t
            if amt is not None and min(abs(amt - value), abs(amt - value - t)) > max(TOL, value * Decimal("0.01")):
                add(
                    "line_amount_mismatch",
                    "warning",
                    f"Line {i + 1}: {qty} × ₹{rate} = ₹{value}, but the document shows ₹{amt}.",
                    f"lines.{i}.amount",
                )
        if not ln.get("product_id"):
            add(
                "line_unmatched",
                "warning",
                f"Line {i + 1} ('{ln.get('description')}') is not linked to a product; "
                "it will not update stock or supplier prices.",
                f"lines.{i}.product_id",
            )
        elif ln.get("unit_code"):
            p = products.get(ln["product_id"])
            if p is not None:
                try:
                    factor(db, p, ln["unit_code"])
                except ValidationFailed:
                    add(
                        "unit_not_convertible",
                        "error",
                        f"Line {i + 1}: unit '{ln['unit_code']}' cannot be converted "
                        f"to {p.name}'s stock unit '{p.unit_code}'. Add a unit conversion or change the unit.",
                        f"lines.{i}.unit_code",
                    )
        if ln.get("unit_assumed"):
            add(
                "unit_assumed",
                "warning",
                f"Line {i + 1}: unit not shown on the document; assumed '{ln.get('unit_code')}'.",
                f"lines.{i}.unit_code",
            )
    sub, tax = q2(sub), q2(tax)
    discount, other = _d(data.get("discount")) or Decimal(0), _d(data.get("other_charges")) or Decimal(0)
    computed_total = q2(sub - discount + tax + other)
    if (st := _d(data.get("subtotal"))) is not None and abs(st - sub) > TOL:
        add("subtotal_mismatch", "warning", f"Subtotal on document ₹{st}; lines add up to ₹{sub}.", "subtotal")
    if (tt := _d(data.get("tax_total"))) is not None:
        if tax == 0 and tt > 0:
            add(
                "tax_rates_missing",
                "warning",
                f"The document shows ₹{tt} GST but no line has a GST rate. Set the rate "
                "on each line so input tax is recorded correctly.",
                "tax_total",
            )
        elif abs(tt - tax) > TOL:
            add("tax_mismatch", "warning", f"GST on document ₹{tt}; line rates give ₹{tax}.", "tax_total")
    total = _d(data.get("total"))
    if total is None:
        if is_invoice:
            add("total_missing", "error", "Invoice total is missing.", "total")
    elif lines and abs(total - computed_total) > TOL:
        add(
            "total_mismatch",
            "error",
            f"Document total ₹{total} does not match subtotal − discount + GST + charges = ₹{computed_total}.",
            "total",
            computed=str(computed_total),
        )
    if not data.get("supplier_id"):
        add("supplier_unmatched", "error", "Choose the supplier (no confident match in your supplier list).", "supplier_id")
    if not data.get("invoice_no"):
        add("number_missing", "error" if is_invoice else "warning", "Document number is missing.", "invoice_no")
    if not data.get("invoice_date"):
        add("date_missing", "error", "Document date is missing.", "invoice_date")
    else:
        d = dt.date.fromisoformat(str(data["invoice_date"]))
        if d > dt.date.today() + dt.timedelta(days=1):
            add("future_date", "error", f"Date {d} is in the future.", "invoice_date")
        elif d < dt.date.today() - dt.timedelta(days=400):
            add("old_date", "warning", f"Date {d} is more than a year old.", "invoice_date")
    if doc.duplicate_of:
        add("duplicate_file", "warning", "The same file was uploaded before.", None, document_id=str(doc.duplicate_of))
    if data.get("supplier_id") and data.get("invoice_no"):
        sid, no = uuid.UUID(str(data["supplier_id"])), str(data["invoice_no"]).strip()
        if is_invoice:
            inv = db.scalar(
                select(PurchaseInvoice.id).where(
                    PurchaseInvoice.org_id == doc.org_id,
                    PurchaseInvoice.supplier_id == sid,
                    PurchaseInvoice.invoice_no == no,
                )
            )
            if inv:
                add(
                    "duplicate_invoice",
                    "error",
                    f"Invoice {no} from this supplier is already recorded.",
                    "invoice_no",
                    invoice_id=str(inv),
                )
        others = db.scalars(
            select(DocumentUpload).where(
                DocumentUpload.org_id == doc.org_id,
                DocumentUpload.id != doc.id,
                DocumentUpload.doc_type == doc.doc_type,
                DocumentUpload.status.in_(("needs_review", "approved")),
            )
        ).all()
        for o in others:
            if str(o.extracted.get("supplier_id")) == str(sid) and str(o.extracted.get("invoice_no") or "").strip() == no:
                add(
                    "possible_duplicate_document",
                    "warning",
                    f"Another uploaded document has the same number ({no}).",
                    "invoice_no",
                    document_id=str(o.id),
                )
                break
        sup = db.get(Supplier, sid)
        if sup and sup.gstin and data.get("supplier_gstin") and sup.gstin.upper() != str(data["supplier_gstin"]).upper():
            add(
                "gstin_mismatch",
                "warning",
                f"GSTIN on document {data['supplier_gstin']} differs from the supplier record {sup.gstin}.",
                "supplier_gstin",
            )
    return {
        "issues": issues,
        "computed": {"subtotal": str(sub), "tax": str(tax), "total": str(computed_total)},
        "errors": sum(1 for i in issues if i["severity"] == "error"),
        "warnings": sum(1 for i in issues if i["severity"] == "warning"),
    }


def _revalidate(db: Session, doc: DocumentUpload, conf: dict[str, float] | None = None) -> None:
    doc.validation = validate(db, doc, doc.extracted)
    if conf is not None:
        key = [conf[k] for k in ("supplier_name", "invoice_no", "invoice_date", "total") if k in conf]
        key += [v for k, v in conf.items() if k.startswith("lines.") and k.endswith((".qty", ".rate"))]
        if key:
            score = sum(key) / len(key)
            if doc.validation["errors"]:
                score *= 0.8
            doc.confidence = Decimal(str(round(score, 3)))
            doc.confidence_label = "high" if score >= 0.85 else "medium" if score >= 0.6 else "low"
        else:
            doc.confidence, doc.confidence_label = Decimal(0), "low"


# ------------------------------------------------------------------------------------------------ review actions
def correct(db: Session, sc: StoreContext, doc: DocumentUpload, data: DocData) -> DocumentUpload:
    if doc.status not in ("needs_review", "failed"):
        raise Conflict(f"Document is {doc.status}; it can no longer be edited", code="invalid_state")
    new_norm = normalise(db, sc.org_id, data.model_dump(mode="json"), keep_ids=True)
    old_flat, new_flat = _flatten(doc.extracted, ids=True), _flatten(new_norm, ids=True)
    changed = sorted(k for k in set(old_flat) | set(new_flat) if old_flat.get(k) != new_flat.get(k))
    for path in changed:
        db.add(
            ExtractedDocumentField(
                org_id=sc.org_id,
                document_id=doc.id,
                path=path[:80],
                value=new_flat.get(path),
                confidence=Decimal(1),
                source="user",
                created_by=sc.auth.user_id,
            )
        )
    doc.extracted = new_norm
    if doc.status == "failed":
        doc.status = "needs_review"
    _revalidate(db, doc)
    if changed:
        audit.record(
            db,
            "document.corrected",
            ctx=sc.auth,
            store_id=sc.store_id,
            entity_type="document",
            entity_id=doc.id,
            data={"fields": ",".join(changed)[:500]},
        )
    db.flush()
    return doc


def _require_approver(ctx: AuthContext, doc: DocumentUpload) -> None:
    ctx.require("documents.approve")
    ctx.require("procurement.invoice" if doc.doc_type == "purchase_invoice" else "suppliers.manage")


def approve(db: Session, sc: StoreContext, doc: DocumentUpload, body: ApproveIn) -> dict:
    _require_approver(sc.auth, doc)
    if doc.status != "needs_review":
        raise Conflict(f"Document is {doc.status}", code="invalid_state")
    _revalidate(db, doc)
    blocking = [
        i
        for i in doc.validation["issues"]
        if i["severity"] == "error" and not (i["code"] == "total_mismatch" and body.accept_total_mismatch)
    ]
    if blocking:
        raise ValidationFailed(
            "Fix the highlighted problems before approving", code="document_invalid", details={"issues": blocking}
        )
    data = doc.extracted
    if doc.doc_type == "purchase_invoice":
        items = [
            ps.InvoiceItemIn(
                product_id=ln.get("product_id"),
                description=ln["description"][:300],
                qty=_d(ln["qty"]),
                unit_code=ln.get("unit_code") if ln.get("product_id") else None,
                rate=_d(ln["rate"]),
                tax_rate_pct=_d(ln.get("tax_rate_pct")) or Decimal(0),
            )
            for ln in data["lines"]
        ]
        inv, warnings = procurement.record_invoice(
            db,
            sc.auth,
            sc.store,
            ps.InvoiceIn(
                supplier_id=uuid.UUID(data["supplier_id"]),
                invoice_no=str(data["invoice_no"]).strip(),
                invoice_date=dt.date.fromisoformat(data["invoice_date"]),
                discount=_d(data.get("discount")) or Decimal(0),
                other_charges=_d(data.get("other_charges")) or Decimal(0),
                inter_state=bool(data.get("inter_state")),
                total=_d(data["total"]),
                items=items,
                receive_stock=body.receive_stock,
                accept_total_mismatch=body.accept_total_mismatch,
                document_id=doc.id,
                source="document",
                notes=f"From uploaded document {doc.filename}",
            ),
        )
        doc.approved_ref_type, doc.approved_ref_id = "purchase_invoice", inv.id
        result = {"purchase_invoice_id": str(inv.id), "warnings": warnings, "stock_received": body.receive_stock}
    else:
        sid = uuid.UUID(data["supplier_id"])
        q = SupplierQuotation(
            org_id=sc.org_id,
            supplier_id=sid,
            quote_ref=data.get("invoice_no"),
            quote_date=dt.date.fromisoformat(data["invoice_date"]),
            valid_until=dt.date.fromisoformat(data["valid_until"]) if data.get("valid_until") else None,
            document_id=doc.id,
            notes=f"From uploaded document {doc.filename}",
        )
        db.add(q)
        db.flush()
        prices = 0
        for ln in data["lines"]:
            if not ln.get("product_id"):
                continue
            p = db.get(Product, uuid.UUID(ln["product_id"]))
            rate = _d(ln["rate"])
            if p is None or rate is None:
                raise ValidationFailed(
                    "A line refers to a product that doesn't exist in this business, or has no rate",
                    code="bad_line",
                    details={"description": ln.get("description")},
                )
            suppliers.record_price(
                db,
                sc.org_id,
                sid,
                p,
                price=rate,
                unit_code=ln.get("unit_code") or p.unit_code,
                source="quotation",
                source_ref=str(q.id),
                observed_on=q.quote_date,
                valid_until=q.valid_until,
                verification_status="unverified",
            )
            prices += 1
        doc.approved_ref_type, doc.approved_ref_id = "supplier_quotation", q.id
        result = {"supplier_quotation_id": str(q.id), "prices_recorded": prices}
    doc.status, doc.approved_by, doc.approved_at = "approved", sc.auth.user_id, utcnow()
    audit.record(
        db,
        "document.approved",
        ctx=sc.auth,
        store_id=sc.store_id,
        entity_type="document",
        entity_id=doc.id,
        data={
            "ref_type": doc.approved_ref_type,
            "ref_id": str(doc.approved_ref_id),
            "method": doc.extraction_method,
            "receive_stock": body.receive_stock,
        },
    )
    db.flush()
    return result


def reject(db: Session, sc: StoreContext, doc: DocumentUpload, reason: str) -> DocumentUpload:
    if not (sc.auth.has("documents.approve") or doc.uploaded_by == sc.auth.user_id):
        raise Forbidden("Only an approver or the uploader can reject this document")
    if doc.status == "approved":
        raise Conflict("Approved documents cannot be rejected; reverse the purchase invoice instead", code="invalid_state")
    doc.status, doc.rejected_reason = "rejected", reason[:500]
    audit.record(
        db,
        "document.rejected",
        ctx=sc.auth,
        store_id=sc.store_id,
        entity_type="document",
        entity_id=doc.id,
        data={"reason": reason[:200]},
    )
    db.flush()
    return doc


def to_dict(doc: DocumentUpload, *, detail: bool = False) -> dict:
    d = {
        "id": str(doc.id),
        "doc_type": doc.doc_type,
        "filename": doc.filename,
        "file_kind": doc.file_kind,
        "size_bytes": doc.size_bytes,
        "status": doc.status,
        "duplicate_of": str(doc.duplicate_of) if doc.duplicate_of else None,
        "extraction_method": doc.extraction_method,
        "extraction_model": doc.extraction_model,
        "confidence": str(doc.confidence) if doc.confidence is not None else None,
        "confidence_label": doc.confidence_label,
        "created_at": doc.created_at.isoformat(),
        "supplier_name": (doc.extracted or {}).get("supplier_name"),
        "invoice_no": (doc.extracted or {}).get("invoice_no"),
        "total": (doc.extracted or {}).get("total"),
        "errors": (doc.validation or {}).get("errors"),
        "warnings": (doc.validation or {}).get("warnings"),
        "approved_ref": {"type": doc.approved_ref_type, "id": str(doc.approved_ref_id)} if doc.approved_ref_id else None,
        "rejected_reason": doc.rejected_reason,
    }
    if detail:
        d.update(
            {
                "extracted": doc.extracted,
                "extracted_original": doc.extracted_original,
                "validation": doc.validation,
                "notes": doc.notes,
                "sha256": doc.sha256,
            }
        )
    return d


def field_history(db: Session, doc: DocumentUpload) -> list[dict]:
    rows = db.scalars(
        select(ExtractedDocumentField)
        .where(ExtractedDocumentField.document_id == doc.id)
        .order_by(ExtractedDocumentField.created_at, ExtractedDocumentField.path)
    )
    return [
        {
            "path": r.path,
            "value": r.value,
            "confidence": str(r.confidence) if r.confidence is not None else None,
            "source": r.source,
            "by": str(r.created_by) if r.created_by else None,
            "at": r.created_at.isoformat(),
        }
        for r in rows
    ]
