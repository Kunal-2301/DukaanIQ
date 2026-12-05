"""End-to-end intelligence through the API on a small shop with 60 days of (test) sales history."""

from __future__ import annotations

import datetime as dt
import uuid
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import Api, add_member, make_business
from tests.helpers import product, sell, supplier

IST = ZoneInfo("Asia/Kolkata")
DAYS = 60


@pytest.fixture(scope="module")
def shop(client) -> dict:
    api = make_business(client, "kirana", gst_status="unregistered", planning_info={"expected_daily_sales": 1500})
    tea = product(api, "Tea 250g", "120")
    biscuit = product(api, "Biscuit", "30")
    milk = product(api, "Milk 500ml", "30", shelf_life_days=3)
    sup = supplier(api, "Dairy")
    api.put(
        f"/suppliers/{sup['id']}/catalogue",
        {
            "product_id": milk["id"],
            "purchase_unit_code": "pcs",
            "units_per_purchase_unit": "1",
            "price": "24",
            "moq": "10",
            "lead_time_days": 1,
            "is_preferred": True,
        },
    )
    api.put(
        f"/suppliers/{sup['id']}/catalogue",
        {
            "product_id": tea["id"],
            "purchase_unit_code": "pcs",
            "units_per_purchase_unit": "1",
            "price": "90",
            "lead_time_days": 2,
            "is_preferred": True,
        },
    )
    api.post(
        "/inventory/opening",
        {
            "items": [
                {"product_id": tea["id"], "qty": "400", "unit_cost": "90"},
                {"product_id": biscuit["id"], "qty": "300", "unit_cost": "20"},
                {"product_id": milk["id"], "qty": "700", "unit_cost": "24"},
            ]
        },
        expected=201,
    )
    today = dt.datetime.now(IST).date()
    wed_start, wed_end = today - dt.timedelta(days=40), today - dt.timedelta(days=30)
    api.post(
        "/events",
        {
            "name": "Local wedding season",
            "event_type": "wedding_season",
            "start_date": str(wed_start),
            "end_date": str(wed_end),
            "intensity": 2,
        },
        expected=201,
    )
    milk_sold = 0
    for i in range(DAYS, 0, -1):
        day = today - dt.timedelta(days=i)
        at = lambda h, day=day: dt.datetime.combine(day, dt.time(h), IST).isoformat()  # noqa: E731
        milk_qty = 12 if day.weekday() >= 5 else 8
        milk_sold += milk_qty
        sell(
            api,
            [{"product_id": milk["id"], "qty": str(milk_qty)}],
            [{"method": "cash", "amount": str(30 * milk_qty)}],
            sold_at=at(8),
            origin="device_offline",
        )
        sell(
            api,
            [{"product_id": tea["id"], "qty": "1"}, {"product_id": biscuit["id"], "qty": "2"}],
            [{"method": "upi", "amount": "180"}],
            sold_at=at(11),
            origin="device_offline",
        )
        if i % 3:
            sell(
                api,
                [{"product_id": tea["id"], "qty": "1"}],
                [{"method": "cash", "amount": "120"}],
                sold_at=at(18),
                origin="device_offline",
            )
    return {
        "api": api,
        "tea": tea,
        "biscuit": biscuit,
        "milk": milk,
        "supplier": sup,
        "today": today,
        "milk_sold": milk_sold,
    }


def test_forecast_run_end_to_end(shop):
    api: Api = shop["api"]
    run = api.post("/intelligence/forecasts", {"horizon_days": 14, "wait": True}, expected=202)
    assert run["status"] == "completed", run
    assert run["data_sufficiency"] == "sufficient" and run["history_days"] == DAYS and run["data_source"] == "real"
    latest = api.get("/intelligence/forecasts/latest")
    assert latest["run"]["id"] == run["id"] and len(latest["series"]["net_sales"]) == 14
    first = latest["series"]["net_sales"][0]
    assert first["date"] == str(shop["today"]) and float(first["predicted"]) > 0
    prods = {p["name"]: p for p in api.get(f"/intelligence/forecasts/{run['id']}/products?days=7")["items"]}
    assert set(prods) == {"Tea 250g", "Biscuit", "Milk 500ml"}
    assert 50 < float(prods["Milk 500ml"]["qty"]) < 80  # ~ 5x8 + 2x12 = 64 per week
    ev = api.get(f"/intelligence/forecasts/{run['id']}/evaluations")
    scopes = {e["scope"] for e in ev["items"]}
    assert {"product_qty/h7", "revenue/h7"} <= scopes
    for sc in scopes:
        assert sum(1 for e in ev["items"] if e["scope"] == sc and e["selected"]) == 1
    assert all(e["folds"] >= 1 for e in ev["items"])
    feats = api.get(f"/intelligence/forecasts/{run['id']}/features")["items"]
    assert any(f["feature"] == "event:wedding_season" for f in feats)
    models = api.get("/intelligence/models")
    assert models and all(m["status"] in ("active", "retired") for m in models)
    hourly = api.get(f"/intelligence/forecasts/{run['id']}/hourly?day={shop['today']}")
    assert {r["hour"] for r in hourly["items"]} == {8, 11, 18}
    cats = api.get(f"/intelligence/forecasts/{run['id']}/categories?days=7")
    assert cats and float(cats[0]["value_at_current_prices"]) > 0


