"""Forecast reports and the recommendation impact report, checked against hand-calculated figures.

Forecast runs and suggestions are written straight into the database (as the engine would), so every number in the
reports can be worked out by hand; sales go through the real API."""

from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.intelligence import recommendations as recs
from app.intelligence.models import ForecastPrediction, ForecastRun, Recommendation
from tests.conftest import Api, add_member, make_business
from tests.helpers import product, sell, supplier

IST = ZoneInfo("Asia/Kolkata")


def _download(api: Api, path: str) -> bytes:
    r = api.c.get(f"/api/v1{path}", headers=api.headers())
    assert r.status_code == 200, r.text
    return r.content


def _csv(api: Api, path: str) -> list[dict]:
    text = _download(api, path).decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def _notes(api: Api, path: str) -> list[str]:
    wb = load_workbook(io.BytesIO(_download(api, path.replace("format=csv", "format=xlsx"))))
    return [r[0] for r in wb["Notes"].iter_rows(values_only=True)]


def _at(day: dt.date, hour: int = 12) -> str:
    return dt.datetime.combine(day, dt.time(hour), IST).isoformat()


def _sale(api: Api, pid: str, qty: int, day: dt.date, price: int = 100) -> dict:
    return sell(
        api,
        [{"product_id": pid, "qty": str(qty)}],
        [{"method": "cash", "amount": str(price * qty)}],
        sold_at=_at(day) if day < dt.datetime.now(IST).date() else None,
        origin="device_offline",
    )


@pytest.fixture(scope="module")
def shop(client) -> dict:
    api = make_business(client, "kirana", gst_status="unregistered")
    a = product(api, "Atta 1kg", "100")
    b = product(api, "Besan 500g", "100")
    api.post(
        "/inventory/opening",
        {
            "items": [
                {"product_id": a["id"], "qty": "500", "unit_cost": "60"},
                {"product_id": b["id"], "qty": "50", "unit_cost": "60"},
            ]
        },
        expected=201,
    )
    return {"api": api, "a": a, "b": b, "today": dt.datetime.now(IST).date()}


def _run(s: Session, api: Api, origin: dt.date, **kw) -> ForecastRun:
    run = ForecastRun(
        org_id=uuid.UUID(api.org_id),
        store_id=uuid.UUID(api.store_id),
        status="completed",
        origin_date=origin,
        horizon_days=30,
        history_days=60,
        data_sufficiency="sufficient",
        **kw,
    )
    s.add(run)
    s.flush()
    return run


def _pred(s: Session, run: ForecastRun, target: str, day: dt.date, value: str, low=None, high=None, pid=None) -> None:
    s.add(
        ForecastPrediction(
            org_id=run.org_id,
            store_id=run.store_id,
            run_id=run.id,
            target=target,
            product_id=uuid.UUID(pid) if pid else None,
            forecast_date=day,
            predicted=Decimal(value),
            lower=Decimal(low) if low else None,
            upper=Decimal(high) if high else None,
            method="seasonal_naive",
            confidence="medium",
        )
    )


