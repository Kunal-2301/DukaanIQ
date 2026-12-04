"""Cloud side of synchronisation: edge node registry + authentication, push (edge -> cloud), pull / snapshot / members
streams (cloud -> edge), customer aggregate recompute, conflicts.

Push processing
* events are grouped by the edge transaction that produced them (`txid`) and each group is applied atomically
  (savepoint) and in the edge's order;
* every event id is recorded in `sync_inbox`, so a replayed event returns its first outcome and changes nothing;
* events are checked against the node's organisation and store, and `central` tables are refused;
* a transient failure (e.g. a missing parent row) stops the batch at that group so later groups are not applied out of
  order; the edge retries with backoff.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import secrets
import uuid
from typing import Any

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import set_bypass, set_sync_context, set_tenant, utcnow
from app.core.deps import AuthContext
from app.core.errors import Conflict, NotFound, Unauthorized, ValidationFailed
from app.core.observability import SYNC_EVENTS
from app.identity.models import Membership, User
from app.organisations.models import Store
from app.sync import apply, policy
from app.sync.models import ChangeLog, EdgeNode, SyncConflict, SyncInbox

log = structlog.get_logger(__name__)
MAX_PUSH = 500


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def schema_rev(db: Session) -> str | None:
    return db.execute(text("SELECT version_num FROM alembic_version")).scalar()


# ------------------------------------------------------------------------------------------------ nodes
def register_node(db: Session, ctx: AuthContext, store_id: uuid.UUID, name: str) -> tuple[EdgeNode, str]:
    org_id = ctx.require_org()
    store = db.scalar(select(Store).where(Store.id == store_id, Store.org_id == org_id))
    if store is None:
        raise NotFound("Store not found")
    if db.scalar(select(EdgeNode.id).where(EdgeNode.store_id == store_id, EdgeNode.status == "active")):
        raise Conflict("This store already has an active local server. Revoke it first.", code="node_exists")
    from app.commercial import entitlements

    entitlements.require_feature(db, org_id, "edge_server")
    secret = secrets.token_urlsafe(32)
    node = EdgeNode(org_id=org_id, store_id=store_id, name=name, secret_hash=_hash(secret), created_by=ctx.user_id)
    db.add(node)
    db.flush()
    audit.record(
        db,
        "sync.node_registered",
        ctx=ctx,
        store_id=store_id,
        entity_type="edge_node",
        entity_id=node.id,
        data={"name": name},
    )
    return node, secret


def revoke_node(db: Session, ctx: AuthContext, node_id: uuid.UUID) -> EdgeNode:
    node = db.scalar(select(EdgeNode).where(EdgeNode.id == node_id, EdgeNode.org_id == ctx.require_org()))
    if node is None:
        raise NotFound("Local server not found")
    node.status = "revoked"
    audit.record(db, "sync.node_revoked", ctx=ctx, store_id=node.store_id, entity_type="edge_node", entity_id=node.id)
    return node


def node_dict(n: EdgeNode) -> dict:
    lag = (utcnow() - n.last_push_at).total_seconds() if n.last_push_at else None
    health = (
        "revoked"
        if n.status != "active"
        else "never_connected"
        if n.last_seen_at is None
        else "offline"
        if (utcnow() - n.last_seen_at) > dt.timedelta(minutes=15)
        else "backlog"
        if n.pending_reported > 0
        else "ok"
    )
    return {
        "id": str(n.id),
        "store_id": str(n.store_id),
        "name": n.name,
        "status": n.status,
        "health": health,
        "app_version": n.app_version,
        "schema_rev": n.schema_rev,
        "last_seen_at": n.last_seen_at.isoformat() if n.last_seen_at else None,
        "last_push_at": n.last_push_at.isoformat() if n.last_push_at else None,
        "last_pull_at": n.last_pull_at.isoformat() if n.last_pull_at else None,
        "seconds_since_push": int(lag) if lag is not None else None,
        "pending_reported": n.pending_reported,
        "last_error": n.last_error,
        "created_at": n.created_at.isoformat(),
    }


def authenticate(db: Session, node_id: str | None, secret: str | None, edge_rev: str | None) -> EdgeNode:
    """Resolve the node (a cross-tenant lookup, done with RLS bypass for this single read), verify the secret, then
    pin the session to the node's organisation so every later statement is tenant-scoped."""
    if not node_id or not secret:
        raise Unauthorized("Edge node credentials required", code="node_auth_required")
    try:
        nid = uuid.UUID(node_id)
    except ValueError as e:
        raise Unauthorized("Invalid edge node credentials", code="node_auth_failed") from e
    set_bypass(db, True)
    try:
        node = db.get(EdgeNode, nid)
    finally:
        set_bypass(db, False)
    if node is None or not hmac.compare_digest(node.secret_hash, _hash(secret)):
        raise Unauthorized("Invalid edge node credentials", code="node_auth_failed")
    if node.status != "active":
        raise Unauthorized("This local server has been revoked", code="node_revoked")
    set_tenant(db, node.org_id)
    rev = schema_rev(db)
    if edge_rev and rev and edge_rev != rev:
        raise Conflict(
            f"Local server database version {edge_rev} differs from the cloud ({rev}). Update the local "
            "server before syncing.",
            code="schema_mismatch",
            details={"edge": edge_rev, "cloud": rev},
        )
    node.last_seen_at = utcnow()
    node.schema_rev = edge_rev or node.schema_rev
    return node


