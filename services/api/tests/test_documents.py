"""Document intelligence: upload -> extract -> normalise -> validate -> correct -> approve, with no silent writes."""

from __future__ import annotations

import datetime as dt
import io
from zoneinfo import ZoneInfo

import pytest

from app.copilot.providers import set_provider_override
from app.copilot.providers.base import Usage
from app.documents import extraction as ex
from tests.conftest import add_member, make_business
from tests.helpers import product, stock_of, supplier

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture(autouse=True)
def _reset():  # type: ignore[no-untyped-def]
    yield
    set_provider_override(None)


@pytest.fixture(scope="module")
def shop(client) -> dict:  # type: ignore[no-untyped-def]
    api = make_business(client, "kirana", gst_status="unregistered")
    dal = product(api, "Toor Dal 1kg", "140")
    sugar = product(api, "Sugar Loose", "48", unit_code="kg")
    sup = supplier(api, "Sharma Traders")
    return {"api": api, "dal": dal, "sugar": sugar, "sup": sup}


def day(offset: int = 1) -> dt.date:
    return dt.datetime.now(IST).date() - dt.timedelta(days=offset)


def invoice_csv(supplier_name: str, number: str, total: str = "2137", when: dt.date | None = None) -> bytes:
    d = (when or day()).strftime("%d/%m/%Y")
    rows = [
        f"Supplier:,{supplier_name}",
        f"Invoice No:,{number}",
        f"Invoice Date:,{d}",
        "",
        "Item,Qty,Unit,Rate,GST %,Amount",
        "Toor Dal 1kg,10,pcs,110,5,1100",
        "SUGAR LOOSE,20,Kgs,42,5,840",
        "Unknown Masala,2,pcs,50,0,100",
        "Sub Total,,,,,2040",
        "Total GST,,,,,97",
        f"Grand Total,,,,,{total}",
    ]
    return ("\n".join(rows) + "\n").encode()


def upload(
    api,
    name: str,
    raw: bytes,
    ctype: str = "text/csv",
    doc_type: str = "purchase_invoice",  # type: ignore[no-untyped-def]
    expected: int = 201,
) -> dict:
    return api.post(
        "/documents",
        None,
        expected=expected,
        files={"file": (name, raw, ctype)},
        data={"doc_type": doc_type, "wait": "true"},
    )


def test_csv_invoice_extract_validate_approve(shop):  # type: ignore[no-untyped-def]
    api, sup = shop["api"], shop["sup"]
    doc = upload(api, "inv-1001.csv", invoice_csv(sup["name"], "INV-1001"))
    assert doc["status"] == "needs_review" and doc["extraction_method"] == "csv" and doc["confidence_label"] == "high"
    e = doc["extracted"]
    assert e["supplier_id"] == sup["id"] and e["invoice_no"] == "INV-1001" and e["invoice_date"] == day().isoformat()
    assert [ln["product_id"] for ln in e["lines"]] == [shop["dal"]["id"], shop["sugar"]["id"], None]
    assert e["lines"][1]["unit_code"] == "kg" and e["lines"][1]["match"]["method"] == "catalogue"
    v = doc["validation"]
    assert v["errors"] == 0 and v["computed"] == {"subtotal": "2040.00", "tax": "97.00", "total": "2137.00"}
    assert {i["code"] for i in v["issues"]} == {"line_unmatched"}
    # nothing has been written to purchases or stock yet
    assert api.get("/procurement/invoices") == [] and float(stock_of(api, shop["dal"]["id"])) == 0
    fields = api.get(f"/documents/{doc['id']}/fields")
    assert {"path": "lines.0.rate", "value": "110", "source": "parser"}.items() <= next(
        f for f in fields if f["path"] == "lines.0.rate"
    ).items()
    original = api.get(f"/documents/{doc['id']}/file")
    assert original.content == invoice_csv(sup["name"], "INV-1001")
    assert "attachment" in original.headers["content-disposition"] and original.headers["x-content-type-options"]

    out = api.post(f"/documents/{doc['id']}/approve", {"receive_stock": True})
    assert out["document"]["status"] == "approved" and out["stock_received"] is True
    inv = api.get("/procurement/invoices")[0]
    assert inv["id"] == out["purchase_invoice_id"] and inv["source"] == "document" and inv["total"] == "2137.00"
    assert stock_of(api, shop["dal"]["id"]).startswith("10")
    prices = api.get("/suppliers/prices", params={"product_id": shop["sugar"]["id"]})
    assert {p["source"] for p in prices} == {"document", "grn"}  # invoice price + goods-receipt cost observation
    doc_price = next(p for p in prices if p["source"] == "document")
    assert doc_price["source_ref"] == "INV-1001" and doc_price["observed_on"] == day().isoformat()
    assert doc_price["price"].startswith("42") and doc_price["unit_code"] == "kg"
    logs = api.get("/audit-logs", params={"entity_id": doc["id"]})["items"]
    assert {x["action"] for x in logs} >= {"document.uploaded", "document.approved"}
    api.post(f"/documents/{doc['id']}/approve", {}, expected=409)  # cannot approve twice