def test_forecast_reports_compare_each_day_with_the_latest_earlier_forecast(shop, admin_engine):
    api, a, b, today = shop["api"], shop["a"]["id"], shop["b"]["id"], shop["today"]
    d3, d2 = today - dt.timedelta(days=3), today - dt.timedelta(days=2)
    # recorded sales: d3 = 2 bills, 3 units, Rs 300; d2 = 1 bill, 2 units, Rs 200; today's sale is not a whole day yet
    _sale(api, a, 1, d3)
    _sale(api, a, 2, d3)
    _sale(api, a, 2, d2)
    _sale(api, a, 5, today)

    with Session(admin_engine) as s:
        old = _run(s, api, today - dt.timedelta(days=5))
        new = _run(s, api, d3)  # made with data up to d3: applies from d2 on, not to d3 itself
        _pred(s, old, "net_sales", d3, "250", "200", "300")
        _pred(s, old, "bills", d3, "3")
        _pred(s, old, "net_sales", d2, "150", "120", "180")  # replaced by the newer run's forecast
        _pred(s, new, "net_sales", d2, "220", "210", "240")
        _pred(s, new, "bills", d2, "2")
        _pred(s, new, "net_sales", today, "100", "80", "120")
        _pred(s, old, "product_qty", d3, "3", pid=a)
        _pred(s, new, "product_qty", d2, "4", pid=a)
        _pred(s, old, "product_qty", d3, "1", pid=b)
        _pred(s, new, "product_qty", today, "9", pid=a)  # today is not over: not compared
        s.commit()

    q = f"start={today - dt.timedelta(days=6)}&end={today}"
    rows = _csv(api, f"/reports/forecast?format=csv&{q}")
    body, total = rows[:-1], rows[-1]
    assert [r["Date"] for r in body] == [str(d3), str(d2), str(today)]  # d1 had no forecast
    r3, r2, rt = body
    assert (r3["Forecast net sales (estimate)"], r3["Actual net sales"], r3["Actual minus forecast"]) == (
        "250.00",
        "300.00",
        "50.00",
    )
    assert (r3["Range low (estimate)"], r3["Range high (estimate)"], r3["Actual inside range"]) == (
        "200.00",
        "300.00",
        "Yes",
    )
    assert (r3["Forecast bills (estimate)"], r3["Actual bills"]) == ("3.00", "2")
    assert r3["Forecast made with data up to"] == str(today - dt.timedelta(days=5))
    assert (r2["Forecast net sales (estimate)"], r2["Actual net sales"], r2["Actual minus forecast"]) == (
        "220.00",
        "200.00",
        "-20.00",
    )
    assert r2["Actual inside range"] == "No" and r2["Forecast made with data up to"] == str(d3)
    assert (rt["Actual net sales"], rt["Actual inside range"]) == ("", "Day not over")
    assert total["Date"] == "Total, days that are over"
    assert (total["Forecast net sales (estimate)"], total["Actual net sales"], total["Actual minus forecast"]) == (
        "470.00",
        "500.00",
        "30.00",
    )
    notes = _notes(api, f"/reports/forecast?format=csv&{q}")
    # |300-250| + |200-220| = 70 over Rs 500 actual -> 14%; 70 / 2 days = Rs 35; (470 - 500) / 2 = 15 lower
    assert notes[0] == (
        "Checked on 2 forecast days that are over; typical error 14.00% of actual (WAPE: total absolute error ÷ total "
        "actual); average error Rs 35.00 a day; forecasts were lower than actual by Rs 15.00 a day on average; actual "
        "inside the forecast range on 1 of 2 days."
    )

    prows = _csv(api, f"/reports/forecast-products?format=csv&{q}")
    pbody, ptotal = prows[:-1], prows[-1]
    assert [(r["Product"], r["Days compared"], r["Forecast quantity (estimate)"], r["Quantity sold"]) for r in pbody] == [
        ("Atta 1kg", "2", "7.00", "5.00"),  # 3 vs 3, 4 vs 2
        ("Besan 500g", "1", "1.00", "0.00"),
    ]
    assert (pbody[0]["Absolute error"], pbody[0]["Error % of sold (WAPE)"], pbody[0]["Sold minus forecast"]) == (
        "2.00",
        "40.00",
        "-2.00",
    )
    assert (pbody[1]["Absolute error"], pbody[1]["Error % of sold (WAPE)"]) == ("1.00", "")
    assert (ptotal["Forecast quantity (estimate)"], ptotal["Quantity sold"], ptotal["Absolute error"]) == (
        "8.00",
        "5.00",
        "3.00",
    )
    assert _notes(api, f"/reports/forecast-products?format=csv&{q}")[0].startswith(
        "Checked on 3 forecast days that are over; typical error 60.00% of actual"
    )
    # PDF renders; a period with no forecast says so instead of inventing accuracy
    assert _download(api, f"/reports/forecast?format=pdf&{q}")[:4] == b"%PDF"
    early = f"start={today - dt.timedelta(days=40)}&end={today - dt.timedelta(days=35)}"
    assert _csv(api, f"/reports/forecast?format=csv&{early}") == []
    assert _notes(api, f"/reports/forecast?format=csv&{early}")[0].startswith("No net sales forecasts can be checked yet")


