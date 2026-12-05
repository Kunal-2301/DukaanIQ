"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, SearchBox, Toolbar, decimalInput, nn, useDebounced, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Stat, Textarea } from "@/components/ui";
import { get, patch, post } from "@/lib/api";
import { useCan, useTimezone } from "@/lib/auth";
import { date, money, number } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Customer = {
  id: string;
  name: string | null;
  phone: string | null;
  email: string | null;
  gstin: string | null;
  notes: string | null;
  tags: string[];
  marketing_consent: boolean;
  consent_recorded_at: string | null;
  loyalty_points: number;
  credit_balance: string;
  visit_count: number;
  total_spent: string;
  first_visit_at: string | null;
  last_visit_at: string | null;
};

export default function CustomersPage() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Customer | "new" | null>(null);
  const dq = useDebounced(q);
  const { q: list, offset, setOffset, limit } = usePaged<Customer>(["customers"], "/customers", { q: dq || undefined });
  return (
    <>
      <PageHeader
        title={t("customers.title")}
        sub={t("customers.sub")}
        actions={
          can("customers.manage") ? (
            <Button variant="primary" onClick={() => setOpen("new")}>
              <Plus className="size-4" />
              {t("customers.add")}
            </Button>
          ) : null
        }
      />
      <Panel>
        <Toolbar>
          <SearchBox value={q} onChange={setQ} placeholder={t("customers.search")} />
        </Toolbar>
        <QueryState q={list}>
          <DataTable
            rows={list.data?.items ?? []}
            rowKey={(r) => r.id}
            onRowClick={setOpen}
            empty={<Empty title={t("customers.empty")}>{t("customers.emptyHint")}</Empty>}
            columns={[
              {
                key: "n",
                header: t("common.name"),
                cell: (r) => (
                  <div>
                    <p className="font-medium">{r.name ?? t("customers.noName")}</p>
                    <p className="text-sm text-muted tnum">{r.phone ?? "—"}</p>
                  </div>
                ),
              },
              { key: "v", header: t("customers.visits"), align: "right", hideBelow: "sm", cell: (r) => number(r.visit_count) },
              { key: "s", header: t("customers.spent"), align: "right", hideBelow: "md", cell: (r) => money(r.total_spent) },
              {
                key: "c",
                header: t("customers.owes"),
                align: "right",
                cell: (r) => (Number(r.credit_balance) > 0 ? <span className="text-khata tnum">{money(r.credit_balance, true)}</span> : "—"),
              },
              { key: "l", header: t("customers.lastVisit"), hideBelow: "lg", cell: (r) => date(r.last_visit_at, tz) },
            ]}
          />
          <Pager total={list.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
        </QueryState>
      </Panel>
      {open === "new" ? <CustomerForm onClose={() => setOpen(null)} /> : open ? <CustomerDetail id={open.id} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

function CustomerForm({ customer, onClose }: { customer?: Customer; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({
    name: customer?.name ?? "",
    phone: customer?.phone ?? "",
    email: customer?.email ?? "",
    gstin: customer?.gstin ?? "",
    notes: customer?.notes ?? "",
    marketing_consent: customer?.marketing_consent ?? false,
  });
  const save = useSave(
    () => {
      const body = nn({ ...f, gstin: f.gstin.toUpperCase() });
      if (customer) {
        const { phone: _phone, ...rest } = body; // the phone number identifies the customer and is not edited here
        void _phone;
        return patch(`/customers/${customer.id}`, rest);
      }
      return post("/customers", body);
    },
    [["customers"], ["customer", customer?.id]],
    onClose,
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={customer ? t("customers.edit") : t("customers.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!customer && !f.phone && !f.name} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <FormGrid>
          <Field label={t("common.name")}>{(id) => <Input id={id} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />}</Field>
          <Field label={t("common.phone")} hint={customer ? t("customers.phoneFixed") : undefined}>
            {(id) => <Input id={id} inputMode="tel" disabled={!!customer} value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value.replace(/[^\d+]/g, "") })} />}
          </Field>
          <Field label={t("common.email")}>{(id) => <Input id={id} type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />}</Field>
          <Field label="GSTIN" hint={t("customers.gstinHint")}>
            {(id) => <Input id={id} maxLength={15} value={f.gstin} onChange={(e) => setF({ ...f, gstin: e.target.value.toUpperCase() })} />}
          </Field>
        </FormGrid>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}</Field>
        <Check label={t("customers.consent")} checked={f.marketing_consent} onChange={(v) => setF({ ...f, marketing_consent: v })} />
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}

function CustomerDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const [mode, setMode] = useState<"view" | "edit" | "pay">("view");
  const c = useQuery({ queryKey: ["customer", id], queryFn: () => get<Customer>(`/customers/${id}`) });
  const exportIt = useSave(async () => {
    const data = await get<unknown>(`/customers/${id}/export`);
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `customer-${id}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }, []);
  const anonymise = useSave(
    async () => (window.confirm(t("customers.anonymiseConfirm")) ? post(`/customers/${id}/anonymise`) : null),
    [["customers"], ["customer", id]],
  );
  const cu = c.data;
  if (cu && mode === "edit") return <CustomerForm customer={cu} onClose={() => setMode("view")} />;
  if (cu && mode === "pay") return <CreditPayment customer={cu} onClose={() => setMode("view")} />;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={cu ? (cu.name ?? cu.phone ?? t("customers.noName")) : t("customers.title")}
      footer={
        cu ? (
          <>
            {can("org.manage") ? (
              <Button variant="danger" busy={anonymise.isPending} onClick={() => anonymise.mutate(undefined)}>
                {t("customers.anonymise")}
              </Button>
            ) : null}
            {can("customers.manage") ? (
              <Button busy={exportIt.isPending} onClick={() => exportIt.mutate(undefined)}>
                <Download className="size-4" />
                {t("customers.export")}
              </Button>
            ) : null}
            {can("customers.manage") ? <Button onClick={() => setMode("edit")}>{t("common.edit")}</Button> : null}
            {can("customers.manage") && Number(cu.credit_balance) > 0 ? (
              <Button variant="primary" onClick={() => setMode("pay")}>
                {t("customers.receivePayment")}
              </Button>
            ) : null}
          </>
        ) : null
      }
    >
      <QueryState q={c}>
        {cu ? (
          <div className="flex flex-col gap-5">
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <Stat label={t("customers.owes")} value={money(cu.credit_balance, true)} tone={Number(cu.credit_balance) > 0 ? "bad" : "neutral"} />
              <Stat label={t("customers.visits")} value={number(cu.visit_count)} note={cu.first_visit_at ? t("customers.since", { date: date(cu.first_visit_at, tz) }) : undefined} />
              <Stat label={t("customers.spent")} value={money(cu.total_spent)} />
              <Stat label={t("customers.points")} value={number(cu.loyalty_points)} />
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm">
              <dt className="text-muted">{t("common.phone")}</dt>
              <dd className="tnum">{cu.phone ?? "—"}</dd>
              <dt className="text-muted">{t("common.email")}</dt>
              <dd>{cu.email ?? "—"}</dd>
              <dt className="text-muted">GSTIN</dt>
              <dd>{cu.gstin ?? "—"}</dd>
              <dt className="text-muted">{t("customers.lastVisit")}</dt>
              <dd>{date(cu.last_visit_at, tz)}</dd>
              <dt className="text-muted">{t("customers.messages")}</dt>
              <dd>
                {cu.marketing_consent ? (
                  <Badge tone="good">{t("customers.consented", { date: date(cu.consent_recorded_at, tz) })}</Badge>
                ) : (
                  <Badge>{t("customers.noConsent")}</Badge>
                )}
              </dd>
              {cu.notes ? (
                <>
                  <dt className="text-muted">{t("common.notes")}</dt>
                  <dd>{cu.notes}</dd>
                </>
              ) : null}
            </dl>
            <p className="text-sm text-muted">{t("customers.privacyNote")}</p>
            {exportIt.isError ? <ErrorNote error={exportIt.error} /> : null}
            {anonymise.isError ? <ErrorNote error={anonymise.error} /> : null}
          </div>
        ) : null}
      </QueryState>
    </Dialog>
  );
}

function CreditPayment({ customer, onClose }: { customer: Customer; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({ amount: Number(customer.credit_balance).toFixed(2), method: "cash", note: "" });
  const save = useSave(() => post(`/customers/${customer.id}/credit-payments`, nn(f)), [["customers"], ["customer", customer.id]], onClose);
  const over = Number(f.amount) > Number(customer.credit_balance);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("customers.receiveFrom", { name: customer.name ?? customer.phone ?? "" })}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!Number(f.amount) || over} onClick={() => save.mutate(undefined)}>
            {t("customers.saveReceipt")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-sm text-muted">{t("customers.owesNow", { amount: money(customer.credit_balance, true) })}</p>
        <FormGrid>
          <Field label={t("common.amount")} required error={over ? t("customers.overPaid") : undefined}>
            {(id) => <Input id={id} inputMode="decimal" aria-invalid={over} value={f.amount} onChange={(e) => setF({ ...f, amount: decimalInput(e.target.value) })} />}
          </Field>
          <Field label={t("suppliers.method")}>
            {(id) => (
              <Select id={id} value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>
                {["cash", "upi", "card"].map((m) => (
                  <option key={m} value={m}>
                    {t(`pos.methods.${m}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </FormGrid>
        <Field label={t("common.notes")}>{(id) => <Input id={id} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />}</Field>
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}
