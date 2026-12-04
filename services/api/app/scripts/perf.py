"""Performance check against a running API, over real HTTP.

    uv run python -m app.scripts.perf --base-url http://localhost:8000 [--sales 300] [--counters 4] [--json out.json]

Creates its own business, clearly named "[PERF] ..." (a new account each run), with products and opening stock,
then measures what counter staff and owners feel:
  * bill save (POST /api/v1/sales) one at a time, then from several counters at once on the same store (all bills
    lock the same stock rows, the worst case for contention)
  * barcode/SKU lookup (GET /api/v1/products/lookup), product search, the owner's dashboard (analytics overview)
Every bill is checked (201 and the right total), so a fast-but-failing server does not look good.
Do not point this at a production business: it writes real (labelled) data into the database it talks to.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import httpx

PASSWORD = "Perf-test-Passw0rd!"  # noqa: S105 - throwaway account created by this script
PRODUCTS = [("Rice 1kg", 64), ("Toor dal 500g", 92), ("Sugar 1kg", 46), ("Tea 250g", 120), ("Soap", 38)] * 4


@dataclass
class Series:
    name: str
    ms: list[float] = field(default_factory=list)
    errors: int = 0
    wall_s: float = 0.0

    def summary(self) -> dict[str, Any]:
        if not self.ms:
            return {"name": self.name, "n": 0, "errors": self.errors}
        q = statistics.quantiles(self.ms, n=100, method="inclusive") if len(self.ms) > 1 else [self.ms[0]] * 99
        return {
            "name": self.name,
            "n": len(self.ms),
            "errors": self.errors,
            "p50_ms": round(q[49], 1),
            "p95_ms": round(q[94], 1),
            "p99_ms": round(q[98], 1),
            "max_ms": round(max(self.ms), 1),
            "per_second": round(len(self.ms) / self.wall_s, 1) if self.wall_s else None,
        }


class Shop:
    def __init__(self, base_url: str):
        self.http = httpx.Client(base_url=base_url.rstrip("/") + "/api/v1", timeout=30)
        email = f"perf-{uuid.uuid4().hex[:10]}@example.com"
        r = self.http.post("/auth/register", json={"full_name": "Perf Runner", "email": email, "password": PASSWORD})
        r.raise_for_status()
        body = {
            "name": f"[PERF] Load test shop {email[5:15]}",
            "business_type": "kirana",
            "gst_status": "unregistered",
            "state": "Delhi",
            "state_code": "07",
            "city": "New Delhi",
            "pincode": "110001",
        }
        r = self.http.post("/orgs", json=body, headers={"Authorization": f"Bearer {r.json()['access_token']}"})
        r.raise_for_status()
        d = r.json()
        self.headers = {
            "Authorization": f"Bearer {d['access_token']}",
            "X-Org-Id": d["org"]["id"],
            "X-Store-Id": d["store"]["id"],
        }
        self.products: list[dict] = []
        for i, (name, price) in enumerate(PRODUCTS):
            r = self.http.post(
                "/products",
                json={"name": f"{name} #{i}", "selling_price": str(price), "sku": f"PERF{i:03d}{uuid.uuid4().hex[:4]}"},
                headers=self.headers,
            )
            r.raise_for_status()
            self.products.append(r.json())
        r = self.http.post(
            "/inventory/opening",
            json={"items": [{"product_id": p["id"], "qty": "100000", "unit_cost": "10"} for p in self.products]},
            headers=self.headers,
        )
        r.raise_for_status()


def bill(shop: Shop, client: httpx.Client, n: int) -> bool:
    picks = [shop.products[(n + k * 7) % len(shop.products)] for k in range(5)]  # a 5-line bill
    lines = [{"product_id": p["id"], "qty": str(1 + (n + k) % 3)} for k, p in enumerate(picks)]
    total = sum(int(float(p["selling_price"])) * (1 + (n + k) % 3) for k, p in enumerate(picks))
    r = client.post(
        "/sales",
        json={
            "client_txn_id": f"perf-{uuid.uuid4()}",
            "lines": lines,
            "payments": [{"method": "cash", "amount": str(total)}],
        },
        headers=shop.headers,
    )
    return r.status_code == 201 and float(r.json()["grand_total"]) == total


def timed(series: Series, fn: Callable[[], bool]) -> None:
    t = time.perf_counter()
    ok = False
    try:
        ok = fn()
    except httpx.HTTPError:
        ok = False
    series.ms.append((time.perf_counter() - t) * 1000)
    if not ok:
        series.errors += 1


def run(base_url: str, sales: int, counters: int) -> list[dict]:
    shop = Shop(base_url)
    http = shop.http
    out = []

    for _ in range(10):  # warm-up (connection pool, caches)
        bill(shop, http, 0)

    seq = Series("bill save, one counter")
    t0 = time.perf_counter()
    for i in range(sales):
        timed(seq, partial(bill, shop, http, i))
    seq.wall_s = time.perf_counter() - t0
    out.append(seq.summary())

    conc = Series(f"bill save, {counters} counters at once (same store)")
    lock = threading.Lock()

    def counter(c: int) -> None:
        with httpx.Client(base_url=str(http.base_url), timeout=30) as own:
            for i in range(sales // counters):
                s = Series("tmp")
                timed(s, partial(bill, shop, own, c * 100_000 + i))
                with lock:
                    conc.ms.extend(s.ms)
                    conc.errors += s.errors

    t0 = time.perf_counter()
    threads = [threading.Thread(target=counter, args=(c,)) for c in range(counters)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    conc.wall_s = time.perf_counter() - t0
    out.append(conc.summary())

    def get_ok(path: str, **params: Any) -> Callable[[], bool]:
        return lambda: http.get(path, params=params, headers=shop.headers).status_code == 200

    for name, fn, n in (
        ("barcode/SKU lookup", get_ok("/products/lookup", code=shop.products[3]["sku"]), 200),
        ("product search", get_ok("/products", q="dal", limit=20), 200),
        ("owner dashboard (analytics overview)", get_ok("/analytics/overview"), 30),
    ):
        s = Series(name)
        t0 = time.perf_counter()
        for _ in range(n):
            timed(s, fn)
        s.wall_s = time.perf_counter() - t0
        out.append(s.summary())
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--sales", type=int, default=300)
    ap.add_argument("--counters", type=int, default=4)
    ap.add_argument("--json", help="also write the results to this file")
    a = ap.parse_args(argv)
    results = run(a.base_url, a.sales, a.counters)
    width = max(len(r["name"]) for r in results)
    print(f"{'':{width}}  {'n':>5} {'err':>4} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7} {'per s':>7}")
    for r in results:
        print(
            f"{r['name']:{width}}  {r['n']:>5} {r['errors']:>4} {r.get('p50_ms', '-'):>7} {r.get('p95_ms', '-'):>7} "
            f"{r.get('p99_ms', '-'):>7} {r.get('max_ms', '-'):>7} {r.get('per_second') or '-':>7}"
        )
    if a.json:
        with open(a.json, "w") as f:
            json.dump(results, f, indent=2)
    return 1 if any(r["errors"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