def test_basket_replenishment_pricing(shop):
    api: Api = shop["api"]
    rules = api.get("/intelligence/basket?min_count=5")["rules"]
    pair = next(r for r in rules if set(r["antecedent_names"] + r["consequent_names"]) == {"Tea 250g", "Biscuit"})
    assert pair["lift"] > 1 and pair["combined_unit_margin"] is not None

    rep = api.get("/intelligence/replenishment?include_ok=true")
    milk = next(i for i in rep["items"] if i["name"] == "Milk 500ml")
    # ~150 on hand; demand over 1 d lead + 7 d review is ~75 + safety stock: no order needed yet
    assert (
        float(milk["on_hand"]) == 700 - shop["milk_sold"] and milk["suggested_qty"] == "0.0000" and milk["urgency"] == "ok"
    )
    assert milk["explanation"] and milk["lead_time_days"] == 1 and milk["supplier_name"].startswith("Dairy")
    assert rep["forecast_run_id"] is not None and "forecast" in milk["demand_method"]
    lead_review = float(milk["demand_lead_review"])
    assert 60 < lead_review < 90

    wi = api.post("/intelligence/pricing/what-if", {"product_id": shop["tea"]["id"], "new_price": "130"})
    assert wi["elasticity"]["status"] == "insufficient_evidence"  # price never changed
    assert [s["basis"] for s in wi["scenarios"]] == ["assumption"] * 4
    assert wi["unit_contribution_current"] == "30.00" and wi["unit_contribution_new"] == "40.00"
    assert wi["breakeven_volume_change_pct"] == "-25.00"  # 30/40 -> volume can fall 25%
    assert wi["is_estimate"] is True


def test_recommendations_lifecycle_and_approval(shop, client):
    api: Api = shop["api"]
    # make milk run low so a reorder is urgent
    api.post(
        "/inventory/adjustments",
        {
            "reason_code": "correction",
            "items": [{"product_id": shop["milk"]["id"], "qty_delta": str(-(float(_stock(api, shop["milk"]["id"])) - 5))}],
        },
        expected=201,
    )
    gen = api.post("/intelligence/recommendations/generate", {})
    assert not gen["errors"], gen
    assert gen["data_quality_score"] is not None
    recs = api.get("/intelligence/recommendations")["items"]
    reorder = next(r for r in recs if r["kind"] == "reorder")
    assert "Milk" in reorder["explanation"] and reorder["proposal"]["lines"] and reorder["status"] == "new"
    assert all(r["explanation"] for r in recs)
    # regenerating does not duplicate open recommendations
    api.post("/intelligence/recommendations/generate", {})
    again = api.get("/intelligence/recommendations")["items"]
    assert sum(1 for r in again if r["kind"] == "reorder") == 1
    # cashier cannot act on recommendations
    cashier = add_member(api, "cashier")
    cashier.post(f"/intelligence/recommendations/{reorder['id']}/apply", {}, expected=403)
    viewed = api.get(f"/intelligence/recommendations/{reorder['id']}")
    assert viewed["status"] == "viewed"
    applied = api.post(f"/intelligence/recommendations/{reorder['id']}/apply", {})
    assert applied["status"] == "applied" and applied["applied_ref"]["status"] == "draft"  # PO is only a draft
    po = api.get(f"/procurement/orders/{applied['applied_ref']['purchase_order_id']}")
    assert po["status"] == "draft" and po["source"] == "recommendation"
    api.post(f"/intelligence/recommendations/{reorder['id']}/apply", {}, expected=409)
    centre = api.get("/intelligence/action-centre")
    assert "sections" in centre and centre["note"].startswith("Every item explains")
    other = [r for r in again if r["kind"] != "reorder" and r["status"] == "new"]
    if other:
        rej = api.post(f"/intelligence/recommendations/{other[0]['id']}/reject", {"reason": "not_relevant"})
        assert rej["status"] == "rejected"
        api.post("/intelligence/recommendations/generate", {})
        ids = [
            r["id"]
            for r in api.get("/intelligence/recommendations?status=new")["items"]
            if r["kind"] == other[0]["kind"] and r["title"] == other[0]["title"]
        ]
        assert ids == []  # rejected suggestions are not re-raised during the cooldown


