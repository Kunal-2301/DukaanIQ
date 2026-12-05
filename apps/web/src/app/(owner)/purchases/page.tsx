"use client";

import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileUp, Plus, Trash2 } from "lucide-react";
import { DataTable, Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, Toolbar, decimalInput, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Tabs, Textarea } from "@/components/ui";
import { api, get, post, put } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { date, dateTime, money, qty, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useStockProducts, useSupplierRefs } from "@/lib/refs";

type POItem = { id: string; product_id: string; unit_code: string; qty_ordered: string; qty_received: string; unit_price: string; tax_rate_pct: string; line_total: string };
type PO = {
  id: string;
  supplier_id: string;
  supplier_name: string | null;
  po_number: string;
  status: string;
  order_date: string;
  expected_date: string | null;
  notes: string | null;
  total: string;
  source: string;
  items: POItem[];
};
type Grn = { id: string; grn_number: string; supplier_id: string; po_id: string | null; received_at: string; supplier_invoice_no: string | null; total_value: string; items: { product_id: string; qty: string; unit_code: string; unit_cost: string }[]; warnings: string[] };
type Invoice = { id: string; supplier_id: string; invoice_no: string; invoice_date: string; due_date: string | null; grn_id: string | null; total: string; amount_paid: string; status: string; source: string };
type Doc = {
  id: string;
  doc_type: string;
  filename: string;
  status: string;
  confidence_label: string | null;
  extraction_method: string | null;
  created_at: string;
  supplier_name: string | null;
  invoice_no: string | null;
  total: string | null;
  errors: Issue[] | null;
  warnings: Issue[] | null;
  approved_ref: { type: string; id: string } | null;
  rejected_reason: string | null;
  extracted?: Extracted;
};
type Issue = { code: string; severity: string; message: string; path: string | null };
type DocLine = { description: string | null; qty: string | null; unit: string | null; unit_code?: string | null; rate: string | null; tax_rate_pct: string | null; amount: string | null; product_id: string | null; match?: { candidates: { product_id: string; name: string; score: number }[] } };
type Extracted = {
  supplier_id?: string | null;
  supplier_name: string | null;
  supplier_gstin: string | null;
  invoice_no: string | null;
  invoice_date: string | null;
  subtotal: string | null;
  tax_total: string | null;
  total: string | null;
  lines: DocLine[];
};

const PO_TONE: Record<string, "neutral" | "warn" | "good" | "bad" | "info"> = {
  draft: "neutral",
  pending_approval: "warn",
  approved: "info",
  partially_received: "info",
  received: "good",
  closed: "good",
  cancelled: "bad",
};

export default function PurchasesPage() {
  const t = useT();
  const { can, module } = useCan();
  const [tab, setTab] = useState<"orders" | "grns" | "invoices" | "documents">("orders");
  const [newPo, setNewPo] = useState(false);
  return (
    <>
      <PageHeader
        title={t("purchases.title")}
        sub={t("purchases.sub")}
        actions={
          can("procurement.po.create") ? (
            <Button variant="primary" onClick={() => setNewPo(true)}>
              <Plus className="size-4" />
              {t("purchases.newOrder")}
            </Button>
          ) : null
        }
      />
      <Panel>
        <Tabs
          className="-mx-4 -mt-4 mb-4 px-2"
          value={tab}
          onChange={setTab}
          items={[
            { key: "orders", label: t("purchases.tabs.orders") },
            { key: "grns", label: t("purchases.tabs.grns") },
            { key: "invoices", label: t("purchases.tabs.invoices") },
            ...(can("documents.upload") && module("documents") ? [{ key: "documents" as const, label: t("purchases.tabs.documents") }] : []),
          ]}
        />
        {tab === "orders" ? <Orders /> : tab === "grns" ? <Grns /> : tab === "invoices" ? <Invoices /> : <Documents />}
      </Panel>
      {newPo ? <NewOrder onClose={() => setNewPo(false)} /> : null}
    </>
  );
}

function useProductName() {
  const products = useStockProducts();
  return useMemo(() => {
    const m = new Map((products.data ?? []).map((p) => [p.id, p.name]));
    return (id: string) => m.get(id) ?? "…";
  }, [products.data]);
}

