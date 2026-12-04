"""Platform administration: separate from business dashboards, aggregate-only views, audited actions, support
requests, regulatory data versioning, releases."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import text

from tests.conftest import add_member, make_business, platform_user
from tests.helpers import product, sell


@pytest.fixture
def admin(client, admin_engine):  # type: ignore[no-untyped-def]
    return platform_user(client, admin_engine, "super_admin")


def test_overview_health_orgs_usage(client, admin):  # type: ignore[no-untyped-def]
    shop = make_business(client, "qsr", gst_status="unregistered")
    p = product(shop, "Veg Burger", "99")
    sell(shop, [{"product_id": p["id"], "qty": "1"}], [{"method": "cash", "amount": "99"}])
    ov = admin.get("/admin/overview")
    assert ov["businesses"]["by_status"]["active"] >= 1 and "mrr_basis" in ov["subscriptions"]
    h = admin.get("/admin/health")
    assert h["database"]["ok"] and h["redis"]["ok"] and h["database"]["schema_rev"]
    found = admin.get("/admin/orgs", params={"q": shop.org["name"]})
    assert found["total"] == 1 and found["items"][0]["last_sale_at"] is not None
    detail = admin.get(f"/admin/orgs/{shop.org_id}")
    assert detail["stores"] == 1 and "entitlements" in detail
    assert "sales" not in detail and "customers" not in detail  # aggregates only, no business records
    usage = admin.get("/admin/usage")
    row = next(r for r in usage["items"] if r["org_id"] == shop.org_id)
    assert row["bills"] == 1


def test_suspend_and_reactivate_business_is_audited(client, admin):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    admin.post(f"/admin/orgs/{shop.org_id}/status", {"status": "suspended", "reason": "Chargeback investigation"})
    r = shop.get("/products", expected=403)
    assert r["error"]["code"] == "org_suspended"
    admin.post(f"/admin/orgs/{shop.org_id}/status", {"status": "active", "reason": "Resolved"})
    shop.get("/products")
    log = [
        a for a in admin.get("/admin/audit") if a["action"] == "platform.org_status_changed" and a["org_id"] == shop.org_id
    ]
    assert [a["data"]["to"] for a in log] == ["active", "suspended"]


def test_support_requests(client, admin, admin_engine):  # type: ignore[no-untyped-def]
    owner = make_business(client, "kirana", gst_status="unregistered")
    cashier = add_member(owner, "cashier")
    cashier.post("/support/requests", {"subject": "Help", "body": "Printer"}, expected=403)
    req = owner.post(
        "/support/requests",
        {"subject": "Sync stuck", "body": "Local server shows 40 pending bills", "category": "sync", "priority": "high"},
        expected=201,
    )
    assert req["status"] == "open" and req["messages"][0]["author_kind"] == "customer"
    queue = admin.get("/admin/support", params={"status": "open"})
    assert any(r["id"] == req["id"] and r["org_name"] == owner.org["name"] for r in queue)
    admin.post(f"/admin/support/{req['id']}/messages", {"body": "Please share /sync/local-status output"})
    detail = owner.get(f"/support/requests/{req['id']}")
    assert detail["status"] == "in_progress" and detail["messages"][-1]["author_kind"] == "platform"
    admin.patch(f"/admin/support/{req['id']}", {"status": "waiting_on_customer"})
    owner.post(f"/support/requests/{req['id']}/messages", {"body": "Here it is"})
    assert owner.get(f"/support/requests/{req['id']}")["status"] == "open"  # customer reply reopens
    other = make_business(client, "kirana", gst_status="unregistered")
    other.get(f"/support/requests/{req['id']}", expected=404)
    assert other.get("/support/requests") == []
    owner.post(f"/support/requests/{req['id']}/close")
    owner.post(f"/support/requests/{req['id']}/messages", {"body": "again"}, expected=409)
    with admin_engine.connect() as c, pytest.raises(Exception, match="append-only"):
        c.execute(text("DELETE FROM support_messages"))


def test_regulatory_versions_and_state_specific_checklist(client, admin):  # type: ignore[no-untyped-def]
    before = {r["key"]: r for r in admin.get("/admin/regulatory-parameters") if r["effective_to"] is None}
    cur = before["fssai.turnover_thresholds"]
    nxt = dt.date.today() + dt.timedelta(days=500)
    new = admin.post(
        "/admin/regulatory-parameters",
        {
            "key": "fssai.turnover_thresholds",
            "value": {**cur["value"], "registration_max_turnover": "20000000"},
            "effective_from": nxt.isoformat(),
            "source_url": "https://www.fssai.gov.in/example-future-order.pdf",
            "verified_on": dt.date.today().isoformat(),
            "rule_version": "test future order",
        },
        expected=201,
    )
    rows = [r for r in admin.get("/admin/regulatory-parameters") if r["key"] == "fssai.turnover_thresholds"]
    old = next(r for r in rows if r["id"] == cur["id"])
    assert old["effective_to"] == (nxt - dt.timedelta(days=1)).isoformat() and new["effective_to"] is None
    shop = make_business(client, "kirana", gst_status="unregistered")  # Delhi (state code 07)
    ref = {r["key"]: r for r in shop.get("/compliance/fssai")["guidance"]["reference"]}
    assert ref["fssai.turnover_thresholds"]["value"]["registration_max_turnover"] == "15000000"  # today's version
    admin.put(
        "/admin/compliance-catalogue",
        {
            "code": "delhi_health_trade_licence_test",
            "category": "trade_licence",
            "title": "Health trade licence (test)",
            "guidance": "Test item for Delhi only",
            "jurisdiction": "07",
            "tracks_expiry": True,
            "links": [{"label": "Official", "url": "https://example.gov.in"}],
        },
    )
    assert "delhi_health_trade_licence_test" in {r["code"] for r in shop.get("/compliance/requirements")}
    mumbai = make_business(
        client, "kirana", gst_status="unregistered", state="Maharashtra", state_code="27", city="Mumbai", pincode="400001"
    )
    assert "delhi_health_trade_licence_test" not in {r["code"] for r in mumbai.get("/compliance/requirements")}
    admin.put(
        "/admin/compliance-catalogue",
        {
            "code": "delhi_health_trade_licence_test",
            "category": "trade_licence",
            "title": "Health trade licence (test)",
            "guidance": "retired",
            "jurisdiction": "07",
            "is_active": False,
        },
    )
    assert "delhi_health_trade_licence_test" not in {r["code"] for r in shop.get("/compliance/requirements")}


def test_releases(client, admin):  # type: ignore[no-untyped-def]
    body = {"version": "1.4.2", "released_on": dt.date.today().isoformat(), "notes": "Bug fixes"}
    admin.post("/admin/releases", body, expected=201)
    assert admin.post("/admin/releases", body, expected=409)["error"]["code"] == "release_exists"
    assert any(r["version"] == "1.4.2" for r in admin.get("/admin/releases"))


def test_sentry_initialises_with_a_dsn():  # type: ignore[no-untyped-def]
    """sentry-sdk 3 removed `send_default_pii`; passing it crashed API startup whenever SENTRY_DSN was set."""
    import subprocess
    import sys

    code = (
        "from fastapi import FastAPI; from app.core.config import Settings;"
        "from app.core.observability import install_observability;"
        "import sentry_sdk;"
        "install_observability(FastAPI(), Settings(_env_file=None, environment='test',"
        " sentry_dsn='https://public@o0.ingest.sentry.invalid/1'));"
        "assert sentry_sdk.get_client().is_active(); print('ok')"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
