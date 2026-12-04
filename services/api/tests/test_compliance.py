"""Compliance Centre: FSSAI per premises (optional, never blocks billing, printed on bills), checklist with official
sources, self-declared vs verified records, expiry reminders, permissions and tenant isolation."""

from __future__ import annotations

import datetime as dt

from tests.conftest import add_member, make_business, platform_user
from tests.helpers import product, sell


def _sale(api):  # type: ignore[no-untyped-def]
    p = product(api, "Tea 100g", "50")
    return sell(api, [{"product_id": p["id"], "qty": "1"}], [{"method": "cash", "amount": "50"}])


def test_food_business_without_fssai_can_bill_and_sees_guidance(client):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    ov = shop.get("/compliance/overview")
    assert ov["settings"]["food_business"] is True and ov["settings"]["food_business_source"] == "default_for_business_type"
    assert ov["fssai"]["records"][0]["status"] == "not_provided"
    codes = {c["code"] for c in ov["checklist"]}
    assert {"fssai", "legal_metrology", "shops_establishments"} <= codes and "fire_safety" not in codes
    missing = [a for a in ov["alerts"] if a["kind"] == "missing"]
    assert len(missing) == 1 and "Billing works without them" in missing[0]["message"]
    ref = {r["key"]: r for r in ov["fssai"]["guidance"]["reference"]}
    t = ref["fssai.turnover_thresholds"]
    assert t["value"]["registration_max_turnover"] == "15000000" and t["source_url"].startswith("https://www.fssai.gov.in")
    assert t["verified_on"] == "2026-12-04" and "not legal advice" in ov["fssai"]["guidance"]["disclaimer"]
    assert "not a legal authority" in ov["disclaimer"]
    fssai_item = next(c for c in ov["checklist"] if c["code"] == "fssai")
    assert fssai_item["verified_on"] == "2026-12-04" and fssai_item["links"][0]["url"] == "https://foscos.fssai.gov.in"
    sale = _sale(shop)  # billing is never gated on compliance
    assert shop.get(f"/sales/{sale['id']}/receipt")["fssai_number"] is None


def test_fssai_record_validation_printing_reminders_and_verification(client, admin_engine):  # type: ignore[no-untyped-def]
    shop = make_business(client, "qsr", gst_status="unregistered")
    sid = shop.store_id
    bad = shop.put(f"/compliance/fssai/{sid}", {"status": "recorded", "number": "1234567890123"}, expected=422)
    assert bad["error"]["code"] == "bad_fssai_number"
    assert shop.put(f"/compliance/fssai/{sid}", {"status": "recorded"}, expected=422)["error"]["code"] == "number_required"
    assert (
        shop.put(f"/compliance/fssai/{sid}", {"status": "deemed_category"}, expected=422)["error"]["code"] == "note_required"
    )
    soon = (dt.date.today() + dt.timedelta(days=20)).isoformat()
    out = shop.put(
        f"/compliance/fssai/{sid}",
        {"status": "recorded", "licence_kind": "registration", "number": "1022 6010 0001 23", "valid_until": soon},
    )
    assert out["record"]["number"] == "10226010000123" and out["warnings"]  # registration numbers start with 2
    assert out["record"]["verification_status"] == "self_declared"
    alerts = shop.get("/compliance/alerts")
    assert [a["kind"] for a in alerts] == ["expiring"] and alerts[0]["due_on"] == soon  # 'missing' resolved
    sale = _sale(shop)
    r = shop.get(f"/sales/{sale['id']}/receipt")
    assert r["fssai_number"] == "10226010000123"
    text = shop.get(f"/sales/{sale['id']}/receipt", params={"format": "text"})
    assert "FSSAI Lic. No.: 10226010000123" in text.text
    # platform staff check the number on FoSCoS and mark it verified; any later edit by the business resets that
    staff = platform_user(client, admin_engine, "support")
    staff.post(
        "/admin/compliance/verify",
        {"record_type": "food_licence", "record_id": out["record"]["id"], "note": "Checked on FoSCoS"},
    )
    assert shop.get("/compliance/fssai")["records"][0]["verification_status"] == "verified"
    past = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    out = shop.put(
        f"/compliance/fssai/{sid}",
        {"status": "recorded", "licence_kind": "state_licence", "number": "10226010000123", "valid_until": past},
    )
    assert out["warnings"] == [] and out["record"]["verification_status"] == "self_declared"
    alerts = shop.get("/compliance/alerts")
    assert alerts[0]["kind"] == "expired" and alerts[0]["severity"] == "critical"
    shop.post(f"/compliance/alerts/{alerts[0]['id']}/acknowledge")
    assert shop.get("/compliance/alerts")[0]["status"] == "acknowledged"
    # printing can be turned off; the bill itself is unaffected
    shop.put(f"/compliance/fssai/{sid}", {"status": "recorded", "number": "10226010000123", "print_on_bills": False})
    assert shop.get(f"/sales/{sale['id']}/receipt")["fssai_number"] is None


