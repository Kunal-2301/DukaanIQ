"""Bill-total cases computed by the server's own tax code, for the web POS to check its offline arithmetic against.

The POS computes a bill's total on the device (it must work offline) and the server refuses payments that do not
equal its own total, so both must agree to the paisa. This script runs `tax.compute_line`, the bill-discount
allocation and the rupee round-off on seeded random carts and writes the results to
`apps/web/src/lib/pos/totals.fixture.json`; `src/lib/pos/totals.test.ts` replays them. `tests/test_pos_fixture.py`
fails when the server's rules change and the file was not regenerated.

    uv run python -m app.scripts.pos_totals_fixture
"""

from __future__ import annotations

import json
import random
from decimal import Decimal
from pathlib import Path

from app.core.money import q2
from app.sales.service import _allocate
from app.tax.service import TaxContext, compute_line

FIXTURE = Path(__file__).resolve().parents[4] / "apps" / "web" / "src" / "lib" / "pos" / "totals.fixture.json"

RATES = [("0", "0"), ("5", "0"), ("12", "0"), ("18", "0"), ("28", "0"), ("28", "12"), ("40", "0"), ("3", "0")]


def bill(case: dict) -> dict:
    """Server arithmetic for one cart (mirrors sales.service._create_sale without the database)."""
    ctx = TaxContext(
        gst_status=case["gst_status"],
        intra_state=case["intra_state"],
        document_type="tax_invoice" if case["gst_status"] == "regular" else "bill_of_supply",
    )
    lines = []
    for ln in case["lines"]:
        gross = q2(Decimal(ln["unit_price"]) * Decimal(ln["qty"]))
        lines.append({"gross": gross, "discount": q2(Decimal(ln["discount_amount"]))})
    extra = _allocate(q2(Decimal(case["bill_discount_amount"])), [x["gross"] - x["discount"] for x in lines])
    out_lines = []
    total = Decimal(0)
    for ln, x, e in zip(case["lines"], lines, extra, strict=True):
        discount = x["discount"] + e
        collects = case["gst_status"] == "regular"
        lt = compute_line(
            ctx,
            amount=x["gross"] - discount,
            rate_pct=Decimal(ln["rate_pct"]) if collects else Decimal(0),
            cess_pct=Decimal(ln["cess_pct"]) if collects else Decimal(0),
            price_includes_tax=ln["price_includes_tax"],
        )
        total += lt.line_total
        out_lines.append(
            {
                "gross": str(x["gross"]),
                "discount": str(q2(discount)),
                "taxable_value": str(q2(lt.taxable_value)),
                "cgst": str(q2(lt.cgst)),
                "sgst": str(q2(lt.sgst)),
                "igst": str(q2(lt.igst)),
                "cess": str(q2(lt.cess)),
                "line_total": str(q2(lt.line_total)),
            }
        )
    round_off = Decimal(0)
    if case["round_off_bills"]:
        round_off = total.quantize(Decimal("1"), rounding="ROUND_HALF_UP") - total
    return {"lines": out_lines, "round_off": str(q2(round_off)), "grand_total": str(q2(total + round_off))}


def cases(n: int = 300, seed: int = 20261204) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        lines = []
        for _ in range(rng.randint(1, 6)):
            weighed = rng.random() < 0.25
            price = Decimal(rng.choice([rng.randint(5, 900), rng.randint(1, 99999) / 100]))
            qty = Decimal(rng.randint(50, 25000)) / 1000 if weighed else Decimal(rng.randint(1, 12))
            rate, cess = rng.choice(RATES)
            gross = q2(q2(price) * qty)
            disc = q2(gross * Decimal(rng.choice([0, 0, 0, 5, 10, 12.5])) / 100)
            lines.append(
                {
                    "unit_price": str(q2(price)),
                    "qty": str(qty.quantize(Decimal("0.0001"))),
                    "discount_amount": str(disc),
                    "rate_pct": rate,
                    "cess_pct": cess,
                    "price_includes_tax": rng.random() < 0.6,
                }
            )
        gross_total = sum(
            (q2(Decimal(str(x["unit_price"])) * Decimal(str(x["qty"]))) - Decimal(str(x["discount_amount"])) for x in lines),
            Decimal(0),
        )
        bill_disc = q2(gross_total * Decimal(rng.choice([0, 0, 0, 3, 7.5, 10])) / 100) if i % 3 else Decimal(0)
        case = {
            "gst_status": rng.choice(["regular", "regular", "composition", "unregistered"]),
            "intra_state": rng.random() < 0.85,
            "round_off_bills": rng.random() < 0.8,
            "bill_discount_amount": str(bill_disc),
            "lines": lines,
        }
        case["expected"] = bill(case)
        out.append(case)
    return out


def render() -> str:
    """One compact case per line (diff-friendly, a third of the indented size)."""
    rows = ",\n".join(json.dumps(c, separators=(",", ":")) for c in cases())
    return '{"generated_by":"services/api/app/scripts/pos_totals_fixture.py","cases":[\n' + rows + "\n]}\n"


def main() -> None:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(render())
    print(f"wrote {FIXTURE}")


if __name__ == "__main__":
    main()
