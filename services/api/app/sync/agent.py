"""Edge sync agent: runs next to the local business server and moves data between the local database and the cloud.

Cycle (every few seconds while online):
1. push: send pending outbox events in local order, whole local transactions at a time; record each result.
   Network/server failures leave events pending with exponential backoff (head of the queue only, so order is kept).
   An event that keeps failing for MAX_ATTEMPTS is parked as `dead` (visible in /sync/local-status) so it can't block
   the queue forever.
2. pull: member users, then configuration changes after the local cursor; applied without re-capturing them.
3. heartbeat: pending count, version, last error (shown on the cloud dashboard).

Billing never waits for any of this: the POS talks only to the local server.

Run:  python -m app.sync.agent           (uses CLOUD_SYNC_URL, EDGE_NODE_ID, EDGE_NODE_SECRET, DATABASE_URL)
"""

from __future__ import annotations

import datetime as dt
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import structlog
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import Database, set_bypass, set_sync_context, set_tenant, utcnow
from app.core.observability import SYNC_EVENTS, SYNC_PENDING
from app.sync import apply, policy
from app.sync.models import SyncConflict, SyncCursor

log = structlog.get_logger(__name__)
MAX_ATTEMPTS = 20
USERS = policy.Policy("users", "cfg")


def backoff_seconds(attempts: int, *, base: float = 2.0, cap: float = 300.0) -> float:
    return min(cap, base * (2 ** max(0, attempts - 1))) * random.uniform(0.8, 1.2)  # jitter


DEFAULT_BATCH = 200  # outbox events per push (whole local transactions)


class CloudUnavailable(Exception):
    pass


class PayloadTooLarge(CloudUnavailable):
    """The cloud refused the push as too large (413): the agent retries with a smaller batch."""


