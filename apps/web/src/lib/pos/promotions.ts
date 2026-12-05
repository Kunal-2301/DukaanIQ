/* Offers on the device, identical to the server's engine (services/api/app/promotions/engine.py): the counter applies
   running offers itself (offline too) and the server refuses an offer discount larger than the offer gives. Exact
   integer arithmetic in paise. Checked against cases computed by the server code (promotions.fixture.json).

   A line takes at most one offer; the offer that takes the most off the lines still free goes first (ties: lower id).
   Combos and buy-get offers count whole units and claim every line of the products involved. */

import { allocate, divRound, toScaled } from "./totals";

const E4 = 10_000n;
const E6 = 1_000_000n;
const ALIASES: Record<string, string> = { clearance: "percent_off", happy_hour: "percent_off", combo: "combo_price" };

export type OfferItem = { productId: string; categoryId: string | null; unitPrice: string; qty: string };
export type Offer = { id: string; kind: string; rules: Record<string, unknown> };
export type Applied = { offerId: string; amount: bigint } | null;

const NUM = /^[+-]?(\d+(\.\d*)?|\.\d+)$/;

/** A decimal rule value as an integer scaled by 10^scale, or null when it is not a number. */
function dec(v: unknown, scale: number): bigint | null {
  if (typeof v === "number") return Number.isFinite(v) ? toScaled(String(v), scale) : null;
  if (typeof v !== "string" || !NUM.test(v.trim())) return null;
  return toScaled(v.trim(), scale);
}

const ids = (v: unknown): Set<string> => new Set(Array.isArray(v) ? v.map(String) : []);
const gross = (it: OfferItem): bigint => divRound(toScaled(it.unitPrice, 2) * toScaled(it.qty, 4), E4);
const whole = (qtyE4: bigint): bigint => qtyE4 / E4; // quantities are positive: truncation is floor
const min = (a: bigint, b: bigint) => (a < b ? a : b);

/** What one offer alone takes off each line it claims (lines not free are ignored). Empty: it does not apply. */
export function lineDiscounts(offer: Offer, items: OfferItem[], free?: boolean[]): Map<number, bigint> {
  const kind = ALIASES[offer.kind] ?? offer.kind;
  const r = offer.rules ?? {};
  const idx = items.map((_, i) => i).filter((i) => !free || free[i]);
  const out = new Map<number, bigint>();

  if (kind === "percent_off" || kind === "flat_off") {
    const products = ids(r.product_ids);
    const categories = ids(r.category_ids);
    const everything = products.size === 0 && categories.size === 0;
    const pct = kind === "percent_off" ? dec("percent" in r ? r.percent : r.discount_pct, 6) : null;
    const amount = kind === "flat_off" ? dec(r.amount, 2) : null;
    if (kind === "percent_off" && (pct === null || pct <= 0n || pct > 90n * E6)) return out;
    if (kind === "flat_off" && (amount === null || amount <= 0n)) return out;
    for (const i of idx) {
      const it = items[i];
      if (!(everything || products.has(it.productId) || categories.has(it.categoryId ?? ""))) continue;
      const g = gross(it);
      const d = pct !== null ? divRound(g * pct, 100n * E6) : min(g, divRound(amount! * toScaled(it.qty, 4), E4));
      if (d > 0n) out.set(i, d);
    }
    return out;
  }

  if (kind === "combo_price") {
    const wanted = [...new Set(Array.isArray(r.product_ids) ? r.product_ids.map(String) : [])];
    const price = dec(r.combo_price, 2);
    if (wanted.length < 2 || price === null || price <= 0n) return out;
    const lines = wanted.map((p) => idx.filter((i) => items[i].productId === p));
    if (lines.some((ls) => ls.length === 0)) return out;
    const sets = lines
      .map((ls) => whole(ls.reduce((a, i) => a + toScaled(items[i].qty, 4), 0n)))
      .reduce((a, b) => (b < a ? b : a));
    const prices = lines.map((ls) => toScaled(items[ls[0]].unitPrice, 2));
    const perSet = prices.reduce((a, b) => a + b, 0n) - price;
    if (sets <= 0n || perSet <= 0n) return out;
    const shares = allocate(perSet * sets, prices);
    lines.forEach((ls, k) => {
      for (const i of ls) out.set(i, 0n);
      out.set(ls[0], min(gross(items[ls[0]]), shares[k]));
    });
    return out;
  }

  if (kind === "bogo") {
    const buy = r.product_id ? String(r.product_id) : "";
    const get = r.free_product_id ? String(r.free_product_id) : buy;
    const buyLines = idx.filter((i) => items[i].productId === buy);
    const getLines = idx.filter((i) => items[i].productId === get);
    if (!buy || buyLines.length === 0 || getLines.length === 0) return out;
    const units = (ls: number[]) => whole(ls.reduce((a, i) => a + toScaled(items[i].qty, 4), 0n));
    const bought = units(buyLines);
    const freeUnits = buy === get ? bought / 2n : min(bought, units(getLines));
    if (freeUnits <= 0n) return out;
    for (const i of [...buyLines, ...getLines]) out.set(i, 0n);
    const first = getLines[0];
    out.set(first, min(gross(items[first]), toScaled(items[first].unitPrice, 2) * freeUnits));
    return out;
  }

  return out;
}

