import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import select

from app.core.config import get_settings
from app.core.deps import DB, StoreContext, StoreCtx, store_perm
from app.core.errors import ValidationFailed
from app.core.schemas import Schema
from app.core.storage import get_storage
from app.documents import service
from app.documents.models import DocumentUpload

router = APIRouter(prefix="/documents", tags=["documents"])
Up = Annotated[StoreContext, Depends(store_perm("documents.upload"))]
Approver = Annotated[StoreContext, Depends(store_perm("documents.approve"))]


class RejectIn(Schema):
    reason: str = Field(min_length=1, max_length=500)


def _tz(sc: StoreContext) -> str:
    return sc.auth.org.timezone if sc.auth.org else "Asia/Kolkata"


def _dispatch(db, sc: StoreContext, doc: DocumentUpload, wait: bool) -> None:
    if wait or get_settings().jobs_inline:
        service.process(db, sc.org_id, doc.id, user_id=sc.auth.user_id, tz=_tz(sc))
        db.commit()
    else:
        from app.worker import extract_document

        extract_document.delay(str(sc.org_id), str(doc.id), str(sc.auth.user_id), _tz(sc))


@router.post("", status_code=201, max_body_size=(get_settings().max_upload_mb + 1) * 1024 * 1024)  # + multipart
def upload(
    sc: Up,
    db: DB,
    file: Annotated[UploadFile, File(description="PDF, JPG/PNG/WEBP, XLSX or CSV")],
    doc_type: Annotated[Literal["purchase_invoice", "quotation"], Form()] = "purchase_invoice",
    wait: Annotated[bool, Form()] = False,
) -> dict:
    limit = get_settings().max_upload_mb * 1024 * 1024
    raw = file.file.read(limit + 1)
    if len(raw) > limit:
        raise ValidationFailed(f"File too large (max {get_settings().max_upload_mb} MB)", code="file_too_large")
    doc = service.upload(db, sc, raw, file.filename or "document", file.content_type, doc_type)
    db.commit()
    _dispatch(db, sc, doc, wait)
    db.refresh(doc)
    return service.to_dict(doc, detail=True)


@router.get("")
def list_documents(
    sc: Up,
    db: DB,
    status: Annotated[str | None, Query(max_length=20)] = None,
    doc_type: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict]:
    q = select(DocumentUpload).where(DocumentUpload.org_id == sc.org_id, DocumentUpload.store_id == sc.store_id)
    if status:
        q = q.where(DocumentUpload.status == status)
    if doc_type:
        q = q.where(DocumentUpload.doc_type == doc_type)
    return [service.to_dict(d) for d in db.scalars(q.order_by(DocumentUpload.created_at.desc()).limit(limit))]


@router.get("/{doc_id}")
def get_document(doc_id: uuid.UUID, sc: Up, db: DB) -> dict:
    return service.to_dict(service.get_doc(db, sc, doc_id), detail=True)


@router.get("/{doc_id}/file")
def original_file(doc_id: uuid.UUID, sc: Up, db: DB) -> Response:
    """The original upload, byte-for-byte. Always served as an attachment (never rendered inline by the browser)."""
    doc = service.get_doc(db, sc, doc_id)
    return Response(
        content=get_storage().get(doc.storage_key),
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{doc.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{doc_id}/fields")
def field_history(doc_id: uuid.UUID, sc: Up, db: DB) -> list[dict]:
    return service.field_history(db, service.get_doc(db, sc, doc_id))


@router.post("/{doc_id}/reprocess")
def reprocess(doc_id: uuid.UUID, sc: Up, db: DB, wait: bool = False) -> dict:
    doc = service.get_doc(db, sc, doc_id)
    _dispatch(db, sc, doc, wait)
    db.refresh(doc)
    return service.to_dict(doc, detail=True)


@router.put("/{doc_id}")
def correct(doc_id: uuid.UUID, data: service.DocData, sc: Up, db: DB) -> dict:
    doc = service.correct(db, sc, service.get_doc(db, sc, doc_id), data)
    db.commit()
    return service.to_dict(doc, detail=True)


@router.post("/{doc_id}/approve")
def approve(doc_id: uuid.UUID, body: service.ApproveIn, sc: Approver, db: DB) -> dict:
    doc = service.get_doc(db, sc, doc_id)
    out = service.approve(db, sc, doc, body)
    db.commit()
    return {**out, "document": service.to_dict(doc)}


@router.post("/{doc_id}/reject")
def reject(doc_id: uuid.UUID, body: RejectIn, sc: StoreCtx, db: DB) -> dict:
    doc = service.reject(db, sc, service.get_doc(db, sc, doc_id), body.reason)
    db.commit()
    return service.to_dict(doc)
