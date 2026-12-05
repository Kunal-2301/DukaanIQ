import { describe, expect, it } from "vitest";
import fixture from "./totals.fixture.json";
import { allocate, computeBill, divRound, paiseToString, toScaled } from "./totals";

type Case = (typeof fixture.cases)[number];

describe("bill arithmetic matches the server", () => {
  it.each(fixture.cases.map((c, i) => [i, c] as [number, Case]))("case %i", (_i, c) => {
    const r = computeBill(
      { gstStatus: c.gst_status, intraState: c.intra_state, roundOffBills: c.round_off_bills },
      c.lines.map((l) => ({
        unitPrice: l.unit_price,
        qty: l.qty,
        discountAmount: l.discount_amount,
        ratePct: l.rate_pct,
        cessPct: l.cess_pct,
        priceIncludesTax: l.price_includes_tax,
      })),
      c.bill_discount_amount,
    );
    expect(paiseToString(r.grandTotal)).toBe(c.expected.grand_total);
    expect(paiseToString(r.roundOff)).toBe(c.expected.round_off);
    r.lines.forEach((l, i) => {
      const e = c.expected.lines[i];
      expect({
        gross: paiseToString(l.gross),
        discount: paiseToString(l.discount),
        taxable_value: paiseToString(l.taxableValue),
        cgst: paiseToString(l.cgst),
        sgst: paiseToString(l.sgst),
        igst: paiseToString(l.igst),
        cess: paiseToString(l.cess),
        line_total: paiseToString(l.lineTotal),
      }).toEqual(e);
    });
  });
});

describe("helpers", () => {
  it("rounds half away from zero", () => {
    expect(divRound(5n, 2n)).toBe(3n);
    expect(divRound(-5n, 2n)).toBe(-3n);
    expect(divRound(4n, 3n)).toBe(1n);
  });
  it("parses decimals exactly", () => {
    expect(toScaled("12.345", 2)).toBe(1235n);
    expect(toScaled("0.5", 4)).toBe(5000n);
    expect(toScaled("-1.005", 2)).toBe(-101n);
    expect(toScaled(69, 2)).toBe(6900n);
  });
  it("allocates a discount exactly", () => {
    const parts = allocate(1000n, [333n, 333n, 334n]);
    expect(parts.reduce((a, b) => a + b, 0n)).toBe(1000n);
  });
  it("formats paise", () => {
    expect(paiseToString(-5n)).toBe("-0.05");
    expect(paiseToString(123456n)).toBe("1234.56");
  });
});