def test_data_quality_and_isolation(shop, client):
    api: Api = shop["api"]
    dq = api.get("/intelligence/data-quality")
    codes = {c["code"]: c for c in dq["checks"]}
    assert {"duplicate_bills", "missing_purchase_costs", "negative_stock", "stock_reconciliation"} <= set(codes)
    assert codes["stock_reconciliation"]["status"] == "pass" and 0 <= dq["score"] <= 100
    run_id = api.get("/intelligence/forecasts")[0]["id"]
    other = make_business(client, "kirana", gst_status="unregistered")
    other.get(f"/intelligence/forecasts/{run_id}/evaluations", expected=404)
    assert other.get("/intelligence/recommendations")["total"] == 0
    cold = other.post("/intelligence/forecasts", {"horizon_days": 7, "wait": True}, expected=202)
    assert cold["status"] == "completed" and cold["data_sufficiency"] == "cold_start"


def _stock(api: Api, pid: str) -> str:
    return next(r["qty_on_hand"] for r in api.get("/inventory/stock")["items"] if r["product_id"] == pid)


def test_duplicate_bills_need_the_same_items_total_and_payment(client):
    api = make_business(client, "qsr", gst_status="unregistered")
    momos = api.post("/products", {"name": "Veg Momos", "selling_price": "99"}, expected=201)
    burger = api.post("/products", {"name": "Veg Burger", "selling_price": "99"}, expected=201)
    t0 = dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)

    def bill(n: int, product: dict, method: str, seconds: int) -> str:
        sale = api.post(
            "/sales",
            {
                "client_txn_id": f"dup-check-{n}-{uuid.uuid4().hex[:8]}",
                "sold_at": (t0 + dt.timedelta(seconds=seconds)).isoformat(),
                "lines": [{"product_id": product["id"], "qty": "1"}],
                "payments": [{"method": method, "amount": "99"}],
            },
            expected=201,
        )
        return sale["bill_number"]

    first = bill(1, momos, "upi", 0)
    second = bill(2, momos, "upi", 30)  # entered twice
    bill(3, burger, "upi", 45)  # another customer, same amount, different item
    bill(4, momos, "cash", 60)  # another customer, same order, paid differently
    checks = {c["code"]: c for c in api.post("/intelligence/data-quality/run", {})["checks"]}
    dup = checks["duplicate_bills"]
    assert dup["status"] == "warn" and dup["count"] == 1, dup
    assert {dup["examples"][0]["bill_a"], dup["examples"][0]["bill_b"]} == {first, second}


def test_saved_purchasing_budget_limits_the_reorder_plan(shop):
    api: Api = shop["api"]
    assert api.get("/budgets") == []
    api.put("/budgets", {"kind": "purchasing_weekly", "amount": "1"})
    rep = api.get("/intelligence/replenishment?include_ok=true")
    assert rep["budget"] == "1.00" and rep["budget_source"] == "purchasing_weekly"
    costly = [i for i in rep["items"] if i["est_cost"] is not None and float(i["est_cost"]) > 1]
    assert all(i["budget_status"] == "deferred_budget" for i in costly)
    # an explicit budget wins; the saved one can be switched off
    assert api.get("/intelligence/replenishment?budget=500")["budget_source"] == "given"
    off = api.get("/intelligence/replenishment?use_saved_budget=false")
    assert off["budget"] is None and off["budget_source"] is None
    # the branch's own budget beats the business-wide one; monthly is scaled to the 7-day review period
    api.put("/budgets", {"kind": "purchasing_monthly", "amount": "3000", "store_id": api.store_id})
    rep = api.get("/intelligence/replenishment")
    assert rep["budget"] == "700.00" and rep["budget_source"] == "purchasing_monthly"
    saved = api.get("/budgets")
    assert sorted(b["kind"] for b in saved) == ["purchasing_monthly", "purchasing_weekly"]
    for b in saved:
        api.delete(f"/budgets/{b['id']}")
    assert api.get("/budgets") == [] and api.get("/intelligence/replenishment")["budget"] is None
