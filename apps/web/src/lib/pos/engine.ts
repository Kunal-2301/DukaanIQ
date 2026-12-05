/* POS data and bill submission. Everything the counter needs to bill is cached on the device (catalogue, categories,
   tax setup, store), refreshed whenever the server is reachable. A bill goes straight to the server when it can;
   otherwise it is saved in the outbox with a provisional number and sent later, exactly once. */

import { createStore, get as idbGet, set as idbSet } from "idb-keyval";
import { ApiError, get, post } from "@/lib/api";
import { session } from "@/lib/session";
import { classify, enqueue, flush, type QueuedSale, type SendResult } from "./queue";
import { computeBill, paiseToString, type BillResult, type TaxSetup } from "./totals";

export type PosProduct = {
  id: string;
  name: string;
  local_name: string | null;
  sku: string;
  product_type: string;
  category_id: string | null;
  unit_code: string;
  selling_price: string;
  mrp: string | null;
  min_selling_price: string | null;
  price_includes_tax: boolean;
  tax_rate_code: string | null;
  tax_rate_pct: string;
  cess_pct?: string;
  barcodes: string[];
  is_weighed: boolean;
  stock_qty: string | null;
  variant_attributes: Record<string, string>;
};
export type Category = { id: string; name: string; parent_id: string | null; sort_order: number; is_active: boolean };
export type TaxConfig = {
  gst_status: string;
  gstin: string | null;
  registration_state_code: string | null;
  round_off_bills: boolean;
  document_title: string;
};
export type PosStore = { id: string; name: string; code: string; bill_prefix: string; state_code: string | null };
export type PosData = {
  catalogue: PosProduct[];
  categories: Category[];
  tax: TaxConfig;
  store: PosStore;
  fetched_at: string;
};

let cacheDb: ReturnType<typeof createStore> | null = null;
const cache = () => (cacheDb ??= createStore("dukaaniq-cache", "kv"));
const key = (orgId: string, storeId: string) => `pos:${orgId}:${storeId}`;

export async function loadCached(orgId: string, storeId: string): Promise<PosData | undefined> {
  try {
    return await idbGet<PosData>(key(orgId, storeId), cache());
  } catch {
    return undefined;
  }
}

/** Fetch the counter's data from the server and keep a copy on the device. */
export async function refresh(orgId: string, storeId: string): Promise<PosData> {
  const [catalogue, categories, tax, stores] = await Promise.all([
    get<PosProduct[]>("/pos/catalogue"),
    get<Category[]>("/categories"),
    get<TaxConfig>("/tax/config", undefined, { noStore: true }),
    get<PosStore[]>("/stores", undefined, { noStore: true }),
  ]);
  const store = stores.find((s) => s.id === storeId);
  if (!store) throw new ApiError(404, "store_not_found", "Store not found");
  const data: PosData = { catalogue, categories, tax, store, fetched_at: new Date().toISOString() };
  await idbSet(key(orgId, storeId), data, cache()).catch(() => undefined);
  return data;
}

/* ------------------------------------------------------------------ device identity and offline numbering */

function randomHex(n: number): string {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("").toUpperCase();
}

export function deviceId(): string {
  let id = localStorage.getItem("diq.device");
  if (!id) {
    id = randomHex(4); // 8 hex characters: also used in offline bill numbers, so it stays short
    localStorage.setItem("diq.device", id);
  }
  return id;
}

/** A number the device can print without the server: <prefix><store>/OFF/<device>/<n>, unique per device. */
export function nextProvisionalNumber(store: PosStore): string {
  const k = "diq.offseq";
  const n = Number(localStorage.getItem(k) ?? "0") + 1;
  localStorage.setItem(k, String(n));
  return `${store.bill_prefix}${store.code}/OFF/${deviceId()}/${String(n).padStart(4, "0")}`.slice(0, 40);
}

export function newTxnId(): string {
  return crypto.randomUUID();
}

/* ------------------------------------------------------------------ the bill */

export type CartLine = { product: PosProduct; qty: string };
export type Payment = { method: "cash" | "upi" | "card" | "credit" | "wallet" | "other"; amount: string; reference?: string; tendered_amount?: string };
export type Channel = "counter" | "takeaway" | "delivery" | "dine_in";

export function taxSetup(tax: TaxConfig | undefined): TaxSetup {
  // Bills at the counter are intra-state (place of supply = the shop) unless a customer GSTIN says otherwise; the POS
  // does not take inter-state B2B sales offline.
  return { gstStatus: tax?.gst_status ?? "unknown", intraState: true, roundOffBills: tax?.round_off_bills ?? true };
}

export function priceBill(lines: CartLine[], tax: TaxConfig | undefined, billDiscount: string): BillResult {
  return computeBill(
    taxSetup(tax),
    lines.map((l) => {
      const total = l.product.tax_rate_pct ?? "0";
      const cess = l.product.cess_pct ?? "0";
      return {
        unitPrice: l.product.selling_price,
        qty: l.qty,
        ratePct: String(Number(total) - Number(cess)),
        cessPct: cess,
        priceIncludesTax: l.product.price_includes_tax,
      };
    }),
    billDiscount || "0",
  );
}

