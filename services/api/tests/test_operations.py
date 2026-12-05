"""Operational acceptance scenarios (PROMPT §25 scenarios 1-4) and core invariants."""

import threading
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from tests.conftest import Api, add_member, make_business
from tests.helpers import grn, product, sell, sell_cash, stock_of, supplier


def D(x) -> Decimal:
    return Decimal(str(x))


# ------------------------------------------------------------------ Scenario 1: unregistered kirana
def test_scenario1_unregistered_kirana(client):
    api = make_business(client, "kirana", gst_status="unregistered")
    tax = api.get("/tax/config")
    assert tax["gst_status"] == "unregistered" and tax["document_type"] == "cash_memo" and tax["gstin"] is None

    rice = product(api, "Sona Masoori Rice", "62", unit_code="kg", conversions=[{"unit_code": "bag", "factor": "25"}])
    milk = product(
        api, "Amul Taaza 500ml", "28", unit_code="pcs", track_expiry=True, shelf_life_days=3, generate_barcode=True
    )
    assert milk["barcodes"][0]["barcode"].startswith("29") and len(milk["barcodes"][0]["barcode"]) == 13
    sup = supplier(api, "Sharma Traders")

    # opening stock for milk, purchase for rice: 2 bags x ₹1250 = 50 kg @ ₹50/kg
    api.post("/inventory/opening", {"items": [{"product_id": milk["id"], "qty": "20", "unit_cost": "24"}]}, expected=201)
    g = grn(api, sup["id"], [{"product_id": rice["id"], "qty": "2", "unit_code": "bag", "unit_cost": "1250"}])
    assert g["items"][0]["stock_qty"] == "50.0000" and g["items"][0]["stock_unit_cost"] == "50.000000"
    assert stock_of(api, rice["id"]) == "50.0000"

    # barcode lookup at the POS
    found = api.get(f"/products/lookup?code={milk['barcodes'][0]['barcode']}")
    assert found["id"] == milk["id"]

    # sale: 2.5 kg rice (155) + 2 milk (56) = 211, ordinary bill, no GST
    sale = sell_cash(api, [{"product_id": rice["id"], "qty": "2.5"}, {"product_id": milk["id"], "qty": "2"}], "211")
    assert sale["document_type"] == "cash_memo"
    assert sale["tax_total"] == "0.00" and sale["grand_total"] == "211.00"
    assert sale["cogs_total"] == "173.00"  # 2.5*50 + 2*24
    assert stock_of(api, rice["id"]) == "47.5000" and stock_of(api, milk["id"]) == "18.0000"
    receipt = api.get(f"/sales/{sale['id']}/receipt?format=text", expected=200)
    assert "BILL / CASH MEMO" in receipt.text and "GSTIN" not in receipt.text and "CGST" not in receipt.text
    pdf = api.get(f"/sales/{sale['id']}/receipt?format=pdf", expected=200)
    assert pdf.content[:4] == b"%PDF"

    # expenses + profitability inputs
    cats = {c["code"]: c for c in api.get("/expenses/categories")}
    api.post(
        "/expenses", {"category_id": cats["electricity"]["id"], "amount": "1500", "expense_date": "2026-12-01"}, expected=201
    )
    summary = api.get("/sales/summary")
    assert summary["bills"] >= 1 and D(summary["gross_profit"]) == D("38.00")

    # ledger and cache agree
    rec = api.get(f"/inventory/reconcile/{rice['id']}")
    assert rec["consistent"] is True


def test_idempotent_sale_replay(kirana: Api):
    p = product(kirana, "Parle-G", "10")
    kirana.post("/inventory/opening", {"items": [{"product_id": p["id"], "qty": "100", "unit_cost": "8"}]}, expected=201)
    body = {
        "client_txn_id": f"txn-{uuid.uuid4()}",
        "lines": [{"product_id": p["id"], "qty": "3"}],
        "payments": [{"method": "upi", "amount": "30", "reference": "UPI123"}],
    }
    first = kirana.post("/sales", body, expected=201)
    second = kirana.post("/sales", body, expected=200)
    assert second["id"] == first["id"] and second["replayed"] is True
    assert stock_of(kirana, p["id"]) == "97.0000"  # deducted once
    assert first["payments"][0]["verification_status"] == "recorded"  # UPI recorded, not verified