@dataclass
class SyncAgent:
    db: Database
    client: httpx.Client
    node_id: str
    secret: str
    org_id: uuid.UUID | None = None
    base_url: str = ""
    batch: int = DEFAULT_BATCH
    app_version: str = "0.1.0"
    last_error: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------------------------------ plumbing
    def _session(self, *, applying: bool = False) -> Session:
        s = self.db.session()
        if self.org_id is None:
            self.org_id = self._discover_org(s)
        set_tenant(s, self.org_id)
        if applying:
            set_sync_context(s, applying=True)
        return s

    @staticmethod
    def _discover_org(s: Session) -> uuid.UUID:
        set_bypass(s, True)
        try:
            ids = s.execute(text("SELECT id FROM organisations")).scalars().all()
        finally:
            set_bypass(s, False)
            s.rollback()
        if len(ids) != 1:
            raise RuntimeError("Local database must contain exactly one organisation (run bootstrap first)")
        return ids[0]

    def _headers(self) -> dict[str, str]:
        with self.db.session() as s:
            rev = s.execute(text("SELECT version_num FROM alembic_version")).scalar()
        return {"X-Node-Id": self.node_id, "Authorization": f"Bearer {self.secret}", "X-Schema-Rev": rev or ""}

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self.client.request(
                method, f"{self.base_url}/api/v1/sync{path}", headers=self._headers(), timeout=30.0, **kw
            )
        except httpx.HTTPError as e:
            raise CloudUnavailable(f"network: {type(e).__name__}") from e
        if r.status_code == 413:
            raise PayloadTooLarge("cloud returned 413 (push too large)")
        if r.status_code >= 500 or r.status_code == 429:
            raise CloudUnavailable(f"cloud returned {r.status_code}")
        if r.status_code >= 400:
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            err = body.get("error", {})
            raise CloudUnavailable(f"{err.get('code', r.status_code)}: {err.get('message', r.text[:200])}")
        return r.json()

    def _cursor(self, s: Session, stream: str) -> SyncCursor:
        c = s.get(SyncCursor, (uuid.UUID(self.node_id), stream))
        if c is None:
            c = SyncCursor(org_id=self.org_id, node_id=uuid.UUID(self.node_id), stream=stream, position=0)
            s.add(c)
        return c

    # ------------------------------------------------------------------------------------------ bootstrap
    def is_bootstrapped(self) -> bool:
        with self.db.session() as s:
            set_bypass(s, True)
            return (
                s.scalar(
                    select(SyncCursor.position).where(
                        SyncCursor.node_id == uuid.UUID(self.node_id), SyncCursor.stream == "config"
                    )
                )
                is not None
            )

    def bootstrap(self) -> dict:
        """First start of a local server: copy the organisation's configuration, members and this store's stock state
        from the cloud. Safe to re-run (upserts)."""
        plan = self._call("GET", "/snapshot")
        self.org_id = uuid.UUID(plan["org_id"])
        counts: dict[str, int] = {}
        with self._session(applying=True) as s:  # users first: memberships reference them
            users = self._fetch_members(since=None)
            self._upsert_members(s, users)
            s.commit()
        counts["users"] = len(users)
        for table in plan["tables"]:
            offset, n = 0, 0
            while True:
                page = self._call("GET", f"/snapshot/{table}", params={"offset": offset, "limit": 1000})
                with self._session(applying=True) as s:
                    for r in page["rows"]:
                        apply.apply_from_cloud(s, table, "I", r["pk"], r["row"])
                    s.commit()
                n += len(page["rows"])
                offset = page["next_offset"]
                if not page["more"]:
                    break
            counts[table] = n
        with self._session() as s:  # cursors last: they reference the organisation copied above
            self._cursor(s, "config").position = plan["position"]
            self._set_users_cursor(s, users)
            s.commit()
        log.info("sync.bootstrapped", node=self.node_id, rows=sum(counts.values()))
        return counts

    def _fetch_members(self, since: str | None) -> list[dict]:
        return self._call("GET", "/members", params={"since": since} if since else None)["users"]

    @staticmethod
    def _upsert_members(s: Session, users: list[dict]) -> None:
        for u in users:
            apply.insert(s, USERS, u["row"], upsert=True)

    def _set_users_cursor(self, s: Session, users: list[dict]) -> None:
        if users:
            latest = max(dt.datetime.fromisoformat(u["updated_at"]) for u in users)
            self._cursor(s, "users").position = int(latest.timestamp() * 1_000_000)

    # ------------------------------------------------------------------------------------------ push
    def _next_batch(self, s: Session) -> list[Any]:
        head = s.execute(
            text("SELECT seq, next_attempt_at FROM sync_outbox WHERE status = 'pending' ORDER BY seq LIMIT 1")
        ).first()
        if head is None or head[1] > utcnow():
            return []  # empty, or the head of the queue is backing off (keeps events in order)
        # whole local transactions only: the txids among the oldest `batch` events, with all of their events
        return list(
            s.execute(
                text(
                    "SELECT seq, event_id, txid, table_name, op, pk::text, row_data::text, old_data::text, attempts "
                    "FROM sync_outbox WHERE status = 'pending' AND txid IN (SELECT txid FROM (SELECT txid FROM sync_outbox "
                    "WHERE status = 'pending' ORDER BY seq LIMIT :n) h) ORDER BY seq"
                ),
                {"n": self.batch},
            ).all()
        )

    def push_once(self) -> dict:
        with self._session() as s:
            rows = self._next_batch(s)
            pending = s.execute(text("SELECT count(*) FROM sync_outbox WHERE status = 'pending'")).scalar() or 0
            SYNC_PENDING.set(pending)
            if not rows:
                return {"sent": 0, "pending": pending}
            events = [
                {
                    "event_id": str(r[1]),
                    "seq": r[0],
                    "txid": r[2],
                    "table": r[3],
                    "op": r[4],
                    "pk": r[5],
                    "row": r[6],
                    "old": r[7],
                }
                for r in rows
            ]
            try:
                out = self._call(
                    "POST", "/push", json={"events": events, "pending": pending, "app_version": self.app_version}
                )
            except PayloadTooLarge as e:
                if self.batch > 1:  # halve and retry at once; one oversized transaction backs off like an outage
                    self.batch = max(1, self.batch // 2)
                    log.warning("sync.push_too_large", batch=self.batch)
                    return {"sent": 0, "pending": pending, "batch": self.batch}
                self._delay(s, [rows[0][0]], str(e), rows[0][8] + 1)
                s.commit()
                raise
            except CloudUnavailable as e:
                self._delay(s, [r[0] for r in rows[:1]], str(e), rows[0][8] + 1)
                s.commit()
                raise
            self.batch = min(DEFAULT_BATCH, self.batch * 2)  # grow back after a 413 once pushes succeed
            by_id = {r["event_id"]: r for r in out["results"]}
            done = 0
            for r in rows:
                res = by_id.get(str(r[1]), {"status": "deferred"})
                st = res["status"]
                if st in ("applied", "duplicate", "conflict"):
                    s.execute(
                        text(
                            "UPDATE sync_outbox SET status = 'sent', result = :res, sent_at = now(), "
                            "attempts = attempts + 1, last_error = NULL WHERE seq = :seq"
                        ),
                        {"res": st, "seq": r[0]},
                    )
                    done += 1
                elif st == "rejected":
                    s.execute(
                        text(
                            "UPDATE sync_outbox SET status = 'dead', result = 'rejected', last_error = :e, "
                            "attempts = attempts + 1 WHERE seq = :seq"
                        ),
                        {"e": res.get("message"), "seq": r[0]},
                    )
                elif st == "retry":
                    if r[8] + 1 >= MAX_ATTEMPTS:
                        s.execute(
                            text(
                                "UPDATE sync_outbox SET status = 'dead', last_error = :e, attempts = attempts + 1 "
                                "WHERE seq = :seq"
                            ),
                            {"e": res.get("message"), "seq": r[0]},
                        )
                    else:
                        self._delay(s, [r[0]], res.get("message") or "retry", r[8] + 1)
                SYNC_EVENTS.labels("push_local", st).inc()
            s.commit()
            return {"sent": done, "pending": pending - done, "results": out}

    @staticmethod
    def _delay(s: Session, seqs: list[int], error: str, attempts: int) -> None:
        wait = dt.timedelta(seconds=backoff_seconds(attempts))
        s.execute(
            text(
                "UPDATE sync_outbox SET attempts = attempts + 1, last_error = :e, next_attempt_at = :t "
                "WHERE seq = ANY(:seqs)"
            ),
            {"e": error[:500], "t": utcnow() + wait, "seqs": seqs},
        )

    def push_all(self, max_rounds: int = 100) -> int:
        sent = 0
        for _ in range(max_rounds):
            r = self.push_once()
            sent += r["sent"]
            if r["sent"] == 0 and "batch" not in r:  # "batch": the cloud said 413 and the batch was halved
                break
        return sent

    # ------------------------------------------------------------------------------------------ pull
    def pull_once(self) -> dict:
        applied = failed = 0
        with self._session(applying=True) as s:
            cur = self._cursor(s, "users")
            since = dt.datetime.fromtimestamp(cur.position / 1_000_000, dt.UTC).isoformat() if cur.position else None
            users = self._fetch_members(since)
            self._upsert_members(s, users)
            self._set_users_cursor(s, users)
            s.commit()
        while True:
            with self._session(applying=True) as s:
                cursor = self._cursor(s, "config")
                page = self._call("GET", "/pull", params={"after": cursor.position, "limit": 500})
                for ch in page["changes"]:
                    try:
                        with s.begin_nested():
                            apply.apply_from_cloud(s, ch["table"], ch["op"], ch["pk"], ch["row"])
                        applied += 1
                    except Exception as e:
                        failed += 1
                        s.add(
                            SyncConflict(
                                org_id=self.org_id,
                                entity_type=ch["table"],
                                pk={"raw": ch["pk"]},
                                description=f"Could not apply cloud change #{ch['position']}: "
                                f"{str(e).splitlines()[0][:300]}",
                                remote_payload={"op": ch["op"], "row": ch["row"]},
                                status="open",
                            )
                        )
                cursor.position = page["next"]
                s.commit()
            if not page["more"]:
                break
        SYNC_EVENTS.labels("pull", "applied").inc(applied)
        return {"applied": applied, "failed": failed}

    # ------------------------------------------------------------------------------------------ loop
    def run_once(self) -> dict:
        try:
            if not self.is_bootstrapped():
                self.bootstrap()
            sent = self.push_all()
            pulled = self.pull_once()
            with self._session() as s:
                pending = s.execute(text("SELECT count(*) FROM sync_outbox WHERE status = 'pending'")).scalar() or 0
            self._call(
                "POST",
                "/heartbeat",
                json={"pending": pending, "app_version": self.app_version, "last_error": self.last_error},
            )
            self.last_error = None
            return {"ok": True, "sent": sent, "pulled": pulled, "pending": pending}
        except CloudUnavailable as e:
            self.last_error = str(e)
            log.warning("sync.cloud_unavailable", error=str(e))
            return {"ok": False, "error": str(e)}

    def run_forever(self, interval: float = 5.0) -> None:  # pragma: no cover - process loop
        failures = 0
        while True:
            r = self.run_once()
            failures = 0 if r["ok"] else failures + 1
            time.sleep(interval if r["ok"] else backoff_seconds(failures))


def main() -> None:  # pragma: no cover - CLI entry
    from app.core.config import get_settings
    from app.core.observability import configure_logging

    s = get_settings()
    configure_logging(s)
    if s.deployment_mode != "edge" or not (s.cloud_sync_url and s.edge_node_id and s.edge_node_secret):
        raise SystemExit("Set DEPLOYMENT_MODE=edge, CLOUD_SYNC_URL, EDGE_NODE_ID and EDGE_NODE_SECRET")
    agent = SyncAgent(
        Database(s.database_url, pool_size=2, sync_role="edge"),
        httpx.Client(),
        node_id=s.edge_node_id,
        secret=s.edge_node_secret,
        base_url=s.cloud_sync_url.rstrip("/"),
    )
    agent.run_forever(interval=s.sync_interval_seconds)


if __name__ == "__main__":  # pragma: no cover
    main()