def _rec(s: Session, api: Api, kind: str, created: dt.datetime, **kw) -> uuid.UUID:
    r = Recommendation(
        org_id=uuid.UUID(api.org_id),
        store_id=uuid.UUID(api.store_id),
        kind=kind,
        category=kw.pop("category", "action"),
        source=kw.pop("source", "test"),
        title=kw.pop("title", kind),
        explanation="test",
        fingerprint=f"test:{uuid.uuid4()}",
        created_at=created,
        updated_at=created,
        **kw,
    )
    s.add(r)
    s.flush()
    return r.id


def test_recommendation_impact_keeps_estimates_decisions_and_recorded_outcomes_apart(shop, admin_engine, client):
    api, a, today = shop["api"], shop["a"]["id"], shop["today"]
    changed = today - dt.timedelta(days=20)
    noon = lambda d: dt.datetime.combine(d, dt.time(12), IST)  # noqa: E731
    sup = supplier(api, "Mill")
    # sales around a price change applied 20 days ago (cost Rs 60 a unit, so Rs 40 contribution each)
    _sale(api, a, 7, changed - dt.timedelta(days=5))  # before window
    _sale(api, a, 5, changed)  # the day of the change: in neither window
    _sale(api, a, 14, changed + dt.timedelta(days=10))  # after window

    with Session(admin_engine) as s:
        measured = _rec(
            s,
            api,
            "price_change",
            noon(changed - dt.timedelta(days=1)),
            title="Raise Atta to Rs 110",
            status="applied",
            acted_at=noon(changed),
            impact={"unit_contribution_restored": "10", "is_estimate": True},
            applied_ref={"product_id": a, "old_price": "100", "new_price": "110", "applied_on": str(changed)},
        )
        recent = _rec(
            s,
            api,
            "price_change",
            noon(today - dt.timedelta(days=3)),
            title="Raise Atta to Rs 112",
            status="applied",
            acted_at=noon(today - dt.timedelta(days=2)),
            applied_ref={"product_id": a, "old_price": "110", "new_price": "112"},
        )
        reorder = _rec(
            s,
            api,
            "reorder",
            noon(today - dt.timedelta(days=4)),
            impact={"estimated_cost": "600", "is_estimate": True},
            proposal={"supplier_id": sup["id"], "lines": [{"product_id": a, "qty": "10", "unit_price": "60"}]},
        )
        offer = _rec(
            s,
            api,
            "clearance",
            noon(today - dt.timedelta(days=4)),
            impact={"value_at_risk": "300", "is_estimate": True},
            proposal={"name": "Clearance Besan", "promotion_kind": "clearance", "rules": {"discount_pct": "10"}},
        )
        rejected = _rec(
            s,
            api,
            "price_change",
            noon(today - dt.timedelta(days=4)),
            title="Raise Atta to Rs 130",
            proposal={"new_price": "130"},
        )
        _rec(s, api, "declining_revenue", noon(today - dt.timedelta(days=4)), category="risk")  # an alert: counted only
        _rec(s, api, "data_quality", noon(today - dt.timedelta(days=4)), category="data_quality")  # not counted
        _rec(s, api, "reorder", noon(today - dt.timedelta(days=60)))  # before the period
        s.commit()

    api.post(f"/intelligence/recommendations/{reorder}/apply")
    api.post(f"/intelligence/recommendations/{offer}/apply")
    api.post(f"/intelligence/recommendations/{rejected}/reject", {"reason": "too_high", "comment": "Customers will notice"})

    q = f"start={today - dt.timedelta(days=30)}&end={today}"
    rows = {r["Suggestion"]: r for r in _csv(api, f"/reports/recommendation-impact?format=csv&{q}")}
    assert len(rows) == 5  # the alert, the data-quality item and the old suggestion are not listed
    m = rows["Raise Atta to Rs 110"]
    assert m["Expected impact (estimate when suggested)"] == "Rs 10.00 more contribution per unit sold"
    assert (m["Decision"], m["Decided on"]) == ("Applied", str(changed))
    assert m["What was done"] == "Price changed from Rs 100.00 to Rs 110.00"
    # before: 7 units, Rs 280 over 14 days; after: 14 units, Rs 560 over 14 days; the change day's 5 units are left out
    assert m["What the records show since (actual)"] == (
        "Units a day 0.500 before, 1.000 after; contribution a day Rs 20.00 before, Rs 40.00 after "
        "(14 days each side; not proof the price caused it)"
    )
    ready = today - dt.timedelta(days=2) + dt.timedelta(days=15)  # 14 whole days after the change day
    assert rows["Raise Atta to Rs 112"]["What the records show since (actual)"] == (
        f"Measuring: sales before and after the change can be compared from {ready}"
    )
    no = rows["Raise Atta to Rs 130"]
    assert (no["Decision"], no["Reason given"], no["What was done"], no["What the records show since (actual)"]) == (
        "Rejected",
        "too_high; Customers will notice",
        "",
        "",
    )
    by_status = {(r["Type"], r["Decision"]): r for r in rows.values()}
    po = by_status[("Reorder", "Applied")]
    assert po["Expected impact (estimate when suggested)"] == "Order cost about Rs 600.00"
    assert po["What was done"].startswith("Purchase order ") and po["What was done"].endswith(" created as a draft")
    assert po["What the records show since (actual)"].endswith(": draft")
    assert by_status[("Clearance offer", "Applied")]["What the records show since (actual)"] == (
        "Offer still a draft (not offered to customers)"
    )
    notes = _notes(api, f"/reports/recommendation-impact?format=csv&{q}")
    assert notes[0] == (
        "5 suggestions in this period: 4 applied, 0 accepted but not applied, 1 rejected, 0 still open, 0 expired, "
        "postponed or marked done. 1 price change with a before/after measurement."
    )
    assert notes[1].startswith("Accepting or applying a suggestion is not proof that it helped.")
    assert notes[-1] == "1 alert (risks to look at) also raised; alerts propose no change and are not listed."

    # the nightly measurement stores the same figures (local days, change day excluded) and leaves recent ones alone
    with Session(admin_engine) as s:
        assert recs.measure_outcomes(s, uuid.UUID(api.org_id), today=today) == 1
        s.commit()
        stored = s.get(Recommendation, measured)
        assert stored is not None and stored.outcome["units_per_day_after"] == "1.000"
        assert stored.outcome["contribution_per_day_before"] == "20.00"
        assert stored.outcome["before"] == [str(changed - dt.timedelta(days=14)), str(changed - dt.timedelta(days=1))]
        assert s.get(Recommendation, recent).outcome == {}  # type: ignore[union-attr]

    # permissions: a cashier sees neither report; the catalogue lists them for the owner
    cashier = add_member(api, "cashier")
    cashier.get(f"/reports/forecast?format=csv&{q}", expected=403)
    cashier.get(f"/reports/recommendation-impact?format=csv&{q}", expected=403)
    cat = {c["kind"]: c["allowed"] for c in api.get("/reports")}
    assert cat["forecast"] and cat["forecast-products"] and cat["recommendation-impact"]
    # another business sees none of these suggestions
    other = make_business(client, "kirana", gst_status="unregistered")
    assert _csv(other, f"/reports/recommendation-impact?format=csv&{q}") == []
