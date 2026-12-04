"""End-to-end check of a packaged local business server against a cloud API (both running as containers).

  python smoke_test.py prepare --cloud http://localhost:8001 --env-out .env   # business + node, writes edge .env
  docker compose up -d --build                                                  # start the local server
  python smoke_test.py verify --cloud http://localhost:8001 --edge http://localhost:8100 --state .smoke.json \\
      --stop-cloud "docker compose -f ../../docker-compose.yml stop api" \\
      --start-cloud "docker compose -f ../../docker-compose.yml start api"

`verify` logs in on the local server with the cloud owner's credentials (replicated users), bills there, takes the
cloud down, bills again (POS retry included), brings the cloud back and checks every bill arrived exactly once.
Uses synthetic data only. Needs httpx (any Python with httpx; the API's uv environment has it).
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
import time
import uuid

import httpx

PASSWORD = "Smoke-Passw0rd!"  # noqa: S105 - synthetic test account on a throwaway business


class Api:
    def __init__(self, base: str, token: str = "", org: str = "", store: str = ""):
        self.base, self.token, self.org, self.store = base.rstrip("/") + "/api/v1", token, org, store
        self.c = httpx.Client(timeout=30)

    def call(self, method: str, path: str, body: dict | None = None, ok: tuple[int, ...] = (200, 201)) -> dict:
        h = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if self.org:
            h |= {"X-Org-Id": self.org, "X-Store-Id": self.store}
        r = self.c.request(method, self.base + path, json=body, headers=h)
        if r.status_code not in ok:
            raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json()


def prepare(a: argparse.Namespace) -> None:
    cloud = Api(a.cloud)
    email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
    tok = cloud.call("POST", "/auth/register", {"full_name": "Smoke Test (synthetic)", "email": email, "password": PASSWORD})
    cloud.token = tok["access_token"]
    biz = cloud.call(
        "POST",
        "/orgs",
        {
            "name": f"[DEMO] Smoke Kirana {email[6:14]}",
            "business_type": "kirana",
            "state": "Delhi",
            "state_code": "07",
            "city": "New Delhi",
            "pincode": "110001",
            "gst_status": "unregistered",
        },
    )
    cloud.token, cloud.org, cloud.store = biz["access_token"], biz["org"]["id"], biz["store"]["id"]
    tea = cloud.call("POST", "/products", {"name": "Tea 250g", "selling_price": "120", "sku": f"TEA-{email[6:14]}"})
    cloud.call("POST", "/inventory/opening", {"items": [{"product_id": tea["id"], "qty": "50", "unit_cost": "90"}]})
    node = cloud.call("POST", "/sync/nodes", {"store_id": cloud.store, "name": "Smoke test counter PC"})
    env = {
        "POSTGRES_PASSWORD": secrets.token_urlsafe(18),
        "APP_DB_PASSWORD": secrets.token_urlsafe(18),
        "JWT_SECRET": secrets.token_urlsafe(48),
        "ENVIRONMENT": "production",
        "CLOUD_SYNC_URL": a.cloud_from_edge,
        "EDGE_NODE_ID": node["id"],
        "EDGE_NODE_SECRET": node["secret"],
        "SYNC_INTERVAL_SECONDS": "3",
        "EDGE_API_PORT": a.edge_port,
        "EDGE_BACKUP_DIR": a.backup_dir,
        "BACKUP_INTERVAL_SECONDS": "3600",
        "DUKAANIQ_VERSION": "local",
    }
    with open(a.env_out, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in env.items())
    with open(a.state, "w") as f:
        json.dump({"email": email, "org": cloud.org, "store": cloud.store, "tea": tea["id"], "cloud_token": cloud.token}, f)
    print(f"prepared business {cloud.org} and node {node['id']}; edge env -> {a.env_out}")


def wait(cond, what: str, seconds: int = 90):  # type: ignore[no-untyped-def]
    end = time.time() + seconds
    while time.time() < end:
        try:
            v = cond()
            if v:
                return v
        except (httpx.HTTPError, SystemExit):
            pass
        time.sleep(2)
    raise SystemExit(f"timed out waiting for {what}")


def verify(a: argparse.Namespace) -> None:
    with open(a.state) as f:
        st = json.load(f)
    edge = Api(a.edge)
    wait(lambda: edge.c.get(a.edge.rstrip("/") + "/health/ready").status_code == 200, "local server ready")
    login = wait(
        lambda: edge.call("POST", "/auth/login", {"email": st["email"], "password": PASSWORD}),
        "owner login on the local server (bootstrap replicates users)",
    )
    edge.token, edge.org, edge.store = login["access_token"], st["org"], st["store"]
    print("ok  local login with replicated cloud credentials")
    cloud = Api(a.cloud, st["cloud_token"], st["org"], st["store"])
    line = [{"product_id": st["tea"], "qty": "1"}]
    pay = [{"method": "cash", "amount": "120"}]
    s1 = edge.call("POST", "/sales", {"client_txn_id": f"smoke-{uuid.uuid4()}", "lines": line, "payments": pay})
    print("ok  bill on the local server:", s1["bill_no"] if "bill_no" in s1 else s1["id"])

    def cloud_ids() -> set[str]:
        return {s["id"] for s in cloud.call("GET", "/sales?limit=200")["items"]}

    wait(lambda: s1["id"] in cloud_ids(), "first bill to reach the cloud")
    print("ok  bill synchronised to the cloud")

    subprocess.run(a.stop_cloud, shell=True, check=True, capture_output=True)  # noqa: S602 - operator-supplied command
    print("..  cloud stopped (internet outage)")
    txn = f"smoke-{uuid.uuid4()}"
    offline = [edge.call("POST", "/sales", {"client_txn_id": txn, "lines": line, "payments": pay})]
    offline.append(edge.call("POST", "/sales", {"client_txn_id": txn, "lines": line, "payments": pay}))  # POS retry
    offline.append(edge.call("POST", "/sales", {"client_txn_id": f"smoke-{uuid.uuid4()}", "lines": line, "payments": pay}))
    assert offline[0]["id"] == offline[1]["id"], "POS retry created a second bill"
    status = edge.call("GET", "/sync/local-status")
    print(
        "ok  billing continued offline; local status:", {k: status.get(k) for k in ("pending", "last_sent_at", "last_error")}
    )
    subprocess.run(a.start_cloud, shell=True, check=True, capture_output=True)  # noqa: S602
    print("..  cloud back")
    wait(lambda: cloud.c.get(a.cloud.rstrip("/") + "/health/ready").status_code == 200, "cloud ready")
    expected = {s1["id"], offline[0]["id"], offline[2]["id"]}
    wait(lambda: expected <= cloud_ids(), "offline bills to reach the cloud", 120)
    sales = cloud.call("GET", "/sales?limit=200")["items"]
    assert len(sales) == 3 and {s["id"] for s in sales} == expected, f"cloud has {len(sales)} sales"
    stock = cloud.call("GET", "/inventory/stock")["items"]
    qty = next(r["qty_on_hand"] for r in stock if r["product_id"] == st["tea"])
    assert float(qty) == 47, f"cloud stock {qty}, expected 47"
    print("ok  all 3 bills on the cloud exactly once (retry deduplicated); cloud stock 50 -> 47")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("prepare")
    pr.add_argument("--cloud", required=True)
    pr.add_argument("--cloud-from-edge", default="http://host.docker.internal:8001")
    pr.add_argument("--env-out", default=".env")
    pr.add_argument("--state", default=".smoke.json")
    pr.add_argument("--edge-port", default="8100")
    pr.add_argument("--backup-dir", default="./backups")
    v = sub.add_parser("verify")
    v.add_argument("--cloud", required=True)
    v.add_argument("--edge", required=True)
    v.add_argument("--state", default=".smoke.json")
    v.add_argument("--stop-cloud", required=True)
    v.add_argument("--start-cloud", required=True)
    a = p.parse_args()
    {"prepare": prepare, "verify": verify}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