/** Cancelling needs a reason (kept on the order's audit trail). Returns null when the user backs out. */
async function cancelOrder(id: string, t: (k: string) => string): Promise<PO | null> {
  const reason = window.prompt(t("purchases.cancelReason"))?.trim();
  if (!reason || reason.length < 2) return null;
  return post<PO>(`/procurement/orders/${id}/cancel`, { reason });
}

/* ------------------------------------------------------------------ orders */

function Orders() {
  const t = useT();
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<PO | null>(null);
  const { q, offset, setOffset, limit } = usePaged<PO>(["pos-orders"], "/procurement/orders", { status: status || undefined });
  return (
    <>
      <Toolbar>
        <Select className="w-auto" value={status} onChange={(e) => setStatus(e.target.value)} aria-label={t("common.status")}>
          <option value="">{t("purchases.allOrders")}</option>
          {Object.keys(PO_TONE).map((s) => (
            <option key={s} value={s}>
              {t(`purchases.po.${s}`)}
            </option>
          ))}
        </Select>
      </Toolbar>
      <QueryState q={q}>
        <DataTable
          rows={q.data?.items ?? []}
          rowKey={(r) => r.id}
          onRowClick={setOpen}
          empty={<Empty title={t("purchases.noOrders")}>{t("purchases.noOrdersHint")}</Empty>}
          columns={[
            { key: "n", header: t("purchases.orderNo"), cell: (r) => <span className="font-medium tnum">{r.po_number}</span> },
            { key: "s", header: t("purchases.supplier"), cell: (r) => r.supplier_name },
            { key: "d", header: t("purchases.ordered"), hideBelow: "md", cell: (r) => date(r.order_date) },
            { key: "e", header: t("purchases.expected"), hideBelow: "lg", cell: (r) => date(r.expected_date) },
            { key: "src", header: t("purchases.source"), hideBelow: "lg", cell: (r) => (r.source === "recommendation" ? <Badge tone="accent">{t("purchases.fromSuggestion")}</Badge> : t("purchases.manual")) },
            { key: "t", header: t("common.total"), align: "right", cell: (r) => money(r.total, true) },
            { key: "st", header: t("common.status"), cell: (r) => <Badge tone={PO_TONE[r.status] ?? "neutral"}>{t(`purchases.po.${r.status}`)}</Badge> },
          ]}
        />
        <Pager total={q.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
      </QueryState>
      {open ? <OrderDialog po={open} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

function OrderDialog({ po, onClose }: { po: PO; onClose: () => void }) {
  const t = useT();
  const { can } = useCan();
  const name = useProductName();
  const [receiving, setReceiving] = useState(false);
  const act = useSave(
    (a: string) => (a === "cancel" ? cancelOrder(po.id, t) : post<PO>(`/procurement/orders/${po.id}/${a}`)),
    [["pos-orders"], ["recs"]],
    (r) => r && onClose(),
  );
  const canReceive = ["approved", "partially_received"].includes(po.status) && can("procurement.receive");
  if (receiving) return <Receive po={po} onClose={onClose} />;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={`${po.po_number}: ${po.supplier_name ?? ""}`}
      footer={
        <>
          {["draft", "pending_approval", "approved", "partially_received"].includes(po.status) && can("procurement.po.create") ? (
            <Button variant="danger" busy={act.isPending && act.variables === "cancel"} onClick={() => act.mutate("cancel")}>
              {po.status === "partially_received" ? t("purchases.closeOrder") : t("purchases.cancelOrder")}
            </Button>
          ) : null}
          {po.status === "draft" && can("procurement.po.create") && !can("procurement.po.approve") ? (
            <Button variant="primary" busy={act.isPending && act.variables === "submit"} onClick={() => act.mutate("submit")}>
              {t("purchases.submit")}
            </Button>
          ) : null}
          {["draft", "pending_approval"].includes(po.status) && can("procurement.po.approve") ? (
            <Button variant="primary" busy={act.isPending && act.variables === "approve"} onClick={() => act.mutate("approve")}>
              {t("purchases.approve")}
            </Button>
          ) : null}
          {canReceive ? (
            <Button variant="primary" onClick={() => setReceiving(true)}>
              {t("purchases.receive")}
            </Button>
          ) : null}
        </>
      }
    >
      <div className="mb-3 flex flex-wrap gap-2 text-sm">
        <Badge tone={PO_TONE[po.status]}>{t(`purchases.po.${po.status}`)}</Badge>
        <span className="text-muted">
          {t("purchases.ordered")} {date(po.order_date)}
          {po.expected_date ? `, ${t("purchases.expected").toLowerCase()} ${date(po.expected_date)}` : ""}
        </span>
      </div>
      <DataTable
        dense
        rows={po.items}
        rowKey={(r) => r.id}
        columns={[
          { key: "p", header: t("inventory.item"), cell: (r) => name(r.product_id) },
          { key: "q", header: t("purchases.qtyOrdered"), align: "right", cell: (r) => qty(r.qty_ordered, r.unit_code) },
          { key: "r", header: t("purchases.qtyReceived"), align: "right", cell: (r) => qty(r.qty_received) },
          { key: "u", header: t("purchases.unitPrice"), align: "right", cell: (r) => money(r.unit_price, true) },
          { key: "l", header: t("common.total"), align: "right", cell: (r) => money(r.line_total, true) },
        ]}
      />
      <p className="mt-3 text-right font-figure text-xl">{money(po.total, true)}</p>
      {po.notes ? <p className="mt-2 text-sm text-muted">{po.notes}</p> : null}
      {act.isError ? <ErrorNote error={act.error} /> : null}
    </Dialog>
  );
}

function Receive({ po, onClose }: { po: PO; onClose: () => void }) {
  const t = useT();
  const name = useProductName();
  const [invoiceNo, setInvoiceNo] = useState("");
  const [rows, setRows] = useState(() =>
    po.items.map((i) => ({ po_item_id: i.id, product_id: i.product_id, unit_code: i.unit_code, qty: String(Math.max(0, Number(i.qty_ordered) - Number(i.qty_received))), unit_cost: i.unit_price })),
  );
  const txn = useRef(crypto.randomUUID());
  const save = useSave(
    () =>
      post("/procurement/grns", {
        supplier_id: po.supplier_id,
        po_id: po.id,
        supplier_invoice_no: invoiceNo || null,
        client_txn_id: txn.current,
        items: rows.filter((r) => Number(r.qty) > 0),
      }),
    [["pos-orders"], ["grns"], ["stock"]],
    onClose,
  );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={t("purchases.receiveTitle", { number: po.po_number })}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!rows.some((r) => Number(r.qty) > 0)} onClick={() => save.mutate(undefined)}>
            {t("purchases.saveDelivery")}
          </Button>
        </>
      }
    >
      <p className="mb-3 text-sm text-muted">{t("purchases.receiveHint")}</p>
      <div className="flex flex-col gap-2">
        {rows.map((r, i) => (
          <div key={r.po_item_id} className="grid grid-cols-[1fr_7rem_7rem] items-end gap-2">
            <span className="pb-2">{name(r.product_id)}</span>
            <Field label={t("purchases.qtyIn", { unit: r.unit_code })}>
              {(id) => <Input id={id} inputMode="decimal" value={r.qty} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, qty: decimalInput(e.target.value) } : x)))} />}
            </Field>
            <Field label={t("purchases.unitCost")}>
              {(id) => <Input id={id} inputMode="decimal" value={r.unit_cost} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, unit_cost: decimalInput(e.target.value) } : x)))} />}
            </Field>
          </div>
        ))}
      </div>
      <Field label={t("purchases.supplierInvoiceNo")} className="mt-4">
        {(id) => <Input id={id} value={invoiceNo} onChange={(e) => setInvoiceNo(e.target.value)} />}
      </Field>
      {save.isError ? <ErrorNote error={save.error} /> : null}
    </Dialog>
  );
}

