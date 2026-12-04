"""Generic application of replicated row events.

Rows travel as the exact JSON text produced by Postgres `to_jsonb(row)` (never re-parsed into floats), and are
applied with `jsonb_populate_record(NULL::<table>, row)`, so every column is cast by the target table's own types.
Version comparisons normalise both sides through the row type, so formatting differences (number scale, timestamp
offsets) never produce false conflicts.

All SQL identifiers come from the policy registry + SQLAlchemy metadata, never from the request.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.sync import policy
from app.sync.models import SyncConflict

_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


@dataclass
class RowEvent:
    table: str
    op: str  # I | U | D
    pk: str  # JSON text
    row: str | None  # JSON text of the new row (I/U)
    old: str | None  # JSON text of the previous row (U/D)
    event_id: uuid.UUID | None = None


def _q(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"bad identifier {name!r}")
    return name


def _columns(table: str) -> list[str]:
    import app.models_registry  # noqa: F401
    from app.core.db import Base

    return [_q(c.name) for c in Base.metadata.tables[table].columns]


def _key_match(p: policy.Policy) -> str:
    t, keys = _q(p.table), ", ".join(_q(k) for k in p.key)
    return f"({keys}) = (SELECT {keys} FROM jsonb_populate_record(NULL::{t}, CAST(:pk AS jsonb)))"


def current(db: Session, p: policy.Policy, pk: str, *, lock: bool = True) -> str | None:
    t = _q(p.table)
    sql = f"SELECT to_jsonb(x)::text FROM {t} x WHERE {_key_match(p)}" + (" FOR UPDATE" if lock else "")
    return db.execute(text(sql), {"pk": pk}).scalar()


def same(db: Session, p: policy.Policy, a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    t = _q(p.table)
    sql = (
        f"SELECT (to_jsonb(jsonb_populate_record(NULL::{t}, CAST(:a AS jsonb))) - CAST(:ign AS text[])) = "
        f"(to_jsonb(jsonb_populate_record(NULL::{t}, CAST(:b AS jsonb))) - CAST(:ign AS text[]))"
    )
    return bool(db.execute(text(sql), {"a": a, "b": b, "ign": policy.compare_ignore(p)}).scalar())


def insert(db: Session, p: policy.Policy, row: str, *, upsert: bool = False) -> None:
    t = _q(p.table)
    cols = [c for c in _columns(p.table) if c not in p.exclude]
    collist = ", ".join(cols)
    sql = f"INSERT INTO {t} ({collist}) SELECT {collist} FROM jsonb_populate_record(NULL::{t}, CAST(:row AS jsonb))"
    if upsert:
        sets = [c for c in cols if c not in p.key]
        keys = ", ".join(_q(k) for k in p.key)
        sql += (
            f" ON CONFLICT ({keys}) DO UPDATE SET " + ", ".join(f"{c} = EXCLUDED.{c}" for c in sets)
            if sets
            else f" ON CONFLICT ({keys}) DO NOTHING"
        )
    db.execute(text(sql), {"row": row})


def update(db: Session, p: policy.Policy, pk: str, row: str) -> None:
    t = _q(p.table)
    cols = [c for c in _columns(p.table) if c not in p.exclude]
    collist = ", ".join(cols)
    db.execute(
        text(
            f"UPDATE {t} SET ({collist}) = (SELECT {collist} FROM jsonb_populate_record(NULL::{t}, "
            f"CAST(:row AS jsonb))) WHERE {_key_match(p)}"
        ),
        {"row": row, "pk": pk},
    )


def delete(db: Session, p: policy.Policy, pk: str) -> None:
    db.execute(text(f"DELETE FROM {_q(p.table)} WHERE {_key_match(p)}"), {"pk": pk})


# ------------------------------------------------------------------------------------------------ cloud side
def apply_from_edge(db: Session, ev: RowEvent) -> tuple[str, str | None, str | None]:
    """Apply one pushed event on the cloud. Returns (status, message, current_row_json).
    status: applied | duplicate | conflict. Caller has already validated tenant/store ownership."""
    p = policy.get(ev.table)
    cur = current(db, p, ev.pk)
    if p.mode == "state":  # edge-owned: edge wins
        if ev.op == "D":
            if cur is None:
                return "duplicate", None, None
            delete(db, p, ev.pk)
            return "applied", None, cur
        if cur is not None and same(db, p, cur, ev.row):
            return "duplicate", None, cur
        insert(db, p, ev.row or "{}", upsert=True)
        return "applied", None, cur
    if ev.op == "I":
        if cur is None:
            insert(db, p, ev.row or "{}")
            return "applied", None, None
        if same(db, p, cur, ev.row):
            return "duplicate", None, cur
        return "conflict", "A different row with this id already exists in the cloud", cur
    if ev.op == "U":
        if cur is None:
            insert(db, p, ev.row or "{}")
            return "applied", "row was missing; inserted", None
        if same(db, p, cur, ev.row):
            return "duplicate", None, cur
        if same(db, p, cur, ev.old):
            update(db, p, ev.pk, ev.row or "{}")
            return "applied", None, cur
        return "conflict", "The cloud copy changed since the edge last saw it", cur
    if ev.op == "D":
        if cur is None:
            return "duplicate", None, None
        if same(db, p, cur, ev.old):
            delete(db, p, ev.pk)
            return "applied", None, cur
        return "conflict", "The cloud copy changed since the edge last saw it", cur
    raise ValueError(f"unknown op {ev.op!r}")


# ------------------------------------------------------------------------------------------------ edge side
def apply_from_cloud(db: Session, table: str, op: str, pk: str, row: str | None) -> str:
    """Apply one cloud change on an edge server. Cloud is authoritative for streamed tables: overwrite."""
    p = policy.get(table)
    cur = current(db, p, pk)
    if op == "D":
        if cur is None:
            return "duplicate"
        delete(db, p, pk)
        return "applied"
    if cur is None:
        insert(db, p, row or "{}", upsert=p.mode == "state")
        return "applied"
    if same(db, p, cur, row) and not p.derived:
        return "duplicate"
    if p.mode == "state":
        insert(db, p, row or "{}", upsert=True)
    else:
        update(db, p, pk, row or "{}")
    return "applied"


def record_conflict(
    db: Session,
    org_id: uuid.UUID,
    ev: RowEvent,
    message: str,
    cloud_row: str | None,
    *,
    node_id: uuid.UUID | None = None,
    store_id: uuid.UUID | None = None,
    resolution: str | None = None,
) -> SyncConflict:
    import json

    p = policy.POLICIES.get(ev.table)
    pk = json.loads(ev.pk)
    entity_id = None
    if p is not None and p.key == ("id",):
        try:
            entity_id = uuid.UUID(str(pk.get("id")))
        except (TypeError, ValueError):
            entity_id = None
    c = SyncConflict(
        org_id=org_id,
        event_id=ev.event_id,
        node_id=node_id,
        store_id=store_id,
        entity_type=ev.table,
        entity_id=entity_id,
        pk=pk,
        description=message,
        local_payload={"op": ev.op, "new": _loads(ev.row), "old": _loads(ev.old)},
        remote_payload={"current": _loads(cloud_row)},
        resolution=resolution,
        status="open",
    )
    db.add(c)
    return c


def _loads(s: str | None) -> Any:
    import json

    return json.loads(s) if s else None
