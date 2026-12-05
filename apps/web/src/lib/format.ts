/* Number, money and date formatting. Figures use Indian digit grouping (₹1,23,456) with Latin digits, as printed on
   Indian bills, in both languages. Dates are shown in the business's timezone. */

const inr0 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const inr2 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const num = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
const qtyFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 });

export function toNumber(v: string | number | null | undefined): number {
  if (v === null || v === undefined || v === "") return 0;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : 0;
}

/** ₹1,23,456 (whole rupees) or ₹1,23,456.50 with paise=true. */
export function money(v: string | number | null | undefined, paise = false): string {
  if (v === null || v === undefined || v === "") return "—";
  return (paise ? inr2 : inr0).format(toNumber(v));
}

/** Compact rupees for chart axes: ₹12.4K, ₹3.2L, ₹1.1Cr. */
export function moneyShort(v: number): string {
  const a = Math.abs(v);
  const sign = v < 0 ? "−" : "";
  if (a >= 1e7) return `${sign}₹${(a / 1e7).toFixed(1)}Cr`;
  if (a >= 1e5) return `${sign}₹${(a / 1e5).toFixed(1)}L`;
  if (a >= 1e3) return `${sign}₹${(a / 1e3).toFixed(1)}K`;
  return `${sign}₹${Math.round(a)}`;
}

export function number(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  return num.format(toNumber(v));
}

export function qty(v: string | number | null | undefined, unit?: string): string {
  if (v === null || v === undefined || v === "") return "—";
  const s = qtyFmt.format(toNumber(v));
  return unit ? `${s} ${unit}` : s;
}

export function pct(v: string | number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = toNumber(v);
  return `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toFixed(digits)}%`;
}

export const DEFAULT_TZ = "Asia/Kolkata";

export function date(v: string | Date | null | undefined, tz = DEFAULT_TZ): string {
  if (!v) return "—";
  const d = typeof v === "string" ? new Date(v.length === 10 ? `${v}T00:00:00` : v) : v;
  // plain dates (YYYY-MM-DD) are calendar days already: format them without shifting the timezone
  const opts: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };
  if (typeof v === "string" && v.length === 10) return d.toLocaleDateString("en-IN", opts);
  return d.toLocaleDateString("en-IN", { ...opts, timeZone: tz });
}

export function dateTime(v: string | Date | null | undefined, tz = DEFAULT_TZ): string {
  if (!v) return "—";
  const d = typeof v === "string" ? new Date(v) : v;
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: tz });
}

export function time(v: string | Date | null | undefined, tz = DEFAULT_TZ): string {
  if (!v) return "—";
  const d = typeof v === "string" ? new Date(v) : v;
  return d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", timeZone: tz });
}

/** Today's calendar date (YYYY-MM-DD) in a timezone. */
export function todayIn(tz = DEFAULT_TZ, offsetDays = 0): string {
  const d = new Date(Date.now() + offsetDays * 86_400_000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

export function shiftDate(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** The UTC instant at which a calendar day (YYYY-MM-DD) starts in a timezone, as an ISO string. */
export function dayStartUtc(iso: string, tz = DEFAULT_TZ): string {
  const guess = Date.parse(`${iso}T00:00:00Z`);
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(new Date(guess))
      .map((p) => [p.type, p.value]),
  );
  const local = Date.parse(`${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}:${parts.second}Z`);
  return new Date(guess - (local - guess)).toISOString();
}
