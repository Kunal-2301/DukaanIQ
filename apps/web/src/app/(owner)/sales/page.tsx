"use client";

import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, FileDown, Printer } from "lucide-react";
import { DataTable, Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, SearchBox, Toolbar, decimalInput, useDebounced, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Stat } from "@/components/ui";
import { api, download, get, post } from "@/lib/api";
import { useCan, useTimezone } from "@/lib/auth";
import { dateTime, dayStartUtc, money, number, qty, shiftDate, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { divRound, paiseToString, toScaled } from "@/lib/pos/totals";
import { printText } from "@/lib/print";

type SaleRow = { id: string; bill_number: string; status: string; channel: string; sold_at: string; grand_total: string; customer_name: string | null; document_type: string; payment_methods: string[] };
type Item = {
  id: string;
  name: string;
  unit_code: string;
  qty: string;
  unit_price: string;
  discount_amount: string;
  promotion_discount: string;
  tax_rate_pct: string;
  line_total: string;
  returned_qty: string;
};
type Sale = {
  id: string;
  bill_number: string;
  document_type: string;
  channel: string;
  status: string;
  customer_id: string | null;
  customer_name: string | null;
  sold_at: string;
  gross_amount: string;
  discount_total: string;
  loyalty_points_redeemed: number;
  loyalty_discount: string;
  taxable_value: string;
  cgst: string;
  sgst: string;
  igst: string;
  cess: string;
  round_off: string;
  grand_total: string;
  origin: string;
  void_reason: string | null;
  items: Item[];
  payments: { id: string; method: string; amount: string; reference: string | null; change_given: string | null }[];
};
type Summary = {
  bills: number;
  net_sales_excl_tax: string;
  tax_collected: string;
  collections_total: string;
  gross_profit: string;
  avg_bill_value: string;
  returns_refunded: string;
  returns_count: number;
  voided_bills: number;
  by_payment_method: Record<string, string>;
  basis: string;
};

const TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { completed: "good", partially_returned: "warn", returned: "neutral", voided: "bad" };

export default function SalesPage() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const today = todayIn(tz);
  const [day, setDay] = useState(today);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const dq = useDebounced(q);
  // a search looks across all days; otherwise the list shows the chosen day
  const range = dq ? {} : { start: dayStartUtc(day, tz), end: dayStartUtc(shiftDate(day, 1), tz) };
  const { q: list, offset, setOffset, limit } = usePaged<SaleRow>(["sales"], "/sales", { q: dq || undefined, status: status || undefined, ...range });
  const summary = useQuery({ queryKey: ["sales-summary", day], queryFn: () => get<Summary>("/sales/summary", { day }), enabled: can("sales.view") });
  const s = summary.data;
  return (
    <>
      <PageHeader title={t("sales.title")} sub={t("sales.sub")} />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" aria-label={t("sales.prevDay")} onClick={() => setDay(shiftDate(day, -1))}>
          <ChevronLeft className="size-4" />
        </Button>
        <Input type="date" className="w-auto" value={day} max={today} onChange={(e) => e.target.value && setDay(e.target.value)} aria-label={t("common.date")} />
        <Button size="sm" variant="ghost" aria-label={t("sales.nextDay")} disabled={day >= today} onClick={() => setDay(shiftDate(day, 1))}>
          <ChevronRight className="size-4" />
        </Button>
        {day !== today ? (
          <Button size="sm" onClick={() => setDay(today)}>
            {t("common.today")}
          </Button>
        ) : null}
      </div>
      {s ? (
        <Panel className="mb-4">
          <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
            <Stat label={t("sales.bills")} value={number(s.bills)} note={s.voided_bills ? t("sales.voidedCount", { n: s.voided_bills }) : undefined} />
            <Stat label={t("sales.collected")} value={money(s.collections_total)} />
            <Stat label={t("sales.netSales")} value={money(s.net_sales_excl_tax)} />
            <Stat label={t("sales.grossProfit")} value={money(s.gross_profit)} />
            <Stat label={t("sales.avgBill")} value={money(s.avg_bill_value)} note={s.returns_count ? t("sales.refunded", { amount: money(s.returns_refunded), n: s.returns_count }) : undefined} />
          </div>
          {Object.keys(s.by_payment_method).length ? (
            <p className="mt-3 text-sm text-muted">
              {Object.entries(s.by_payment_method)
                .map(([m, v]) => `${t(`pos.methods.${m}`)} ${money(v)}`)
                .join(", ")}
            </p>
          ) : null}
        </Panel>
      ) : null}
      <Panel>
        <Toolbar>
          <SearchBox value={q} onChange={setQ} placeholder={t("sales.search")} />
          <Select className="w-auto" value={status} onChange={(e) => setStatus(e.target.value)} aria-label={t("common.status")}>
            <option value="">{t("sales.allBills")}</option>
            {Object.keys(TONE).map((x) => (
              <option key={x} value={x}>
                {t(`sales.status.${x}`)}
              </option>
            ))}
          </Select>
          {dq ? <span className="text-sm text-muted">{t("sales.searchAllDays")}</span> : null}
        </Toolbar>
        <QueryState q={list}>
          <DataTable
            rows={list.data?.items ?? []}
            rowKey={(r) => r.id}
            onRowClick={(r) => setOpen(r.id)}
            empty={<Empty title={t("sales.empty")} />}
            columns={[
              { key: "n", header: t("sales.billNo"), cell: (r) => <span className="font-medium tnum">{r.bill_number}</span> },
              { key: "t", header: t("sales.time"), cell: (r) => dateTime(r.sold_at, tz) },
              { key: "c", header: t("sales.channel"), hideBelow: "lg", cell: (r) => t(`pos.channels.${r.channel}`) },
              { key: "cu", header: t("sales.customer"), hideBelow: "md", cell: (r) => r.customer_name ?? "—" },
              { key: "p", header: t("sales.paidBy"), hideBelow: "sm", cell: (r) => r.payment_methods.map((m) => t(`pos.methods.${m}`)).join(", ") },
              { key: "a", header: t("common.total"), align: "right", cell: (r) => money(r.grand_total, true) },
              { key: "s", header: t("common.status"), cell: (r) => <Badge tone={TONE[r.status]}>{t(`sales.status.${r.status}`)}</Badge> },
            ]}
          />
          <Pager total={list.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
        </QueryState>
        {s ? <p className="mt-3 text-sm text-muted">{s.basis}</p> : null}
      </Panel>
      {open ? <SaleDialog id={open} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

function SaleDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const [returning, setReturning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const sale = useQuery({ queryKey: ["sale", id], queryFn: () => get<Sale>(`/sales/${id}`) });
  const voidIt = useSave(
    async () => {
      const reason = window.prompt(t("sales.voidReason"))?.trim();
      if (!reason || reason.length < 3) return null;
      return post(`/sales/${id}/void`, { reason });
    },
    [["sales"], ["sale", id], ["sales-summary"]],
  );
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  const s = sale.data;
  if (returning && s) return <ReturnDialog sale={s} onClose={() => setReturning(false)} />;
  const returnable = s && ["completed", "partially_returned"].includes(s.status);
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={s ? s.bill_number : t("sales.bill")}
      footer={
        s ? (
          <>
            <Button busy={busy} onClick={() => run(async () => printText(await api<string>(`/sales/${id}/receipt`, { query: { format: "text", width: 58 } })))}>
              <Printer className="size-4" />
              {t("pos.print")}
            </Button>
            <Button busy={busy} onClick={() => run(() => download(`/sales/${id}/receipt`, { format: "pdf" }, `${s.bill_number.replaceAll("/", "-")}.pdf`))}>
              <FileDown className="size-4" />
              {t("sales.pdf")}
            </Button>
            {s.status === "completed" && can("sales.cancel") ? (
              <Button variant="danger" busy={voidIt.isPending} onClick={() => voidIt.mutate(undefined)}>
                {t("sales.void")}
              </Button>
            ) : null}
            {returnable && can("sales.return") ? (
              <Button variant="primary" onClick={() => setReturning(true)}>
                {t("sales.return")}
              </Button>
            ) : null}
          </>
        ) : null
      }
    >
      <QueryState q={sale}>
        {s ? (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge tone={TONE[s.status]}>{t(`sales.status.${s.status}`)}</Badge>
              <span className="text-muted">
                {dateTime(s.sold_at, tz)}, {t(`pos.channels.${s.channel}`)}, {t(`sales.docType.${s.document_type}`)}
              </span>
              {s.origin !== "online" ? <Badge tone="info">{t("sales.offline")}</Badge> : null}
              {s.customer_name ? <span>{s.customer_name}</span> : null}
            </div>
            {s.void_reason ? <p className="text-sm text-khata">{t("sales.voidedBecause", { reason: s.void_reason })}</p> : null}
            <DataTable
              dense
              rows={s.items}
              rowKey={(r) => r.id}
              columns={[
                {
                  key: "n",
                  header: t("inventory.item"),
                  cell: (r) => (
                    <span>
                      {r.name}
                      {Number(r.returned_qty) > 0 ? <span className="ml-2 text-sm text-amber">{t("sales.returnedQty", { qty: qty(r.returned_qty) })}</span> : null}
                    </span>
                  ),
                },
                { key: "q", header: t("common.quantity"), align: "right", cell: (r) => qty(r.qty, r.unit_code) },
                { key: "p", header: t("common.price"), align: "right", hideBelow: "sm", cell: (r) => money(r.unit_price, true) },
                { key: "g", header: t("sales.gst"), align: "right", hideBelow: "md", cell: (r) => `${number(r.tax_rate_pct)}%` },
                { key: "t", header: t("common.total"), align: "right", cell: (r) => money(r.line_total, true) },
              ]}
            />
            <dl className="ml-auto grid w-full max-w-xs grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
              {Number(s.discount_total) > 0 ? (
                <>
                  <dt className="text-muted">{t("pos.discount")}</dt>
                  <dd className="text-right tnum">−{money(s.discount_total, true)}</dd>
                </>
              ) : null}
              {s.items.some((i) => Number(i.promotion_discount) > 0) ? (
                <>
                  <dt className="pl-3 text-muted">{t("sales.ofWhichOffers")}</dt>
                  <dd className="text-right tnum">
                    −{money(s.items.reduce((a, i) => a + Number(i.promotion_discount), 0).toFixed(2), true)}
                  </dd>
                </>
              ) : null}
              {s.loyalty_points_redeemed ? (
                <>
                  <dt className="pl-3 text-muted">{t("sales.ofWhichPoints", { points: s.loyalty_points_redeemed })}</dt>
                  <dd className="text-right tnum">−{money(s.loyalty_discount, true)}</dd>
                </>
              ) : null}
              <dt className="text-muted">{t("sales.taxable")}</dt>
              <dd className="text-right tnum">{money(s.taxable_value, true)}</dd>
              {Number(s.igst) > 0 ? (
                <>
                  <dt className="text-muted">IGST</dt>
                  <dd className="text-right tnum">{money(s.igst, true)}</dd>
                </>
              ) : (
                <>
                  <dt className="text-muted">CGST + SGST</dt>
                  <dd className="text-right tnum">{money(Number(s.cgst) + Number(s.sgst), true)}</dd>
                </>
              )}
              {Number(s.cess) > 0 ? (
                <>
                  <dt className="text-muted">{t("sales.cess")}</dt>
                  <dd className="text-right tnum">{money(s.cess, true)}</dd>
                </>
              ) : null}
              {Number(s.round_off) !== 0 ? (
                <>
                  <dt className="text-muted">{t("pos.roundOff")}</dt>
                  <dd className="text-right tnum">{money(s.round_off, true)}</dd>
                </>
              ) : null}
              <dt className="font-medium">{t("common.total")}</dt>
              <dd className="font-figure text-right text-xl">{money(s.grand_total, true)}</dd>
            </dl>
            <div className="text-sm">
              <p className="mb-1 font-medium">{t("sales.payments")}</p>
              <ul className="flex flex-col gap-0.5 text-muted">
                {s.payments.map((p) => (
                  <li key={p.id}>
                    {t(`pos.methods.${p.method}`)} {money(p.amount, true)}
                    {p.reference ? `, ${p.reference}` : ""}
                    {p.change_given && Number(p.change_given) > 0 ? `, ${t("sales.change", { amount: money(p.change_given, true) })}` : ""}
                  </li>
                ))}
              </ul>
            </div>
            {err ? <ErrorNote error={err} /> : null}
            {voidIt.isError ? <ErrorNote error={voidIt.error} /> : null}
          </div>
        ) : null}
      </QueryState>
    </Dialog>
  );
}

/** Refund for returning `ret` of an item: the line total pro rata, rounded half-up to the paisa (as the server does). */
function refundPaise(it: Item, ret: string): bigint {
  const r = toScaled(ret || "0", 4);
  if (r <= 0n) return 0n;
  return divRound(toScaled(it.line_total, 2) * r, toScaled(it.qty, 4));
}

function ReturnDialog({ sale, onClose }: { sale: Sale; onClose: () => void }) {
  const t = useT();
  const txn = useRef(crypto.randomUUID());
  const items = sale.items.filter((i) => Number(i.qty) > Number(i.returned_qty));
  const [qtys, setQtys] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [restock, setRestock] = useState(true);
  const [method, setMethod] = useState("cash");
  const [reference, setReference] = useState("");
  const available = (i: Item) => Number(i.qty) - Number(i.returned_qty);
  const lines = items.filter((i) => Number(qtys[i.id] || 0) > 0);
  const over = lines.some((i) => Number(qtys[i.id]) > available(i));
  const refund = lines.reduce((a, i) => a + refundPaise(i, qtys[i.id]), 0n);
  const save = useSave(
    () =>
      post(`/sales/${sale.id}/returns`, {
        client_txn_id: txn.current,
        reason,
        restock,
        lines: lines.map((i) => ({ sale_item_id: i.id, qty: qtys[i.id] })),
        refunds: [{ method, amount: paiseToString(refund), reference: reference || null }],
      }),
    [["sales"], ["sale", sale.id], ["sales-summary"], ["stock"]],
    onClose,
  );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={t("sales.returnTitle", { number: sale.bill_number })}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!lines.length || over || reason.trim().length < 2} onClick={() => save.mutate(undefined)}>
            {t("sales.refundAmount", { amount: money(paiseToString(refund), true) })}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          {items.map((i) => (
            <div key={i.id} className="grid grid-cols-[1fr_7rem_auto] items-center gap-3">
              <span>
                {i.name}
                <span className="block text-sm text-muted">{t("sales.canReturn", { qty: qty(available(i), i.unit_code) })}</span>
              </span>
              <Input
                inputMode="decimal"
                aria-label={t("sales.returnQtyFor", { name: i.name })}
                aria-invalid={Number(qtys[i.id] || 0) > available(i)}
                value={qtys[i.id] ?? ""}
                placeholder="0"
                onChange={(e) => setQtys({ ...qtys, [i.id]: decimalInput(e.target.value) })}
              />
              <Button size="sm" variant="ghost" onClick={() => setQtys({ ...qtys, [i.id]: String(available(i)) })}>
                {t("sales.all")}
              </Button>
            </div>
          ))}
        </div>
        <FormGrid>
          <Field label={t("common.reason")} required>
            {(id) => <Input id={id} value={reason} onChange={(e) => setReason(e.target.value)} />}
          </Field>
          <Field label={t("sales.refundBy")}>
            {(id) => (
              <Select id={id} value={method} onChange={(e) => setMethod(e.target.value)}>
                {["cash", "upi", "card", ...(sale.customer_id ? ["credit"] : [])].map((m) => (
                  <option key={m} value={m}>
                    {m === "credit" ? t("sales.toKhata") : t(`pos.methods.${m}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {method === "upi" || method === "card" ? (
            <Field label={t("suppliers.reference")}>{(id) => <Input id={id} value={reference} onChange={(e) => setReference(e.target.value)} />}</Field>
          ) : null}
        </FormGrid>
        <Check label={t("sales.restock")} checked={restock} onChange={setRestock} />
        <p className="text-sm text-muted">{t("sales.returnNote")}</p>
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}