function NewOrder({ onClose }: { onClose: () => void }) {
  const t = useT();
  const suppliers = useSupplierRefs();
  const products = useStockProducts();
  const [supplier, setSupplier] = useState("");
  const [expected, setExpected] = useState("");
  const [notes, setNotes] = useState("");
  const [submit, setSubmit] = useState(true);
  const [lines, setLines] = useState([{ product_id: "", qty: "", unit_price: "" }]);
  const save = useSave(
    () =>
      post("/procurement/orders", {
        supplier_id: supplier,
        expected_date: expected || null,
        notes: notes || null,
        submit,
        items: lines.filter((l) => l.product_id && Number(l.qty) > 0).map((l) => ({ product_id: l.product_id, qty: l.qty, unit_price: l.unit_price || null })),
      }),
    [["pos-orders"]],
    onClose,
  );
  const total = lines.reduce((a, l) => a + Number(l.qty || 0) * Number(l.unit_price || 0), 0);
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={t("purchases.newOrder")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!supplier || !lines.some((l) => l.product_id && Number(l.qty) > 0)} onClick={() => save.mutate(undefined)}>
            {submit ? t("purchases.createAndSubmit") : t("purchases.saveDraft")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <FormGrid>
          <Field label={t("purchases.supplier")} required>
            {(id) => (
              <Select id={id} value={supplier} onChange={(e) => setSupplier(e.target.value)}>
                <option value="">{t("common.choose")}</option>
                {suppliers.data?.filter((s) => s.is_active).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("purchases.expected")}>{(id) => <Input id={id} type="date" min={todayIn()} value={expected} onChange={(e) => setExpected(e.target.value)} />}</Field>
        </FormGrid>
        <div className="flex flex-col gap-2">
          {lines.map((l, i) => (
            <div key={i} className="grid grid-cols-[1fr_6rem_7rem_auto] items-end gap-2">
              <Field label={i === 0 ? t("inventory.item") : ""}>
                {(id) => (
                  <Select
                    id={id}
                    value={l.product_id}
                    onChange={(e) => {
                      const p = products.data?.find((x) => x.id === e.target.value);
                      setLines(lines.map((x, j) => (j === i ? { ...x, product_id: e.target.value, unit_price: x.unit_price || (p?.avg_cost ? Number(p.avg_cost).toFixed(2) : "") } : x)));
                    }}
                  >
                    <option value="">{t("common.choose")}</option>
                    {products.data?.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.unit_code})
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label={i === 0 ? t("common.quantity") : ""}>
                {(id) => <Input id={id} inputMode="decimal" value={l.qty} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, qty: decimalInput(e.target.value) } : x)))} />}
              </Field>
              <Field label={i === 0 ? t("purchases.unitPrice") : ""}>
                {(id) => <Input id={id} inputMode="decimal" value={l.unit_price} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, unit_price: decimalInput(e.target.value) } : x)))} />}
              </Field>
              <Button variant="ghost" aria-label={t("common.remove")} disabled={lines.length === 1} onClick={() => setLines(lines.filter((_, j) => j !== i))}>
                <Trash2 className="size-4" />
              </Button>
            </div>
          ))}
          <div className="flex items-center justify-between">
            <Button size="sm" variant="ghost" onClick={() => setLines([...lines, { product_id: "", qty: "", unit_price: "" }])}>
              <Plus className="size-4" />
              {t("purchases.addLine")}
            </Button>
            <span className="text-sm text-muted">{t("purchases.estimate", { amount: money(total, true) })}</span>
          </div>
        </div>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={notes} onChange={(e) => setNotes(e.target.value)} />}</Field>
        <Check label={t("purchases.submitForApproval")} checked={submit} onChange={setSubmit} />
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ deliveries and invoices */