# ------------------------------------------------------------------------------------------------ push
def _row_ids(ev: apply.RowEvent) -> tuple[Any, Any]:
    d = json.loads(ev.row or ev.old or "{}")
    org = d.get("id") if ev.table == "organisations" else d.get("org_id")
    return org, d.get("store_id")


def _validate(node: EdgeNode, ev: apply.RowEvent) -> str | None:
    p = policy.POLICIES.get(ev.table)
    if p is None:
        return f"table {ev.table} is not replicated"
    if p.mode == "central":
        return f"{ev.table} is managed centrally and cannot be changed by a local server"
    if ev.op not in ("I", "U", "D") or (ev.op in ("I", "U") and not ev.row) or (ev.op in ("U", "D") and not ev.old):
        return "malformed event"
    org, store = _row_ids(ev)
    if str(org) != str(node.org_id):
        return "event belongs to another organisation"
    if ev.old:
        old = json.loads(ev.old)
        if str(old.get("org_id", org)) != str(node.org_id):
            return "event belongs to another organisation"
    if store is not None and str(store) != str(node.store_id):
        return "event belongs to another store"
    return None


def _groups(events: list[dict]) -> list[list[dict]]:
    """One group per source transaction, events in local order. Groups are ordered by their *last* event: a
    transaction that read another's committed rows wrote after that commit, so this order respects dependencies even
    when concurrent transactions interleave their sequence numbers."""
    by_tx: dict[int, list[dict]] = {}
    for e in sorted(events, key=lambda e: e["seq"]):
        by_tx.setdefault(e["txid"], []).append(e)
    return sorted(by_tx.values(), key=lambda g: g[-1]["seq"])


def push(db: Session, node: EdgeNode, events: list[dict], *, pending: int = 0, app_version: str | None = None) -> dict:
    if len(events) > MAX_PUSH:
        raise ValidationFailed(f"At most {MAX_PUSH} events per push", code="batch_too_large")
    set_sync_context(db, origin_node=str(node.id))
    results: list[dict] = []
    customers: set[str] = set()
    stopped = False
    for group in _groups(events):
        if stopped:
            results += [{"event_id": str(e["event_id"]), "status": "deferred"} for e in group]
            continue
        seen = {
            r.event_id: r
            for r in db.scalars(
                select(SyncInbox).where(SyncInbox.event_id.in_([uuid.UUID(str(e["event_id"])) for e in group]))
            )
        }
        evs = [
            apply.RowEvent(e["table"], e["op"], e["pk"], e.get("row"), e.get("old"), uuid.UUID(str(e["event_id"])))
            for e in group
        ]
        bad = next((m for ev in evs if ev.event_id not in seen and (m := _validate(node, ev))), None)
        if bad:  # refuse the whole source transaction: never apply part of it
            for ev, e in zip(evs, group, strict=True):
                if ev.event_id in seen:
                    results.append({"event_id": str(ev.event_id), "status": seen[ev.event_id].status, "replayed": True})
                    continue
                db.add(
                    SyncInbox(
                        event_id=ev.event_id,
                        org_id=node.org_id,
                        source_node_id=node.id,
                        node_seq=e["seq"],
                        table_name=ev.table[:60],
                        op=ev.op[:1],
                        status="rejected",
                        error=bad,
                    )
                )
                results.append({"event_id": str(ev.event_id), "status": "rejected", "message": bad})
                SYNC_EVENTS.labels("push", "rejected").inc()
            log.warning("sync.push_rejected", node=str(node.id), reason=bad)
            continue
        group_results: list[dict] = []
        try:
            with db.begin_nested():
                for ev, e in zip(evs, group, strict=True):
                    if ev.event_id in seen:  # already received: report the original outcome, change nothing
                        group_results.append(
                            {"event_id": str(ev.event_id), "status": seen[ev.event_id].status, "replayed": True}
                        )
                        continue
                    status, msg, cur = apply.apply_from_edge(db, ev)
                    if status == "conflict":
                        mode = policy.get(ev.table).mode
                        apply.record_conflict(
                            db,
                            node.org_id,
                            ev,
                            msg or "conflict",
                            cur,
                            node_id=node.id,
                            store_id=node.store_id,
                            resolution="cloud_wins" if mode == "cfg" else None,
                        )
                    db.add(
                        SyncInbox(
                            event_id=ev.event_id,
                            org_id=node.org_id,
                            source_node_id=node.id,
                            node_seq=e["seq"],
                            table_name=ev.table,
                            op=ev.op,
                            status=status,
                            error=msg,
                        )
                    )
                    group_results.append(
                        {"event_id": str(ev.event_id), "status": status, **({"message": msg} if msg else {})}
                    )
                    customers |= _customer_refs(ev)
                db.flush()
        except DBAPIError as exc:
            err = str(exc.orig).split("\n")[0][:300]
            log.warning("sync.push_group_failed", node=str(node.id), error=err)
            results += [{"event_id": str(e["event_id"]), "status": "retry", "message": err} for e in group]
            stopped = True
            node.last_error = err
            continue
        results += group_results
        for r in group_results:
            SYNC_EVENTS.labels("push", r["status"]).inc()
    if customers:
        set_sync_context(db, origin_node="")  # recomputed values must stream back to every edge, incl. this one
        recompute_customers(db, node.org_id, customers)
        set_sync_context(db, origin_node=str(node.id))
    node.last_push_at = utcnow()
    node.pending_reported = pending
    node.app_version = app_version or node.app_version
    if not stopped:
        node.last_error = None
    fresh = [r for r in results if not r.get("replayed")]
    return {
        "results": results,
        "applied": sum(r["status"] == "applied" for r in fresh),
        "duplicates": sum(r["status"] == "duplicate" for r in fresh),
        "conflicts": sum(r["status"] == "conflict" for r in fresh),
        "replayed": len(results) - len(fresh),
    }


