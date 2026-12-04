"""Single-writer rule for branch transactions.

When a store has an active local server (edge node), that server is authoritative for the store's sales, returns,
stock movements and purchase orders. The cloud API refuses to create them for that store, so the two databases can't
diverge; the edge pushes its transactions to the cloud instead."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict


def assert_store_writable(db: Session, store_id: uuid.UUID) -> None:
    if db.info.get("sync_role") != "cloud":
        return
    from app.sync.models import EdgeNode

    managed = db.scalar(select(EdgeNode.id).where(EdgeNode.store_id == store_id, EdgeNode.status == "active").limit(1))
    if managed:
        raise Conflict(
            "This store runs on its local server. Record sales, returns, stock and purchase orders there; they reach "
            "the cloud automatically.",
            code="store_managed_by_edge",
        )
