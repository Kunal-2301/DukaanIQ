"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, Toolbar, decimalInput, nn, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Stat, Textarea } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useCan, useStores, useTimezone } from "@/lib/auth";
import { date, money, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Category = { id: string; code: string; name: string; cost_behaviour: "fixed" | "variable"; is_system: boolean };
type Expense = {
  id: string;
  category: string;
  cost_behaviour: string;
  amount: string;
  tax_amount: string;
  expense_date: string;
  period_start: string | null;
  period_end: string | null;
  store_id: string | null;
  paid_to: string | null;
  payment_method: string | null;
  notes: string | null;
  status: string;
  void_reason: string | null;
};
type ExpensePage = { items: Expense[]; total: number; total_amount: string };

const METHODS = ["cash", "upi", "bank_transfer", "card", "cheque"] as const;

function monthRange(month: string): { start: string; end: string } {
  const [y, m] = month.split("-").map(Number);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return { start: `${month}-01`, end: `${month}-${String(last).padStart(2, "0")}` };
}

export default function ExpensesPage() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const [month, setMonth] = useState(todayIn(tz).slice(0, 7));
  const [category, setCategory] = useState("");
  const [showVoid, setShowVoid] = useState(false);
  const [adding, setAdding] = useState(false);
  const categories = useQuery({ queryKey: ["expense-categories"], queryFn: () => get<Category[]>("/expenses/categories") });
  const { q, offset, setOffset, limit } = usePaged<Expense>(["expenses"], "/expenses", {
    ...monthRange(month),
    category_id: category || undefined,
    include_void: showVoid,
  });
  const voidIt = useSave(
    async (id: string) => {
      const reason = window.prompt(t("expenses.voidReason"))?.trim();
      if (!reason || reason.length < 3) return null;
      return post(`/expenses/${id}/void`, { reason });
    },
    [["expenses"]],
  );
  const data = q.data as ExpensePage | undefined;
  return (
    <>
      <PageHeader
        title={t("expenses.title")}
        sub={t("expenses.sub")}
        actions={
          can("expenses.manage") ? (
            <Button variant="primary" onClick={() => setAdding(true)}>
              <Plus className="size-4" />
              {t("expenses.add")}
            </Button>
          ) : null
        }
      />
      <Panel>
        <Toolbar>
          <Input type="month" className="w-auto" value={month} max={todayIn(tz).slice(0, 7)} onChange={(e) => e.target.value && setMonth(e.target.value)} aria-label={t("expenses.month")} />
          <Select className="w-auto" value={category} onChange={(e) => setCategory(e.target.value)} aria-label={t("common.category")}>
            <option value="">{t("expenses.allCategories")}</option>
            {categories.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          <Check label={t("expenses.showVoided")} checked={showVoid} onChange={setShowVoid} />
          {data ? <Stat className="ml-auto text-right" label={t("expenses.monthTotal")} value={money(data.total_amount)} /> : null}
        </Toolbar>
        <QueryState q={q}>
          <DataTable
            rows={data?.items ?? []}
            rowKey={(r) => r.id}
            empty={<Empty title={t("expenses.empty")}>{t("expenses.emptyHint")}</Empty>}
            columns={[
              { key: "d", header: t("common.date"), cell: (r) => date(r.expense_date) },
              {
                key: "c",
                header: t("common.category"),
                cell: (r) => (
                  <span className="inline-flex flex-wrap items-center gap-1.5">
                    {r.category}
                    <Badge>{t(`expenses.behaviour.${r.cost_behaviour}`)}</Badge>
                  </span>
                ),
              },
              { key: "p", header: t("expenses.details"), hideBelow: "md", cell: (r) => [r.paid_to, r.notes].filter(Boolean).join(", ") || "—" },
              { key: "m", header: t("suppliers.method"), hideBelow: "lg", cell: (r) => (r.payment_method ? t(`suppliers.methods.${r.payment_method}`) : "—") },
              {
                key: "a",
                header: t("common.amount"),
                align: "right",
                cell: (r) => <span className={r.status === "void" ? "text-muted line-through" : "tnum"}>{money(r.amount, true)}</span>,
              },
              {
                key: "x",
                header: <span className="sr-only">{t("common.actions")}</span>,
                align: "right",
                cell: (r) =>
                  r.status === "void" ? (
                    <span className="text-sm text-muted" title={r.void_reason ?? ""}>
                      {t("expenses.voided")}
                    </span>
                  ) : can("expenses.manage") ? (
                    <Button size="sm" variant="ghost" busy={voidIt.isPending && voidIt.variables === r.id} onClick={() => voidIt.mutate(r.id)}>
                      {t("expenses.void")}
                    </Button>
                  ) : null,
              },
            ]}
          />
          <Pager total={data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
        </QueryState>
        {voidIt.isError ? <ErrorNote error={voidIt.error} /> : null}
        <p className="mt-3 text-sm text-muted">{t("expenses.note")}</p>
      </Panel>
      {adding ? <ExpenseForm categories={categories.data ?? []} onClose={() => setAdding(false)} /> : null}
    </>
  );
}

function ExpenseForm({ categories, onClose }: { categories: Category[]; onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const stores = useStores();
  const [newCat, setNewCat] = useState<{ name: string; cost_behaviour: "fixed" | "variable" } | null>(null);
  const [f, setF] = useState({
    category_id: "",
    amount: "",
    tax_amount: "",
    expense_date: todayIn(tz),
    store_id: "",
    payment_method: "cash",
    paid_to: "",
    reference: "",
    notes: "",
    period_start: "",
    period_end: "",
  });
  const txn = useState(() => crypto.randomUUID())[0];
  const addCat = useSave(
    () => {
      const name = newCat!.name.trim();
      const code = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 40) || `custom_${Date.now()}`;
      return post<{ id: string }>("/expenses/categories", { code, name, cost_behaviour: newCat!.cost_behaviour });
    },
    [["expense-categories"]],
    (r) => {
      setF((x) => ({ ...x, category_id: (r as { id: string }).id }));
      setNewCat(null);
    },
  );
  const save = useSave(() => post("/expenses", { ...nn(f), tax_amount: f.tax_amount || "0", client_txn_id: txn }), [["expenses"]], onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("expenses.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!f.category_id || !Number(f.amount)} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {newCat ? (
          <div className="flex flex-col gap-3 rounded-[var(--radius-ctl)] border border-rule p-3">
            <Field label={t("expenses.newCategory")}>{(id) => <Input id={id} autoFocus value={newCat.name} onChange={(e) => setNewCat({ ...newCat, name: e.target.value })} />}</Field>
            <Field label={t("expenses.behaviourLabel")} hint={t("expenses.behaviourHint")}>
              {(id) => (
                <Select id={id} value={newCat.cost_behaviour} onChange={(e) => setNewCat({ ...newCat, cost_behaviour: e.target.value as "fixed" | "variable" })}>
                  <option value="fixed">{t("expenses.behaviour.fixed")}</option>
                  <option value="variable">{t("expenses.behaviour.variable")}</option>
                </Select>
              )}
            </Field>
            <div className="flex justify-end gap-2">
              <Button size="sm" onClick={() => setNewCat(null)}>
                {t("common.cancel")}
              </Button>
              <Button size="sm" variant="primary" busy={addCat.isPending} disabled={newCat.name.trim().length < 2} onClick={() => addCat.mutate(undefined)}>
                {t("expenses.addCategory")}
              </Button>
            </div>
            {addCat.isError ? <ErrorNote error={addCat.error} /> : null}
          </div>
        ) : (
          <Field label={t("common.category")} required>
            {(id) => (
              <div className="flex gap-2">
                <Select id={id} value={f.category_id} onChange={(e) => setF({ ...f, category_id: e.target.value })}>
                  <option value="">{t("common.choose")}</option>
                  {categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
                <Button onClick={() => setNewCat({ name: "", cost_behaviour: "fixed" })}>{t("expenses.newShort")}</Button>
              </div>
            )}
          </Field>
        )}
        <FormGrid>
          <Field label={t("common.amount")} required hint={t("expenses.amountHint")}>
            {(id) => <Input id={id} inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: decimalInput(e.target.value) })} />}
          </Field>
          <Field label={t("expenses.gstPaid")} hint={t("expenses.gstPaidHint")}>
            {(id) => <Input id={id} inputMode="decimal" value={f.tax_amount} onChange={(e) => setF({ ...f, tax_amount: decimalInput(e.target.value) })} />}
          </Field>
          <Field label={t("common.date")} required>
            {(id) => <Input id={id} type="date" max={todayIn(tz)} value={f.expense_date} onChange={(e) => setF({ ...f, expense_date: e.target.value })} />}
          </Field>
          <Field label={t("suppliers.method")}>
            {(id) => (
              <Select id={id} value={f.payment_method} onChange={(e) => setF({ ...f, payment_method: e.target.value })}>
                {METHODS.map((m) => (
                  <option key={m} value={m}>
                    {t(`suppliers.methods.${m}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("expenses.paidTo")}>{(id) => <Input id={id} value={f.paid_to} onChange={(e) => setF({ ...f, paid_to: e.target.value })} />}</Field>
          {(stores.data?.length ?? 0) > 1 ? (
            <Field label={t("common.store")} hint={t("expenses.storeHint")}>
              {(id) => (
                <Select id={id} value={f.store_id} onChange={(e) => setF({ ...f, store_id: e.target.value })}>
                  <option value="">{t("expenses.wholeBusiness")}</option>
                  {stores.data?.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
          <Field label={t("expenses.periodStart")} hint={t("expenses.periodHint")}>
            {(id) => <Input id={id} type="date" value={f.period_start} onChange={(e) => setF({ ...f, period_start: e.target.value })} />}
          </Field>
          <Field label={t("expenses.periodEnd")}>{(id) => <Input id={id} type="date" min={f.period_start || undefined} value={f.period_end} onChange={(e) => setF({ ...f, period_end: e.target.value })} />}</Field>
        </FormGrid>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}</Field>
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}
