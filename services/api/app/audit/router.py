from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.audit import service
from app.core.deps import DB, AuthContext, require_perm

router = APIRouter(prefix="/audit-logs", tags=["audit"])
Viewer = Annotated[AuthContext, Depends(require_perm("audit.view"))]


@router.get("")
def list_logs(
    ctx: Viewer,
    db: DB,
    entity_type: Annotated[str | None, Query(max_length=60)] = None,
    entity_id: Annotated[str | None, Query(max_length=64)] = None,
    action_prefix: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    rows = service.list_logs(
        db,
        ctx.require_org(),
        entity_type=entity_type,
        entity_id=entity_id,
        action_prefix=action_prefix,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [
            {
                "id": str(r.id),
                "action": r.action,
                "actor_user_id": str(r.actor_user_id) if r.actor_user_id else None,
                "actor_kind": r.actor_kind,
                "store_id": str(r.store_id) if r.store_id else None,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "data": r.data,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
        "limit": limit,
        "offset": offset,
    }
