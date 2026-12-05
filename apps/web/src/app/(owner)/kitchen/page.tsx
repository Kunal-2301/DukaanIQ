"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Minus, Plus, Printer, X } from "lucide-react";
import { Empty, ErrorNote, QueryState } from "@/components/data";
import { SearchBox, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, PageHeader, Panel, Select, Tabs, cx } from "@/components/ui";
import { api, get, post } from "@/lib/api";
import { useCan, useSessionVersion } from "@/lib/auth";
import { money } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { priceBill, refresh, type PosData, type PosProduct } from "@/lib/pos/engine";
import { paiseToString } from "@/lib/pos/totals";
import { printText } from "@/lib/print";
import { session } from "@/lib/session";

type Table = {
  id: string;
  name: string;
  area: string | null;
  seats: number;
  status: "free" | "occupied";
  order_id: string | null;
  order_number: string | null;
  covers: number | null;
  opened_at: string | null;
  running_total: string;
  pending_items: number;
};
type OrderItem = { id: string; product_id: string; name: string; qty: string; unit_price: string; notes: string | null; status: string; kot_id: string | null };
type Order = {
  id: string;
  order_number: string;
  table_id: string | null;
  channel: "dine_in" | "takeaway" | "delivery";
  status: string;
  covers: number;
  opened_at: string;
  sale_id: string | null;
  notes: string | null;
  items: OrderItem[];
  running_total: string;
};
type Kot = {
  id: string;
  kot_number: string;
  status: "new" | "preparing" | "ready";
  created_at: string;
  order_number: string;
  channel: string;
  table: string | null;
  items: { name: string; qty: string; notes: string | null; status: string }[];
};

const NEXT: Record<Kot["status"], ("preparing" | "ready" | "served")[]> = { new: ["preparing", "ready"], preparing: ["ready"], ready: ["served"] };
const ITEM_TONE: Record<string, "neutral" | "info" | "warn" | "good" | "bad"> = { pending: "warn", sent: "info", preparing: "info", ready: "good", served: "neutral", cancelled: "bad" };

/** Minutes since a moment, refreshed every 30 seconds. */
function useMinutesSince() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);
  return (iso: string) => Math.max(0, Math.floor((now - new Date(iso).getTime()) / 60_000));
}

export default function KitchenPage() {
  const t = useT();
  const [tab, setTab] = useState<"orders" | "queue">("orders");
  return (
    <>
      <PageHeader title={t("kitchen.title")} sub={t("kitchen.sub")} />
      <Tabs
        className="mb-4"
        value={tab}
        onChange={setTab}
        items={[
          { key: "orders", label: t("kitchen.tabs.orders") },
          { key: "queue", label: t("kitchen.tabs.queue") },
        ]}
      />
      {tab === "orders" ? <Orders /> : <Queue />}
    </>
  );
}

/* ------------------------------------------------------------------ kitchen screen */

