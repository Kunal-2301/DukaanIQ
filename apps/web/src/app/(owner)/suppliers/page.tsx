"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, SearchBox, Toolbar, decimalInput, nn, useDebounced, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Stat, Tabs, Textarea } from "@/components/ui";
import { get, post, put } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { date, money, number, pct, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useStockProducts } from "@/lib/refs";
import { STATES } from "@/lib/states";

type Supplier = {
  id: string;
  name: string;
  contact_person: string | null;
  phone: string | null;
  email: string | null;
  address_line: string | null;
  city: string | null;
  state: string | null;
  state_code: string | null;
  pincode: string | null;
  gstin: string | null;
  payment_terms_days: number;
  lead_time_days: number;
  opening_balance: string;
  notes: string | null;
  is_active: boolean;
};
type Summary = {
  balance: { opening_balance: string; invoiced: string; paid: string; returns_credit: string; outstanding: string; basis: string };
  performance: { completed_orders: number; avg_lead_time_days: string | null; configured_lead_time_days: number; fill_rate_pct: string | null; on_time_pct: string | null };
};
type Payment = { id: string; amount: string; method: string; paid_on: string; reference: string | null; purchase_invoice_id: string | null };
type Price = { id: string; supplier_name: string; product_name: string; price: string; unit_code: string; price_per_stock_unit: string; source: string; observed_on: string; verification_status: string };
type Rise = { supplier_name: string; product_name: string; previous: string; current: string; previous_on: string; current_on: string; change_pct: string };
type Compare = {
  product_name: string;
  cheapest_supplier_id: string | null;
  note: string;
  options: { supplier_id: string; supplier_name: string; price: string; unit_code: string; price_per_stock_unit: string; stock_unit: string; observed_on: string; age_days: number; stale: boolean; is_expired: boolean; lead_time_days: number }[];
};
type Invoice = { id: string; invoice_no: string; total: string; amount_paid: string; status: string };

const METHODS = ["bank_transfer", "upi", "cash", "cheque", "card"] as const;

export default function SuppliersPage() {
  const t = useT();
  const { can } = useCan();
  const [tab, setTab] = useState<"list" | "prices">("list");
  const [edit, setEdit] = useState<Supplier | "new" | null>(null);
  return (
    <>
      <PageHeader
        title={t("suppliers.title")}
        sub={t("suppliers.sub")}
        actions={
          can("suppliers.manage") ? (
            <Button variant="primary" onClick={() => setEdit("new")}>
              <Plus className="size-4" />
              {t("suppliers.add")}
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
            { key: "list", label: t("suppliers.tabs.list") },
            { key: "prices", label: t("suppliers.tabs.prices") },
          ]}
        />
        {tab === "list" ? <List onEdit={setEdit} /> : <PriceWatch />}
      </Panel>
      {edit === "new" ? <SupplierForm onClose={() => setEdit(null)} /> : edit ? <SupplierDetail supplier={edit} onClose={() => setEdit(null)} /> : null}
    </>
  );
}

function List({ onEdit }: { onEdit: (s: Supplier) => void }) {
  const t = useT();
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false);
  const dq = useDebounced(q);
  const { q: list, offset, setOffset, limit } = usePaged<Supplier>(["suppliers"], "/suppliers", { q: dq || undefined, active_only: !all });
  return (
    <>
      <Toolbar>
        <SearchBox value={q} onChange={setQ} placeholder={t("suppliers.search")} />
        <Check label={t("suppliers.showInactive")} checked={all} onChange={setAll} />
      </Toolbar>
      <QueryState q={list}>
        <DataTable
          rows={list.data?.items ?? []}
          rowKey={(r) => r.id}
          onRowClick={onEdit}
          empty={<Empty title={t("suppliers.empty")}>{t("suppliers.emptyHint")}</Empty>}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (r) => (
                <div>
                  <p className="font-medium">{r.name}</p>
                  {r.contact_person ? <p className="text-sm text-muted">{r.contact_person}</p> : null}
                </div>
              ),
            },
            { key: "c", header: t("suppliers.city"), hideBelow: "md", cell: (r) => r.city ?? "—" },
            { key: "p", header: t("common.phone"), hideBelow: "sm", cell: (r) => r.phone ?? "—" },
            { key: "terms", header: t("suppliers.terms"), hideBelow: "lg", cell: (r) => (r.payment_terms_days ? t("suppliers.days", { n: r.payment_terms_days }) : t("suppliers.onDelivery")) },
            { key: "lead", header: t("suppliers.leadTime"), hideBelow: "lg", cell: (r) => t("suppliers.days", { n: r.lead_time_days }) },
            { key: "s", header: t("common.status"), cell: (r) => (r.is_active ? <Badge tone="good">{t("common.active")}</Badge> : <Badge>{t("common.inactive")}</Badge>) },
          ]}
        />
        <Pager total={list.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
      </QueryState>
    </>
  );
}

