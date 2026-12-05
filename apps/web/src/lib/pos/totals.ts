/* Bill arithmetic on the device, identical to the server's (sales.service + tax.compute_line): the server refuses
   payments that do not equal its own total, and offline bills are priced here before the server ever sees them.
   Exact integer arithmetic: money in paise, quantities and rates to 4 decimals, ROUND_HALF_UP (away from zero).
   Checked against cases computed by the server code (totals.fixture.json). */

const E4 = 10_000n;

/** Parse a decimal string to an integer scaled by 10^scale, rounding half up beyond that scale. */
export function toScaled(v: string | number, scale: number): bigint {
  let s = typeof v === "number" ? v.toFixed(Math.max(scale + 2, 6)) : v.trim();
  let neg = false;
  if (s.startsWith("-")) {
    neg = true;
    s = s.slice(1);
  } else if (s.startsWith("+")) s = s.slice(1);
  const [ip = "0", fp = ""] = s.split(".");
  const digits = fp.padEnd(scale + 1, "0");
  let n = BigInt(ip || "0") * 10n ** BigInt(scale) + BigInt(digits.slice(0, scale) || "0");
  if (Number(digits[scale] ?? "0") >= 5) n += 1n;
  return neg ? -n : n;
}

/** Integer division rounding half away from zero (Decimal ROUND_HALF_UP). */
export function divRound(n: bigint, d: bigint): bigint {
  if (d < 0n) return divRound(-n, -d);
  const neg = n < 0n;
  const a = neg ? -n : n;
  const q = (2n * a + d) / (2n * d);
  return neg ? -q : q;
}

export function paiseToString(p: bigint): string {
  const neg = p < 0n;
  const a = neg ? -p : p;
  const r = (a % 100n).toString().padStart(2, "0");
  return `${neg ? "-" : ""}${a / 100n}.${r}`;
}

export type TaxSetup = { gstStatus: string; intraState: boolean; roundOffBills: boolean };

export type CartLine = {
  unitPrice: string; // rupees, as sent to the server
  qty: string; // up to 4 decimals
  discountAmount?: string; // rupees
  ratePct: string; // GST rate excluding cess
  cessPct: string;
  priceIncludesTax: boolean;
};

export type LineResult = {
  gross: bigint;
  discount: bigint;
  taxableValue: bigint;
  cgst: bigint;
  sgst: bigint;
  igst: bigint;
  cess: bigint;
  lineTotal: bigint;
};

export type BillResult = {
  lines: LineResult[];
  gross: bigint;
  discount: bigint;
  taxableValue: bigint;
  tax: bigint;
  roundOff: bigint;
  grandTotal: bigint;
};

/** Split a total across lines proportionally to weights, exact to the paisa, remainder on the last line. */
export function allocate(total: bigint, weights: bigint[]): bigint[] {
  const sw = weights.reduce((a, b) => a + b, 0n);
  if (total === 0n || sw === 0n) return weights.map(() => 0n);
  const out = weights.map((w) => divRound(total * w, sw));
  out[out.length - 1] += total - out.reduce((a, b) => a + b, 0n);
  return out;
}

function computeLine(setup: TaxSetup, amount: bigint, rateE4: bigint, cessE4: bigint, inclusive: boolean): LineResult {
  const zero = { cgst: 0n, sgst: 0n, igst: 0n, cess: 0n };
  const base = { gross: 0n, discount: 0n };
  if (setup.gstStatus !== "regular" || (rateE4 === 0n && cessE4 === 0n)) {
    return { ...base, ...zero, taxableValue: amount, lineTotal: amount };
  }
  const totalE4 = rateE4 + cessE4;
  let taxable: bigint, gst: bigint, cess: bigint, lineTotal: bigint;
  if (inclusive) {
    taxable = divRound(amount * 100n * E4, 100n * E4 + totalE4);
    const taxAll = amount - taxable;
    cess = divRound(taxable * cessE4, 100n * E4);
    gst = taxAll - cess;
    lineTotal = amount;
  } else {
    taxable = amount;
    gst = divRound(taxable * rateE4, 100n * E4);
    cess = divRound(taxable * cessE4, 100n * E4);
    lineTotal = taxable + gst + cess;
  }
  if (setup.intraState) {
    const cgst = divRound(gst, 2n);
    return { ...base, taxableValue: taxable, cgst, sgst: gst - cgst, igst: 0n, cess, lineTotal };
  }
  return { ...base, taxableValue: taxable, cgst: 0n, sgst: 0n, igst: gst, cess, lineTotal };
}

export function computeBill(setup: TaxSetup, lines: CartLine[], billDiscount = "0"): BillResult {
  const pre = lines.map((ln) => {
    const gross = divRound(toScaled(ln.unitPrice, 2) * toScaled(ln.qty, 4), E4);
    return { ln, gross, discount: toScaled(ln.discountAmount ?? "0", 2) };
  });
  const extra = allocate(
    toScaled(billDiscount, 2),
    pre.map((p) => p.gross - p.discount),
  );
  const out: LineResult[] = pre.map((p, i) => {
    const discount = p.discount + extra[i];
    const r = computeLine(setup, p.gross - discount, toScaled(p.ln.ratePct, 4), toScaled(p.ln.cessPct, 4), p.ln.priceIncludesTax);
    return { ...r, gross: p.gross, discount };
  });
  const sum = (f: (l: LineResult) => bigint) => out.reduce((a, l) => a + f(l), 0n);
  const total = sum((l) => l.lineTotal);
  const roundOff = setup.roundOffBills ? divRound(total, 100n) * 100n - total : 0n;
  return {
    lines: out,
    gross: sum((l) => l.gross),
    discount: sum((l) => l.discount),
    taxableValue: sum((l) => l.taxableValue),
    tax: sum((l) => l.cgst + l.sgst + l.igst + l.cess),
    roundOff,
    grandTotal: total + roundOff,
  };
}