function Grns() {
  const t = useT();
  const suppliers = useSupplierRefs();
  const sname = (id: string) => suppliers.data?.find((s) => s.id === id)?.name ?? "…";
  const q = useQuery({ queryKey: ["grns"], queryFn: () => get<Grn[]>("/procurement/grns", { limit: 100 }) });
  return (
    <QueryState q={q}>
      <DataTable
        rows={q.data ?? []}
        rowKey={(r) => r.id}
        empty={<Empty title={t("purchases.noGrns")}>{t("purchases.noGrnsHint")}</Empty>}
        columns={[
          { key: "n", header: t("purchases.grnNo"), cell: (r) => <span className="font-medium tnum">{r.grn_number}</span> },
          { key: "s", header: t("purchases.supplier"), cell: (r) => sname(r.supplier_id) },
          { key: "d", header: t("purchases.received"), hideBelow: "md", cell: (r) => dateTime(r.received_at) },
          { key: "i", header: t("purchases.supplierInvoiceNo"), hideBelow: "lg", cell: (r) => r.supplier_invoice_no ?? "—" },
          { key: "c", header: t("purchases.items"), align: "right", hideBelow: "sm", cell: (r) => r.items.length },
          { key: "v", header: t("inventory.value"), align: "right", cell: (r) => money(r.total_value, true) },
        ]}
      />
      <p className="mt-2 text-sm text-muted">{t("purchases.latest100")}</p>
    </QueryState>
  );
}