/** The offer (id, paise off) each line gets when the given offers run together. */
export function applyOffers(offers: Offer[], items: OfferItem[]): Applied[] {
  const free = items.map(() => true);
  const result: Applied[] = items.map(() => null);
  let remaining = [...offers].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  while (remaining.length) {
    let best: { offer: Offer; total: bigint; d: Map<number, bigint> } | null = null;
    for (const o of remaining) {
      const d = lineDiscounts(o, items, free);
      let total = 0n;
      for (const v of d.values()) total += v;
      if (total > 0n && (best === null || total > best.total)) best = { offer: o, total, d };
    }
    if (!best) break;
    for (const [i, amount] of best.d) {
      free[i] = false;
      if (amount > 0n) result[i] = { offerId: best.offer.id, amount };
    }
    const chosen = best.offer.id;
    remaining = remaining.filter((o) => o.id !== chosen);
  }
  return result;
}

export type Schedule = {
  status?: string;
  store_id: string | null;
  starts_on: string | null;
  ends_on: string | null;
  days_of_week: number[] | null;
  start_hour: number | null;
  end_hour: number | null;
};
export type LocalTime = { date: string; weekday: number; hour: number }; // weekday: Monday = 0

/** Whether an offer runs at this store at this local time. Hours: start up to (not including) end; an end before the
 *  start runs past midnight. */
export function isRunning(o: Schedule, atStore: string, local: LocalTime): boolean {
  if ((o.status ?? "active") !== "active" || (o.store_id && o.store_id !== atStore)) return false;
  if ((o.starts_on && local.date < o.starts_on) || (o.ends_on && local.date > o.ends_on)) return false;
  if (o.days_of_week && o.days_of_week.length && !o.days_of_week.includes(local.weekday)) return false;
  if (o.start_hour !== null || o.end_hour !== null) {
    const start = o.start_hour ?? 0;
    const end = o.end_hour ?? 24;
    const h = local.hour;
    if (start <= end && !(start <= h && h < end)) return false;
    if (start > end && !(h >= start || h < end)) return false;
  }
  return true;
}

const WEEKDAYS: Record<string, number> = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };

/** The business's local date, weekday and hour at an instant. */
export function localTime(at: Date, timeZone: string): LocalTime {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    hourCycle: "h23",
    weekday: "short",
  }).formatToParts(at);
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  return { date: `${get("year")}-${get("month")}-${get("day")}`, weekday: WEEKDAYS[get("weekday")] ?? 0, hour: Number(get("hour")) % 24 };
}