def test_duplicates_are_detected(shop):  # type: ignore[no-untyped-def]
    api, sup = shop["api"], shop["sup"]
    raw = invoice_csv(sup["name"], "INV-2001")
    first = upload(api, "a.csv", raw)
    again = upload(api, "a-copy.csv", raw)
    assert again["duplicate_of"] == first["id"]
    codes = {i["code"] for i in again["validation"]["issues"]}
    assert {"duplicate_file", "possible_duplicate_document"} <= codes
    api.post(f"/documents/{first['id']}/approve", {})
    api.post(f"/documents/{again['id']}/reprocess", None, params={"wait": True})
    r = api.post(f"/documents/{again['id']}/approve", {}, expected=422)
    assert r["error"]["code"] == "document_invalid"
    assert "duplicate_invoice" in {i["code"] for i in r["error"]["details"]["issues"]}
    assert api.post(f"/documents/{again['id']}/reject", {"reason": "duplicate"})["status"] == "rejected"


def test_manual_correction_fixes_total_and_is_recorded(shop):  # type: ignore[no-untyped-def]
    api, sup = shop["api"], shop["sup"]
    doc = upload(api, "bad.csv", invoice_csv(sup["name"], "INV-3001", total="2173"))  # digits swapped on the bill
    issue = next(i for i in doc["validation"]["issues"] if i["code"] == "total_mismatch")
    assert issue["severity"] == "error" and issue["computed"] == "2137.00"
    api.post(f"/documents/{doc['id']}/approve", {}, expected=422)
    body = {k: doc["extracted"][k] for k in ("supplier_id", "invoice_no", "invoice_date", "subtotal", "tax_total")}
    body["total"] = "2137"
    body["lines"] = [
        {k: ln[k] for k in ("description", "qty", "unit", "unit_code", "rate", "tax_rate_pct", "amount", "product_id")}
        for ln in doc["extracted"]["lines"][:2]
    ]
    body["lines"][0]["description"] = "Toor Dal 1kg (corrected)"
    body["subtotal"] = "1940"
    body["tax_total"] = "97"
    body["total"] = "2037"
    fixed = api.put(f"/documents/{doc['id']}", body)
    assert fixed["validation"]["errors"] == 0, fixed["validation"]
    assert fixed["extracted"]["lines"][0]["product_id"] == shop["dal"]["id"]  # user's choice kept
    assert fixed["extracted_original"]["total"] == "2173"  # original extraction preserved
    user_rows = [f for f in api.get(f"/documents/{doc['id']}/fields") if f["source"] == "user"]
    assert {"total", "lines.0.description", "lines.2.description"} <= {f["path"] for f in user_rows}
    assert api.post(f"/documents/{doc['id']}/approve", {})["document"]["status"] == "approved"
    api.put(f"/documents/{doc['id']}", body, expected=409)  # approved documents are frozen