function Invoices() {
  const t = useT();
  const { can } = useCan();
  const suppliers = useSupplierRefs();
  const sname = (id: string) => suppliers.data?.find((s) => s.id === id)?.name ?? "…";
  const [status, setStatus] = useState("");
  const [adding, setAdding] = useState(false);
  const q = useQuery({ queryKey: ["invoices", status], queryFn: () => get<Invoice[]>("/procurement/invoices", { status: status || undefined, limit: 100 }) });
  return (
    <>
      <Toolbar>
        <Select className="w-auto" value={status} onChange={(e) => setStatus(e.target.value)} aria-label={t("common.status")}>
          <option value="">{t("purchases.allInvoices")}</option>
          {["unpaid", "partially_paid", "paid"].map((s) => (
            <option key={s} value={s}>
              {t(`purchases.invoiceStatus.${s}`)}
            </option>
          ))}
        </Select>
        {can("procurement.invoice") ? (
          <Button className="ml-auto" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            {t("purchases.recordInvoice")}
          </Button>
        ) : null}
      </Toolbar>
      <QueryState q={q}>
        <DataTable
          rows={q.data ?? []}
          rowKey={(r) => r.id}
          empty={<Empty title={t("purchases.noInvoices")} />}
          columns={[
            { key: "n", header: t("purchases.invoiceNo"), cell: (r) => <span className="font-medium tnum">{r.invoice_no}</span> },
            { key: "s", header: t("purchases.supplier"), cell: (r) => sname(r.supplier_id) },
            { key: "d", header: t("common.date"), hideBelow: "md", cell: (r) => date(r.invoice_date) },
            { key: "due", header: t("purchases.due"), hideBelow: "lg", cell: (r) => date(r.due_date) },
            { key: "t", header: t("common.total"), align: "right", cell: (r) => money(r.total, true) },
            { key: "p", header: t("purchases.paid"), align: "right", hideBelow: "sm", cell: (r) => money(r.amount_paid, true) },
            { key: "st", header: t("common.status"), cell: (r) => <Badge tone={r.status === "paid" ? "good" : r.status === "unpaid" ? "warn" : "info"}>{t(`purchases.invoiceStatus.${r.status}`)}</Badge> },
          ]}
        />
      </QueryState>
      {adding ? <InvoiceForm onClose={() => setAdding(false)} /> : null}
    </>
  );
}

function InvoiceForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const suppliers = useSupplierRefs();
  const products = useStockProducts();
  const grns = useQuery({ queryKey: ["grns"], queryFn: () => get<Grn[]>("/procurement/grns", { limit: 100 }) });
  const [f, setF] = useState({ supplier_id: "", invoice_no: "", invoice_date: todayIn(), due_date: "", grn_id: "", total: "", accept: false });
  const [lines, setLines] = useState<{ product_id: string; description: string; qty: string; rate: string; tax_rate_pct: string }[]>([]);
  const supplierGrns = (grns.data ?? []).filter((g) => g.supplier_id === f.supplier_id);
  const pname = (id: string) => products.data?.find((p) => p.id === id)?.name ?? "";
  const fromGrn = (id: string) => {
    const g = grns.data?.find((x) => x.id === id);
    setF({ ...f, grn_id: id, invoice_no: f.invoice_no || g?.supplier_invoice_no || "" });
    setLines(g ? g.items.map((i) => ({ product_id: i.product_id, description: pname(i.product_id), qty: i.qty, rate: Number(i.unit_cost).toFixed(2), tax_rate_pct: "0" })) : []);
  };
  const computed = lines.reduce((a, l) => a + Number(l.qty || 0) * Number(l.rate || 0) * (1 + Number(l.tax_rate_pct || 0) / 100), 0);
  const save = useSave(
    () =>
      post("/procurement/invoices", {
        supplier_id: f.supplier_id,
        invoice_no: f.invoice_no,
        invoice_date: f.invoice_date,
        due_date: f.due_date || null,
        grn_id: f.grn_id || null,
        total: f.total,
        accept_total_mismatch: f.accept,
        receive_stock: false,
        items: lines.map((l) => ({ product_id: l.product_id || null, description: l.description || pname(l.product_id) || "Item", qty: l.qty, rate: l.rate, tax_rate_pct: l.tax_rate_pct || "0" })),
      }),
    [["invoices"]],
    onClose,
  );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={t("purchases.recordInvoice")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!f.supplier_id || !f.invoice_no || !f.total || !lines.length} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-sm text-muted">{t("purchases.invoiceHint")}</p>
        <FormGrid>
          <Field label={t("purchases.supplier")} required>
            {(id) => (
              <Select id={id} value={f.supplier_id} onChange={(e) => (setF({ ...f, supplier_id: e.target.value, grn_id: "" }), setLines([]))}>
                <option value="">{t("common.choose")}</option>
                {suppliers.data?.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("purchases.fromDelivery")}>
            {(id) => (
              <Select id={id} value={f.grn_id} disabled={!f.supplier_id} onChange={(e) => fromGrn(e.target.value)}>
                <option value="">{t("common.choose")}</option>
                {supplierGrns.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.grn_number} ({date(g.received_at)}, {money(g.total_value)})
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("purchases.invoiceNo")} required>
            {(id) => <Input id={id} value={f.invoice_no} onChange={(e) => setF({ ...f, invoice_no: e.target.value })} />}
          </Field>
          <Field label={t("common.date")} required>
            {(id) => <Input id={id} type="date" value={f.invoice_date} onChange={(e) => setF({ ...f, invoice_date: e.target.value })} />}
          </Field>
          <Field label={t("purchases.due")}>{(id) => <Input id={id} type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} />}</Field>
          <Field label={t("purchases.invoiceTotal")} hint={t("purchases.computed", { amount: money(computed, true) })} required>
            {(id) => <Input id={id} inputMode="decimal" value={f.total} onChange={(e) => setF({ ...f, total: decimalInput(e.target.value) })} />}
          </Field>
        </FormGrid>
        {lines.length ? (
          <div className="flex flex-col gap-2">
            {lines.map((l, i) => (
              <div key={i} className="grid grid-cols-[1fr_5rem_6rem_5rem] items-end gap-2">
                <span className="truncate pb-2 text-sm">{l.description}</span>
                <Field label={i === 0 ? t("common.quantity") : ""}>{(id) => <Input id={id} value={l.qty} readOnly />}</Field>
                <Field label={i === 0 ? t("purchases.rate") : ""}>
                  {(id) => <Input id={id} inputMode="decimal" value={l.rate} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, rate: decimalInput(e.target.value) } : x)))} />}
                </Field>
                <Field label={i === 0 ? t("purchases.gstPct") : ""}>
                  {(id) => <Input id={id} inputMode="decimal" value={l.tax_rate_pct} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, tax_rate_pct: decimalInput(e.target.value) } : x)))} />}
                </Field>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-sm text-muted">{t("purchases.pickDelivery")}</p>
        )}
        <Check label={t("purchases.acceptMismatch")} checked={f.accept} onChange={(v) => setF({ ...f, accept: v })} />
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ document intake */