function Queue() {
  const t = useT();
  const since = useMinutesSince();
  const q = useQuery({ queryKey: ["kitchen"], queryFn: () => get<Kot[]>("/restaurant/kitchen"), refetchInterval: 10_000 });
  const move = useSave(({ id, status }: { id: string; status: string }) => post(`/restaurant/kots/${id}/status`, { status }), [["kitchen"], ["restaurant"]]);
  const cols = ["new", "preparing", "ready"] as const;
  return (
    <QueryState q={q}>
      {move.isError ? (
        <div className="mb-3">
          <ErrorNote error={move.error} />
        </div>
      ) : null}
      {q.data?.length ? (
        <div className="grid gap-4 lg:grid-cols-3">
          {cols.map((c) => {
            const kots = (q.data ?? []).filter((k) => k.status === c);
            return (
              <section key={c} aria-label={t(`kitchen.kot.${c}`)}>
                <h2 className="mb-2 font-heading text-[17px]">
                  {t(`kitchen.kot.${c}`)} <span className="text-muted tnum">{kots.length}</span>
                </h2>
                <ul className="flex flex-col gap-3">
                  {kots.map((k) => {
                    const mins = since(k.created_at);
                    return (
                      <li key={k.id} className={cx("rounded-[var(--radius-panel)] border bg-paper p-3", mins >= 20 && c !== "ready" ? "border-khata" : "border-rule")}>
                        <div className="flex items-baseline justify-between gap-2">
                          <p className="font-semibold">{k.table ? t("kitchen.tableName", { name: k.table }) : t(`pos.channels.${k.channel}`)}</p>
                          <p className={cx("text-sm tnum", mins >= 20 && c !== "ready" ? "font-semibold text-khata" : "text-muted")}>{t("kitchen.minutes", { n: mins })}</p>
                        </div>
                        <p className="text-sm text-muted tnum">
                          {k.kot_number} · {k.order_number}
                        </p>
                        <ul className="my-2 flex flex-col gap-1">
                          {k.items.map((i, n) => (
                            <li key={n} className={cx(i.status === "cancelled" && "text-muted line-through")}>
                              <span className="font-semibold tnum">{Number(i.qty)} ×</span> {i.name}
                              {i.notes ? <span className="block pl-6 text-sm text-amber">{i.notes}</span> : null}
                            </li>
                          ))}
                        </ul>
                        <div className="flex flex-wrap gap-2">
                          {NEXT[k.status].map((s, idx) => (
                            <Button
                              key={s}
                              size="sm"
                              variant={idx === 0 ? "primary" : "secondary"}
                              busy={move.isPending && move.variables?.id === k.id && move.variables.status === s}
                              onClick={() => move.mutate({ id: k.id, status: s })}
                            >
                              {t(`kitchen.move.${s}`)}
                            </Button>
                          ))}
                          {k.status !== "ready" ? (
                            <Button size="sm" variant="ghost" onClick={() => window.confirm(t("kitchen.confirmCancelKot", { kot: k.kot_number })) && move.mutate({ id: k.id, status: "cancelled" })}>
                              {t("kitchen.move.cancelled")}
                            </Button>
                          ) : null}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}
        </div>
      ) : (
        <Empty title={t("kitchen.queueEmpty")}>{t("kitchen.queueEmptyHint")}</Empty>
      )}
    </QueryState>
  );
}

/* ------------------------------------------------------------------ tables and orders */

function usePosData() {
  const v = useSessionVersion();
  const org = session.orgId();
  const store = session.storeId();
  return useQuery({
    queryKey: ["pos-data", org, store],
    queryFn: () => refresh(org!, store!),
    enabled: v !== "ssr" && !!org && !!store,
    staleTime: 5 * 60_000,
  });
}

function Orders() {
  const t = useT();
  const { can } = useCan();
  const since = useMinutesSince();
  const tables = useQuery({ queryKey: ["restaurant", "tables"], queryFn: () => get<Table[]>("/restaurant/tables"), refetchInterval: 15_000 });
  const orders = useQuery({ queryKey: ["restaurant", "orders"], queryFn: () => get<Order[]>("/restaurant/orders"), refetchInterval: 15_000 });
  const [open, setOpen] = useState<{ id: string; label: string } | null>(null);
  const [newOrder, setNewOrder] = useState<{ channel: Order["channel"]; table?: Table } | null>(null);
  const [addTable, setAddTable] = useState(false);
  const loose = (orders.data ?? []).filter((o) => !o.table_id);
  const areas = useMemo(() => {
    const m = new Map<string, Table[]>();
    for (const tb of tables.data ?? []) m.set(tb.area ?? "", [...(m.get(tb.area ?? "") ?? []), tb]);
    return [...m.entries()];
  }, [tables.data]);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => setNewOrder({ channel: "takeaway" })}>
          <Plus className="size-4" />
          {t("kitchen.newTakeaway")}
        </Button>
        <Button onClick={() => setNewOrder({ channel: "delivery" })}>
          <Plus className="size-4" />
          {t("kitchen.newDelivery")}
        </Button>
        {can("stores.manage") ? (
          <Button variant="ghost" onClick={() => setAddTable(true)}>
            <Plus className="size-4" />
            {t("kitchen.addTable")}
          </Button>
        ) : null}
      </div>
      <QueryState q={tables}>
        {tables.data?.length ? (
          areas.map(([area, list]) => (
            <Panel key={area} title={area || t("kitchen.tables")}>
              <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
                {list.map((tb) => (
                  <li key={tb.id}>
                    <button
                      type="button"
                      onClick={() => (tb.order_id ? setOpen({ id: tb.order_id, label: t("kitchen.tableName", { name: tb.name }) }) : setNewOrder({ channel: "dine_in", table: tb }))}
                      className={cx(
                        "flex h-full min-h-24 w-full flex-col items-start gap-1 rounded-[var(--radius-panel)] border p-3 text-left",
                        tb.status === "occupied" ? "border-ink bg-paper" : "border-dashed border-rule bg-canvas hover:bg-sunk",
                      )}
                    >
                      <span className="font-heading text-lg">{tb.name}</span>
                      {tb.status === "occupied" ? (
                        <>
                          <span className="text-sm tnum">
                            {money(tb.running_total)} · {t("kitchen.guests", { n: tb.covers ?? 1 })}
                          </span>
                          <span className="text-sm text-muted tnum">{t("kitchen.minutes", { n: since(tb.opened_at!) })}</span>
                          {tb.pending_items ? <Badge tone="warn">{t("kitchen.notSent", { n: tb.pending_items })}</Badge> : null}
                        </>
                      ) : (
                        <span className="text-sm text-muted">{t("kitchen.free", { n: tb.seats })}</span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            </Panel>
          ))
        ) : (
          <Empty title={t("kitchen.noTables")}>{can("stores.manage") ? t("kitchen.noTablesHint") : null}</Empty>
        )}
      </QueryState>
      {loose.length ? (
        <Panel title={t("kitchen.otherOrders")}>
          <ul className="flex flex-col divide-y divide-rule">
            {loose.map((o) => (
              <li key={o.id}>
                <button type="button" onClick={() => setOpen({ id: o.id, label: t(`pos.channels.${o.channel}`) })} className="flex w-full items-center justify-between gap-2 py-2.5 text-left hover:bg-sunk">
                  <span>
                    <span className="font-medium">{t(`pos.channels.${o.channel}`)}</span> <span className="text-sm text-muted tnum">{o.order_number}</span>
                    {o.notes ? <span className="block text-sm text-muted">{o.notes}</span> : null}
                  </span>
                  <span className="text-right text-sm tnum">
                    {money(o.running_total)}
                    <span className="block text-muted">{t("kitchen.minutes", { n: since(o.opened_at) })}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}
      {newOrder ? (
        <NewOrderDialog
          channel={newOrder.channel}
          table={newOrder.table}
          onClose={() => setNewOrder(null)}
          onOpened={(id) => {
            setOpen({ id, label: newOrder.table ? t("kitchen.tableName", { name: newOrder.table.name }) : t(`pos.channels.${newOrder.channel}`) });
            setNewOrder(null);
          }}
        />
      ) : null}
      {open ? <OrderDialog id={open.id} label={open.label} onClose={() => setOpen(null)} /> : null}
      {addTable ? <TableForm onClose={() => setAddTable(false)} /> : null}
    </div>
  );
}

function NewOrderDialog({ channel, table, onClose, onOpened }: { channel: Order["channel"]; table?: Table; onClose: () => void; onOpened: (id: string) => void }) {
  const t = useT();
  const [covers, setCovers] = useState(table ? String(Math.min(2, table.seats)) : "1");
  const [notes, setNotes] = useState("");
  const [txn] = useState(() => crypto.randomUUID());
  const open = useSave(
    () => post<Order>("/restaurant/orders", { channel, table_id: table?.id ?? null, covers: Number(covers) || 1, notes: notes.trim() || null, client_txn_id: txn }),
    [["restaurant"]],
    (o) => onOpened((o as Order).id),
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={table ? t("kitchen.openTable", { name: table.name }) : t(`kitchen.open.${channel}`)}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={open.isPending} onClick={() => open.mutate(undefined)}>
            {t("kitchen.startOrder")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {open.isError ? <ErrorNote error={open.error} /> : null}
        {channel === "dine_in" ? (
          <Field label={t("kitchen.covers")}>
            {(id) => <Input id={id} inputMode="numeric" className="w-28" value={covers} onChange={(e) => setCovers(e.target.value.replace(/\D/g, "").slice(0, 3))} />}
          </Field>
        ) : null}
        <Field label={t("common.notes")} hint={channel === "delivery" ? t("kitchen.deliveryHint") : undefined}>
          {(id) => <Input id={id} value={notes} onChange={(e) => setNotes(e.target.value)} />}
        </Field>
      </div>
    </Dialog>
  );
}

type Draft = { product: PosProduct; qty: number; notes: string };

function OrderDialog({ id, label, onClose }: { id: string; label: string; onClose: () => void }) {
  const t = useT();
  const { can } = useCan();
  const q = useQuery({ queryKey: ["restaurant", "order", id], queryFn: () => get<Order>(`/restaurant/orders/${id}`) });
  const pos = usePosData();
  const [search, setSearch] = useState("");
  const [draft, setDraft] = useState<Draft[]>([]);
  const [billing, setBilling] = useState(false);
  const add = useSave(
    () => post<Order>(`/restaurant/orders/${id}/items`, { items: draft.map((d) => ({ product_id: d.product.id, qty: String(d.qty), notes: d.notes.trim() || null })) }),
    [["restaurant"]],
    () => setDraft([]),
  );
  const kot = useSave(() => post(`/restaurant/orders/${id}/kot`), [["restaurant"], ["kitchen"]]);
  const cancel = useSave(({ item, reason }: { item: string; reason: string }) => post(`/restaurant/orders/${id}/items/${item}/cancel`, { reason }), [["restaurant"], ["kitchen"]]);
  const o = q.data;
  const matches = useMemo(() => {
    const s = search.trim().toLowerCase();
    if (!s) return [];
    return (pos.data?.catalogue ?? []).filter((p) => p.product_type !== "variant_parent" && (p.name.toLowerCase().includes(s) || p.sku.toLowerCase() === s)).slice(0, 8);
  }, [search, pos.data]);
  const pick = (p: PosProduct) => {
    const i = draft.findIndex((d) => d.product.id === p.id && !d.notes);
    setDraft(i >= 0 ? draft.map((d, n) => (n === i ? { ...d, qty: d.qty + 1 } : d)) : [...draft, { product: p, qty: 1, notes: "" }]);
    setSearch("");
  };
  const pending = o?.items.filter((i) => i.status === "pending").length ?? 0;
  if (billing && o && pos.data) return <BillDialog order={o} pos={pos.data} onBack={() => setBilling(false)} onClose={onClose} />;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={o ? `${label} · ${o.order_number}` : label}
      footer={
        o && o.status === "open" ? (
          <>
            {can("sales.create") ? (
              <Button disabled={!o.items.some((i) => i.status !== "cancelled") || !pos.data || draft.length > 0} onClick={() => setBilling(true)}>
                {t("kitchen.bill", { amount: money(o.running_total) })}
              </Button>
            ) : null}
            <Button variant="primary" busy={kot.isPending} disabled={!pending || draft.length > 0} onClick={() => kot.mutate(undefined)}>
              {t("kitchen.sendKot", { n: pending })}
            </Button>
          </>
        ) : (
          <Button onClick={onClose}>{t("common.close")}</Button>
        )
      }
    >
      <QueryState q={q}>
        {o ? (
          <div className="flex flex-col gap-4">
            {[kot, add, cancel].map((m, n) => (m.isError ? <ErrorNote key={n} error={m.error} /> : null))}
            {o.items.length ? (
              <ul className="flex flex-col divide-y divide-rule">
                {o.items.map((i) => (
                  <li key={i.id} className="flex items-start justify-between gap-2 py-2">
                    <div className={cx("min-w-0", i.status === "cancelled" && "text-muted line-through")}>
                      <p>
                        <span className="font-semibold tnum">{Number(i.qty)} ×</span> {i.name}
                      </p>
                      {i.notes ? <p className="text-sm text-amber">{i.notes}</p> : null}
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <Badge tone={ITEM_TONE[i.status] ?? "neutral"}>{t(`kitchen.item.${i.status}`)}</Badge>
                      <span className="w-20 text-right tnum">{money(Number(i.unit_price) * Number(i.qty))}</span>
                      {o.status === "open" && !["served", "cancelled"].includes(i.status) ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={t("kitchen.cancelItem", { name: i.name })}
                          onClick={() => {
                            const reason = window.prompt(t("kitchen.cancelReason", { name: i.name }));
                            if (reason && reason.trim().length >= 2) cancel.mutate({ item: i.id, reason: reason.trim() });
                          }}
                        >
                          <X className="size-4" />
                        </Button>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted">{t("kitchen.noItems")}</p>
            )}
            {o.status === "open" ? (
              <div className="rounded-[var(--radius-panel)] border border-rule bg-canvas p-3">
                <SearchBox value={search} onChange={setSearch} placeholder={t("kitchen.searchMenu")} />
                {pos.isError ? <ErrorNote error={pos.error} /> : null}
                {matches.length ? (
                  <ul className="mt-2 grid gap-2 sm:grid-cols-2">
                    {matches.map((p) => (
                      <li key={p.id}>
                        <button type="button" onClick={() => pick(p)} className="flex w-full justify-between gap-2 rounded-[var(--radius-ctl)] border border-rule bg-paper px-3 py-2 text-left hover:bg-sunk">
                          <span>{p.name}</span>
                          <span className="tnum text-muted">{money(p.selling_price)}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : search.trim() && pos.data ? (
                  <p className="mt-2 text-sm text-muted">{t("kitchen.noMatch")}</p>
                ) : null}
                {draft.length ? (
                  <div className="mt-3 flex flex-col gap-2">
                    {draft.map((d, n) => (
                      <div key={n} className="flex flex-wrap items-center gap-2">
                        <div className="flex items-center">
                          <Button size="sm" variant="ghost" aria-label={t("kitchen.less", { name: d.product.name })} onClick={() => setDraft(d.qty > 1 ? draft.map((x, m) => (m === n ? { ...x, qty: x.qty - 1 } : x)) : draft.filter((_, m) => m !== n))}>
                            <Minus className="size-4" />
                          </Button>
                          <span className="w-8 text-center font-semibold tnum">{d.qty}</span>
                          <Button size="sm" variant="ghost" aria-label={t("kitchen.more", { name: d.product.name })} onClick={() => setDraft(draft.map((x, m) => (m === n ? { ...x, qty: x.qty + 1 } : x)))}>
                            <Plus className="size-4" />
                          </Button>
                        </div>
                        <span className="min-w-0 flex-1">{d.product.name}</span>
                        <Input
                          className="w-full sm:w-56"
                          placeholder={t("kitchen.itemNote")}
                          aria-label={t("kitchen.itemNoteFor", { name: d.product.name })}
                          value={d.notes}
                          onChange={(e) => setDraft(draft.map((x, m) => (m === n ? { ...x, notes: e.target.value } : x)))}
                        />
                      </div>
                    ))}
                    <div className="flex gap-2">
                      <Button variant="primary" busy={add.isPending} onClick={() => add.mutate(undefined)}>
                        {t("kitchen.addToOrder", { n: draft.reduce((a, d) => a + d.qty, 0) })}
                      </Button>
                      <Button variant="ghost" onClick={() => setDraft([])}>
                        {t("kitchen.clearDraft")}
                      </Button>
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}
      </QueryState>
    </Dialog>
  );
}

function BillDialog({ order, pos, onBack, onClose }: { order: Order; pos: PosData; onBack: () => void; onClose: () => void }) {
  const t = useT();
  const [method, setMethod] = useState<"cash" | "upi" | "card">("cash");
  const [reference, setReference] = useState("");
  const [done, setDone] = useState<{ id: string; bill_number: string; warnings: string[] } | null>(null);
  const items = order.items.filter((i) => i.status !== "cancelled");
  const missing = items.filter((i) => !pos.catalogue.some((p) => p.id === i.product_id));
  // priced exactly as the server will: the order keeps the price at the time of ordering
  const bill = missing.length
    ? null
    : priceBill(
        items.map((i) => ({ product: { ...pos.catalogue.find((p) => p.id === i.product_id)!, selling_price: i.unit_price }, qty: i.qty })),
        pos.tax,
        "0",
      );
  const total = bill ? paiseToString(bill.grandTotal) : null;
  const pay = useSave(
    () => post<{ id: string; bill_number: string; warnings: string[] }>(`/restaurant/orders/${order.id}/bill`, { payments: [{ method, amount: total, reference: reference.trim() || null }] }),
    [["restaurant"], ["kitchen"], ["sales"]],
    (s) => setDone(s as { id: string; bill_number: string; warnings: string[] }),
  );
  const print = useSave(async () => printText(await api<string>(`/sales/${done!.id}/receipt`, { query: { format: "text", width: 58 } })), []);
  if (done) {
    return (
      <Dialog
        open
        onClose={onClose}
        title={t("kitchen.billed", { bill: done.bill_number })}
        footer={
          <>
            <Button busy={print.isPending} onClick={() => print.mutate(undefined)}>
              <Printer className="size-4" />
              {t("kitchen.printBill")}
            </Button>
            <Button variant="primary" onClick={onClose}>
              {t("common.close")}
            </Button>
          </>
        }
      >
        <p>{t("kitchen.billedBody", { amount: money(total), method: t(`pos.methods.${method}`) })}</p>
        {done.warnings.length ? (
          <ul className="mt-3 flex flex-col gap-1">
            {done.warnings.map((w) => (
              <li key={w} className="rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">
                {w}
              </li>
            ))}
          </ul>
        ) : null}
        {print.isError ? <ErrorNote error={print.error} /> : null}
      </Dialog>
    );
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("kitchen.billTitle", { order: order.order_number })}
      footer={
        <>
          <Button onClick={onBack}>{t("common.back")}</Button>
          <Button variant="charge" busy={pay.isPending} disabled={!total} onClick={() => pay.mutate(undefined)}>
            {t("kitchen.collect", { amount: money(total) })}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {pay.isError ? <ErrorNote error={pay.error} /> : null}
        {missing.length ? <p className="rounded-[var(--radius-ctl)] bg-khata-wash px-3 py-2 text-sm">{t("kitchen.missingItems", { names: missing.map((i) => i.name).join(", ") })}</p> : null}
        {bill ? (
          <dl className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-1 tnum">
            <dt className="text-muted">{t("kitchen.items", { n: items.length })}</dt>
            <dd className="text-right">{money(paiseToString(bill.gross))}</dd>
            {bill.tax ? (
              <>
                <dt className="text-muted">{t("kitchen.tax")}</dt>
                <dd className="text-right">{money(paiseToString(bill.tax))}</dd>
              </>
            ) : null}
            {bill.roundOff ? (
              <>
                <dt className="text-muted">{t("kitchen.roundOff")}</dt>
                <dd className="text-right">{money(paiseToString(bill.roundOff))}</dd>
              </>
            ) : null}
            <dt className="font-semibold">{t("kitchen.total")}</dt>
            <dd className="text-right font-heading text-2xl">{money(total)}</dd>
          </dl>
        ) : null}
        <div className="flex flex-wrap items-end gap-3">
          <Field label={t("kitchen.paidBy")}>
            {(id) => (
              <Select id={id} className="w-auto" value={method} onChange={(e) => setMethod(e.target.value as "cash" | "upi" | "card")}>
                {(["cash", "upi", "card"] as const).map((m) => (
                  <option key={m} value={m}>
                    {t(`pos.methods.${m}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {method !== "cash" ? (
            <Field label={t("kitchen.reference")} className="min-w-48 flex-1">
              {(id) => <Input id={id} value={reference} onChange={(e) => setReference(e.target.value)} />}
            </Field>
          ) : null}
        </div>
        <p className="text-sm text-muted">{t("kitchen.billNote")}</p>
      </div>
    </Dialog>
  );
}

function TableForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({ name: "", area: "", seats: "4" });
  const save = useSave(() => post("/restaurant/tables", { name: f.name.trim(), area: f.area.trim() || null, seats: Number(f.seats) || 4 }), [["restaurant"]], onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("kitchen.addTable")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <Field label={t("common.name")} required hint={t("kitchen.tableNameHint")}>
          {(id) => <Input id={id} maxLength={40} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />}
        </Field>
        <Field label={t("kitchen.area")} hint={t("kitchen.areaHint")}>
          {(id) => <Input id={id} value={f.area} onChange={(e) => setF({ ...f, area: e.target.value })} />}
        </Field>
        <Field label={t("kitchen.seats")}>
          {(id) => <Input id={id} inputMode="numeric" className="w-28" value={f.seats} onChange={(e) => setF({ ...f, seats: e.target.value.replace(/\D/g, "").slice(0, 2) })} />}
        </Field>
      </div>
    </Dialog>
  );
}
