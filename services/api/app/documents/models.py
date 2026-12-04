"""Document intelligence: uploaded supplier invoices/quotations, the extracted values (with per-field provenance and
confidence), and processing jobs. Nothing here creates purchase or stock records; approval does, explicitly."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin, utcnow


class DocumentUpload(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "document_uploads"
    __table_args__ = (Index("ix_document_uploads_org_sha", "org_id", "sha256"),)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"), index=True)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    doc_type: Mapped[str] = mapped_column(String(20))  # purchase_invoice | quotation
    filename: Mapped[str] = mapped_column(String(160))
    content_type: Mapped[str] = mapped_column(String(80))
    file_kind: Mapped[str] = mapped_column(String(10))  # pdf | image | csv | xlsx
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(400))
    # uploaded -> processing -> needs_review -> approved | rejected ; failed (extraction error; still correctable)
    status: Mapped[str] = mapped_column(String(20), default="uploaded")
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document_uploads.id"))
    extraction_method: Mapped[str | None] = mapped_column(String(30))  # csv | xlsx | ai_pdf | ai_image | pdf_text | manual
    extraction_model: Mapped[str | None] = mapped_column(String(80))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))  # 0..1 overall
    confidence_label: Mapped[str | None] = mapped_column(String(10))  # low | medium | high
    extracted_original: Mapped[dict[str, Any]] = mapped_column(default=dict)  # as extracted, never edited
    extracted: Mapped[dict[str, Any]] = mapped_column(default=dict)  # current values (after manual corrections)
    validation: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {"issues": [...], "computed": {...}}
    notes: Mapped[list[Any]] = mapped_column(default=list)  # processing notes shown to the user
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[dt.datetime | None]
    approved_ref_type: Mapped[str | None] = mapped_column(String(30))  # purchase_invoice | supplier_quotation
    approved_ref_id: Mapped[uuid.UUID | None]
    rejected_reason: Mapped[str | None] = mapped_column(Text)


class ExtractedDocumentField(IdMixin, TenantMixin, Base):
    """Append-only history of field values: what the parser/AI extracted (with confidence) and every manual change."""

    __tablename__ = "extracted_document_fields"
    __table_args__ = (Index("ix_extracted_fields_doc", "document_id", "path"),)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_uploads.id"))
    path: Mapped[str] = mapped_column(String(80))  # e.g. invoice_no, lines.2.rate
    value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    source: Mapped[str] = mapped_column(String(20))  # parser | ai | heuristic | user
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class DocumentProcessingJob(IdMixin, TenantMixin, Base):
    __tablename__ = "document_processing_jobs"
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_uploads.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="extract")
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | completed | failed
    method: Mapped[str | None] = mapped_column(String(30))
    provider: Mapped[str | None] = mapped_column(String(30))
    model: Mapped[str | None] = mapped_column(String(80))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[dt.datetime | None]
    finished_at: Mapped[dt.datetime | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
