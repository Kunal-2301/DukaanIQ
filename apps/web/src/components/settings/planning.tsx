"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { Empty, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, decimalInput, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { del, get, put, post } from "@/lib/api";
import { useCan, useStores, useTimezone } from "@/lib/auth";
import { date, money, todayIn } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type Event = {
  id: string;
  name: string;
  event_type: string;
  start_date: string;
  end_date: string;
  store_id: string | null;
  intensity: number;
  source: string;
  notes: string | null;
  expected_impact_note: string | null;
};
type Budget = { id: string; kind: string; amount: string; store_id: string | null; notes: string | null; updated_at: string };
type SharedMethod = "equal" | "by_sales" | "none" | "full";
type Loyalty = { enabled: boolean; points_per_100: number; rupee_value_per_point: string };

const EVENT_TYPES = ["festival", "public_holiday", "school_holiday", "wedding_season", "local_event", "business", "salary_period", "promotion"];
const BUDGET_KINDS = ["purchasing_weekly", "purchasing_monthly", "investment"];
const SHARED_METHODS: SharedMethod[] = ["equal", "by_sales", "none", "full"];

export function PlanningSection() {
  const { can } = useCan();
  return (
    <>
      <Events />
      <Budgets />
      {can("customers.view") ? <LoyaltySettings /> : null}
      {can("reports.financial") ? <SharedExpenseSettings /> : null}
    </>
  );
}

