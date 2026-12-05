"""How a single store is charged for expenses that are not assigned to any store.

Two outlets and a warehouse. Today: store A sells 300.00, store B sells 100.00 (no GST, so net sales = bill value).
Expenses today: 1,000 shared rent, 50 for store A only.
  business total           1,050.00 whatever the setting
  equal (2 outlets)        A 500 + 50 = 550, B 500, warehouse 0   -> adds up to 1,050
  by_sales (3 : 1)         A 750 + 50 = 800, B 250, warehouse 0   -> adds up to 1,050
  none                     A 50, B 0
  full                     A 1,050, B 1,000
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import Api, add_member, make_business
from tests.helpers import product, sell_cash


@pytest.fixture(scope="module")
def chain(client) -> dict:
    api = make_business(client, "retail")
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    a = api.store_id
    b = api.post("/stores", {"name": "Branch B", "code": "B2"}, expected=201)["id"]
    wh = api.post("/stores", {"name": "Godown", "code": "WH", "kind": "warehouse"}, expected=201)["id"]
    item = product(api, "Item", "100", track_inventory=False)
    sell_cash(api, [{"product_id": item["id"], "qty": "3"}], "300.00")
    sell_cash(Api(api.c, api.token, api.org_id, b), [{"product_id": item["id"], "qty": "1"}], "100.00")
    cats = {c["code"]: c["id"] for c in api.get("/expenses/categories")}
    api.post("/expenses", {"category_id": cats["rent"], "amount": "1000", "expense_date": str(today)}, expected=201)
    api.post(
        "/expenses",
        {"category_id": cats["electricity"], "amount": "50", "expense_date": str(today), "store_id": a},
        expected=201,
    )
    return {"api": api, "a": a, "b": b, "wh": wh, "q": f"start={today}&end={today}&compare=false"}


def pnl(chain: dict, store: str | None = None) -> dict:
    return chain["api"].get(f"/analytics/pnl?{chain['q']}" + (f"&store_id={chain[store]}" if store else ""))


@pytest.mark.parametrize(
    "method,a,b,wh",
    [
        ("equal", "550.00", "500.00", "0.00"),
        ("by_sales", "800.00", "250.00", "0.00"),
        ("none", "50.00", "0.00", "0.00"),
        ("full", "1050.00", "1000.00", "1000.00"),
    ],
)
def test_each_method_by_hand(chain, method, a, b, wh):
    chain["api"].put("/analytics/settings", {"shared_expenses": method})
    assert pnl(chain)["fixed_expenses"] == "1050.00"  # the business total never changes
    got = {s: pnl(chain, s) for s in ("a", "b", "wh")}
    assert [got[s]["fixed_expenses"] for s in ("a", "b", "wh")] == [a, b, wh]
    assert got["b"]["shared_expenses"]["total"] == "1000.00" and got["b"]["shared_expenses"]["method"] == method
    assert any("Shared expenses" in d and "1000.00" in d for d in got["b"]["disclosures"])
    assert not any("Shared expenses" in d for d in pnl(chain)["disclosures"])


def test_default_permissions_and_validation(chain, client):
    fresh = make_business(client, "retail")
    assert fresh.get("/analytics/settings") == {"shared_expenses": "equal"}
    api: Api = chain["api"]
    api.put("/analytics/settings", {"shared_expenses": "half"}, expected=422)
    manager = add_member(api, "store_manager")
    manager.put("/analytics/settings", {"shared_expenses": "none"}, expected=403)


def test_one_store_business_carries_everything(client):
    api = make_business(client, "retail")
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    rent = next(c["id"] for c in api.get("/expenses/categories") if c["code"] == "rent")
    api.post("/expenses", {"category_id": rent, "amount": "700", "expense_date": str(today)}, expected=201)
    api.put("/analytics/settings", {"shared_expenses": "none"})  # "none" cannot hide rent from an only store
    p = api.get(f"/analytics/pnl?start={today}&end={today}&store_id={api.store_id}&compare=false")
    assert p["fixed_expenses"] == "700.00" and p["shared_expenses"]["applies"] is False
