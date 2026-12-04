import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import Field
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.deps import DB, AuthContext, require_perm
from app.core.schemas import Schema
from app.sync import service
from app.sync.models import EdgeNode, SyncCursor, SyncOutbox

router = APIRouter(prefix="/sync", tags=["sync"])
Manage = Annotated[AuthContext, Depends(require_perm("sync.manage"))]
MAX_ROW_CHARS = 1_000_000


def node_ctx(
    db: DB,
    x_node_id: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
    x_schema_rev: Annotated[str | None, Header()] = None,
) -> EdgeNode:
    secret = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None
    return service.authenticate(db, x_node_id, secret, x_schema_rev)


Node = Annotated[EdgeNode, Depends(node_ctx)]


# ------------------------------------------------------------------------------------------------ edge -> cloud API
class EventIn(Schema):
    event_id: uuid.UUID
    seq: int
    txid: int
    table: str = Field(max_length=60)
    op: Literal["I", "U", "D"]
    pk: str = Field(max_length=2000)
    row: str | None = Field(default=None, max_length=MAX_ROW_CHARS)
    old: str | None = Field(default=None, max_length=MAX_ROW_CHARS)


class PushIn(Schema):
    events: list[EventIn] = Field(max_length=service.MAX_PUSH)
    pending: int = Field(default=0, ge=0)
    app_version: str | None = Field(default=None, max_length=20)


class HeartbeatIn(Schema):
    pending: int = Field(default=0, ge=0)
    app_version: str | None = Field(default=None, max_length=20)
    last_error: str | None = Field(default=None, max_length=500)


@router.post("/push", max_body_size=get_settings().sync_max_push_mb * 1024 * 1024)
def push(body: PushIn, node: Node, db: DB) -> dict:
    out = service.push(db, node, [e.model_dump() for e in body.events], pending=body.pending, app_version=body.app_version)
    db.commit()
    return out


@router.get("/pull")
def pull(
    node: Node, db: DB, after: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=1000)] = 500
) -> dict:
    out = service.pull(db, node, after, limit)
    db.commit()
    return out


@router.get("/snapshot")
def snapshot(node: Node, db: DB) -> dict:
    out = service.snapshot_start(db, node)
    db.commit()
    return out


@router.get("/snapshot/{table}")
def snapshot_table(
    table: str,
    node: Node,
    db: DB,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
) -> dict:
    return service.snapshot_rows(db, node, table, offset, limit)


@router.get("/members")
def members(node: Node, db: DB, since: dt.datetime | None = None) -> dict:
    return {"users": service.members(db, node, since)}


@router.post("/heartbeat")
def heartbeat(body: HeartbeatIn, node: Node, db: DB) -> dict:
    out = service.heartbeat(db, node, body.pending, body.app_version, body.last_error)
    db.commit()
    return out


# ------------------------------------------------------------------------------------------------ owner API (cloud)
class NodeIn(Schema):
    store_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)


class ResolveIn(Schema):
    resolution: Literal["accepted_cloud", "fixed_manually", "dismissed"]
    note: str | None = Field(default=None, max_length=500)


@router.post("/nodes", status_code=201)
def register_node(body: NodeIn, ctx: Manage, db: DB) -> dict:
    node, secret = service.register_node(db, ctx, body.store_id, body.name)
    db.commit()
    return {
        **service.node_dict(node),
        "secret": secret,
        "note": "Store this secret in the local server's EDGE_NODE_SECRET. It is shown only once.",
    }


@router.get("/nodes")
def list_nodes(ctx: Manage, db: DB) -> list[dict]:
    rows = db.scalars(select(EdgeNode).where(EdgeNode.org_id == ctx.require_org()).order_by(EdgeNode.created_at))
    return [service.node_dict(n) for n in rows]


@router.post("/nodes/{node_id}/revoke")
def revoke_node(node_id: uuid.UUID, ctx: Manage, db: DB) -> dict:
    node = service.revoke_node(db, ctx, node_id)
    db.commit()
    return service.node_dict(node)


@router.get("/conflicts")
def list_conflicts(ctx: Manage, db: DB, status: Annotated[str | None, Query(max_length=10)] = "open") -> list[dict]:
    return service.conflicts(db, ctx.require_org(), status or None)


@router.post("/conflicts/{cid}/resolve")
def resolve_conflict(cid: uuid.UUID, body: ResolveIn, ctx: Manage, db: DB) -> dict:
    c = service.resolve_conflict(db, ctx, cid, body.resolution, body.note)
    db.commit()
    return {"id": str(c.id), "status": c.status, "resolution": c.resolution}


@router.get("/local-status")
def local_status(ctx: Manage, db: DB) -> dict:
    """On a local server: what is waiting to reach the cloud. On the cloud the outbox is always empty."""
    org = ctx.require_org()
    counts = dict(
        db.execute(select(SyncOutbox.status, func.count()).where(SyncOutbox.org_id == org).group_by(SyncOutbox.status)).all()
    )
    oldest = db.scalar(
        select(func.min(SyncOutbox.created_at)).where(SyncOutbox.org_id == org, SyncOutbox.status == "pending")
    )
    last_sent = db.scalar(select(func.max(SyncOutbox.sent_at)).where(SyncOutbox.org_id == org))
    last_error = db.scalar(
        select(SyncOutbox.last_error)
        .where(SyncOutbox.org_id == org, SyncOutbox.status == "pending", SyncOutbox.last_error.is_not(None))
        .order_by(SyncOutbox.seq)
        .limit(1)
    )
    cursors = {c.stream: c.position for c in db.scalars(select(SyncCursor).where(SyncCursor.org_id == org))}
    return {
        "role": db.info.get("sync_role") or "none",
        "pending": counts.get("pending", 0),
        "sent": counts.get("sent", 0),
        "dead": counts.get("dead", 0),
        "oldest_pending_at": oldest.isoformat() if oldest else None,
        "last_sent_at": last_sent.isoformat() if last_sent else None,
        "last_error": last_error,
        "cursors": cursors,
    }
