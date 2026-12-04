"""Edge <-> cloud synchronisation with two real databases: the cloud test DB and a separate edge DB, each with its own
app instance. Most tests drive the cloud through the test client with a transport that can raise connection errors;
test_08 runs the cloud as a real uvicorn process over HTTP and actually stops and restarts it.

Covers: bootstrap, offline billing, retry with backoff, no duplicates on replay, cloud -> edge config changes,
conflict detection (config: cloud wins; financial records: never overwritten), single-writer guard, central data
protection, tenant/store isolation of node credentials, customer balances derived from ledgers.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import uuid
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.db import Database
from app.sync.agent import SyncAgent
from tests.conftest import Api, make_business, rebuild_database
from tests.helpers import product, sell, stock_of

EDGE_DB = "dukaaniq_test_edge"


class Network:
    """Wraps the cloud TestClient; `down=True` makes every request fail like a dropped connection."""

    def __init__(self, client: TestClient):
        self.client, self.down, self.calls = client, False, 0

    def request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        self.calls += 1
        if self.down:
            raise httpx.ConnectError("network unreachable")
        kw.pop("timeout", None)
        return self.client.request(method, url, **kw)


@pytest.fixture(scope="module")
def edge(settings):  # type: ignore[no-untyped-def]
    base_admin = settings.database_admin_url
    server = base_admin.rsplit("/", 1)[0]
    eng = create_engine(f"{server}/postgres", isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {EDGE_DB} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {EDGE_DB}"))
    eng.dispose()
    rebuild_database(f"{server}/{EDGE_DB}")
    edge_url = settings.database_url.rsplit("/", 1)[0] + f"/{EDGE_DB}"
    from app.main import create_app

    edge_settings = settings.model_copy(update={"deployment_mode": "edge", "database_url": edge_url})
    db = Database(edge_url, pool_size=2, sync_role="edge")
    app = create_app(edge_settings, database=db)
    with TestClient(app) as c:
        yield {"client": c, "db": db, "admin": create_engine(f"{server}/{EDGE_DB}")}


@pytest.fixture(scope="module")
def world(client, edge):  # type: ignore[no-untyped-def]
    cloud = make_business(client, "kirana", gst_status="unregistered")
    tea = product(cloud, "Assam Tea 250g", "120")
    biscuit = product(cloud, "Marie Biscuit", "30")
    cloud.post(
        "/inventory/opening",
        {
            "items": [
                {"product_id": tea["id"], "qty": "50", "unit_cost": "90"},
                {"product_id": biscuit["id"], "qty": "40", "unit_cost": "20"},
            ]
        },
        expected=201,
    )
    node = cloud.post("/sync/nodes", {"store_id": cloud.store_id, "name": "Counter PC"}, expected=201)
    net = Network(client)
    agent = SyncAgent(edge["db"], net, node_id=node["id"], secret=node["secret"])  # type: ignore[arg-type]
    return {"cloud": cloud, "tea": tea, "biscuit": biscuit, "node": node, "net": net, "agent": agent}


def edge_login(edge, world) -> Api:  # type: ignore[no-untyped-def]
    cloud = world["cloud"]
    r = edge["client"].post("/api/v1/auth/login", json={"email": cloud.email, "password": "Passw0rd!x"})
    assert r.status_code == 200, r.text
    return Api(edge["client"], r.json()["access_token"], cloud.org_id, cloud.store_id)


def node_headers(world, secret: str | None = None) -> dict:  # type: ignore[no-untyped-def]
    return {"X-Node-Id": world["node"]["id"], "Authorization": f"Bearer {secret or world['node']['secret']}"}


def outbox(edge, sql: str = "SELECT status, count(*) FROM sync_outbox GROUP BY status") -> dict:  # type: ignore[no-untyped-def]
    with edge["admin"].connect() as c:
        return dict(c.execute(text(sql)).all())


def test_00_every_tenant_table_has_a_sync_policy(admin_engine):  # type: ignore[no-untyped-def]
    import app.models_registry  # noqa: F401
    from app.core.db import Base
    from app.sync import policy

    tenant = {t for t, tb in Base.metadata.tables.items() if "org_id" in tb.c}
    unclassified = tenant - set(policy.POLICIES) - policy.CLOUD_ONLY
    assert not unclassified, f"add to app/sync/policy.py (POLICIES or CLOUD_ONLY): {sorted(unclassified)}"
    assert not set(policy.POLICIES) & policy.CLOUD_ONLY
    with admin_engine.connect() as c:
        triggers = set(
            c.execute(
                text("SELECT tgrelid::regclass::text FROM pg_trigger WHERE tgname LIKE '%\\_sync' AND NOT tgisinternal")
            ).scalars()
        )
    missing = set(policy.POLICIES) - triggers
    assert not missing, f"replicated tables without a sync_capture trigger: {sorted(missing)}"
    assert not triggers & policy.CLOUD_ONLY


def test_01_bootstrap_and_local_login(world, edge):  # type: ignore[no-untyped-def]
    cloud = world["cloud"]
    # single-writer rule: the cloud no longer bills for a store that runs on a local server
    r = cloud.post(
        "/sales",
        {
            "client_txn_id": f"t-{uuid.uuid4()}",
            "lines": [{"product_id": world["tea"]["id"], "qty": "1"}],
            "payments": [{"method": "cash", "amount": "120"}],
        },
        expected=409,
    )
    assert r["error"]["code"] == "store_managed_by_edge"
    out = world["agent"].run_once()
    assert out["ok"], out
    assert outbox(edge) == {}  # applying cloud data does not echo it back
    local = edge_login(edge, world)  # credentials work on the local server (offline-capable login)
    names = {p["name"] for p in local.get("/products")["items"]}
    assert {"Assam Tea 250g", "Marie Biscuit"} <= names
    assert float(stock_of(local, world["tea"]["id"])) == 50  # stock state copied for this store
    assert outbox(edge, "SELECT table_name, count(*) FROM sync_outbox GROUP BY 1") == {"audit_logs": 1}  # the login
    nodes = cloud.get("/sync/nodes")
    assert nodes[0]["health"] == "ok" and nodes[0]["schema_rev"]


def test_02_offline_billing_then_recovery_without_duplicates(world, edge, client):  # type: ignore[no-untyped-def]
    local, cloud, net, agent = edge_login(edge, world), world["cloud"], world["net"], world["agent"]
    net.down = True
    cust = local.post("/customers", {"name": "Ramesh", "phone": "9876543210"}, expected=201)
    txn = f"pos-{uuid.uuid4()}"
    line = [{"product_id": world["tea"]["id"], "qty": "2"}]
    s1 = sell(local, line, [{"method": "cash", "amount": "240"}], client_txn_id=txn)
    again = local.post("/sales", {"client_txn_id": txn, "lines": line, "payments": [{"method": "cash", "amount": "240"}]})
    assert again["id"] == s1["id"]  # POS retry of the same bill: still one sale
    s2 = sell(
        local,
        [{"product_id": world["biscuit"]["id"], "qty": "3"}],
        [{"method": "credit", "amount": "90"}],
        customer_id=cust["id"],
    )
    assert float(stock_of(local, world["tea"]["id"])) == 48  # billing works with the cloud unreachable
    r = agent.run_once()
    assert r["ok"] is False and "network" in r["error"]
    with edge["admin"].connect() as c:
        head = c.execute(
            text(
                "SELECT attempts, next_attempt_at > now(), last_error FROM sync_outbox "
                "WHERE status = 'pending' ORDER BY seq LIMIT 1"
            )
        ).one()
    assert head[0] == 1 and head[1] is True and "network" in head[2]  # backing off
    pending = outbox(edge)["pending"]
    assert outbox(
        edge, "SELECT count(*), count(DISTINCT txid) FROM sync_outbox WHERE table_name = 'sales' AND op = 'I'"
    ) == {2: 2}
    calls = net.calls
    net.down = False
    assert agent.push_once()["sent"] == 0 and net.calls == calls  # still backing off: no request sent
    with edge["admin"].begin() as c:
        c.execute(text("UPDATE sync_outbox SET next_attempt_at = now()"))
    r = agent.run_once()
    assert r["ok"] and r["sent"] == pending, r
    assert outbox(edge) == {"sent": pending}
    # the cloud now has exactly these bills, same ids and numbers, and the edge's stock
    sales = {s["id"]: s for s in cloud.get("/sales")["items"]}
    assert set(sales) == {s1["id"], s2["id"]}
    assert sales[s1["id"]]["bill_number"] == s1["bill_number"]
    assert float(stock_of(cloud, world["tea"]["id"])) == 48 and float(stock_of(cloud, world["biscuit"]["id"])) == 37
    c = cloud.get(f"/customers/{cust['id']}")
    assert c["credit_balance"] == "90.00" and c["visit_count"] == 1  # derived from the ledger on the cloud
    # replaying the very same events changes nothing
    with edge["admin"].connect() as conn:
        rows = conn.execute(
            text(
                "SELECT seq, event_id, txid, table_name, op, pk::text, row_data::text, "
                "old_data::text FROM sync_outbox ORDER BY seq"
            )
        ).all()
    events = [
        {"event_id": str(r[1]), "seq": r[0], "txid": r[2], "table": r[3], "op": r[4], "pk": r[5], "row": r[6], "old": r[7]}
        for r in rows
    ]
    out = client.post("/api/v1/sync/push", json={"events": events}, headers=node_headers(world)).json()
    assert out["applied"] == 0 and out["replayed"] == len(events)  # inbox: each event id is applied once
    assert len(cloud.get("/sales")["items"]) == 2


def test_03_cloud_config_reaches_edge_and_conflicts_keep_cloud(world, edge):  # type: ignore[no-untyped-def]
    local, cloud, agent = edge_login(edge, world), world["cloud"], world["agent"]
    cloud.patch(f"/products/{world['tea']['id']}", {"selling_price": "125", "price_change_reason": "supplier rate"})
    assert agent.run_once()["ok"]
    assert local.get(f"/products/{world['tea']['id']}")["selling_price"] == "125.00"
    # both sides rename the same product before syncing
    bid = world["biscuit"]["id"]
    local.patch(f"/products/{bid}", {"name": "Marie Biscuit (edge)"})
    cloud.patch(f"/products/{bid}", {"name": "Marie Biscuit (cloud)"})
    assert agent.run_once()["ok"]
    assert cloud.get(f"/products/{bid}")["name"] == "Marie Biscuit (cloud)"
    assert local.get(f"/products/{bid}")["name"] == "Marie Biscuit (cloud)"  # edge converged to the cloud version
    conflicts = cloud.get("/sync/conflicts")
    c = next(x for x in conflicts if x["table"] == "products")
    assert c["resolution"] == "cloud_wins" and c["edge"]["new"]["name"] == "Marie Biscuit (edge)"
    assert cloud.post(f"/sync/conflicts/{c['id']}/resolve", {"resolution": "accepted_cloud"})["status"] == "resolved"


def test_04_central_data_cannot_be_changed_on_edge(world, edge):  # type: ignore[no-untyped-def]
    local = edge_login(edge, world)
    r = local.patch("/orgs/current", {"name": "Hacked name"}, expected=403)
    assert r["error"]["code"] == "managed_centrally"
    assert outbox(edge, "SELECT count(*), 0 FROM sync_outbox WHERE table_name = 'organisations'") == {0: 0}


def test_05_financial_records_are_never_overwritten(world, edge, client):  # type: ignore[no-untyped-def]
    cloud = world["cloud"]
    sale = cloud.get("/sales")["items"][0]
    with edge["admin"].connect() as c:
        row = c.execute(text("SELECT to_jsonb(s)::text FROM sales s WHERE id = :i"), {"i": sale["id"]}).scalar()
    tampered = json.loads(row)
    tampered["grand_total"] = "1.00"
    forged_old = dict(tampered, notes="not what the cloud has")
    ev = {
        "event_id": str(uuid.uuid4()),
        "seq": 10**9,
        "txid": 10**9,
        "table": "sales",
        "op": "U",
        "pk": json.dumps({"id": sale["id"]}),
        "row": json.dumps(tampered),
        "old": json.dumps(forged_old),
    }
    out = client.post("/api/v1/sync/push", json={"events": [ev]}, headers=node_headers(world)).json()
    assert out["results"][0]["status"] == "conflict"
    assert cloud.get("/sales")["items"][0]["grand_total"] == sale["grand_total"]
    c = next(x for x in cloud.get("/sync/conflicts") if x["table"] == "sales")
    assert c["resolution"] is None and c["status"] == "open"  # needs a human; nothing was changed


def test_06_node_credentials_are_scoped(world, edge, client):  # type: ignore[no-untyped-def]
    bad = client.post("/api/v1/sync/push", json={"events": []}, headers=node_headers(world, "wrong-secret"))
    assert bad.status_code == 401
    other = make_business(client, "kirana", gst_status="unregistered")
    other_store = other.get("/stores")
    other_store_id = (other_store["items"] if isinstance(other_store, dict) else other_store)[0]["id"]
    with edge["admin"].connect() as c:
        row = json.loads(c.execute(text("SELECT to_jsonb(p)::text FROM products p LIMIT 1")).scalar())
    for patch, reason in (
        ({"org_id": other.org_id}, "another organisation"),
        ({"store_id": other_store_id}, "another store"),
    ):
        forged = {**row, "id": str(uuid.uuid4()), **patch}
        table = "products" if "org_id" in patch else "wastage_records"
        ev = {
            "event_id": str(uuid.uuid4()),
            "seq": 1,
            "txid": 1,
            "table": table,
            "op": "I",
            "pk": json.dumps({"id": forged["id"]}),
            "row": json.dumps(forged),
            "old": None,
        }
        res = client.post("/api/v1/sync/push", json={"events": [ev]}, headers=node_headers(world)).json()["results"][0]
        assert res["status"] == "rejected" and reason in res["message"]
    central = {
        "event_id": str(uuid.uuid4()),
        "seq": 2,
        "txid": 2,
        "table": "roles",
        "op": "I",
        "pk": json.dumps({"id": str(uuid.uuid4())}),
        "row": json.dumps({"org_id": world["cloud"].org_id}),
        "old": None,
    }
    res = client.post("/api/v1/sync/push", json={"events": [central]}, headers=node_headers(world)).json()
    assert res["results"][0]["status"] == "rejected" and "managed centrally" in res["results"][0]["message"]
    other.get("/sync/conflicts")  # other tenant sees none of this org's conflicts
    assert other.get("/sync/conflicts") == []


def test_07_local_status(world, edge):  # type: ignore[no-untyped-def]
    local = edge_login(edge, world)
    assert local.get("/sync/local-status")["pending"] > 0  # this login's audit entry (and earlier ones) waiting
    assert world["agent"].run_once()["ok"]
    st = local.get("/sync/local-status")
    assert st["role"] == "edge" and st["pending"] == 0 and st["sent"] > 0 and st["cursors"]["config"] > 0
    assert world["cloud"].get("/sync/local-status")["role"] == "cloud"


class CloudProcess:
    """The cloud API as a separate uvicorn process on a local port (same test database)."""

    def __init__(self) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--log-level",
            "warning",
        ]
        self.proc = subprocess.Popen(cmd, cwd=here, env=os.environ.copy())
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{self.url}/health/live", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        raise RuntimeError("cloud process did not start")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=15)


def test_08_real_disconnect_and_reconnect(world, edge):  # type: ignore[no-untyped-def]
    """Real HTTP, real process: the cloud goes away mid-business and comes back."""
    cloud_proc = CloudProcess()
    cloud_proc.start()
    try:
        with httpx.Client() as http:
            agent = SyncAgent(
                edge["db"], http, node_id=world["node"]["id"], secret=world["node"]["secret"], base_url=cloud_proc.url
            )
            assert agent.run_once()["ok"]
            cloud_proc.stop()  # connection refused from here on
            local = edge_login(edge, world)
            tea = world["tea"]["id"]
            before = float(stock_of(local, tea))
            bills = [sell(local, [{"product_id": tea, "qty": "1"}], [{"method": "cash", "amount": "125"}]) for _ in range(3)]
            assert float(stock_of(local, tea)) == before - 3  # the shop keeps billing
            down = agent.run_once()
            assert down["ok"] is False and "ConnectError" in down["error"], down
            cloud_proc.start()
            with edge["admin"].begin() as c:  # skip the backoff wait instead of sleeping through it
                c.execute(text("UPDATE sync_outbox SET next_attempt_at = now() WHERE status = 'pending'"))
            up = agent.run_once()
            assert up["ok"] and up["pending"] == 0, up
            again = agent.run_once()  # nothing left to send, nothing duplicated
            assert again["ok"] and again["sent"] == 0
    finally:
        cloud_proc.stop()
    cloud = world["cloud"]
    ids = [s["id"] for s in cloud.get("/sales", params={"limit": 200})["items"]]
    assert {b["id"] for b in bills} <= set(ids) and len(ids) == len(set(ids))
    assert float(stock_of(cloud, tea)) == before - 3


def test_09_plan_and_fssai_reach_the_local_server(world, edge, client, admin_engine):  # type: ignore[no-untyped-def]
    """Subscriptions (central) and FSSAI records (cfg) replicate, so a local server enforces the same plan and prints
    the FSSAI number on its bills without the cloud."""
    from tests.conftest import platform_user, uniq

    cloud = world["cloud"]
    admin = platform_user(client, admin_engine)
    code = uniq("edgeplan_").lower()
    admin.post(
        "/admin/plans",
        {
            "code": code,
            "name": "Edge plan",
            "limits": {"products": 2},
            "features": {"edge_server": True},
            "is_default": False,
        },
        expected=201,
    )
    admin.put(f"/admin/orgs/{cloud.org_id}/subscription", {"plan_code": code, "status": "active"})
    cloud.put(
        f"/compliance/fssai/{cloud.store_id}",
        {"status": "recorded", "licence_kind": "registration", "number": "20826010000777"},
    )
    assert world["agent"].run_once()["ok"]
    local = edge_login(edge, world)
    e = local.get("/billing/entitlements")
    assert e["source"] == "subscription" and e["plan_code"] == code and e["limits"]["products"] == 2
    r = local.post("/products", {"name": "One more", "selling_price": "5"}, expected=403)  # 2 exist already
    assert r["error"]["code"] == "plan_limit_reached"
    bill = sell(local, [{"product_id": world["tea"]["id"], "qty": "1"}], [{"method": "cash", "amount": "125"}])
    assert local.get(f"/sales/{bill['id']}/receipt")["fssai_number"] == "20826010000777"
    assert world["agent"].run_once()["ok"]


def test_10_push_rejected_as_too_large_is_split(world, edge):  # type: ignore[no-untyped-def]
    """The cloud caps a push's size (413). The agent halves its batch until the push fits, sends everything exactly
    once, and does not stall."""
    from app.sync.agent import DEFAULT_BATCH

    local, cloud, net, agent = edge_login(edge, world), world["cloud"], world["net"], world["agent"]
    before = len(cloud.get("/sales")["items"])
    for _ in range(3):
        sell(local, [{"product_id": world["tea"]["id"], "qty": "1"}], [{"method": "cash", "amount": "125"}])
    pushes: list[tuple[int, int]] = []
    real = net.request

    def one_transaction_per_push(method: str, url: str, **kw: Any) -> httpx.Response:
        if url.endswith("/sync/push"):
            txids = len({e["txid"] for e in kw["json"]["events"]})
            pushes.append((txids, 413 if txids > 1 else 200))
            if txids > 1:
                return httpx.Response(413, json={"detail": "Request body too large"})
        return real(method, url, **kw)

    net.request = one_transaction_per_push
    try:
        r = agent.run_once()
    finally:
        del net.request
    assert r["ok"], r
    assert outbox(edge, "SELECT status, count(*) FROM sync_outbox WHERE status <> 'sent' GROUP BY status") == {}
    # first refused, then split down to one local transaction per push (the bills plus the edge login's session)
    assert pushes[0][1] == 413 and all(n == 1 for n, status in pushes if status == 200)
    assert sum(1 for _, status in pushes if status == 200) >= 3
    assert len(cloud.get("/sales")["items"]) == before + 3
    agent.batch = DEFAULT_BATCH


@pytest.mark.perf
def test_11_sync_throughput(world, edge):  # type: ignore[no-untyped-def]
    """Measurement: bills made offline on the local server, then drained to the cloud by one agent run."""
    local, net, agent = edge_login(edge, world), world["net"], world["agent"]
    bills = int(os.environ.get("PERF_BILLS", "300"))
    ids = [world["biscuit"]["id"], world["tea"]["id"]]
    total = str(sum(float(local.get(f"/products/{pid}")["selling_price"]) for pid in ids))  # prices change in test_03
    net.down = True
    t0 = time.perf_counter()
    for i in range(bills):
        line = [{"product_id": pid, "qty": "1"} for pid in ids]
        sell(local, line, [{"method": "cash", "amount": total}], client_txn_id=f"perf-{uuid.uuid4()}-{i}")
    billing = time.perf_counter() - t0
    events = outbox(edge, "SELECT count(*), 0 FROM sync_outbox WHERE status = 'pending'")
    pending = next(iter(events))
    net.down = False
    with edge["admin"].begin() as c:
        c.execute(text("UPDATE sync_outbox SET next_attempt_at = now()"))
    t0 = time.perf_counter()
    r = agent.run_once()
    drain = time.perf_counter() - t0
    assert r["ok"] and r["sent"] == pending, r
    print(
        f"\nSYNC PERF: {bills} offline bills in {billing:.1f}s ({bills / billing:.0f}/s, local); "
        f"{pending} outbox events pushed + applied in {drain:.1f}s = {pending / drain:.0f} events/s, "
        f"{bills / drain:.0f} bills/s"
    )