def _customer_refs(ev: apply.RowEvent) -> set[str]:
    if ev.table not in ("customers", "customer_credit_entries", "loyalty_entries", "sales"):
        return set()
    d = json.loads(ev.row or ev.old or "{}")
    cid = d.get("id") if ev.table == "customers" else d.get("customer_id")
    return {str(cid)} if cid else set()


def recompute_customers(db: Session, org_id: uuid.UUID, ids: set[str]) -> None:
    """Customer balances/visits are derived from ledgers and bills, which the cloud has from every branch."""
    db.execute(
        text("""
        WITH agg AS (
          SELECT c.id,
                 coalesce((SELECT sum(e.amount) FROM customer_credit_entries e WHERE e.customer_id = c.id), 0) AS credit,
                 coalesce((SELECT sum(l.points) FROM loyalty_entries l WHERE l.customer_id = c.id), 0) AS points,
                 (SELECT count(*) FROM sales s WHERE s.customer_id = c.id AND s.status <> 'voided') AS visits,
                 coalesce((SELECT sum(s.grand_total) FROM sales s WHERE s.customer_id = c.id AND s.status <> 'voided'),
                          0) AS spent,
                 (SELECT min(s.sold_at) FROM sales s WHERE s.customer_id = c.id AND s.status <> 'voided') AS first_at,
                 (SELECT max(s.sold_at) FROM sales s WHERE s.customer_id = c.id AND s.status <> 'voided') AS last_at
          FROM customers c WHERE c.org_id = :org AND c.id = ANY(CAST(:ids AS uuid[]))
        )
        UPDATE customers c SET credit_balance = agg.credit, loyalty_points = agg.points, visit_count = agg.visits,
               total_spent = agg.spent, first_visit_at = agg.first_at, last_visit_at = agg.last_at
        FROM agg
        WHERE c.id = agg.id AND (c.credit_balance, c.loyalty_points, c.visit_count, c.total_spent, c.first_visit_at,
                                 c.last_visit_at)
              IS DISTINCT FROM (agg.credit, agg.points, agg.visits, agg.spent, agg.first_at, agg.last_at)
    """),
        {"org": org_id, "ids": sorted(ids)},
    )