function Events() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const stores = useStores().data ?? [];
  const today = todayIn(tz);
  const events = useQuery({ queryKey: ["events"], queryFn: () => get<Event[]>("/events") });
  const [adding, setAdding] = useState(false);
  const [showPast, setShowPast] = useState(false);
  const remove = useSave((id: string) => del(`/events/${id}`), [["events"]]);
  const all = [...(events.data ?? [])].sort((a, b) => a.start_date.localeCompare(b.start_date));
  const upcoming = all.filter((e) => e.end_date >= today);
  const past = all.filter((e) => e.end_date < today).reverse();
  const rows = showPast ? past : upcoming;
  const edit = can("org.manage");
  return (
    <Panel
      title={t("settings.events.title")}
      actions={
        edit ? (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            {t("settings.events.add")}
          </Button>
        ) : null
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("settings.events.sub")}</p>
      <div className="mb-3 flex gap-2">
        <Button size="sm" variant={showPast ? "secondary" : "primary"} onClick={() => setShowPast(false)}>
          {t("settings.events.upcoming", { n: upcoming.length })}
        </Button>
        <Button size="sm" variant={showPast ? "primary" : "secondary"} onClick={() => setShowPast(true)}>
          {t("settings.events.past", { n: past.length })}
        </Button>
      </div>
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      <QueryState q={events}>
        {rows.length ? (
          <ul className="flex flex-col divide-y divide-rule">
            {rows.map((e) => (
              <li key={e.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="font-medium">
                    {e.name}{" "}
                    {labelFor(t, "settings.events.types", e.event_type).toLowerCase() !== e.name.toLowerCase() ? (
                      <Badge className="ml-1">{labelFor(t, "settings.events.types", e.event_type)}</Badge>
                    ) : null}
                  </p>
                  <p className="text-sm text-muted">
                    {e.start_date === e.end_date ? date(e.start_date, tz) : `${date(e.start_date, tz)} – ${date(e.end_date, tz)}`}
                    {" · "}
                    {t(`settings.events.intensity.${e.intensity}`)}
                    {" · "}
                    {e.store_id ? (stores.find((s) => s.id === e.store_id)?.name ?? "—") : t("settings.team.allStores")}
                  </p>
                  {e.notes || e.expected_impact_note ? <p className="text-sm text-muted">{[e.expected_impact_note, e.notes].filter(Boolean).join(" — ")}</p> : null}
                </div>
                {edit ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    busy={remove.isPending && remove.variables === e.id}
                    aria-label={t("common.remove")}
                    onClick={() => window.confirm(t("settings.events.confirmRemove", { name: e.name })) && remove.mutate(e.id)}
                  >
                    <Trash2 className="size-4" />
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <Empty title={showPast ? t("settings.events.noPast") : t("settings.events.none")}>{showPast ? null : t("settings.events.noneHint")}</Empty>
        )}
      </QueryState>
      {adding ? <EventForm onClose={() => setAdding(false)} /> : null}
    </Panel>
  );
}

function EventForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const stores = useStores().data ?? [];
  const today = todayIn(tz);
  const [f, setF] = useState({ name: "", event_type: "festival", start_date: today, end_date: today, store_id: "", intensity: "2", notes: "", expected_impact_note: "" });
  const save = useSave(
    () =>
      post("/events", {
        ...f,
        name: f.name.trim(),
        store_id: f.store_id || null,
        intensity: Number(f.intensity),
        notes: f.notes.trim() || null,
        expected_impact_note: f.expected_impact_note.trim() || null,
      }),
    [["events"]],
    onClose,
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("settings.events.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={f.name.trim().length < 2 || f.end_date < f.start_date} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("common.name")} required>
            {(id) => <Input id={id} value={f.name} placeholder={t("settings.events.namePlaceholder")} onChange={(e) => setF({ ...f, name: e.target.value })} />}
          </Field>
          <Field label={t("settings.events.type")}>
            {(id) => (
              <Select id={id} value={f.event_type} onChange={(e) => setF({ ...f, event_type: e.target.value })}>
                {EVENT_TYPES.map((k) => (
                  <option key={k} value={k}>
                    {t(`settings.events.types.${k}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("common.from")}>
            {(id) => <Input id={id} type="date" value={f.start_date} onChange={(e) => e.target.value && setF({ ...f, start_date: e.target.value, end_date: f.end_date < e.target.value ? e.target.value : f.end_date })} />}
          </Field>
          <Field label={t("common.to")}>
            {(id) => <Input id={id} type="date" min={f.start_date} value={f.end_date} onChange={(e) => e.target.value && setF({ ...f, end_date: e.target.value })} />}
          </Field>
          <Field label={t("settings.events.size")} hint={t("settings.events.sizeHint")}>
            {(id) => (
              <Select id={id} value={f.intensity} onChange={(e) => setF({ ...f, intensity: e.target.value })}>
                {[1, 2, 3].map((n) => (
                  <option key={n} value={String(n)}>
                    {t(`settings.events.intensity.${n}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {stores.length > 1 ? (
            <Field label={t("common.store")}>
              {(id) => (
                <Select id={id} value={f.store_id} onChange={(e) => setF({ ...f, store_id: e.target.value })}>
                  <option value="">{t("settings.team.allStores")}</option>
                  {stores.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
        </FormGrid>
        <Field label={t("settings.events.expected")} hint={t("settings.events.expectedHint")}>
          {(id) => <Input id={id} value={f.expected_impact_note} onChange={(e) => setF({ ...f, expected_impact_note: e.target.value })} />}
        </Field>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}</Field>
      </div>
    </Dialog>
  );
}

function Budgets() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const stores = useStores().data ?? [];
  const budgets = useQuery({ queryKey: ["budgets"], queryFn: () => get<Budget[]>("/budgets") });
  const [open, setOpen] = useState<Budget | "new" | null>(null);
  const remove = useSave((id: string) => del(`/budgets/${id}`), [["budgets"], ["replenishment"]]);
  const edit = can("org.manage");
  return (
    <Panel
      title={t("settings.budgets.title")}
      actions={
        edit ? (
          <Button size="sm" onClick={() => setOpen("new")}>
            <Plus className="size-4" />
            {t("settings.budgets.add")}
          </Button>
        ) : null
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("settings.budgets.sub")}</p>
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      <QueryState q={budgets}>
        {budgets.data?.length ? (
          <ul className="flex flex-col divide-y divide-rule">
            {budgets.data.map((b) => (
              <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
                <button type="button" className="min-w-0 text-left disabled:cursor-default" disabled={!edit} onClick={() => setOpen(b)}>
                  <p className="font-medium">
                    {t(`settings.budgets.kinds.${b.kind}`)} <span className="tnum">{money(b.amount)}</span>
                  </p>
                  <p className="text-sm text-muted">
                    {b.store_id ? (stores.find((s) => s.id === b.store_id)?.name ?? "—") : t("settings.budgets.wholeBusiness")}
                    {" · "}
                    {t("settings.budgets.updated", { date: date(b.updated_at, tz) })}
                    {b.notes ? ` · ${b.notes}` : ""}
                  </p>
                </button>
                {edit ? (
                  <Button size="sm" variant="ghost" aria-label={t("common.remove")} busy={remove.isPending && remove.variables === b.id} onClick={() => remove.mutate(b.id)}>
                    <Trash2 className="size-4" />
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <Empty title={t("settings.budgets.none")}>{t("settings.budgets.noneHint")}</Empty>
        )}
      </QueryState>
      {open ? <BudgetForm budget={open === "new" ? undefined : open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function BudgetForm({ budget, onClose }: { budget?: Budget; onClose: () => void }) {
  const t = useT();
  const stores = useStores().data ?? [];
  const [f, setF] = useState({ kind: budget?.kind ?? "purchasing_weekly", amount: budget ? String(Number(budget.amount)) : "", store_id: budget?.store_id ?? "", notes: budget?.notes ?? "" });
  const save = useSave(
    () => put("/budgets", { kind: f.kind, amount: f.amount, store_id: f.store_id || null, notes: f.notes.trim() || null }),
    [["budgets"], ["replenishment"]],
    onClose,
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={budget ? t("settings.budgets.edit") : t("settings.budgets.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={f.amount === ""} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("settings.budgets.kind")} hint={t(`settings.budgets.kindHints.${f.kind}`)}>
            {(id) => (
              <Select id={id} value={f.kind} disabled={!!budget} onChange={(e) => setF({ ...f, kind: e.target.value })}>
                {BUDGET_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {t(`settings.budgets.kinds.${k}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("common.amount")} required>
            {(id) => <Input id={id} inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: decimalInput(e.target.value) })} />}
          </Field>
          {stores.length > 1 ? (
            <Field label={t("common.store")}>
              {(id) => (
                <Select id={id} value={f.store_id} disabled={!!budget} onChange={(e) => setF({ ...f, store_id: e.target.value })}>
                  <option value="">{t("settings.budgets.wholeBusiness")}</option>
                  {stores.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
        </FormGrid>
        <Field label={t("common.notes")}>{(id) => <Input id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}</Field>
      </div>
    </Dialog>
  );
}

function LoyaltySettings() {
  const q = useQuery({ queryKey: ["loyalty-settings"], queryFn: () => get<Loyalty>("/customers/loyalty-settings") });
  return <QueryState q={q}>{q.data ? <LoyaltyForm key={JSON.stringify(q.data)} data={q.data} /> : null}</QueryState>;
}

function LoyaltyForm({ data }: { data: Loyalty }) {
  const t = useT();
  const { can } = useCan();
  const edit = can("org.manage");
  const [f, setF] = useState({ enabled: data.enabled, points_per_100: String(data.points_per_100), rupee_value_per_point: String(Number(data.rupee_value_per_point)) });
  const dirty = f.enabled !== data.enabled || Number(f.points_per_100) !== data.points_per_100 || Number(f.rupee_value_per_point) !== Number(data.rupee_value_per_point);
  const save = useSave(
    () => put("/customers/loyalty-settings", { enabled: f.enabled, points_per_100: Number(f.points_per_100 || 0), rupee_value_per_point: f.rupee_value_per_point || "0" }),
    [["loyalty-settings"]],
  );
  const pts = Number(f.points_per_100 || 0);
  const value = Number(f.rupee_value_per_point || 0);
  return (
    <Panel title={t("settings.loyalty.title")}>
      <fieldset disabled={!edit} className="flex flex-col gap-4">
        <Check label={t("settings.loyalty.enabled")} checked={f.enabled} onChange={(v) => setF({ ...f, enabled: v })} />
        <FormGrid>
          <Field label={t("settings.loyalty.points")} hint={t("settings.loyalty.pointsHint")}>
            {(id) => <Input id={id} inputMode="numeric" value={f.points_per_100} onChange={(e) => setF({ ...f, points_per_100: e.target.value.replace(/\D/g, "").slice(0, 3) })} />}
          </Field>
          <Field label={t("settings.loyalty.value")} hint={t("settings.loyalty.valueHint")}>
            {(id) => <Input id={id} inputMode="decimal" value={f.rupee_value_per_point} onChange={(e) => setF({ ...f, rupee_value_per_point: decimalInput(e.target.value) })} />}
          </Field>
        </FormGrid>
        {f.enabled && pts > 0 ? (
          <p className="text-sm text-muted">{t("settings.loyalty.example", { points: pts * 10, value: money(pts * 10 * value), pct: (pts * value).toLocaleString("en-IN", { maximumFractionDigits: 2 }) })}</p>
        ) : null}
      </fieldset>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      {edit ? (
        <div className="mt-4 flex items-center gap-3">
          <Button variant="primary" busy={save.isPending} disabled={!dirty || Number(f.points_per_100 || 0) > 100} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
          {save.isSuccess && !dirty ? <span className="text-sm text-leaf">{t("common.saved")}</span> : null}
        </div>
      ) : null}
    </Panel>
  );
}

function SharedExpenseSettings() {
  const q = useQuery({ queryKey: ["analytics-settings"], queryFn: () => get<{ shared_expenses: SharedMethod }>("/analytics/settings") });
  return <QueryState q={q}>{q.data ? <SharedExpenseForm saved={q.data.shared_expenses} /> : null}</QueryState>;
}

function SharedExpenseForm({ saved }: { saved: SharedMethod }) {
  const t = useT();
  const { can } = useCan();
  const edit = can("org.manage");
  const [method, setMethod] = useState<SharedMethod>(saved);
  const save = useSave(
    () => put("/analytics/settings", { shared_expenses: method }),
    [["analytics-settings"], ["overview"], ["analytics"], ["series"]],
  );
  return (
    <Panel title={t("settings.sharedExpenses.title")}>
      <p className="mb-3 text-muted">{t("settings.sharedExpenses.sub")}</p>
      <fieldset disabled={!edit}>
        <Field label={t("settings.sharedExpenses.method")} hint={t(`settings.sharedExpenses.hint.${method}`)}>
          {(id) => (
            <Select id={id} value={method} onChange={(e) => setMethod(e.target.value as SharedMethod)}>
              {SHARED_METHODS.map((m) => (
                <option key={m} value={m}>
                  {t(`settings.sharedExpenses.option.${m}`)}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </fieldset>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      {edit ? (
        <div className="mt-4 flex items-center gap-3">
          <Button variant="primary" busy={save.isPending} disabled={method === saved} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
          {save.isSuccess && method === saved ? <span className="text-sm text-leaf">{t("common.saved")}</span> : null}
        </div>
      ) : null}
    </Panel>
  );
}