function Documents() {
  const t = useT();
  const [open, setOpen] = useState<string | null>(null);
  const [docType, setDocType] = useState("purchase_invoice");
  const file = useRef<HTMLInputElement>(null);
  const q = useQuery({ queryKey: ["documents"], queryFn: () => get<Doc[]>("/documents", { limit: 50 }) });
  const upload = useSave(
    (f: File) => {
      const fd = new FormData();
      fd.append("file", f);
      fd.append("doc_type", docType);
      fd.append("wait", "true");
      return api<Doc>("/documents", { method: "POST", body: fd });
    },
    [["documents"]],
    (d) => setOpen((d as Doc).id),
  );
  return (
    <>
      <div className="mb-4 rounded-[var(--radius-ctl)] border border-dashed border-rule p-4">
        <p className="font-medium">{t("purchases.docs.uploadTitle")}</p>
        <p className="mb-3 text-sm text-muted">{t("purchases.docs.uploadHint")}</p>
        <div className="flex flex-wrap items-center gap-2">
          <Select className="w-auto" value={docType} onChange={(e) => setDocType(e.target.value)} aria-label={t("purchases.docs.type")}>
            <option value="purchase_invoice">{t("purchases.docs.types.purchase_invoice")}</option>
            <option value="quotation">{t("purchases.docs.types.quotation")}</option>
          </Select>
          <input
            ref={file}
            type="file"
            accept=".pdf,.csv,.xlsx,.png,.jpg,.jpeg,.webp"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) upload.mutate(f);
              e.target.value = "";
            }}
          />
          <Button variant="primary" busy={upload.isPending} onClick={() => file.current?.click()}>
            <FileUp className="size-4" />
            {upload.isPending ? t("purchases.docs.reading") : t("purchases.docs.choose")}
          </Button>
        </div>
        {upload.isError ? (
          <div className="mt-3">
            <ErrorNote error={upload.error} />
          </div>
        ) : null}
      </div>
      <QueryState q={q}>
        <DataTable
          rows={q.data ?? []}
          rowKey={(r) => r.id}
          onRowClick={(r) => setOpen(r.id)}
          empty={<Empty title={t("purchases.docs.none")} />}
          columns={[
            { key: "f", header: t("purchases.docs.file"), cell: (r) => <span className="font-medium">{r.filename}</span> },
            { key: "s", header: t("purchases.supplier"), hideBelow: "md", cell: (r) => r.supplier_name ?? "—" },
            { key: "n", header: t("purchases.invoiceNo"), hideBelow: "lg", cell: (r) => r.invoice_no ?? "—" },
            { key: "t", header: t("common.total"), align: "right", hideBelow: "sm", cell: (r) => (r.total ? money(r.total, true) : "—") },
            { key: "c", header: t("purchases.docs.read"), hideBelow: "lg", cell: (r) => (r.extraction_method ? `${r.extraction_method}${r.confidence_label ? `, ${r.confidence_label}` : ""}` : "—") },
            { key: "st", header: t("common.status"), cell: (r) => <Badge tone={r.status === "approved" ? "good" : r.status === "rejected" || r.status === "failed" ? "bad" : "warn"}>{t(`purchases.docs.status.${r.status}`)}</Badge> },
          ]}
        />
      </QueryState>
      {open ? <DocReview id={open} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

function DocReview({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useT();
  const { can } = useCan();
  const suppliers = useSupplierRefs();
  const products = useStockProducts();
  const doc = useQuery({ queryKey: ["document", id], queryFn: () => get<Doc>(`/documents/${id}`) });
  const [draft, setDraft] = useState<Extracted | null>(null);
  const [receive, setReceive] = useState(true);
  const [accept, setAccept] = useState(false);
  const ex = draft ?? doc.data?.extracted ?? null;
  const editable = ["needs_review", "failed"].includes(doc.data?.status ?? "") && can("documents.upload");
  const set = (patchEx: Partial<Extracted>) => ex && setDraft({ ...ex, ...patchEx });
  const save = useSave(() => put<Doc>(`/documents/${id}`, ex), [["documents"], ["document", id]], () => setDraft(null));
  const approve = useSave(
    async () => {
      if (draft) await put(`/documents/${id}`, draft);
      return post(`/documents/${id}/approve`, { receive_stock: receive, accept_total_mismatch: accept });
    },
    [["documents"], ["invoices"], ["stock"], ["document", id]],
    onClose,
  );
  const reject = useSave((reason: string) => post(`/documents/${id}/reject`, { reason }), [["documents"]], onClose);
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={doc.data?.filename ?? t("purchases.docs.review")}
      footer={
        editable ? (
          <>
            <Button variant="danger" busy={reject.isPending} onClick={() => {
              const r = window.prompt(t("purchases.docs.rejectReason"));
              if (r) reject.mutate(r);
            }}>
              {t("purchases.docs.reject")}
            </Button>
            {draft ? (
              <Button busy={save.isPending} onClick={() => save.mutate(undefined)}>
                {t("purchases.docs.saveCorrections")}
              </Button>
            ) : null}
            {can("documents.approve") ? (
              <Button variant="primary" busy={approve.isPending} onClick={() => approve.mutate(undefined)}>
                {t("purchases.docs.approve")}
              </Button>
            ) : null}
          </>
        ) : null
      }
    >
      <QueryState q={doc}>
        {doc.data && ex ? (
          <div className="flex flex-col gap-4">
            <p className="text-sm text-muted">{t("purchases.docs.reviewHint")}</p>
            {doc.data.errors?.length ? (
              <ul className="list-disc rounded-[var(--radius-ctl)] bg-khata-wash py-2 pl-8 pr-3 text-sm">
                {doc.data.errors.map((e) => (
                  <li key={`${e.code}-${e.path}`}>{e.message}</li>
                ))}
              </ul>
            ) : null}
            {doc.data.warnings?.length ? (
              <ul className="list-disc rounded-[var(--radius-ctl)] bg-amber-wash py-2 pl-8 pr-3 text-sm">
                {doc.data.warnings.map((e) => (
                  <li key={`${e.code}-${e.path}`}>{e.message}</li>
                ))}
              </ul>
            ) : null}
            <fieldset disabled={!editable}>
              <FormGrid cols={3}>
                <Field label={t("purchases.supplier")}>
                  {(fid) => (
                    <Select id={fid} value={ex.supplier_id ?? ""} onChange={(e) => set({ supplier_id: e.target.value || null })}>
                      <option value="">{ex.supplier_name ? t("purchases.docs.asRead", { name: ex.supplier_name }) : t("common.choose")}</option>
                      {suppliers.data?.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <Field label={t("purchases.invoiceNo")}>{(fid) => <Input id={fid} value={ex.invoice_no ?? ""} onChange={(e) => set({ invoice_no: e.target.value })} />}</Field>
                <Field label={t("common.date")}>{(fid) => <Input id={fid} type="date" value={ex.invoice_date ?? ""} onChange={(e) => set({ invoice_date: e.target.value })} />}</Field>
              </FormGrid>
              <div className="mt-4 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-rule text-left text-muted">
                      <th className="py-1 pr-2 font-medium">{t("purchases.docs.asWritten")}</th>
                      <th className="py-1 pr-2 font-medium">{t("purchases.docs.matched")}</th>
                      <th className="py-1 pr-2 text-right font-medium">{t("common.quantity")}</th>
                      <th className="py-1 pr-2 text-right font-medium">{t("purchases.rate")}</th>
                      <th className="py-1 text-right font-medium">{t("common.amount")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ex.lines.map((l, i) => (
                      <tr key={i} className="border-b border-rule/60 align-top">
                        <td className="py-1.5 pr-2">{l.description}</td>
                        <td className="py-1 pr-2">
                          <Select
                            className="h-8 min-w-40 text-sm"
                            value={l.product_id ?? ""}
                            aria-label={t("purchases.docs.matched")}
                            onChange={(e) => set({ lines: ex.lines.map((x, j) => (j === i ? { ...x, product_id: e.target.value || null } : x)) })}
                          >
                            <option value="">{t("purchases.docs.noMatch")}</option>
                            {(l.match?.candidates ?? []).map((c) => (
                              <option key={`c-${c.product_id}`} value={c.product_id}>
                                {c.name} ({c.score}%)
                              </option>
                            ))}
                            {products.data?.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.name}
                              </option>
                            ))}
                          </Select>
                        </td>
                        <td className="py-1.5 pr-2 text-right tnum">{l.qty ? qty(l.qty, l.unit_code ?? l.unit ?? undefined) : "—"}</td>
                        <td className="py-1.5 pr-2 text-right tnum">{l.rate ? money(l.rate, true) : "—"}</td>
                        <td className="py-1.5 text-right tnum">{l.amount ? money(l.amount, true) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-3 text-right">
                {t("purchases.invoiceTotal")}: <span className="font-figure text-lg">{ex.total ? money(ex.total, true) : "—"}</span>
              </p>
            </fieldset>
            {editable ? (
              <div className="flex flex-col gap-2">
                <Check label={t("purchases.docs.receiveStock")} checked={receive} onChange={setReceive} />
                <Check label={t("purchases.acceptMismatch")} checked={accept} onChange={setAccept} />
              </div>
            ) : doc.data.status === "rejected" ? (
              <p className="text-sm text-khata">{doc.data.rejected_reason}</p>
            ) : null}
            {save.isError ? <ErrorNote error={save.error} /> : null}
            {approve.isError ? <ErrorNote error={approve.error} /> : null}
            {reject.isError ? <ErrorNote error={reject.error} /> : null}
          </div>
        ) : null}
      </QueryState>
    </Dialog>
  );
}
