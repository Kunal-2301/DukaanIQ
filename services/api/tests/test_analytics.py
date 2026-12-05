"""Phase 4: financial analytics validated against hand-calculated figures.

Scenario (GST-regular retail shop, prices include 18% GST):
  Shirt  price 118.00 (taxable 100.00), opening stock 10 @ 60.00
  Belt   price  59.00 (taxable  50.00), opening stock 10 @ 30.00
  D  (today-3) 10:00  bill 1: 2 x Shirt                         = 236.00  taxable 200.00  COGS 120.00
  D  (today-3) 15:00  bill 2: 1 x Shirt (disc 11.80) + 1 x Belt  = 165.20 -> 165.00 after round-off (-0.20)
                                                                     taxable 140.00  COGS  90.00
  D2 (today-2) 12:00  bill 3: 3 x Belt                          = 177.00  taxable 150.00  COGS  90.00
  D2 (today-2) 13:00  bill 4: 1 x Shirt                         = 118.00  -> voided (excluded)
  today: return 1 Shirt from bill 1 (restocked): taxable 100.00, tax 18.00, cost reversal 60.00
  today: wastage 1 Belt @ 30.00
  expenses: rent 30,000 for 30 days ending today (fixed, 1,000/day), delivery commission 1,180 incl. 180 GST
            on D (variable; GST excluded as ITC), electricity 500 on D2 (fixed), one voided expense (ignored)

Window today-3 .. today (4 days):
  gross sales 578.00 (round-off -0.20 reported separately), discounts 11.80
  net sales 490 - 100 = 390.00, GST 88.20 - 18 = 70.20
  COGS 300 - 60 = 240.00, gross profit 150.00 (38.46%), wastage 30.00, variable 1,000.00
  contribution 150 - 30 - 1000 = -880.00, fixed 4,000 + 500 = 4,500.00, net operating profit -5,380.00
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
from zoneinfo import ZoneInfo

import pytest
from openpyxl import load_workbook

from tests.conftest import Api, add_member, make_business
from tests.helpers import product, sell, sell_cash

IST = ZoneInfo("Asia/Kolkata")


def at(day: dt.date, hour: int) -> str:
    return dt.datetime.combine(day, dt.time(hour), IST).isoformat()


@pytest.fixture(scope="module")
def shop(client) -> dict:
    api = make_business(client, "retail", gst_status="regular", gstin="07AAACS1234A1Z5")
    today = dt.datetime.now(IST).date()
    d, d2 = today - dt.timedelta(days=3), today - dt.timedelta(days=2)
    shirt = product(api, "Shirt", "118", tax_rate_code="GST_18")
    belt = product(api, "Belt", "59", tax_rate_code="GST_18")
    api.post(
        "/inventory/opening",
        {
            "items": [
                {"product_id": shirt["id"], "qty": "10", "unit_cost": "60"},
                {"product_id": belt["id"], "qty": "10", "unit_cost": "30"},
            ]
        },
        expected=201,
    )
    cash = lambda amt: [{"method": "cash", "amount": amt}]  # noqa: E731
    b1 = sell(api, [{"product_id": shirt["id"], "qty": "2"}], cash("236.00"), sold_at=at(d, 10))
    b2 = sell(
        api,
        [{"product_id": shirt["id"], "qty": "1", "discount_amount": "11.80"}, {"product_id": belt["id"], "qty": "1"}],
        cash("165.00"),
        sold_at=at(d, 15),
        customer_phone="9876543210",
        customer_name="Asha",
    )
    b3 = sell(api, [{"product_id": belt["id"], "qty": "3"}], cash("177.00"), sold_at=at(d2, 12), customer_phone="9876543210")
    b4 = sell(api, [{"product_id": shirt["id"], "qty": "1"}], cash("118.00"), sold_at=at(d2, 13))
    assert (b1["taxable_value"], b2["taxable_value"], b3["taxable_value"]) == ("200.00", "140.00", "150.00")
    api.post(f"/sales/{b4['id']}/void", {"reason": "Entered twice"})
    api.post(
        f"/sales/{b1['id']}/returns",
        {
            "client_txn_id": f"ret-{uuid.uuid4()}",
            "reason": "Wrong size",
            "restock": True,
            "lines": [{"sale_item_id": b1["items"][0]["id"], "qty": "1"}],
        },
        expected=201,
    )
    api.post("/inventory/wastage", {"product_id": belt["id"], "qty": "1", "reason": "damaged"}, expected=201)
    cats = {c["code"]: c["id"] for c in api.get("/expenses/categories")}
    api.post(
        "/expenses",
        {
            "category_id": cats["rent"],
            "amount": "30000",
            "expense_date": str(today),
            "period_start": str(today - dt.timedelta(days=29)),
            "period_end": str(today),
        },
        expected=201,
    )
    api.post(
        "/expenses",
        {"category_id": cats["delivery_commission"], "amount": "1180", "tax_amount": "180", "expense_date": str(d)},
        expected=201,
    )
    api.post("/expenses", {"category_id": cats["electricity"], "amount": "500", "expense_date": str(d2)}, expected=201)
    void_me = api.post("/expenses", {"category_id": cats["other"], "amount": "999", "expense_date": str(d2)}, expected=201)
    api.post(f"/expenses/{void_me['id']}/void", {"reason": "duplicate"})
    return {"api": api, "today": today, "d": d, "d2": d2, "shirt": shirt, "belt": belt, "q": f"start={d}&end={today}"}


def test_pnl_matches_hand_calculation(shop):
    api: Api = shop["api"]
    p = api.get(f"/analytics/pnl?{shop['q']}")
    expected = {
        "bills": 3,
        "gross_sales_incl_tax": "578.00",
        "round_off": "-0.20",
        "gross_amount_before_discount": "590.00",
        "discounts": "11.80",
        "returns": "100.00",
        "refunds_paid": "118.00",
        "net_sales": "390.00",
        "tax_collected": "70.20",
        "cogs": "240.00",
        "gross_profit": "150.00",
        "gross_margin_pct": "38.46",
        "wastage": "30.00",
        "variable_expenses": "1000.00",
        "contribution_margin": "-880.00",
        "fixed_expenses": "4500.00",
        "net_operating_profit": "-5380.00",
        "avg_bill_value": "192.67",
    }
    assert {k: p[k] for k in expected} == expected
    assert p["period"]["days"] == 4 and p["is_estimate"] is False
    exp = {e["code"]: e["amount"] for e in p["expenses_by_category"]}
    assert exp == {"rent": "4000.00", "delivery_commission": "1000.00", "electricity": "500.00"}
    assert any("not included" in d for d in p["disclosures"])  # never presents gross profit as net profit
    assert p["previous_period"]["net_sales"] == "0.00" and p["change_pct"]["net_sales"] is None


def test_product_category_and_series(shop):
    api: Api = shop["api"]
    items = {r["name"]: r for r in api.get(f"/analytics/products?{shop['q']}")["items"]}
    assert (
        items["Shirt"]["qty"],
        items["Shirt"]["net_sales"],
        items["Shirt"]["cogs"],
        items["Shirt"]["gross_profit"],
        items["Shirt"]["margin_pct"],
    ) == ("2.0000", "190.00", "120.00", "70.00", "36.84")
    assert (
        items["Belt"]["qty"],
        items["Belt"]["net_sales"],
        items["Belt"]["gross_profit"],
        items["Belt"]["margin_pct"],
    ) == ("4.0000", "200.00", "80.00", "40.00")
    assert items["Shirt"]["discounts"] == "11.80"
    assert items["Belt"]["profit_share_pct"] == "53.33"
    cats = api.get(f"/analytics/categories?{shop['q']}")["items"]
    assert sum(float(c["net_sales"]) for c in cats) == pytest.approx(390.00)

    series = api.get(f"/analytics/sales/series?{shop['q']}&granularity=day")["items"]
    assert [s["bucket"] for s in series] == [str(shop["d"] + dt.timedelta(days=i)) for i in range(4)]
    by_day = {s["bucket"]: s for s in series}
    assert by_day[str(shop["d"])]["bills"] == 2 and by_day[str(shop["d"])]["net_sales"] == "340.00"
    assert by_day[str(shop["d2"])]["bills"] == 1 and by_day[str(shop["d2"])]["gross_profit"] == "60.00"
    assert by_day[str(shop["today"])]["bills"] == 0

    pattern = api.get(f"/analytics/sales/hourly-pattern?{shop['q']}")["items"]
    assert {(r["hour"], r["avg_bills"]) for r in pattern} == {(10, "1.00"), (15, "1.00"), (12, "1.00")}

    pay = api.get(f"/analytics/sales/payments?{shop['q']}")["items"]
    assert pay == [{"method": "cash", "verification_status": "recorded", "count": 3, "amount": "578.00"}]

    disc = api.get(f"/analytics/sales/discounts?{shop['q']}")
    assert (disc["discount_total"], disc["discount_pct_of_gross"], disc["discounted_bills"]) == ("11.80", "2.00", 1)

    rc = api.get(f"/analytics/sales/returns?{shop['q']}")
    assert (rc["voided_bills"], rc["voided_value"], rc["returns"], rc["returned_value"]) == (1, "118.00", 1, "118.00")
    assert rc["reasons"] == [{"reason": "Wrong size", "count": 1}]


def test_inventory_and_customer_analytics(shop):
    api: Api = shop["api"]
    inv = api.get(f"/analytics/inventory?{shop['q']}")
    # Shirt 10-2-1+1 (return) = 8 @ 60 = 480 (void restored its unit); Belt 10-1-3-1 = 5 @ 30 = 150
    assert inv["stock_value"] == "630.00" and inv["wastage_value"] == "30.00"
    assert inv["annualised_turnover"] == "34.76"  # 240 / 630 * 365 / 4
    cust = api.get(f"/analytics/customers?{shop['q']}")
    assert (cust["bills"], cust["bills_with_customer"], cust["unique_customers"], cust["repeat_customers"]) == (3, 2, 1, 1)
    assert cust["customer_capture_pct"] == "66.67" and cust["top_customers"][0]["spent"] == "342.00"
    assert sum(m["new_customers"] for m in cust["retention"]) == 1


def test_overview_and_financial_year(shop):
    api: Api = shop["api"]
    ov = api.get(f"/analytics/overview?on={shop['today']}")
    assert ov["last_7_days"]["net_sales"] == "390.00" and ov["last_7_days"]["bills"] == 3
    assert ov["today"]["bills"] == 0 and ov["today"]["net_sales"] == "-100.00"  # today's return only
    assert "estimate" in ov["estimated_operating_profit_note"]
    today = shop["today"]
    fy_start = today.year if today.month >= 4 else today.year - 1
    p = api.get(f"/analytics/pnl?fy={fy_start}&compare=false")
    assert p["period"]["start"] == f"{fy_start}-04-01" and p["period"]["end"] == f"{fy_start + 1}-03-31"
    assert p["net_sales"] == "390.00"


def test_analytics_permissions_and_isolation(shop, client):
    api: Api = shop["api"]
    manager = add_member(api, "store_manager")
    ov = manager.get("/analytics/overview")
    assert ov["profit_hidden"] is True and "gross_profit" not in ov["today"]
    manager.get(f"/analytics/pnl?{shop['q']}", expected=403)
    series = manager.get(f"/analytics/sales/series?{shop['q']}")["items"]
    assert "cogs" not in series[0]
    cashier = add_member(api, "cashier")
    cashier.get("/analytics/overview", expected=403)
    cashier.get("/reports/profitability?format=csv", expected=403)
    other = make_business(client, "retail")
    assert other.get(f"/analytics/pnl?{shop['q']}")["bills"] == 0
    other.get(f"/analytics/pnl?store_id={api.store_id}", expected=404)  # cannot target another tenant's store
    api.get("/analytics/pnl?start=2026-01-10&end=2026-01-01", expected=422)


def _download(api: Api, path: str) -> bytes:
    r = api.c.get(f"/api/v1{path}", headers=api.headers())
    assert r.status_code == 200, r.text
    return r.content


def test_report_exports(shop):
    api: Api = shop["api"]
    raw = _download(api, f"/reports/profitability?format=csv&{shop['q']}").decode("utf-8-sig")
    rows = {r[0]: r[1] for r in csv.reader(io.StringIO(raw)) if len(r) == 2}
    assert rows["Net sales (excl. GST)"] == "390.00" and rows["Net operating profit"] == "-5380.00"

    raw = _download(api, f"/reports/sales-daily?format=csv&{shop['q']}").decode("utf-8-sig")
    lines = list(csv.reader(io.StringIO(raw)))
    assert lines[0][0] == "Period" and lines[-1][0] == "Total" and lines[-1][4] == "490.00"

    wb = load_workbook(io.BytesIO(_download(api, f"/reports/products?format=xlsx&{shop['q']}")))
    ws = wb.active
    header = [c.value for c in ws[5]]
    assert header[:4] == ["Product", "Category", "Qty", "Net sales"]
    names = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=4).value for r in range(6, ws.max_row + 1)}
    assert names["Belt"] == 200.0 and names["Total"] == 390.0

    pdf = _download(api, f"/reports/expenses?format=pdf&{shop['q']}")
    assert pdf.startswith(b"%PDF")
    raw = _download(api, f"/reports/expenses?format=csv&{shop['q']}").decode("utf-8-sig")
    total = list(csv.reader(io.StringIO(raw)))[-1]
    assert total[0] == "Total" and total[3] == "31680.00"  # voided 999 excluded

    for kind in ("sales-weekly", "sales-monthly", "categories", "inventory", "wastage", "purchases", "supplier-comparison"):
        assert _download(api, f"/reports/{kind}?format=csv&{shop['q']}")
    api.get("/reports/unknown?format=csv", expected=422)
    cat = {c["kind"]: c["allowed"] for c in api.get("/reports")}
    assert cat["profitability"] is True


def test_csv_formula_injection_is_neutralised():
    from app.reports.export import Column, Report, to_csv

    out = to_csv(
        Report("t", [Column("a", "A"), Column("b", "B", True)], [{"a": '=HYPERLINK("http://x")', "b": "-5.00"}])
    ).decode("utf-8-sig")
    row = list(csv.reader(io.StringIO(out)))[1]
    assert row == ['\'=HYPERLINK("http://x")', "-5.00"]


def test_overview_compares_a_running_day_with_the_same_hours(client):
    """While today is running, it is compared with the same hours of last week's day, not the whole day."""
    api = make_business(client, "retail", gst_status="unregistered")
    item = product(api, "Cap", "100", track_inventory=False)
    now = dt.datetime.now(IST)
    week_ago = now - dt.timedelta(days=7)
    early, late = week_ago - dt.timedelta(minutes=30), week_ago + dt.timedelta(minutes=30)
    if early.date() != week_ago.date() or late.date() != week_ago.date():
        pytest.skip("too close to midnight to place a bill on either side of this time of day")
    for t in (early, late):
        sell_cash(api, [{"product_id": item["id"], "qty": "1"}], "100.00", sold_at=t.isoformat(), origin="device_offline")
    ov = api.get("/analytics/overview")
    assert ov["compared_until"] is not None
    assert ov["same_day_last_week"]["bills"] == 1  # the later bill is after this time of day
    assert ov["previous_7_days"]["bills"] == 1
    assert any("like for like" in d for d in ov["disclosures"])
    # a finished day compares whole days
    past = api.get(f"/analytics/overview?on={(now - dt.timedelta(days=1)).date()}")
    assert past["compared_until"] is None
    whole = api.get(f"/analytics/pnl?start={week_ago.date()}&end={week_ago.date()}&compare=false")
    assert whole["bills"] == 2