# ------------------------------------------------------------------------------------------------ pull / snapshot
def pull(db: Session, node: EdgeNode, after: int, limit: int = 500) -> dict:
    """Changes after `after`, oldest first. `head` is read first: every position up to a visible head is committed
    (change_log writers hold a per-organisation lock until commit), so the cursor can safely move to `head`."""
    head = db.scalar(select(func.coalesce(func.max(ChangeLog.position), 0)).where(ChangeLog.org_id == node.org_id))
    rows = db.execute(
        text(
            "SELECT position, table_name, op, pk::text, row_data::text FROM change_log WHERE org_id = :org "
            "AND position > :after AND position <= :head AND origin_node_id IS DISTINCT FROM :node "
            "ORDER BY position LIMIT :lim"
        ),
        {"org": node.org_id, "after": after, "head": head, "node": node.id, "lim": limit + 1},
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    node.last_pull_at = utcnow()
    nxt = rows[-1][0] if more else max(head or 0, after)
    return {
        "changes": [{"position": r[0], "table": r[1], "op": r[2], "pk": r[3], "row": r[4]} for r in rows],
        "next": nxt,
        "more": more,
    }


def snapshot_start(db: Session, node: EdgeNode) -> dict:
    """Bootstrap plan: change_log position to resume from + the tables to copy (parents first)."""
    head = db.scalar(select(func.coalesce(func.max(ChangeLog.position), 0)).where(ChangeLog.org_id == node.org_id))
    tables = [t for t in policy.ordered() if policy.streamed(policy.POLICIES[t]) or t in policy.STORE_BOOTSTRAP]
    return {
        "position": head,
        "tables": tables,
        "org_id": str(node.org_id),
        "store_id": str(node.store_id),
        "schema_rev": schema_rev(db),
    }


def snapshot_rows(db: Session, node: EdgeNode, table: str, offset: int, limit: int = 1000) -> dict:
    p = policy.POLICIES.get(table)
    if p is None or not (policy.streamed(p) or table in policy.STORE_BOOTSTRAP):
        raise ValidationFailed("Table is not part of the bootstrap", code="bad_table")
    t = apply._q(table)
    org_col = "id" if table == "organisations" else "org_id"
    where = f"x.{org_col} = :org"
    if table in policy.STORE_BOOTSTRAP:
        where += " AND x.store_id = :store"
    keys = [apply._q(k) for k in p.key]
    order = ", ".join(f"x.{k}" for k in keys)
    pk_obj = ", ".join(f"'{k}', x.{k}" for k in keys)
    sql = (
        f"SELECT to_jsonb(x)::text, jsonb_build_object({pk_obj})::text FROM {t} x WHERE {where} "
        f"ORDER BY {order} OFFSET :off LIMIT :lim"
    )
    rows = db.execute(text(sql), {"org": node.org_id, "store": node.store_id, "off": offset, "lim": limit + 1}).all()
    return {
        "table": table,
        "rows": [{"row": r[0], "pk": r[1]} for r in rows[:limit]],
        "more": len(rows) > limit,
        "next_offset": offset + min(len(rows), limit),
    }


def members(db: Session, node: EdgeNode, since: dt.datetime | None) -> list[dict]:
    """Users who are members of the node's organisation (incl. password hashes, needed for offline login)."""
    q = select(User).join(Membership, Membership.user_id == User.id).where(Membership.org_id == node.org_id)
    if since:
        q = q.where(User.updated_at > since)
    users = db.scalars(q.distinct()).all()
    out = []
    for u in users:
        row = db.execute(text("SELECT to_jsonb(u)::text FROM users u WHERE u.id = :id"), {"id": u.id}).scalar()
        out.append({"id": str(u.id), "row": row, "updated_at": u.updated_at.isoformat()})
    return out


def heartbeat(db: Session, node: EdgeNode, pending: int, app_version: str | None, last_error: str | None) -> dict:
    node.pending_reported, node.app_version = pending, app_version or node.app_version
    node.last_error = (last_error or None) and last_error[:500]
    return {"ok": True, "server_time": utcnow().isoformat()}


# ------------------------------------------------------------------------------------------------ conflicts
def conflicts(db: Session, org_id: uuid.UUID, status: str | None = "open", limit: int = 100) -> list[dict]:
    q = select(SyncConflict).where(SyncConflict.org_id == org_id)
    if status:
        q = q.where(SyncConflict.status == status)
    return [
        {
            "id": str(c.id),
            "table": c.entity_type,
            "pk": c.pk,
            "description": c.description,
            "resolution": c.resolution,
            "status": c.status,
            "node_id": str(c.node_id) if c.node_id else None,
            "edge": c.local_payload,
            "cloud": c.remote_payload,
            "created_at": c.created_at.isoformat(),
            "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None,
        }
        for c in db.scalars(q.order_by(SyncConflict.created_at.desc()).limit(limit))
    ]


def resolve_conflict(db: Session, ctx: AuthContext, cid: uuid.UUID, resolution: str, note: str | None) -> SyncConflict:
    c = db.scalar(select(SyncConflict).where(SyncConflict.id == cid, SyncConflict.org_id == ctx.require_org()))
    if c is None:
        raise NotFound("Conflict not found")
    c.status, c.resolution, c.resolved_by, c.resolved_at = "resolved", resolution, ctx.user_id, utcnow()
    audit.record(
        db,
        "sync.conflict_resolved",
        ctx=ctx,
        entity_type="sync_conflict",
        entity_id=c.id,
        data={"resolution": resolution, "note": (note or "")[:200]},
    )
    return c