function SupplierForm({ supplier, onClose }: { supplier?: Supplier; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({
    name: supplier?.name ?? "",
    contact_person: supplier?.contact_person ?? "",
    phone: supplier?.phone ?? "",
    email: supplier?.email ?? "",
    address_line: supplier?.address_line ?? "",
    city: supplier?.city ?? "",
    state_code: supplier?.state_code ?? "",
    pincode: supplier?.pincode ?? "",
    gstin: supplier?.gstin ?? "",
    payment_terms_days: String(supplier?.payment_terms_days ?? 0),
    lead_time_days: String(supplier?.lead_time_days ?? 1),
    opening_balance: supplier?.opening_balance ?? "0",
    notes: supplier?.notes ?? "",
    is_active: supplier?.is_active ?? true,
  });
  const set = (k: keyof typeof f, v: string | boolean) => setF({ ...f, [k]: v });
  const save = useSave(
    () => {
      const state = STATES.find((s) => s.code === f.state_code);
      const body = nn({
        ...f,
        gstin: f.gstin.toUpperCase(),
        state: state?.name ?? "",
        payment_terms_days: Number(f.payment_terms_days || 0),
        lead_time_days: Number(f.lead_time_days || 0),
        opening_balance: f.opening_balance || "0",
      });
      return supplier ? put(`/suppliers/${supplier.id}`, body) : post("/suppliers", body);
    },
    [["suppliers"]],
    onClose,
  );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={supplier ? supplier.name : t("suppliers.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={f.name.trim().length < 2} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <FormGrid>
          <Field label={t("common.name")} required>
            {(id) => <Input id={id} value={f.name} onChange={(e) => set("name", e.target.value)} />}
          </Field>
          <Field label={t("suppliers.contact")}>{(id) => <Input id={id} value={f.contact_person} onChange={(e) => set("contact_person", e.target.value)} />}</Field>
          <Field label={t("common.phone")} hint={t("suppliers.phoneHint")}>
            {(id) => <Input id={id} inputMode="tel" value={f.phone} onChange={(e) => set("phone", e.target.value.replace(/[^\d+]/g, ""))} />}
          </Field>
          <Field label={t("common.email")}>{(id) => <Input id={id} type="email" value={f.email} onChange={(e) => set("email", e.target.value)} />}</Field>
          <Field label={t("suppliers.address")} className="sm:col-span-2">
            {(id) => <Input id={id} value={f.address_line} onChange={(e) => set("address_line", e.target.value)} />}
          </Field>
          <Field label={t("suppliers.city")}>{(id) => <Input id={id} value={f.city} onChange={(e) => set("city", e.target.value)} />}</Field>
          <Field label={t("suppliers.state")} hint={t("suppliers.stateHint")}>
            {(id) => (
              <Select id={id} value={f.state_code} onChange={(e) => set("state_code", e.target.value)}>
                <option value="">{t("common.choose")}</option>
                {STATES.map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("suppliers.pincode")}>{(id) => <Input id={id} inputMode="numeric" maxLength={6} value={f.pincode} onChange={(e) => set("pincode", e.target.value.replace(/\D/g, ""))} />}</Field>
          <Field label="GSTIN">{(id) => <Input id={id} maxLength={15} value={f.gstin} onChange={(e) => set("gstin", e.target.value.toUpperCase())} />}</Field>
          <Field label={t("suppliers.termsDays")} hint={t("suppliers.termsHint")}>
            {(id) => <Input id={id} inputMode="numeric" value={f.payment_terms_days} onChange={(e) => set("payment_terms_days", e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <Field label={t("suppliers.leadDays")} hint={t("suppliers.leadHint")}>
            {(id) => <Input id={id} inputMode="numeric" value={f.lead_time_days} onChange={(e) => set("lead_time_days", e.target.value.replace(/\D/g, ""))} />}
          </Field>
          {!supplier ? (
            <Field label={t("suppliers.openingBalance")} hint={t("suppliers.openingHint")}>
              {(id) => <Input id={id} inputMode="decimal" value={f.opening_balance} onChange={(e) => set("opening_balance", decimalInput(e.target.value))} />}
            </Field>
          ) : null}
        </FormGrid>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={f.notes} onChange={(e) => set("notes", e.target.value)} />}</Field>
        {supplier ? <Check label={t("suppliers.activeLabel")} checked={f.is_active} onChange={(v) => set("is_active", v)} /> : null}
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}

function SupplierDetail({ supplier, onClose }: { supplier: Supplier; onClose: () => void }) {
  const t = useT();
  const { can } = useCan();
  const [tab, setTab] = useState<"summary" | "payments" | "prices">("summary");
  const [editing, setEditing] = useState(false);
  const [paying, setPaying] = useState(false);
  const summary = useQuery({ queryKey: ["supplier-summary", supplier.id], queryFn: () => get<Summary>(`/suppliers/${supplier.id}/summary`) });
  const payments = useQuery({ queryKey: ["supplier-payments", supplier.id], queryFn: () => get<Payment[]>(`/suppliers/${supplier.id}/payments`), enabled: tab === "payments" });
  const prices = useQuery({ queryKey: ["supplier-prices", supplier.id], queryFn: () => get<Price[]>("/suppliers/prices", { supplier_id: supplier.id }), enabled: tab === "prices" });
  if (editing) return <SupplierForm supplier={supplier} onClose={onClose} />;
  if (paying) return <PaymentForm supplier={supplier} outstanding={summary.data?.balance.outstanding} onClose={() => setPaying(false)} />;
  const b = summary.data?.balance;
  const p = summary.data?.performance;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={supplier.name}
      footer={
        <>
          {can("suppliers.manage") ? <Button onClick={() => setEditing(true)}>{t("common.edit")}</Button> : null}
          {can("procurement.invoice") ? (
            <Button variant="primary" onClick={() => setPaying(true)}>
              {t("suppliers.recordPayment")}
            </Button>
          ) : null}
        </>
      }
    >
      <Tabs
        className="-mx-5 -mt-4 mb-4 px-3"
        value={tab}
        onChange={setTab}
        items={[
          { key: "summary", label: t("suppliers.detail.summary") },
          { key: "payments", label: t("suppliers.detail.payments") },
          { key: "prices", label: t("suppliers.detail.prices") },
        ]}
      />
      {tab === "summary" ? (
        <QueryState q={summary}>
          {b && p ? (
            <div className="flex flex-col gap-5">
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <Stat label={t("suppliers.outstanding")} value={money(b.outstanding)} tone={Number(b.outstanding) > 0 ? "bad" : "neutral"} />
                <Stat label={t("suppliers.invoiced")} value={money(b.invoiced)} />
                <Stat label={t("suppliers.paid")} value={money(b.paid)} />
                <Stat label={t("suppliers.returnsCredit")} value={money(b.returns_credit)} />
              </div>
              <p className="text-sm text-muted">{b.basis}</p>
              <div>
                <h3 className="mb-2 font-heading">{t("suppliers.performance")}</h3>
                {p.completed_orders ? (
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                    <Stat label={t("suppliers.completedOrders")} value={number(p.completed_orders)} />
                    <Stat
                      label={t("suppliers.avgLead")}
                      value={p.avg_lead_time_days !== null ? t("suppliers.days", { n: number(p.avg_lead_time_days) }) : "—"}
                      note={t("suppliers.promised", { n: p.configured_lead_time_days })}
                    />
                    <Stat label={t("suppliers.fillRate")} value={p.fill_rate_pct !== null ? pct(p.fill_rate_pct) : "—"} />
                    <Stat label={t("suppliers.onTime")} value={p.on_time_pct !== null ? pct(p.on_time_pct) : "—"} />
                  </div>
                ) : (
                  <p className="text-sm text-muted">{t("suppliers.noOrdersYet")}</p>
                )}
              </div>
            </div>
          ) : null}
        </QueryState>
      ) : tab === "payments" ? (
        <QueryState q={payments}>
          <DataTable
            dense
            rows={payments.data ?? []}
            rowKey={(r) => r.id}
            empty={<Empty title={t("suppliers.noPayments")} />}
            columns={[
              { key: "d", header: t("common.date"), cell: (r) => date(r.paid_on) },
              { key: "m", header: t("suppliers.method"), cell: (r) => t(`suppliers.methods.${r.method}`) },
              { key: "r", header: t("suppliers.reference"), hideBelow: "sm", cell: (r) => r.reference ?? "—" },
              { key: "a", header: t("common.amount"), align: "right", cell: (r) => money(r.amount, true) },
            ]}
          />
        </QueryState>
      ) : (
        <QueryState q={prices}>
          <DataTable
            dense
            rows={prices.data ?? []}
            rowKey={(r) => r.id}
            empty={<Empty title={t("suppliers.noPrices")}>{t("suppliers.noPricesHint")}</Empty>}
            columns={[
              { key: "p", header: t("inventory.item"), cell: (r) => r.product_name },
              { key: "pr", header: t("common.price"), align: "right", cell: (r) => `${money(r.price, true)} / ${r.unit_code}` },
              { key: "s", header: t("suppliers.from"), hideBelow: "sm", cell: (r) => t(`suppliers.sources.${r.source}`) },
              { key: "d", header: t("common.date"), cell: (r) => date(r.observed_on) },
            ]}
          />
        </QueryState>
      )}
    </Dialog>
  );
}

function PaymentForm({ supplier, outstanding, onClose }: { supplier: Supplier; outstanding?: string; onClose: () => void }) {
  const t = useT();
  const invoices = useQuery({
    queryKey: ["invoices", "supplier", supplier.id],
    queryFn: () => get<Invoice[]>("/procurement/invoices", { supplier_id: supplier.id, status: "unpaid,partially_paid", limit: 100 }),
  });
  const [f, setF] = useState({ amount: "", method: "bank_transfer", paid_on: todayIn(), reference: "", purchase_invoice_id: "", notes: "" });
  const save = useSave(() => post(`/suppliers/${supplier.id}/payments`, nn(f)), [["supplier-summary", supplier.id], ["supplier-payments", supplier.id], ["invoices"]], onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("suppliers.payTitle", { name: supplier.name })}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!Number(f.amount)} onClick={() => save.mutate(undefined)}>
            {t("suppliers.savePayment")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {outstanding ? <p className="text-sm text-muted">{t("suppliers.outstandingNow", { amount: money(outstanding, true) })}</p> : null}
        <Field label={t("suppliers.againstBill")} hint={t("suppliers.againstBillHint")}>
          {(id) => (
            <Select
              id={id}
              value={f.purchase_invoice_id}
              onChange={(e) => {
                const inv = invoices.data?.find((i) => i.id === e.target.value);
                setF({ ...f, purchase_invoice_id: e.target.value, amount: inv ? (Number(inv.total) - Number(inv.amount_paid)).toFixed(2) : f.amount });
              }}
            >
              <option value="">{t("suppliers.onAccount")}</option>
              {invoices.data?.map((i) => (
                <option key={i.id} value={i.id}>
                  {i.invoice_no}: {t("suppliers.due", { amount: money(Number(i.total) - Number(i.amount_paid), true) })}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <FormGrid>
          <Field label={t("common.amount")} required>
            {(id) => <Input id={id} inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: decimalInput(e.target.value) })} />}
          </Field>
          <Field label={t("common.date")} required>
            {(id) => <Input id={id} type="date" max={todayIn()} value={f.paid_on} onChange={(e) => setF({ ...f, paid_on: e.target.value })} />}
          </Field>
          <Field label={t("suppliers.method")}>
            {(id) => (
              <Select id={id} value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>
                {METHODS.map((m) => (
                  <option key={m} value={m}>
                    {t(`suppliers.methods.${m}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("suppliers.reference")} hint={t("suppliers.referenceHint")}>
            {(id) => <Input id={id} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} />}
          </Field>
        </FormGrid>
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}

function PriceWatch() {
  const t = useT();
  const products = useStockProducts();
  const [days, setDays] = useState("30");
  const [productId, setProductId] = useState("");
  const rises = useQuery({ queryKey: ["price-rises", days], queryFn: () => get<Rise[]>("/suppliers/price-increases", { days }) });
  const compare = useQuery({ queryKey: ["compare", productId], queryFn: () => get<Compare>(`/suppliers/compare/${productId}`), enabled: !!productId });
  return (
    <div className="flex flex-col gap-6">
      <section>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-heading text-[17px]">{t("suppliers.rises")}</h2>
          <Select className="w-auto" value={days} onChange={(e) => setDays(e.target.value)} aria-label={t("inventory.window")}>
            {["30", "60", "90"].map((d) => (
              <option key={d} value={d}>
                {t("suppliers.lastDays", { n: d })}
              </option>
            ))}
          </Select>
        </div>
        <QueryState q={rises}>
          <DataTable
            dense
            rows={rises.data ?? []}
            rowKey={(r) => `${r.supplier_name}-${r.product_name}-${r.current_on}`}
            empty={<Empty title={t("suppliers.noRises")}>{t("suppliers.noRisesHint")}</Empty>}
            columns={[
              { key: "p", header: t("inventory.item"), cell: (r) => r.product_name },
              { key: "s", header: t("purchases.supplier"), cell: (r) => r.supplier_name },
              { key: "o", header: t("suppliers.was"), align: "right", hideBelow: "sm", cell: (r) => money(r.previous, true) },
              { key: "n", header: t("suppliers.now"), align: "right", cell: (r) => money(r.current, true) },
              { key: "c", header: t("suppliers.change"), align: "right", cell: (r) => <span className="text-khata tnum">+{pct(r.change_pct)}</span> },
              { key: "d", header: t("common.date"), hideBelow: "md", cell: (r) => date(r.current_on) },
            ]}
          />
        </QueryState>
      </section>
      <section>
        <h2 className="mb-1 font-heading text-[17px]">{t("suppliers.compareTitle")}</h2>
        <p className="mb-3 text-sm text-muted">{t("suppliers.compareHint")}</p>
        <Select className="mb-3 sm:max-w-sm" value={productId} onChange={(e) => setProductId(e.target.value)} aria-label={t("inventory.item")}>
          <option value="">{t("suppliers.pickProduct")}</option>
          {products.data?.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
        {productId ? (
          <QueryState q={compare}>
            {compare.data ? (
              <>
                <DataTable
                  dense
                  rows={compare.data.options}
                  rowKey={(r) => r.supplier_id}
                  empty={<Empty title={t("suppliers.noPrices")}>{t("suppliers.noPricesHint")}</Empty>}
                  columns={[
                    {
                      key: "s",
                      header: t("purchases.supplier"),
                      cell: (r) => (
                        <span className="inline-flex flex-wrap items-center gap-1.5">
                          {r.supplier_name}
                          {r.supplier_id === compare.data.cheapest_supplier_id ? <Badge tone="good">{t("suppliers.cheapest")}</Badge> : null}
                          {r.stale ? <Badge tone="warn">{t("suppliers.stale")}</Badge> : null}
                          {r.is_expired ? <Badge tone="bad">{t("suppliers.expired")}</Badge> : null}
                        </span>
                      ),
                    },
                    { key: "p", header: t("common.price"), align: "right", cell: (r) => `${money(r.price, true)} / ${r.unit_code}` },
                    { key: "ps", header: t("suppliers.perStockUnit"), align: "right", hideBelow: "sm", cell: (r) => `${money(r.price_per_stock_unit, true)} / ${r.stock_unit}` },
                    { key: "l", header: t("suppliers.leadTime"), hideBelow: "md", cell: (r) => t("suppliers.days", { n: r.lead_time_days }) },
                    { key: "d", header: t("suppliers.seen"), hideBelow: "md", cell: (r) => date(r.observed_on) },
                  ]}
                />
                <p className="mt-2 text-sm text-muted">{compare.data.note}</p>
              </>
            ) : null}
          </QueryState>
        ) : null}
      </section>
    </div>
  );
}
