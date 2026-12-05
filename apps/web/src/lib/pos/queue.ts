/* Offline outbox for bills. A bill that cannot reach the server is kept in IndexedDB with its client_txn_id and
   replayed later; the server treats a repeated client_txn_id as the same bill, so a replay never duplicates one
   (even when the first attempt did arrive and only its answer was lost). */

import { createStore, del, entries, get, set, type UseStore } from "idb-keyval";

export type QueuedSale = {
  client_txn_id: string;
  org_id: string;
  store_id: string;
  payload: Record<string, unknown>;
  queued_at: string;
  attempts: number;
  status: "pending" | "failed";
  last_error?: { code: string; message: string };
  provisional_bill_number?: string;
  grand_total: string;
};

export type SendResult =
  | { ok: true; bill_number: string }
  /** the server did not decide (offline, 5xx, session to renew): keep it and stop this round */
  | { ok: false; retry: true; code: string; message: string }
  /** the server refused this bill: keep it for a person to look at, go on with the others */
  | { ok: false; retry: false; code: string; message: string };

let defaultStore: UseStore | null = null;
export function outboxStore(): UseStore {
  defaultStore ??= createStore("dukaaniq-pos", "outbox");
  return defaultStore;
}

export async function enqueue(item: QueuedSale, store = outboxStore()): Promise<void> {
  await set(item.client_txn_id, item, store);
  notify();
}

export async function list(store = outboxStore()): Promise<QueuedSale[]> {
  const rows = (await entries<string, QueuedSale>(store)).map(([, v]) => v);
  return rows.sort((a, b) => a.queued_at.localeCompare(b.queued_at));
}

export async function counts(store = outboxStore()): Promise<{ pending: number; failed: number }> {
  const rows = await list(store);
  return { pending: rows.filter((r) => r.status === "pending").length, failed: rows.filter((r) => r.status === "failed").length };
}

export async function remove(id: string, store = outboxStore()): Promise<void> {
  await del(id, store);
  notify();
}

/** Put a refused bill back in line (after the cause was fixed, e.g. a product reactivated). */
export async function retry(id: string, store = outboxStore()): Promise<void> {
  const row = await get<QueuedSale>(id, store);
  if (row) await set(id, { ...row, status: "pending", last_error: undefined }, store);
  notify();
}

let flushing: Promise<FlushReport> | null = null;
export type FlushReport = { sent: { id: string; bill_number: string }[]; failed: string[]; stoppedBy?: string };

/** Send pending bills oldest first. Only one flush runs at a time. */
export function flush(send: (item: QueuedSale) => Promise<SendResult>, store = outboxStore()): Promise<FlushReport> {
  if (flushing) return flushing;
  flushing = (async () => {
    const report: FlushReport = { sent: [], failed: [] };
    try {
      for (const item of await list(store)) {
        if (item.status !== "pending") continue;
        const r = await send(item);
        if (r.ok) {
          await del(item.client_txn_id, store);
          report.sent.push({ id: item.client_txn_id, bill_number: r.bill_number });
          continue;
        }
        const updated: QueuedSale = { ...item, attempts: item.attempts + 1, last_error: { code: r.code, message: r.message } };
        if (r.retry) {
          await set(item.client_txn_id, updated, store);
          report.stoppedBy = r.code;
          break;
        }
        await set(item.client_txn_id, { ...updated, status: "failed" }, store);
        report.failed.push(item.client_txn_id);
      }
    } finally {
      flushing = null;
      notify();
    }
    return report;
  })();
  return flushing;
}

/** Classify an HTTP outcome for the outbox: retry later, or keep as refused. */
export function classify(status: number, code: string): "retry" | "refused" {
  if (status === 0 || status >= 500 || status === 401 || status === 408 || status === 429) return "retry";
  if (code === "store_managed_by_edge" || code === "network_error") return "retry";
  return "refused";
}

const subs = new Set<() => void>();
function notify() {
  subs.forEach((f) => f());
}
export function subscribe(f: () => void): () => void {
  subs.add(f);
  return () => void subs.delete(f);
}
