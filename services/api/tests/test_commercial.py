"""Plans, subscriptions, entitlements and one-time licences.

Key property checked throughout: limits and lapsed plans/licences only pause growth and premium features; billing,
stock and existing data keep working."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import jwt
import pytest
from sqlalchemy import text

from app.commercial import licensing
from tests.conftest import add_member, make_business, platform_user, uniq
from tests.helpers import product, sell

LIMITS = {
    "branches": 1,
    "employees": 2,
    "products": 3,
    "pos_devices": 1,
    "monthly_transactions": 2,
    "storage_mb": 1,
    "ai_tokens_monthly": 1000,
}
FEATURES = {
    "forecasting": False,
    "advanced_analytics": False,
    "ai_assistant": True,
    "document_ai": False,
    "edge_server": False,
    "support_level": "email",
}


@pytest.fixture
def admin(client, admin_engine):  # type: ignore[no-untyped-def]
    return platform_user(client, admin_engine, "super_admin")


@pytest.fixture
def trial_plan(admin, admin_engine):  # type: ignore[no-untyped-def]
    code = uniq("starter_").lower()
    plan = admin.post(
        "/admin/plans",
        {
            "code": code,
            "name": "Starter (test)",
            "monthly_price": "499",
            "yearly_price": "4990",
            "limits": LIMITS,
            "features": FEATURES,
            "trial_days": 14,
            "is_default": True,
        },
        expected=201,
    )
    yield plan
    with admin_engine.begin() as c:  # later tests must not start trials on this plan
        c.execute(
            text("UPDATE subscription_plans SET is_default = false, is_active = false WHERE id = :i"), {"i": plan["id"]}
        )


def _sale(api, pid, amount="50"):  # type: ignore[no-untyped-def]
    return sell(api, [{"product_id": pid, "qty": "1"}], [{"method": "cash", "amount": amount}])


def test_unconfigured_platform_is_unrestricted(client):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    e = shop.get("/billing/entitlements")
    assert e["source"] in ("unconfigured", "none") and e["restricted"] is False
    assert all(e["features"][k] for k in ("forecasting", "ai_assistant", "edge_server"))


def test_trial_limits_and_billing_never_blocked(client, admin, trial_plan):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    e = shop.get("/billing/entitlements")
    assert e["source"] == "subscription" and e["state"] == "trialing" and e["plan_code"] == trial_plan["code"]
    assert e["limits"]["products"] == 3 and e["usage"]["branches"] == 1
    sub = shop.get("/billing/subscription")
    assert sub["subscription"]["trial_ends_on"] == (dt.date.today() + dt.timedelta(days=14)).isoformat()
    assert sub["history"][0]["data"]["source"] == "signup"
    # growth limits
    r = shop.post("/stores", {"name": "Branch 2", "code": "B2"}, expected=403)
    assert r["error"]["code"] == "plan_limit_reached" and r["error"]["details"]["allowed"] == 1
    ps = [product(shop, f"Item {i}", "50") for i in range(3)]
    r = shop.post("/products", {"name": "Item 4", "selling_price": "10"}, expected=403)
    assert r["error"]["code"] == "plan_limit_reached"
    add_member(shop, "cashier")
    r = shop.post(
        "/members",
        {
            "email": f"{uniq()}@example.com",
            "full_name": "Third",
            "role_code": "cashier",
            "temporary_password": "TempPassw0rd!",
        },
        expected=403,
    )
    assert r["error"]["details"]["limit"] == "employees"
    shop.post("/registers", {"name": "Counter 1"}, expected=201)
    shop.post("/registers", {"name": "Counter 2"}, expected=403)
    # premium features not in the plan
    assert shop.post("/intelligence/forecasts", {"horizon_days": 7}, expected=403)["error"]["code"] == "feature_not_in_plan"
    shop.post("/sync/nodes", {"store_id": shop.store_id, "name": "PC"}, expected=403)
    # billing keeps working at every limit; the bill-count limit is soft
    for _ in range(3):
        _sale(shop, ps[0]["id"])
    e = shop.get("/billing/entitlements")
    assert e["usage"]["monthly_transactions"] == 3 and any("bills this month" in w for w in e["warnings"])
    # add-on: one extra branch
    admin.put(
        f"/admin/orgs/{shop.org_id}/subscription",
        {"addons": [{"code": "extra_branch", "name": "Extra branch", "limits_add": {"branches": 1}, "price": "299"}]},
    )
    b2 = shop.post("/stores", {"name": "Branch 2", "code": "B2"}, expected=201)
    assert shop.get("/billing/entitlements")["limits"]["branches"] == 2
    # switching a branch or a person back on counts against the limit like adding one
    shop.patch(f"/stores/{b2['id']}", {"is_active": False})
    shop.post("/stores", {"name": "Branch 3", "code": "B3"}, expected=201)
    r = shop.patch(f"/stores/{b2['id']}", {"is_active": True}, expected=403)
    assert r["error"]["details"]["limit"] == "branches"
    cashier = next(m for m in shop.get("/members") if m["role_code"] == "cashier")
    shop.patch(f"/members/{cashier['id']}", {"status": "disabled"})
    add_member(shop, "cashier")
    r = shop.patch(f"/members/{cashier['id']}", {"status": "active"}, expected=403)
    assert r["error"]["details"]["limit"] == "employees"


def test_lapsed_and_past_due_states(client, admin, trial_plan):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    p = product(shop, "Rice 1kg", "60")
    today = dt.date.today()
    admin.put(
        f"/admin/orgs/{shop.org_id}/subscription",
        {
            "status": "active",
            "current_period_start": (today - dt.timedelta(days=33)).isoformat(),
            "current_period_end": (today - dt.timedelta(days=3)).isoformat(),
            "payment_reference": "UPI-REF-1",
        },
    )
    e = shop.get("/billing/entitlements")
    assert e["state"] == "past_due" and e["restricted"] is False and "pending" in e["warnings"][0]
    admin.put(
        f"/admin/orgs/{shop.org_id}/subscription",
        {
            "current_period_start": (today - dt.timedelta(days=60)).isoformat(),
            "current_period_end": (today - dt.timedelta(days=30)).isoformat(),
        },
    )
    e = shop.get("/billing/entitlements")
    assert e["state"] == "lapsed" and e["restricted"] is True and not e["features"]["ai_assistant"]
    assert shop.post("/products", {"name": "New", "selling_price": "5"}, expected=403)["error"]["code"] == "plan_restricted"
    _sale(shop, p["id"], "60")  # still bills
    assert shop.get(f"/products/{p['id']}")["name"] == "Rice 1kg"  # existing data untouched
    # renewal restores everything
    admin.put(
        f"/admin/orgs/{shop.org_id}/subscription",
        {
            "current_period_start": today.isoformat(),
            "current_period_end": (today + dt.timedelta(days=30)).isoformat(),
            "payment_reference": "UPI-REF-2",
        },
    )
    assert shop.get("/billing/entitlements")["state"] == "active"
    product(shop, "New", "5")
    kinds = [h["kind"] for h in shop.get("/billing/subscription")["history"]]
    assert kinds.count("changed") == 3 and kinds[-1] == "created"


def test_plan_edits_and_snapshots(client, admin, admin_engine, trial_plan):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    r = admin.patch(f"/admin/plans/{trial_plan['id']}", {"limits": {**LIMITS, "products": 10}})
    assert r["version"] == 2 and r["subscribers_updated"] == 0
    assert shop.get("/billing/entitlements")["limits"]["products"] == 3  # existing subscriber keeps its snapshot
    r = admin.patch(f"/admin/plans/{trial_plan['id']}", {"apply_to_subscribers": True, "name": "Starter v3"})
    assert r["subscribers_updated"] >= 1
    assert shop.get("/billing/entitlements")["limits"]["products"] == 10
    bad = admin.post("/admin/plans", {"code": uniq("x").lower(), "name": "Bad", "limits": {"unicorns": 1}}, expected=422)
    assert bad["error"]["code"] == "bad_limit"
    with admin_engine.connect() as c, pytest.raises(Exception, match="append-only"):
        c.execute(text("UPDATE subscription_events SET kind = 'x'"))


def test_admin_endpoints_require_platform_role(client, admin_engine):  # type: ignore[no-untyped-def]
    owner = make_business(client, "kirana", gst_status="unregistered")
    owner.get("/admin/overview", expected=403)
    owner.post("/admin/plans", {"code": "hack", "name": "Hack"}, expected=403)
    support = platform_user(client, admin_engine, "support")
    support.get("/admin/overview")
    support.post("/admin/plans", {"code": "hack", "name": "Hack"}, expected=403)


# ------------------------------------------------------------------------------------------------ licences
@pytest.fixture
def keys(settings, monkeypatch):  # type: ignore[no-untyped-def]
    priv, pub = licensing.generate_keypair()
    monkeypatch.setattr(settings, "licence_private_key", priv)
    monkeypatch.setattr(settings, "licence_public_key", pub)
    return priv, pub


def _issue(admin, plan_code, **kw):  # type: ignore[no-untyped-def]
    body = {
        "licensee_name": "Sharma Kirana",
        "edition": plan_code,
        "maintenance_until": (dt.date.today() + dt.timedelta(days=365)).isoformat(),
        **kw,
    }
    return admin.post("/admin/licences", body, expected=201)


def test_licence_activation_limits_refresh_and_offline_verification(client, admin, keys, trial_plan):  # type: ignore[no-untyped-def]
    lic = _issue(admin, trial_plan["code"], max_installations=1)
    key = lic["licence_key"]
    assert key.startswith("DIQ-") and lic["limits"]["products"] == 3
    assert all("licence_key" not in x for x in admin.get("/admin/licences"))  # shown once only
    act = client.post(
        "/api/v1/licensing/activate",
        json={"licence_key": key, "installation_id": "inst-aaaa-0001", "installation_name": "Shop PC"},
    )
    assert act.status_code == 200, act.text
    token = act.json()["token"]
    claims = licensing.verify_token(token, "inst-aaaa-0001")
    assert claims["edition"] == trial_plan["code"] and claims["limits"]["products"] == 3
    with pytest.raises(Exception, match="not valid for this installation"):
        licensing.verify_token(token, "inst-bbbb-0002")
    r = client.post("/api/v1/licensing/activate", json={"licence_key": key, "installation_id": "inst-bbbb-0002"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "installation_limit"
    assert (
        client.post(
            "/api/v1/licensing/activate", json={"licence_key": "DIQ-WRONG-WRONG-WRONG-WRONG", "installation_id": "inst-cccc"}
        ).status_code
        == 404
    )
    # offline verification over time (no network involved)
    now = dt.datetime.now(dt.UTC)
    assert licensing.evaluate(claims, now)["state"] == "valid"
    due = licensing.evaluate(claims, now + dt.timedelta(days=35))
    assert due["state"] == "refresh_due" and due["restricted"] is False and due["grace_days_left"] >= 24
    gone = licensing.evaluate(claims, now + dt.timedelta(days=61))
    assert gone["state"] == "grace_expired" and gone["restricted"] is True and "Billing continues" in gone["warnings"][0]
    # tampering breaks the signature
    header, body, sig = token.split(".")
    forged = jwt.utils.base64url_encode(jwt.utils.base64url_decode(body).replace(b'"products":3', b'"products":999'))
    with pytest.raises(Exception, match="not valid"):
        licensing.verify_token(f"{header}.{forged.decode()}.{sig}", "inst-aaaa-0001")
    # refresh, suspension (installation keeps its current token until grace ends), deactivation frees the seat
    r = client.post("/api/v1/licensing/refresh", json={"token": token})
    assert r.status_code == 200 and r.json()["token"] != token
    admin.patch(f"/admin/licences/{lic['id']}", {"status": "suspended"})
    r = client.post("/api/v1/licensing/refresh", json={"token": token})
    assert r.status_code == 403 and r.json()["error"]["code"] == "licence_suspended"
    assert licensing.evaluate(licensing.verify_token(token, "inst-aaaa-0001"), now)["state"] == "valid"
    admin.patch(f"/admin/licences/{lic['id']}", {"status": "active"})
    assert client.post("/api/v1/licensing/deactivate", json={"token": token}).status_code == 200
    r = client.post("/api/v1/licensing/activate", json={"licence_key": key, "installation_id": "inst-bbbb-0002"})
    assert r.status_code == 200
    acts = admin.get(f"/admin/licences/{lic['id']}/activations")
    assert {a["installation_id"]: a["status"] for a in acts} == {"inst-aaaa-0001": "deactivated", "inst-bbbb-0002": "active"}
    # update entitlement: releases after maintenance_until are not included
    admin.post(
        "/admin/releases",
        {
            "version": f"9.{uuid.uuid4().int % 1000}.0",
            "channel": "beta",
            "released_on": (dt.date.today() + dt.timedelta(days=400)).isoformat(),
        },
        expected=201,
    )
    latest = client.post("/api/v1/licensing/releases/latest", json={"channel": "beta", "token": r.json()["token"]}).json()
    assert latest["entitled"] is False
    expired = licensing.evaluate({**claims, "valid_until": (dt.date.today() - dt.timedelta(days=1)).isoformat()}, now)
    assert expired["state"] == "expired" and expired["restricted"] is True


def test_self_hosted_installation_restricted_without_licence_then_offline_activation(  # type: ignore[no-untyped-def]
    client, admin, keys, trial_plan, settings, monkeypatch
):
    shop = make_business(client, "kirana", gst_status="unregistered")
    p = product(shop, "Sugar 1kg", "45")
    monkeypatch.setattr(settings, "commercial_model", "licence")
    with client.app.state.db.session() as s:  # fresh installation state for this test
        s.execute(text("DELETE FROM installation_licence"))
        s.commit()
    st = shop.get("/licence/status")
    assert st["state"] == "unlicensed" and st["restricted"] is True
    e = shop.get("/billing/entitlements")
    assert e["source"] == "licence" and e["restricted"] is True
    assert (
        shop.post("/products", {"name": "Salt", "selling_price": "20"}, expected=403)["error"]["code"] == "plan_restricted"
    )
    _sale(shop, p["id"], "45")  # an unlicensed shop still bills
    lic = _issue(admin, trial_plan["code"], max_installations=2)
    tok = admin.post(
        f"/admin/licences/{lic['id']}/offline-token",
        {"installation_id": st["installation_id"], "installation_name": "Back office"},
    )["token"]
    bad = shop.post("/licence/install-token", {"token": tok[:-4] + "AAAA"}, expected=422)
    assert bad["error"]["code"] == "licence_invalid"
    st = shop.post("/licence/install-token", {"token": tok})
    assert st["state"] == "valid" and st["licensee"] == "Sharma Kirana" and st["key_hint"] == lic["key_hint"]
    e = shop.get("/billing/entitlements")
    assert e["restricted"] is False and e["limits"]["products"] == 3
    product(shop, "Salt", "20")
    acts = admin.get(f"/admin/licences/{lic['id']}/activations")
    assert acts[0]["method"] == "offline" and acts[0]["installation_id"] == st["installation_id"]


def test_online_activation_against_a_real_licensing_server(  # type: ignore[no-untyped-def]
    client, admin, keys, trial_plan, settings, monkeypatch
):
    """The installation talks HTTP to a separately running licensing server process (same DB for the test)."""
    from tests.test_sync import CloudProcess

    priv, _pub = keys
    monkeypatch.setenv("LICENCE_PRIVATE_KEY", priv)
    server = CloudProcess()
    server.start()
    try:
        shop = make_business(client, "kirana", gst_status="unregistered")
        lic = _issue(admin, trial_plan["code"], max_installations=1)
        monkeypatch.setattr(settings, "commercial_model", "licence")
        monkeypatch.setattr(settings, "licensing_server_url", server.url)
        monkeypatch.setattr(settings, "licence_private_key", "")  # installations only hold the public key
        with client.app.state.db.session() as s:
            s.execute(text("DELETE FROM installation_licence"))
            s.commit()
        bad = shop.post("/licence/activate", {"licence_key": "DIQ-AAAAA-BBBBB-CCCCC-DDDDD"}, expected=None)
        assert bad["error"]["code"] == "licence_not_found"
        st = shop.post("/licence/activate", {"licence_key": lic["licence_key"], "installation_name": "Counter PC"})
        assert st["state"] == "valid" and st["edition"] == trial_plan["code"]
        st = shop.post("/licence/refresh")
        assert st["state"] == "valid" and st["last_refresh_error"] is None
        server.stop()  # licensing server unreachable: refresh fails, the installation keeps working
        r = shop.post("/licence/refresh", expected=503)
        assert r["error"]["code"] == "licensing_unreachable"
        st = shop.get("/licence/status")
        assert st["state"] == "valid" and "licensing_unreachable" in st["last_refresh_error"]
    finally:
        server.stop()


def test_estimated_revenue_counts_only_subscriptions_that_renew(client, admin, trial_plan):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")  # starts a trial: not revenue
    before = Decimal(admin.get("/admin/overview")["subscriptions"]["estimated_mrr_inr"])
    admin.put(f"/admin/orgs/{shop.org_id}/subscription", {"status": "active", "billing_cycle": "monthly"})
    assert Decimal(admin.get("/admin/overview")["subscriptions"]["estimated_mrr_inr"]) == before + Decimal("499")
    admin.put(f"/admin/orgs/{shop.org_id}/subscription", {"status": "cancelled"})  # active until period end, won't renew
    assert shop.get("/billing/entitlements")["state"] == "active"
    assert Decimal(admin.get("/admin/overview")["subscriptions"]["estimated_mrr_inr"]) == before
