"""Shared builders for operational tests."""

from __future__ import annotations

import uuid
from typing import Any

from tests.conftest import Api, uniq


def product(api: Api, name: str, price: str = "0", **kw: Any) -> dict:
    return api.post("/products", {"name": name, "selling_price": price, "sku": kw.pop("sku", uniq("SKU")), **kw},
                    expected=201)


def supplier(api: Api, name: str = "Supplier", **kw: Any) -> dict:
    return api.post("/suppliers", {"name": f"{name} {uniq()}", "lead_time_days": 2, **kw}, expected=201)


def grn(api: Api, supplier_id: str, items: list[dict], **kw: Any) -> dict:
    return api.post("/procurement/grns", {"supplier_id": supplier_id, "items": items, **kw}, expected=201)


def sell(api: Api, lines: list[dict], payments: list[dict] | None = None, expected: int = 201, **kw: Any) -> dict:
    body = {"client_txn_id": kw.pop("client_txn_id", f"txn-{uuid.uuid4()}"), "lines": lines, **kw}
    if payments is None:
        # pay exactly the total: first price the bill with a probe on a throwaway id is not possible, so callers
        # that don't know the total use `sell_cash`.
        raise ValueError("payments required")
    body["payments"] = payments
    return api.post("/sales", body, expected=expected)


def sell_cash(api: Api, lines: list[dict], total: str, **kw: Any) -> dict:
    return sell(api, lines, [{"method": "cash", "amount": total}], **kw)


def stock_of(api: Api, product_id: str) -> str:
    rows = api.get("/inventory/stock")["items"]
    return next(r["qty_on_hand"] for r in rows if r["product_id"] == product_id)
