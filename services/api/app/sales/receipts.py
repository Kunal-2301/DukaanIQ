"""Receipt rendering.

- `receipt_data`: structured receipt used by the web POS for browser printing (58mm / 80mm CSS layouts).
- `text_receipt`: fixed-width plain text for thermal printers (32 cols @58mm, 48 cols @80mm). Can be sent raw to
  ESC/POS printers that accept text; device-specific drivers are documented in docs/USER_GUIDE.md.
- `pdf_invoice`: A4 PDF invoice/bill via ReportLab.
"""

from __future__ import annotations

import io
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.compliance.service import fssai_for_receipt
from app.core.money import ZERO, q2
from app.identity.models import User
from app.organisations.models import Organisation, Store
from app.products.models import OrgSetting
from app.sales.models import Sale
from app.tax.service import DOC_TITLE

COMPOSITION_NOTE = "Composition taxable person, not eligible to collect tax on supplies"


def receipt_data(db: Session, sale: Sale) -> dict:
    org = db.get(Organisation, sale.org_id)
    store = db.get(Store, sale.store_id)
    assert org and store
    cashier = db.get(User, sale.cashier_id) if sale.cashier_id else None
    footer_row = db.get(OrgSetting, (org.id, "receipt"))
    footer = (footer_row.value or {}).get("footer") if footer_row else None
    tz = ZoneInfo(store.timezone or org.timezone)
    snap = sale.tax_snapshot or {}
    tax_summary: dict[str, dict] = defaultdict(
        lambda: {"taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO, "cess": ZERO}
    )
    for it in sale.items:
        if sale.document_type == "tax_invoice":
            row = tax_summary[f"{Decimal(it.tax_rate_pct).normalize()}%"]
            for k, attr in (
                ("taxable", "taxable_value"),
                ("cgst", "cgst"),
                ("sgst", "sgst"),
                ("igst", "igst"),
                ("cess", "cess"),
            ):
                row[k] += Decimal(getattr(it, attr))
    notes = []
    if sale.document_type == "bill_of_supply" and snap.get("gst_status") == "composition":
        notes.append(COMPOSITION_NOTE)
    if sale.status == "voided":
        notes.append(f"VOIDED: {sale.void_reason}")
    return {
        "title": DOC_TITLE.get(sale.document_type, "Bill"),
        "document_type": sale.document_type,
        "business_name": snap.get("legal_name") or org.name,
        "trade_name": org.name,
        "store_name": store.name,
        "address": ", ".join(x for x in [store.address_line, store.city, store.pincode] if x),
        "phone": store.phone or org.phone,
        "gstin": snap.get("gstin") if sale.document_type in ("tax_invoice", "bill_of_supply") else None,
        # FSSAI order: food businesses print their 14-digit licence/registration number on bills (when recorded)
        "fssai_number": fssai_for_receipt(db, org, store.id),
        "bill_number": sale.bill_number,
        "date": sale.sold_at.astimezone(tz).strftime("%d-%m-%Y %I:%M %p"),
        "cashier": cashier.full_name if cashier else None,
        "customer_name": sale.customer_name,
        "customer_gstin": sale.customer_gstin,
        "channel": sale.channel,
        "items": [
            {
                "name": it.name,
                "qty": format(Decimal(it.qty).normalize(), "f"),
                "unit": it.unit_code,
                "rate": str(it.unit_price),
                "discount": str(it.discount_amount),
                "amount": str(it.line_total),
                "hsn": it.hsn_code,
                "tax_rate_pct": str(it.tax_rate_pct),
            }
            for it in sale.items
        ],
        "gross_amount": str(sale.gross_amount),
        "discount_total": str(sale.discount_total),
        "offer_discount": str(q2(sum((Decimal(it.promotion_discount) for it in sale.items), ZERO))),
        "loyalty_points_redeemed": sale.loyalty_points_redeemed,
        "loyalty_discount": str(sale.loyalty_discount),
        "taxable_value": str(sale.taxable_value),
        "cgst": str(sale.cgst),
        "sgst": str(sale.sgst),
        "igst": str(sale.igst),
        "cess": str(sale.cess),
        "tax_total": str(sale.tax_total),
        "round_off": str(sale.round_off),
        "grand_total": str(sale.grand_total),
        "tax_summary": [{"rate": k, **{kk: str(q2(vv)) for kk, vv in v.items()}} for k, v in tax_summary.items()],
        "payments": [
            {"method": p.method.upper(), "amount": str(p.amount), "change": str(p.change_given) if p.change_given else None}
            for p in sale.payments
        ],
        "notes": notes,
        "footer": footer or "Thank you! Visit again.",
        "is_demo": sale.is_demo,
        "status": sale.status,
    }


def _money(v: str) -> str:
    return f"{Decimal(v):,.2f}"


def text_receipt(d: dict, width_mm: int = 58) -> str:
    w = 32 if width_mm <= 58 else 48
    out: list[str] = []

    def center(t: str) -> None:
        out.append(t[:w].center(w).rstrip())

    def lr(left: str, right: str) -> None:
        space = w - len(right)
        out.append(left[: max(space - 1, 1)].ljust(space) + right)

    center(d["business_name"])
    if d["trade_name"] != d["business_name"]:
        center(d["trade_name"])
    if d["address"]:
        for i in range(0, len(d["address"]), w):
            center(d["address"][i : i + w])
    if d["phone"]:
        center(f"Ph: {d['phone']}")
    if d["gstin"]:
        center(f"GSTIN: {d['gstin']}")
    if d.get("fssai_number"):
        center(f"FSSAI Lic. No.: {d['fssai_number']}")
    if d["is_demo"]:
        center("*** DEMO DATA - NOT A REAL BILL ***")
    out.append("-" * w)
    center(d["title"].upper())
    lr(f"Bill: {d['bill_number']}", "")
    out.append(d["date"])
    if d["customer_name"]:
        out.append(f"Customer: {d['customer_name']}"[:w])
    out.append("-" * w)
    for it in d["items"]:
        out.append(it["name"][:w])
        lr(f"  {it['qty']} {it['unit']} x {_money(it['rate'])}", _money(it["amount"]))
        if Decimal(it["discount"]):
            lr("  Discount", f"-{_money(it['discount'])}")
    out.append("-" * w)
    if Decimal(d["discount_total"]):
        lr("Total discount", f"-{_money(d['discount_total'])}")
        if Decimal(d.get("offer_discount", "0")):
            lr("  of which offers", f"-{_money(d['offer_discount'])}")
        if d.get("loyalty_points_redeemed"):
            lr(f"  of which {d['loyalty_points_redeemed']} points", f"-{_money(d['loyalty_discount'])}")
    if d["document_type"] == "tax_invoice":
        lr("Taxable value", _money(d["taxable_value"]))
        for t in d["tax_summary"]:
            if Decimal(t["igst"]):
                lr(f"IGST @{t['rate']}", _money(t["igst"]))
            else:
                half = Decimal(t["rate"].rstrip("%")) / 2
                lr(f"CGST @{half.normalize()}%", _money(t["cgst"]))
                lr(f"SGST @{half.normalize()}%", _money(t["sgst"]))
    if Decimal(d["round_off"]):
        lr("Round off", _money(d["round_off"]))
    lr("TOTAL", f"Rs {_money(d['grand_total'])}")
    out.append("-" * w)
    for p in d["payments"]:
        lr(p["method"], _money(p["amount"]))
        if p["change"]:
            lr("Change", _money(p["change"]))
    for n in d["notes"]:
        for i in range(0, len(n), w):
            out.append(n[i : i + w])
    out.append("")
    center(d["footer"])
    return "\n".join(out) + "\n"


def pdf_invoice(d: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title=f"{d['title']} {d['bill_number']}",
    )
    st = getSampleStyleSheet()
    els = [Paragraph(f"<b>{d['business_name']}</b>", st["Title"])]
    meta = [
        d["address"],
        f"Phone: {d['phone']}" if d["phone"] else "",
        f"GSTIN: {d['gstin']}" if d["gstin"] else "",
        f"FSSAI Lic. No.: {d['fssai_number']}" if d.get("fssai_number") else "",
    ]
    els.append(Paragraph("<br/>".join(m for m in meta if m), st["Normal"]))
    if d["is_demo"]:
        els.append(Paragraph("<font color='red'>DEMO DATA — NOT A REAL BILL</font>", st["Normal"]))
    els.append(Spacer(1, 6 * mm))
    els.append(Paragraph(f"<b>{d['title']}</b> &nbsp; No. {d['bill_number']} &nbsp; Date: {d['date']}", st["Heading3"]))
    if d["customer_name"]:
        cust = d["customer_name"] + (f" (GSTIN {d['customer_gstin']})" if d["customer_gstin"] else "")
        els.append(Paragraph(f"Customer: {cust}", st["Normal"]))
    rows = [["#", "Item", "HSN", "Qty", "Rate", "Disc.", "Amount"]]
    for i, it in enumerate(d["items"], 1):
        rows.append(
            [
                str(i),
                it["name"],
                it["hsn"] or "",
                f"{it['qty']} {it['unit']}",
                _money(it["rate"]),
                _money(it["discount"]),
                _money(it["amount"]),
            ]
        )
    t = Table(rows, colWidths=[8 * mm, 62 * mm, 18 * mm, 22 * mm, 22 * mm, 18 * mm, 26 * mm], repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
            ]
        )
    )
    els += [Spacer(1, 3 * mm), t, Spacer(1, 3 * mm)]
    tot = [["Gross amount", _money(d["gross_amount"])], ["Discount", _money(d["discount_total"])]]
    if Decimal(d.get("offer_discount", "0")):
        tot.append(["  of which offers", _money(d["offer_discount"])])
    if d.get("loyalty_points_redeemed"):
        tot.append([f"  of which {d['loyalty_points_redeemed']} loyalty points", _money(d["loyalty_discount"])])
    if d["document_type"] == "tax_invoice":
        tot += [
            ["Taxable value", _money(d["taxable_value"])],
            ["CGST", _money(d["cgst"])],
            ["SGST", _money(d["sgst"])],
            ["IGST", _money(d["igst"])],
        ]
        if Decimal(d["cess"]):
            tot.append(["Cess", _money(d["cess"])])
    tot += [["Round off", _money(d["round_off"])], ["Total (INR)", _money(d["grand_total"])]]
    tt = Table(tot, colWidths=[40 * mm, 30 * mm], hAlign="RIGHT")
    tt.setStyle(
        TableStyle(
            [
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("LINEABOVE", (0, -1), (-1, -1), 0.5, colors.black),
            ]
        )
    )
    els.append(tt)
    pay = ", ".join(f"{p['method']} {_money(p['amount'])}" for p in d["payments"])
    els += [Spacer(1, 4 * mm), Paragraph(f"Paid: {pay}", st["Normal"])]
    for n in d["notes"]:
        els.append(Paragraph(n, st["Italic"]))
    els += [Spacer(1, 6 * mm), Paragraph(d["footer"], st["Normal"])]
    doc.build(els)
    return buf.getvalue()