def test_non_food_business_and_settings(client):  # type: ignore[no-untyped-def]
    shop = make_business(client, "retail", gst_status="unregistered")
    ov = shop.get("/compliance/overview")
    assert ov["settings"]["food_business"] is False and "fssai" not in {c["code"] for c in ov["checklist"]}
    assert not [a for a in ov["alerts"] if a["source_type"] == "food_licence"]
    shop.put("/compliance/settings", {"food_business": True})  # e.g. a retail store that also sells packaged snacks
    ov = shop.get("/compliance/overview")
    assert ov["settings"]["food_business_source"] == "business"
    assert any(a["kind"] == "missing" for a in ov["alerts"])


def test_checklist_items_custom_items_and_rules(client):  # type: ignore[no-untyped-def]
    shop = make_business(client, "restaurant", gst_status="unregistered")
    reqs = {r["code"]: r for r in shop.get("/compliance/requirements")}
    assert "fire_safety" in reqs and "legal_metrology" not in reqs
    fire, epf = reqs["fire_safety"]["id"], reqs["epf_esic"]["id"]
    r = shop.put(f"/compliance/requirements/{fire}/record", {"status": "recorded"}, expected=422)
    assert r["error"]["code"] == "store_required"  # tracked per premises
    r = shop.put(f"/compliance/requirements/{epf}/record", {"status": "not_applicable"}, expected=422)
    assert r["error"]["code"] == "note_required"
    item = shop.put(
        f"/compliance/requirements/{epf}/record",
        {"status": "not_applicable", "applicability_note": "Two family members only, no employees"},
    )
    assert item["store_id"] is None and item["verification_status"] == "self_declared"
    in_10 = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    shop.put(
        f"/compliance/requirements/{fire}/record",
        {"status": "recorded", "reference_number": "FNOC/2026/77", "valid_until": in_10},
        params={"store_id": shop.store_id},
    )
    custom = shop.post("/compliance/requirements", {"title": "Signboard permission", "tracks_expiry": True}, expected=201)
    assert custom["custom"] is True and custom["code"].startswith("custom_signboard")
    ov = shop.get("/compliance/overview")
    fire_row = next(c for c in ov["checklist"] if c["code"] == "fire_safety")["records"][0]
    assert fire_row["status"] == "recorded" and fire_row["reference_number"] == "FNOC/2026/77"
    assert any(
        a["kind"] == "expiring" and a["source_type"] == "business_compliance" and a["severity"] == "warning"
        for a in ov["alerts"]
    )
    assert any(c["code"] == custom["code"] for c in ov["checklist"])
    # another business sees neither the custom item nor these records
    other = make_business(client, "restaurant", gst_status="unregistered")
    assert custom["code"] not in {r["code"] for r in other.get("/compliance/requirements")}
    other_fire = next(c for c in other.get("/compliance/overview")["checklist"] if c["code"] == "fire_safety")
    assert other_fire["records"][0]["status"] == "not_started"


def test_permissions(client):  # type: ignore[no-untyped-def]
    owner = make_business(client, "kirana", gst_status="unregistered")
    cashier = add_member(owner, "cashier")
    manager = add_member(owner, "store_manager")
    cashier.get("/compliance/overview", expected=403)
    manager.get("/compliance/overview")
    manager.put(f"/compliance/fssai/{owner.store_id}", {"status": "pending"}, expected=403)
    owner.put(f"/compliance/fssai/{owner.store_id}", {"status": "pending", "application_reference": "APP123"})
    assert [a["kind"] for a in manager.get("/compliance/alerts")] == ["pending"]
    owner.post(
        "/admin/compliance/verify",
        {"record_type": "food_licence", "record_id": owner.get("/compliance/fssai")["records"][0]["id"]},
        expected=403,
    )  # businesses cannot mark their own records verified