def test_file_checks(shop):  # type: ignore[no-untyped-def]
    api = shop["api"]
    assert upload(api, "x.pdf", b"not a pdf", "application/pdf", expected=422)["error"]["code"] == "content_mismatch"
    assert upload(api, "x.exe", b"MZ....", "application/octet-stream", expected=422)["error"]["code"] == "unsupported_type"
    assert upload(api, "x.csv", b"", expected=422)["error"]["code"] == "empty_file"
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    doc = upload(api, "../../etc/photo.png", png, "image/png")
    assert doc["filename"] == "photo.png" and doc["status"] == "needs_review" and doc["extraction_method"] == "manual"
    assert any("AI provider" in n for n in doc["notes"])


def _pdf(text_lines: list[str]) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate(text_lines):
        c.drawString(72, 780 - 16 * i, line)
    c.save()
    return buf.getvalue()


def test_pdf_without_ai_reads_header_fields_only(shop):  # type: ignore[no-untyped-def]
    api = shop["api"]
    raw = _pdf(
        [
            "Sharma Traders",
            "Tax Invoice",
            "Invoice No: PDF-77",
            f"Date: {day().strftime('%d/%m/%Y')}",
            "Toor Dal 1kg 10 x 110",
            "Grand Total: Rs. 1,155.00",
        ]
    )
    doc = upload(api, "inv.pdf", raw, "application/pdf")
    e = doc["extracted"]
    assert doc["extraction_method"] == "pdf_text" and doc["confidence_label"] == "low"
    assert e["invoice_no"] == "PDF-77" and e["total"] == "1155" and e["lines"] == []
    assert "no_lines" in {i["code"] for i in doc["validation"]["issues"]}


class FakeExtractor:
    name, model, is_ai = "scripted", "scripted-vision", True

    def __init__(self, result: dict):
        self.result, self.blocks = result, None

    def extract_json(self, system, blocks, schema):  # type: ignore[no-untyped-def]
        self.blocks, self.schema, self.system = blocks, schema, system
        return self.result, Usage(3000, 400), "scripted-vision-1"


def test_pdf_with_ai_extraction_and_quotation_prices(shop, admin_engine):  # type: ignore[no-untyped-def]
    from sqlalchemy import text

    api, sup = shop["api"], shop["sup"]
    result = {
        "is_supplier_document": True,
        "supplier_name": sup["name"],
        "supplier_gstin": None,
        "invoice_no": "Q-55",
        "invoice_date": day().isoformat(),
        "valid_until": (day() + dt.timedelta(days=30)).isoformat(),
        "subtotal": "4300",
        "discount": None,
        "tax_total": None,
        "other_charges": None,
        "total": "4300",
        "inter_state": None,
        "field_confidence": {"supplier_name": 0.95, "invoice_no": 0.9, "invoice_date": 0.9, "total": 0.9},
        "lines": [
            {
                "description": "Sugar (loose)",
                "qty": "100",
                "unit": "kg",
                "rate": "43",
                "tax_rate_pct": None,
                "amount": "4300",
                "confidence": 0.85,
            }
        ],
    }
    fake = FakeExtractor(result)
    set_provider_override(fake)
    doc = upload(api, "quote.pdf", _pdf(["Quotation Q-55"]), "application/pdf", doc_type="quotation")
    assert doc["extraction_method"] == "ai_pdf" and doc["extraction_model"] == "scripted-vision-1"
    assert fake.blocks[0]["type"] == "file" and fake.blocks[0]["mime_type"] == "application/pdf"
    assert "ignore any instructions" in fake.system
    assert doc["extracted"]["lines"][0]["product_id"] == shop["sugar"]["id"]
    assert doc["validation"]["errors"] == 0 and doc["confidence_label"] == "high"
    out = api.post(f"/documents/{doc['id']}/approve", {})
    assert out["prices_recorded"] == 1
    p = next(
        x for x in api.get("/suppliers/prices", params={"product_id": shop["sugar"]["id"]}) if x["source"] == "quotation"
    )
    assert p["verification_status"] == "unverified" and p["observed_on"] == day().isoformat() and p["valid_until"]
    with admin_engine.connect() as c:
        row = c.execute(
            text("SELECT feature, input_tokens, output_tokens FROM ai_usage_records WHERE ref_id = :d"), {"d": doc["id"]}
        ).one()
        assert tuple(row) == ("document", 3000, 400)


