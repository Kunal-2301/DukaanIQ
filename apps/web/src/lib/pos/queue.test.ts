import "fake-indexeddb/auto";
import { createStore } from "idb-keyval";
import { beforeEach, describe, expect, it } from "vitest";
import { classify, counts, enqueue, flush, list, retry, type QueuedSale, type SendResult } from "./queue";

let n = 0;
let store: ReturnType<typeof createStore>;
beforeEach(() => {
  store = createStore(`test-${++n}`, "outbox");
});

function bill(id: string, at: string): QueuedSale {
  return {
    client_txn_id: id,
    org_id: "o",
    store_id: "s",
    payload: { client_txn_id: id },
    queued_at: at,
    attempts: 0,
    status: "pending",
    grand_total: "100.00",
  };
}

describe("offline outbox", () => {
  it("sends oldest first and removes what the server accepted", async () => {
    await enqueue(bill("b", "2026-12-04T10:02:00Z"), store);
    await enqueue(bill("a", "2026-12-04T10:01:00Z"), store);
    const order: string[] = [];
    const report = await flush(async (i) => {
      order.push(i.client_txn_id);
      return { ok: true, bill_number: `N-${i.client_txn_id}` };
    }, store);
    expect(order).toEqual(["a", "b"]);
    expect(report.sent.map((s) => s.bill_number)).toEqual(["N-a", "N-b"]);
    expect(await list(store)).toEqual([]);
  });

  it("keeps everything and stops when the server cannot be reached", async () => {
    await enqueue(bill("a", "1"), store);
    await enqueue(bill("b", "2"), store);
    let calls = 0;
    const report = await flush(async (): Promise<SendResult> => {
      calls++;
      return { ok: false, retry: true, code: "network_error", message: "offline" };
    }, store);
    expect(calls).toBe(1);
    expect(report.stoppedBy).toBe("network_error");
    const rows = await list(store);
    expect(rows.map((r) => [r.client_txn_id, r.status, r.attempts])).toEqual([
      ["a", "pending", 1],
      ["b", "pending", 0],
    ]);
  });

  it("sets aside a refused bill and carries on with the rest", async () => {
    await enqueue(bill("a", "1"), store);
    await enqueue(bill("b", "2"), store);
    const report = await flush(async (i): Promise<SendResult> =>
      i.client_txn_id === "a"
        ? { ok: false, retry: false, code: "validation_failed", message: "Product is not active" }
        : { ok: true, bill_number: "N-b" },
    store);
    expect(report.failed).toEqual(["a"]);
    expect(await counts(store)).toEqual({ pending: 0, failed: 1 });
    const [row] = await list(store);
    expect(row.last_error?.message).toBe("Product is not active");
    await retry("a", store);
    expect(await counts(store)).toEqual({ pending: 1, failed: 0 });
  });

  it("re-sending the same bill is safe because the id does not change", async () => {
    await enqueue(bill("a", "1"), store);
    await enqueue(bill("a", "1"), store); // queued twice (double tap): one entry
    expect((await list(store)).length).toBe(1);
  });

  it("classifies server answers", () => {
    expect(classify(0, "network_error")).toBe("retry");
    expect(classify(503, "service_unavailable")).toBe("retry");
    expect(classify(401, "token_expired")).toBe("retry");
    expect(classify(422, "payment_mismatch")).toBe("refused");
    expect(classify(409, "integrity_conflict")).toBe("refused");
  });
});
