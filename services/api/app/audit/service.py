"""Audit trail writer. Call `record(...)` for every sensitive action inside the same DB transaction as the action,
so the audit entry commits (or rolls back) atomically with the change it describes."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog

if TYPE_CHECKING:
    from app.core.deps import AuthContext

_REDACT = {"password", "password_hash", "token", "refresh_token", "secret", "api_key", "gstin_document"}


def _clean(data: dict[str, Any] | None) -> dict[str, Any]:
    if not data:
        return {}
    out: dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in _REDACT:
            out[k] = "***"
        elif isinstance(v, dict):
            out[k] = _clean(v)
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v
        else:
            out[k] = str(v)
    return out


def record(
    db: Session,
    action: str,
    *,
    ctx: AuthContext | None = None,
    org_id: uuid.UUID | None = None,
    store_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    actor_kind: str = "user",
    entity_type: str | None = None,
    entity_id: Any = None,
    data: dict[str, Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        org_id=org_id or (ctx.org_id if ctx else None),
        store_id=store_id,
        actor_user_id=user_id or (ctx.user_id if ctx else None),
        actor_kind=actor_kind,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        ip_address=ip or (ctx.ip if ctx else None),
        data=_clean(data),
    )
    db.add(entry)
    return entry


def list_logs(
    db: Session,
    org_id: uuid.UUID,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    action_prefix: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[AuditLog]:
    q = select(AuditLog).where(AuditLog.org_id == org_id)
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type)
    if entity_id:
        q = q.where(AuditLog.entity_id == entity_id)
    if action_prefix:
        q = q.where(AuditLog.action.startswith(action_prefix))
    return list(db.scalars(q.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)))