def test_concurrent_sales_same_item_and_duplicate_submissions(app, kirana: Api):
    p = product(kirana, "Maggi", "14")
    kirana.post("/inventory/opening", {"items": [{"product_id": p["id"], "qty": "50", "unit_cost": "11"}]}, expected=201)
    dup_id = f"txn-{uuid.uuid4()}"
    results: list[int] = []

    def worker(i: int) -> None:
        with TestClient(app) as c:
            cid = dup_id if i < 4 else f"txn-{uuid.uuid4()}"
            r = c.post(
                "/api/v1/sales",
                headers=kirana.headers(),
                json={
                    "client_txn_id": cid,
                    "lines": [{"product_id": p["id"], "qty": "1"}],
                    "payments": [{"method": "cash", "amount": "14"}],
                },
            )
            results.append(r.status_code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(s in (200, 201) for s in results), results
    # 4 submissions of the same bill => 1 sale; plus 6 distinct bills => 7 units sold
    assert stock_of(kirana, p["id"]) == "43.0000"
    assert kirana.get(f"/inventory/reconcile/{p['id']}")["consistent"] is True


def test_payment_validation_and_card_safety(kirana: Api):
    p = product(kirana, "Soap", "40")
    r = sell(kirana, [{"product_id": p["id"], "qty": "1"}], [{"method": "cash", "amount": "30"}], expected=422)
    assert r["error"]["code"] == "payment_mismatch"
    r = sell(
        kirana,
        [{"product_id": p["id"], "qty": "1"}],
        [{"method": "card", "amount": "40", "reference": "4111 1111 1111 1111"}],
        expected=422,
    )
    sale = sell(
        kirana,
        [{"product_id": p["id"], "qty": "1"}],
        [{"method": "cash", "amount": "20", "tendered_amount": "50"}, {"method": "upi", "amount": "20"}],
    )
    cash = next(x for x in sale["payments"] if x["method"] == "cash")
    assert cash["change_given"] == "30.00"
    r = sell(kirana, [{"product_id": p["id"], "qty": "1"}], [{"method": "credit", "amount": "40"}], expected=422)


# ------------------------------------------------------------------ GST engine
def test_gst_regular_inclusive_exclusive_and_composition(client):
    api = make_business(client, "retail", gst_status="regular", gstin="07AAACS1234A1Z5")
    incl = product(api, "Shirt", "118", tax_rate_code="GST_18", hsn_code="6205", track_inventory=False)
    excl = product(api, "Belt", "100", tax_rate_code="GST_18", price_includes_tax=False, track_inventory=False)
    sale = sell_cash(api, [{"product_id": incl["id"], "qty": "1"}], "118")
    assert sale["document_type"] == "tax_invoice"
    assert (sale["taxable_value"], sale["cgst"], sale["sgst"], sale["igst"]) == ("100.00", "9.00", "9.00", "0.00")
    sale2 = sell_cash(api, [{"product_id": excl["id"], "qty": "1"}], "118")
    assert sale2["taxable_value"] == "100.00" and sale2["tax_total"] == "18.00"
    inter = sell_cash(api, [{"product_id": incl["id"], "qty": "1"}], "118", place_of_supply_state="27")
    assert inter["igst"] == "18.00" and inter["cgst"] == "0.00"
    text = api.get(f"/sales/{sale['id']}/receipt?format=text&width=80", expected=200).text
    assert "TAX INVOICE" in text and "GSTIN: 07AAACS1234A1Z5" in text and "CGST @9%" in text

    # switching to composition: bill of supply, no tax collected; old invoice keeps its snapshot
    api.put("/tax/config", {"gst_status": "composition", "gstin": "07AAACS1234A1Z5", "composition_category": "trader"})
    comp = sell_cash(api, [{"product_id": incl["id"], "qty": "1"}], "118")
    assert comp["document_type"] == "bill_of_supply" and comp["tax_total"] == "0.00"
    receipt = api.get(f"/sales/{comp['id']}/receipt")
    assert any("not eligible to collect tax" in n for n in receipt["notes"])
    old = api.get(f"/sales/{sale['id']}")
    assert old["document_type"] == "tax_invoice" and old["cgst"] == "9.00"
    assert len(api.get("/tax/history")) >= 1
    api.put("/tax/config", {"gst_status": "regular"}, expected=422)  # GSTIN required


def test_rounding_and_bill_discount_allocation(client):
    api = make_business(client, "kirana", gst_status="regular", gstin="07AAACS1234A1Z5")
    a = product(api, "Item A", "33.33", tax_rate_code="GST_5", track_inventory=False)
    b = product(api, "Item B", "66.67", tax_rate_code="GST_18", track_inventory=False)
    # 100.00 gross, 10 bill discount split 3.33/6.67
    sale = sell_cash(
        api, [{"product_id": a["id"], "qty": "1"}, {"product_id": b["id"], "qty": "1"}], "90", bill_discount_amount="10"
    )
    assert sale["discount_total"] == "10.00" and sale["grand_total"] == "90.00"
    items = sale["items"]
    assert D(items[0]["discount_amount"]) + D(items[1]["discount_amount"]) == D("10.00")
    for it in items:  # every line: taxable + taxes == line total exactly
        assert D(it["taxable_value"]) + D(it["cgst"]) + D(it["sgst"]) == D(it["line_total"])


# ------------------------------------------------------------------ Scenario 2: QSR with recipes
def test_scenario2_qsr_recipe_consumption(client):
    api = make_business(client, "qsr", gst_status="unregistered")
    bun = product(api, "Burger bun", product_type="ingredient", unit_code="pcs")
    patty = product(api, "Veg patty", product_type="ingredient", unit_code="pcs")
    cheese = product(api, "Cheese slice", product_type="ingredient", unit_code="pcs")
    sauce = product(api, "Burger sauce", product_type="ingredient", unit_code="kg")
    veg = product(api, "Lettuce & onion", product_type="ingredient", unit_code="kg", is_perishable=True)
    box = product(api, "Burger box", product_type="ingredient", unit_code="pcs")
    burger = product(api, "Veg Cheese Burger", "120", product_type="menu_item", unit_code="portion")
    assert burger["track_inventory"] is False
    sup = supplier(api, "Bakery")
    grn(
        api,
        sup["id"],
        [
            {"product_id": bun["id"], "qty": "50", "unit_cost": "5"},
            {"product_id": patty["id"], "qty": "50", "unit_cost": "18"},
            {"product_id": cheese["id"], "qty": "50", "unit_cost": "9"},
            {"product_id": sauce["id"], "qty": "2", "unit_cost": "250"},
            {"product_id": veg["id"], "qty": "3", "unit_cost": "60"},
            {"product_id": box["id"], "qty": "100", "unit_cost": "3"},
        ],
    )
    api.post(
        "/recipes",
        {
            "product_id": burger["id"],
            "items": [
                {"ingredient_id": bun["id"], "qty": "1", "unit_code": "pcs"},
                {"ingredient_id": patty["id"], "qty": "1", "unit_code": "pcs"},
                {"ingredient_id": cheese["id"], "qty": "1", "unit_code": "pcs"},
                {"ingredient_id": sauce["id"], "qty": "20", "unit_code": "g"},
                {"ingredient_id": veg["id"], "qty": "30", "unit_code": "g", "wastage_pct": "10"},
                {"ingredient_id": box["id"], "qty": "1", "unit_code": "pcs", "is_packaging": True},
            ],
        },
        expected=201,
    )
    costing = api.get(f"/products/{burger['id']}/costing")
    # 5 + 18 + 9 + 0.02*250 + 0.033*60 + 3 = 41.98
    assert costing["cost_per_portion"] == "41.98" and costing["contribution_per_portion"] == "78.02"

    sale = sell_cash(api, [{"product_id": burger["id"], "qty": "3"}], "360")
    assert sale["cogs_total"] == "125.94"
    assert stock_of(api, bun["id"]) == "47.0000"
    assert stock_of(api, sauce["id"]) == "1.9400"
    assert stock_of(api, veg["id"]) == "2.9010"
    assert stock_of(api, box["id"]) == "97.0000"

    # recipe revision creates a new version; old version kept
    api.post(
        "/recipes",
        {
            "product_id": burger["id"],
            "items": [
                {"ingredient_id": bun["id"], "qty": "1", "unit_code": "pcs"},
                {"ingredient_id": patty["id"], "qty": "2", "unit_code": "pcs"},
            ],
        },
        expected=201,
    )
    versions = api.get(f"/recipes/by-product/{burger['id']}")
    assert versions["active"]["version"] == 2 and len(versions["versions"]) == 2

    # wastage reduces stock and is valued
    w = api.post(
        "/inventory/wastage", {"product_id": veg["id"], "qty": "200", "unit_code": "g", "reason": "spoiled"}, expected=201
    )
    assert w["value"] == "12.00"


# ------------------------------------------------------------------ Scenario 3: restaurant
def test_scenario3_restaurant_tables_kot_bill(client):
    api = make_business(client, "restaurant", gst_status="regular", gstin="07AAACR1234A1Z5")
    rice = product(api, "Basmati rice", product_type="ingredient", unit_code="kg")
    paneer = product(api, "Paneer", product_type="ingredient", unit_code="kg")
    biryani = product(api, "Paneer Biryani", "250", product_type="menu_item", tax_rate_code="GST_5")
    lassi = product(api, "Sweet Lassi", "80", product_type="menu_item", tax_rate_code="GST_5")
    sup = supplier(api)
    grn(
        api,
        sup["id"],
        [
            {"product_id": rice["id"], "qty": "10", "unit_cost": "120"},
            {"product_id": paneer["id"], "qty": "5", "unit_cost": "380"},
        ],
    )
    api.post(
        "/recipes",
        {
            "product_id": biryani["id"],
            "items": [
                {"ingredient_id": rice["id"], "qty": "150", "unit_code": "g"},
                {"ingredient_id": paneer["id"], "qty": "100", "unit_code": "g"},
            ],
        },
        expected=201,
    )

    t = api.post("/restaurant/tables", {"name": "T1", "area": "Hall", "seats": 4}, expected=201)
    order = api.post("/restaurant/orders", {"table_id": t["id"], "covers": 2}, expected=201)
    api.post("/restaurant/orders", {"table_id": t["id"]}, expected=409)  # table occupied
    api.post(f"/restaurant/orders/{order['id']}/items", {"items": [{"product_id": biryani["id"], "qty": "2"}]})
    kot1 = api.post(f"/restaurant/orders/{order['id']}/kot", expected=201)
    queue = api.get("/restaurant/kitchen")
    assert any(k["id"] == kot1["id"] and k["table"] == "T1" for k in queue)
    api.post(f"/restaurant/kots/{kot1['id']}/status", {"status": "preparing"})
    api.post(f"/restaurant/kots/{kot1['id']}/status", {"status": "served"}, expected=422)  # must be ready first
    api.post(f"/restaurant/kots/{kot1['id']}/status", {"status": "ready"})
    api.post(f"/restaurant/orders/{order['id']}/items", {"items": [{"product_id": lassi["id"], "qty": "2"}]})
    api.post(f"/restaurant/orders/{order['id']}/kot", expected=201)
    tables = api.get("/restaurant/tables")
    assert tables[0]["status"] == "occupied" and tables[0]["running_total"] == "660.00"
    takeaway = api.post("/restaurant/orders", {"channel": "takeaway"}, expected=201)
    listed = {o["id"]: o for o in api.get("/restaurant/orders")}
    assert listed[order["id"]]["table"] == "T1" and listed[order["id"]]["running_total"] == "660.00"
    assert listed[takeaway["id"]]["channel"] == "takeaway" and listed[takeaway["id"]]["table"] is None

    bill = api.post(
        f"/restaurant/orders/{order['id']}/bill",
        {"payments": [{"method": "card", "amount": "660", "reference": "1234"}]},
        expected=201,
    )
    assert bill["document_type"] == "tax_invoice" and bill["channel"] == "dine_in"
    assert bill["grand_total"] == "660.00" and D(bill["tax_total"]) == D("31.43")
    again = api.post(
        f"/restaurant/orders/{order['id']}/bill", {"payments": [{"method": "card", "amount": "660"}]}, expected=200
    )
    assert again["id"] == bill["id"]
    assert stock_of(api, rice["id"]) == "9.7000" and stock_of(api, paneer["id"]) == "4.8000"
    assert api.get("/restaurant/tables")[0]["status"] == "free"
    assert [o["id"] for o in api.get("/restaurant/orders")] == [takeaway["id"]]


# ------------------------------------------------------------------ Scenario 4: retail variants + return
def test_scenario4_retail_variants_return(client):
    api = make_business(client, "retail", gst_status="unregistered")
    tee = product(api, "Cotton T-Shirt", "499", sku="TEE")
    variants = api.post(
        f"/products/{tee['id']}/variants", {"attributes": {"size": ["S", "M", "L"], "colour": ["Red", "Blue"]}}, expected=201
    )
    assert len(variants) == 6
    assert all(v["barcodes"] and v["sku"].startswith("TEE-") for v in variants)
    assert api.get(f"/products/{tee['id']}")["product_type"] == "variant_parent"
    red_m = next(v for v in variants if v["variant_attributes"] == {"size": "M", "colour": "Red"})
    sup = supplier(api)
    grn(api, sup["id"], [{"product_id": v["id"], "qty": "10", "unit_cost": "220"} for v in variants])
    found = api.get(f"/products/lookup?code={red_m['barcodes'][0]['barcode']}")
    assert found["id"] == red_m["id"]
    sale = sell_cash(api, [{"product_id": red_m["id"], "qty": "2"}], "998")
    assert stock_of(api, red_m["id"]) == "8.0000"
    ret = api.post(
        f"/sales/{sale['id']}/returns",
        {
            "client_txn_id": f"ret-{uuid.uuid4()}",
            "reason": "Size issue",
            "restock": True,
            "lines": [{"sale_item_id": sale["items"][0]["id"], "qty": "1"}],
        },
        expected=201,
    )
    assert ret["refund_total"] == "499.00" and ret["return_number"].startswith("R")
    assert stock_of(api, red_m["id"]) == "9.0000"
    assert api.get(f"/sales/{sale['id']}")["status"] == "partially_returned"
    api.post(
        f"/sales/{sale['id']}/returns",
        {
            "client_txn_id": f"ret-{uuid.uuid4()}",
            "reason": "again",
            "lines": [{"sale_item_id": sale["items"][0]["id"], "qty": "2"}],
        },
        expected=422,
    )  # only 1 left
    # cannot sell the parent template
    sell_cash(api, [{"product_id": tee["id"], "qty": "1"}], "499", expected=422)


def test_void_reverses_stock(kirana: Api):
    p = product(kirana, "Tea 250g", "120")
    kirana.post("/inventory/opening", {"items": [{"product_id": p["id"], "qty": "10", "unit_cost": "95"}]}, expected=201)
    sale = sell_cash(kirana, [{"product_id": p["id"], "qty": "4"}], "480")
    voided = kirana.post(f"/sales/{sale['id']}/void", {"reason": "Customer cancelled"})
    assert voided["status"] == "voided" and voided["grand_total"] == "480.00"  # amounts preserved
    assert stock_of(kirana, p["id"]) == "10.0000"
    kirana.post(f"/sales/{sale['id']}/void", {"reason": "again"}, expected=422)
    assert kirana.get("/sales/summary")["voided_bills"] >= 1


def test_batches_fefo(kirana: Api):
    p = product(kirana, "Curd 400g", "35", track_expiry=True)
    sup = supplier(kirana)
    grn(kirana, sup["id"], [{"product_id": p["id"], "qty": "5", "unit_cost": "28", "expiry_date": "2027-01-20"}])
    grn(kirana, sup["id"], [{"product_id": p["id"], "qty": "5", "unit_cost": "29", "expiry_date": "2026-12-10"}])
    sell_cash(kirana, [{"product_id": p["id"], "qty": "6"}], "210")
    exp = {e["expiry_date"]: e["qty_remaining"] for e in kirana.get("/inventory/expiring?days=400")}
    assert exp == {"2027-01-20": "4.0000"}  # the earlier-expiring batch was consumed first


# ------------------------------------------------------------------ procurement workflow
def test_procurement_po_approval_grn_invoice(client):
    owner = make_business(client, "kirana", gst_status="unregistered")
    pm = add_member(owner, "procurement_manager")
    oil = product(owner, "Sunflower Oil 1L", "160", conversions=[{"unit_code": "carton", "factor": "12"}])
    sup = supplier(owner, "Oil Distributor")
    po = pm.post(
        "/procurement/orders",
        {
            "supplier_id": sup["id"],
            "submit": True,
            "items": [{"product_id": oil["id"], "qty": "2", "unit_code": "carton", "unit_price": "1500"}],
        },
        expected=201,
    )
    assert po["status"] == "pending_approval" and po["total"] == "3000.00"
    pm.post(f"/procurement/orders/{po['id']}/approve", expected=403)  # cannot approve own PO
    owner.post(f"/procurement/orders/{po['id']}/approve")
    line = po["items"][0]
    pm.post(
        "/procurement/grns",
        {
            "supplier_id": sup["id"],
            "po_id": po["id"],
            "items": [
                {"product_id": oil["id"], "po_item_id": line["id"], "qty": "5", "unit_code": "carton", "unit_cost": "1500"}
            ],
        },
        expected=422,
    )  # over-receipt
    g = pm.post(
        "/procurement/grns",
        {
            "supplier_id": sup["id"],
            "po_id": po["id"],
            "client_txn_id": "grn-abc-123",
            "items": [
                {"product_id": oil["id"], "po_item_id": line["id"], "qty": "1", "unit_code": "carton", "unit_cost": "1600"}
            ],
        },
        expected=201,
    )
    assert any("differs from PO price" in w for w in g["warnings"])
    assert owner.get(f"/procurement/orders/{po['id']}")["status"] == "partially_received"
    assert stock_of(owner, oil["id"]) == "12.0000"
    inv = {
        "supplier_id": sup["id"],
        "invoice_no": "INV-77",
        "invoice_date": "2026-12-02",
        "total": "1600",
        "items": [{"product_id": oil["id"], "description": "Oil carton", "qty": "1", "unit_code": "carton", "rate": "1600"}],
    }
    pm.post("/procurement/invoices", inv, expected=201)
    dup = pm.post("/procurement/invoices", inv, expected=409)
    assert dup["error"]["code"] == "duplicate_invoice"
    bad = pm.post("/procurement/invoices", {**inv, "invoice_no": "INV-78", "total": "1700"}, expected=422)
    assert bad["error"]["code"] == "total_mismatch"
    summary = owner.get(f"/suppliers/{sup['id']}/summary")
    assert summary["balance"]["outstanding"] == "1600.00"
    cmp_ = owner.get(f"/suppliers/compare/{oil['id']}")
    assert cmp_["options"][0]["price_per_stock_unit"] == "133.333333"


# ------------------------------------------------------------------ role limits
def test_cashier_discount_limit_and_inventory_limit(kirana: Api):
    p = product(kirana, "Ghee 1L", "600")
    kirana.post("/inventory/opening", {"items": [{"product_id": p["id"], "qty": "100", "unit_cost": "500"}]}, expected=201)
    cashier = add_member(kirana, "cashier")
    r = sell(
        cashier,
        [{"product_id": p["id"], "qty": "1", "discount_amount": "120"}],
        [{"method": "cash", "amount": "480"}],
        expected=403,
    )
    assert r["error"]["code"] == "discount_override_required"
    sell(cashier, [{"product_id": p["id"], "qty": "1", "discount_amount": "50"}], [{"method": "cash", "amount": "550"}])
    cashier.post(
        "/inventory/adjustments",
        {"reason_code": "damage", "items": [{"product_id": p["id"], "qty_delta": "-1"}]},
        expected=403,
    )
    inv_mgr = add_member(kirana, "inventory_manager")
    r = inv_mgr.post(
        "/inventory/adjustments",
        {"reason_code": "damage", "items": [{"product_id": p["id"], "qty_delta": "-30"}]},
        expected=403,
    )  # 30 x 500 = 15000 > 10000 limit
    assert r["error"]["code"] == "adjustment_limit_exceeded"
    inv_mgr.post(
        "/inventory/adjustments",
        {"reason_code": "damage", "items": [{"product_id": p["id"], "qty_delta": "-2"}]},
        expected=201,
    )


def test_register_session_close(kirana: Api):
    p = product(kirana, "Pen", "10")
    reg = kirana.post("/registers", {"name": "Counter 1"}, expected=201)
    rs = kirana.post("/register-sessions", {"register_id": reg["id"], "opening_float": "500"}, expected=201)
    sell(kirana, [{"product_id": p["id"], "qty": "5"}], [{"method": "cash", "amount": "50"}], register_session_id=rs["id"])
    sell(kirana, [{"product_id": p["id"], "qty": "3"}], [{"method": "upi", "amount": "30"}], register_session_id=rs["id"])
    kirana.post(f"/register-sessions/{rs['id']}/cash", {"direction": "out", "amount": "20", "reason": "Tea"}, expected=201)
    closed = kirana.post(f"/register-sessions/{rs['id']}/close", {"counted_cash": "525"})
    assert closed["expected_cash"] == "530.00" and closed["variance"] == "-5.00"
    assert closed["totals"]["by_method"]["upi"]["amount"] == "30.00"


def test_stock_count_and_transfer(kirana: Api):
    p = product(kirana, "Salt 1kg", "25")
    kirana.post("/inventory/opening", {"items": [{"product_id": p["id"], "qty": "40", "unit_cost": "18"}]}, expected=201)
    count = kirana.post("/inventory/counts", {"product_ids": [p["id"]]}, expected=201)
    kirana.put(f"/inventory/counts/{count['id']}", {"counts": {p["id"]: "37"}})
    posted = kirana.post(f"/inventory/counts/{count['id']}/post")
    assert posted["items"][0]["variance_qty"] == "-3.0000" and posted["variance_value"] == "-54.00"
    b2 = kirana.post("/stores", {"name": "Branch 2", "code": "BR2"}, expected=201)
    tr = kirana.post(
        "/inventory/transfers", {"to_store_id": b2["id"], "items": [{"product_id": p["id"], "qty": "7"}]}, expected=201
    )
    assert stock_of(kirana, p["id"]) == "30.0000"
    branch = Api(kirana.c, kirana.token, kirana.org_id, b2["id"])
    branch.post(f"/inventory/transfers/{tr['id']}/receive")
    assert stock_of(branch, p["id"]) == "7.0000"


def test_customer_credit_loyalty_privacy(kirana: Api):
    kirana.put("/customers/loyalty-settings", {"enabled": True, "points_per_100": 2})
    p = product(kirana, "Biscuits", "250", track_inventory=False)
    sale = sell(
        kirana,
        [{"product_id": p["id"], "qty": "2"}],
        [{"method": "credit", "amount": "500"}],
        customer_phone="9876543210",
        customer_name="Ramesh",
    )
    cust = kirana.get(f"/customers/{sale['customer_id']}")
    assert cust["credit_balance"] == "500.00" and cust["loyalty_points"] == 10 and cust["visit_count"] == 1
    kirana.post(f"/customers/{cust['id']}/credit-payments", {"amount": "500", "method": "upi"})
    export = kirana.get(f"/customers/{cust['id']}/export")
    assert export["profile"]["phone"] == "9876543210" and len(export["purchases"]) == 1
    anon = kirana.post(f"/customers/{cust['id']}/anonymise")
    assert anon["phone"] is None and anon["name"] is None
    assert kirana.get(f"/sales/{sale['id']}")["customer_name"] is None
    assert kirana.get(f"/sales/{sale['id']}")["grand_total"] == "500.00"  # financial record intact


def test_product_reads_show_each_products_own_cost(client):  # type: ignore[no-untyped-def]
    """Regression: attach_stock read the loop variable of the previous loop, so every product showed the cost of the
    last stock row (or the request crashed when the store had none)."""
    api = make_business(client, "retail")
    fresh = product(api, "No stock yet", "10")
    assert api.get(f"/products/{fresh['id']}")["avg_cost"] is None  # crashed before the fix
    cheap, dear = product(api, "Cheap", "20"), product(api, "Dear", "500")
    api.post(
        "/inventory/opening",
        {
            "items": [
                {"product_id": cheap["id"], "qty": "5", "unit_cost": "12"},
                {"product_id": dear["id"], "qty": "2", "unit_cost": "350"},
            ]
        },
        expected=201,
    )
    costs = {p["name"]: p["avg_cost"] for p in api.get("/products", params={"limit": 50})["items"]}
    assert Decimal(costs["Cheap"]) == Decimal("12") and Decimal(costs["Dear"]) == Decimal("350")
    assert costs["No stock yet"] is None
    assert Decimal(api.get(f"/products/{cheap['id']}")["avg_cost"]) == Decimal("12")