export type BillInput = {
  lines: CartLine[];
  payments: Payment[];
  billDiscount: string;
  channel: Channel;
  customer?: { phone?: string; name?: string };
  registerSessionId?: string | null;
  notes?: string;
};

export type SaleOut = {
  id: string;
  bill_number: string;
  grand_total: string;
  round_off: string;
  tax_total: string;
  document_type: string;
  sold_at: string;
  replayed: boolean;
  warnings: string[];
  payments: { method: string; amount: string; change_given: string | null }[];
};

export type SubmitResult =
  | { kind: "saved"; sale: SaleOut }
  | { kind: "queued"; provisional: string; grandTotal: string; txn: string };

function payload(b: BillInput, txn: string, soldAt: string) {
  return {
    client_txn_id: txn,
    lines: b.lines.map((l) => ({ product_id: l.product.id, qty: l.qty })),
    payments: b.payments.map((p) => ({
      method: p.method,
      amount: p.amount,
      ...(p.reference ? { reference: p.reference } : {}),
      ...(p.tendered_amount ? { tendered_amount: p.tendered_amount } : {}),
    })),
    bill_discount_amount: b.billDiscount || "0",
    channel: b.channel,
    customer_phone: b.customer?.phone || null,
    customer_name: b.customer?.name || null,
    register_session_id: b.registerSessionId || null,
    device_id: deviceId(),
    sold_at: soldAt,
    notes: b.notes || null,
  };
}

/**
 * Save a bill. Online: straight to the server. If the server cannot be reached (or fails), the same bill (same id)
 * goes to the outbox as an offline bill with a provisional number and the prices shown on screen, so the replay
 * computes the total the customer paid. A bill the server refused (validation, permissions) is not queued: the
 * cashier sees why and fixes it.
 */
export async function submitBill(b: BillInput, data: PosData, online: boolean): Promise<SubmitResult> {
  const txn = newTxnId();
  const soldAt = new Date().toISOString();
  const body = payload(b, txn, soldAt);
  if (online) {
    try {
      const sale = await post<SaleOut>("/sales", { ...body, origin: "online" });
      return { kind: "saved", sale };
    } catch (e) {
      if (!(e instanceof ApiError) || classify(e.status, e.code) !== "retry" || e.status === 401) throw e;
    }
  }
  const provisional = nextProvisionalNumber(data.store);
  const priced = priceBill(b.lines, data.tax, b.billDiscount);
  const item: QueuedSale = {
    client_txn_id: txn,
    org_id: session.orgId() ?? "",
    store_id: data.store.id,
    payload: {
      ...body,
      lines: b.lines.map((l) => ({ product_id: l.product.id, qty: l.qty, unit_price: l.product.selling_price })),
      origin: "device_offline",
      provisional_bill_number: provisional,
    },
    queued_at: soldAt,
    attempts: 0,
    status: "pending",
    provisional_bill_number: provisional,
    grand_total: paiseToString(priced.grandTotal),
  };
  await enqueue(item);
  return { kind: "queued", provisional, grandTotal: item.grand_total, txn };
}

/** Send queued bills (oldest first). */
export function syncOutbox() {
  return flush(async (item): Promise<SendResult> => {
    try {
      const sale = await post<SaleOut>("/sales", item.payload, { orgId: item.org_id, storeId: item.store_id });
      return { ok: true, bill_number: sale.bill_number };
    } catch (e) {
      const err = e instanceof ApiError ? e : new ApiError(0, "network_error", String(e));
      return classify(err.status, err.code) === "retry"
        ? { ok: false, retry: true, code: err.code, message: err.message }
        : { ok: false, retry: false, code: err.code, message: err.message };
    }
  });
}

/** Plain-text receipt for a bill saved offline (the server's receipt replaces it once the bill is sent). */
export function offlineReceipt(
  b: BillInput,
  data: PosData,
  orgName: string,
  provisional: string,
  priced: BillResult,
  width = 32,
): string {
  const line = (l: string, r = "") => {
    const space = Math.max(1, width - l.length - r.length);
    return (l + " ".repeat(space) + r).slice(0, Math.max(width, l.length + r.length + 1));
  };
  const rule = "-".repeat(width);
  const out = [orgName.slice(0, width), data.store.name.slice(0, width)];
  if (data.tax.gstin) out.push(`GSTIN ${data.tax.gstin}`);
  out.push(rule, `${data.tax.document_title}`, `No. ${provisional}`, new Date().toLocaleString("en-IN"), "(saved offline, provisional)", rule);
  b.lines.forEach((l, i) => {
    out.push(l.product.name.slice(0, width));
    out.push(line(`  ${l.qty} x ${l.product.selling_price}`, paiseToString(priced.lines[i].lineTotal)));
  });
  out.push(rule);
  if (priced.discount > 0n) out.push(line("Discount", `-${paiseToString(priced.discount)}`));
  if (priced.tax > 0n) out.push(line("GST incl.", paiseToString(priced.tax)));
  if (priced.roundOff !== 0n) out.push(line("Round off", paiseToString(priced.roundOff)));
  out.push(line("TOTAL", `Rs ${paiseToString(priced.grandTotal)}`));
  b.payments.forEach((p) => out.push(line(p.method.toUpperCase(), p.amount)));
  out.push(rule, "Thank you");
  return out.join("\n");
}