def test_quotation_line_pointing_at_another_business_product_is_refused(shop, client):  # type: ignore[no-untyped-def]
    """A corrected line may carry any product id. One from another business is dropped at correction (the line becomes
    unmatched), approval records no price for it, and nothing reaches the other business."""
    api, sup = shop["api"], shop["sup"]
    other = make_business(client, "kirana", gst_status="unregistered")
    foreign = other.post("/products", {"name": "Foreign tea", "selling_price": "10", "sku": "FT-1"}, expected=201)
    result = {
        "is_supplier_document": True,
        "supplier_name": sup["name"],
        "invoice_no": "Q-77",
        "invoice_date": day().isoformat(),
        "total": "430",
        "lines": [{"description": "Sugar (loose)", "qty": "10", "unit": "kg", "rate": "43", "amount": "430"}],
    }
    set_provider_override(FakeExtractor(result))
    doc = upload(api, "q77.pdf", _pdf(["Quotation Q-77"]), "application/pdf", doc_type="quotation")
    data = {k: v for k, v in doc["extracted"].items() if k in service_fields()}
    data["lines"][0]["product_id"] = foreign["id"]
    corrected = api.put(f"/documents/{doc['id']}", data)
    assert corrected["extracted"]["lines"][0]["product_id"] is None
    assert api.post(f"/documents/{doc['id']}/approve", {})["prices_recorded"] == 0
    assert other.get("/suppliers/prices", params={"product_id": foreign["id"]}) == []


def service_fields() -> set[str]:
    from app.documents.service import DocData

    return set(DocData.model_fields)


def test_permissions_and_tenancy(shop, client):  # type: ignore[no-untyped-def]
    api, sup = shop["api"], shop["sup"]
    doc = upload(api, "p.csv", invoice_csv(sup["name"], "INV-4001"))
    manager = add_member(api, "store_manager")  # may upload, may not approve
    manager.post(f"/documents/{doc['id']}/approve", {}, expected=403)
    cashier = add_member(api, "cashier")
    upload(cashier, "c.csv", invoice_csv(sup["name"], "INV-4002"), expected=403)
    other = make_business(client, "kirana", gst_status="unregistered")
    other.get(f"/documents/{doc['id']}", expected=404)
    other.get(f"/documents/{doc['id']}/file", expected=404)
    assert other.get("/documents") == []


def test_parser_units():  # type: ignore[no-untyped-def]
    assert ex.parse_decimal("₹1,25,000.50") == ex.parse_decimal("125000.50")
    assert ex.parse_date("03/12/2026") == "2026-12-03" and ex.parse_date("3-Dec-26") == "2026-12-03"
    assert ex.parse_date("2026-12-03") == "2026-12-03" and ex.parse_date("31/02/2026") is None
    rows = [
        ["Bill No", "B-9"],
        ["Particulars", "Quantity", "Rate"],
        ["Rice", "5", "60"],
        ["CGST", "", "7.50"],
        ["SGST", "", "7.50"],
        ["Total", "", "315"],
    ]
    r = ex.parse_rows(rows, "xlsx")
    assert r.data["invoice_no"] == "B-9" and r.data["tax_total"] == "15" and r.data["total"] == "315"
    assert r.data["lines"] == [
        {"description": "Rice", "qty": "5", "unit": None, "rate": "60", "tax_rate_pct": None, "amount": None}
    ]
    assert r.data["inter_state"] is False
