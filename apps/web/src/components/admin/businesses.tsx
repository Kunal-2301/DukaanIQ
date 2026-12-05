"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { DataTable, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, SearchBox, Toolbar, nn, useDebounced, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { get, post, put } from "@/lib/api";
import { date, dateTime, number } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";
import { FEATURE_KEYS, LIMIT_KEYS, useStaff } from "./common";

type OrgRow = {
  id: string;
  name: string;
  business_type: string;
  status: string;
  is_demo: boolean;
  city: string | null;
  state: string | null;
  created_at: string;
  stores: number;
  members: number;
  plan: string | null;
  subscription_state: string | null;
  last_sale_at: string | null;
};
type Subscription = {
  plan: { code?: string; name?: string } | null;
  billing_cycle: string;
  status: string;
  current_period_start: string;
  current_period_end: string;
  trial_ends_on: string | null;
  payment_reference: string | null;
  notes: string | null;
};
type OrgDetail = OrgRow & {
  contact: { phone: string | null; email: string | null };
  members_list: { name: string; email: string }[];
  store_list: { id: string; name: string; code: string; city: string | null; is_active: boolean }[];
  entitlements: {
    source: string;
    state: string;
    restricted: boolean;
    limits: Record<string, number | null>;
    features: Record<string, boolean | string | null>;
    warnings: string[];
    usage: Record<string, number>;
  };
  subscription: Subscription | null;
  subscription_history: { kind: string; data: Record<string, unknown>; created_at: string }[];
  local_servers: { id: string; name: string; health: string; app_version: string | null; last_seen_at: string | null }[];
  support_requests: number;
};
type PlanOpt = { code: string; name: string; is_active: boolean };

const STATUS_TONE: Record<string, "good" | "bad" | "neutral"> = { active: "good", suspended: "bad", closed: "neutral" };
const SUB_TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { active: "good", trialing: "good", past_due: "warn", lapsed: "bad", expired: "bad", cancelled: "neutral" };

export function BusinessesSection() {
  const t = useT();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const dq = useDebounced(q);
  const { q: list, offset, setOffset, limit } = usePaged<OrgRow>(["admin", "orgs"], "/admin/orgs", { q: dq || undefined, status: status || undefined });
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Panel title={t("admin.orgs.title")}>
      <Toolbar>
        <SearchBox value={q} onChange={setQ} placeholder={t("admin.orgs.search")} className="min-w-56 flex-1" />
        <Select aria-label={t("common.status")} value={status} onChange={(e) => setStatus(e.target.value)} className="w-auto">
          <option value="">{t("admin.orgs.allStatuses")}</option>
          {["active", "suspended", "closed"].map((s) => (
            <option key={s} value={s}>
              {t(`admin.orgStatus.${s}`)}
            </option>
          ))}
        </Select>
      </Toolbar>
      <QueryState q={list}>
        <DataTable
          rows={list.data?.items ?? []}
          rowKey={(o) => o.id}
          onRowClick={(o) => setOpen(o.id)}
          empty={<p className="py-6 text-center text-muted">{t("admin.orgs.none")}</p>}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (o) => (
                <div>
                  <p className="font-medium">
                    {o.name} {o.is_demo ? <Badge tone="info">{t("admin.orgs.demo")}</Badge> : null}
                  </p>
                  <p className="text-sm text-muted">{[labelFor(t, "verticals", o.business_type), o.city].filter(Boolean).join(", ")}</p>
                </div>
              ),
            },
            {
              key: "p",
              header: t("admin.orgs.plan"),
              hideBelow: "sm",
              cell: (o) =>
                o.plan ? (
                  <span>
                    {o.plan} <Badge tone={SUB_TONE[o.subscription_state ?? ""] ?? "neutral"}>{labelFor(t, "settings.plan.states", o.subscription_state ?? "no_plan")}</Badge>
                  </span>
                ) : (
                  <span className="text-muted">{t("settings.plan.states.no_plan")}</span>
                ),
            },
            { key: "s", header: t("admin.orgs.size"), hideBelow: "md", align: "right", cell: (o) => <span className="tnum">{o.stores} / {o.members}</span> },
            { key: "l", header: t("admin.orgs.lastSale"), hideBelow: "lg", cell: (o) => (o.last_sale_at ? dateTime(o.last_sale_at) : "—") },
            { key: "st", header: t("common.status"), cell: (o) => <Badge tone={STATUS_TONE[o.status] ?? "neutral"}>{labelFor(t, "admin.orgStatus", o.status)}</Badge> },
          ]}
        />
        {list.data ? <Pager total={list.data.total} limit={limit} offset={offset} onChange={setOffset} /> : null}
      </QueryState>
      {open ? <OrgDialog id={open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function OrgDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useT();
  const { isSuper } = useStaff();
  const q = useQuery({ queryKey: ["admin", "orgs", id], queryFn: () => get<OrgDetail>(`/admin/orgs/${id}`) });
  const [mode, setMode] = useState<"view" | "status" | "subscription">("view");
  const o = q.data;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={o?.name ?? t("admin.orgs.title")}
      footer={
        <>
          {o && isSuper && mode === "view" ? (
            <>
              <Button variant={o.status === "active" ? "danger" : "secondary"} onClick={() => setMode("status")}>
                {o.status === "active" ? t("admin.orgs.suspend") : t("admin.orgs.reactivate")}
              </Button>
              <Button onClick={() => setMode("subscription")}>{t("admin.orgs.setSubscription")}</Button>
            </>
          ) : null}
          <Button variant="primary" onClick={mode === "view" ? onClose : () => setMode("view")}>
            {mode === "view" ? t("common.close") : t("common.back")}
          </Button>
        </>
      }
    >
      <QueryState q={q}>
        {o ? (
          mode === "status" ? (
            <StatusForm org={o} onDone={() => setMode("view")} />
          ) : mode === "subscription" ? (
            <SubscriptionForm org={o} onDone={() => setMode("view")} />
          ) : (
            <OrgFacts o={o} />
          )
        ) : null}
      </QueryState>
    </Dialog>
  );
}

function OrgFacts({ o }: { o: OrgDetail }) {
  const t = useT();
  const e = o.entitlements;
  const s = o.subscription;
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge tone={STATUS_TONE[o.status] ?? "neutral"}>{labelFor(t, "admin.orgStatus", o.status)}</Badge>
        <span>{labelFor(t, "verticals", o.business_type)}</span>
        <span className="text-muted">{[o.city, o.state].filter(Boolean).join(", ")}</span>
        <span className="text-muted">{t("admin.orgs.since", { date: date(o.created_at) })}</span>
        {o.support_requests ? <span className="text-muted">{t("admin.orgs.supportCount", { n: o.support_requests })}</span> : null}
      </div>
      <section className="grid gap-4 sm:grid-cols-2">
        <div>
          <h3 className="mb-1 font-semibold">{t("admin.orgs.people")}</h3>
          <ul className="text-sm">
            {o.members_list.map((m) => (
              <li key={m.email}>
                {m.name} <span className="text-muted">{m.email}</span>
              </li>
            ))}
          </ul>
          {o.contact.phone || o.contact.email ? <p className="mt-1 text-sm text-muted">{[o.contact.phone, o.contact.email].filter(Boolean).join(", ")}</p> : null}
        </div>
        <div>
          <h3 className="mb-1 font-semibold">{t("admin.orgs.stores")}</h3>
          <ul className="text-sm">
            {o.store_list.map((st) => (
              <li key={st.id}>
                {st.name} <span className="text-muted tnum">{st.code}</span> {st.is_active ? null : <Badge>{t("common.inactive")}</Badge>}
              </li>
            ))}
          </ul>
        </div>
      </section>
      <section>
        <h3 className="mb-1 font-semibold">{t("admin.orgs.subscription")}</h3>
        {s ? (
          <p className="text-sm">
            {s.plan?.name ?? s.plan?.code} · {labelFor(t, "settings.plan.cycles", s.billing_cycle)} ·{" "}
            <Badge tone={SUB_TONE[s.status] ?? "neutral"}>{labelFor(t, "settings.plan.states", s.status)}</Badge>{" "}
            {t("admin.orgs.period", { from: date(s.current_period_start), to: date(s.current_period_end) })}
            {s.payment_reference ? <span className="text-muted"> · {s.payment_reference}</span> : null}
          </p>
        ) : (
          <p className="text-sm text-muted">{t("settings.plan.noSubscription")}</p>
        )}
        {o.subscription_history.length ? (
          <ul className="mt-2 text-sm text-muted">
            {o.subscription_history.slice(0, 5).map((h, i) => (
              <li key={i}>
                {dateTime(h.created_at)}: {labelFor(t, "admin.orgs.events", h.kind)}
                {typeof h.data.plan_code === "string" ? ` (${h.data.plan_code})` : ""}
              </li>
            ))}
          </ul>
        ) : null}
      </section>
      <section>
        <h3 className="mb-1 font-semibold">
          {t("admin.orgs.usage")} <Badge>{labelFor(t, "settings.plan.states", e.state)}</Badge>
        </h3>
        {e.warnings.map((w) => (
          <p key={w} className="mb-2 rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">
            {w}
          </p>
        ))}
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-rule text-left text-muted">
              <th className="py-1.5 font-medium">{t("settings.plan.what")}</th>
              <th className="py-1.5 text-right font-medium">{t("settings.plan.used")}</th>
              <th className="py-1.5 text-right font-medium">{t("settings.plan.allowed")}</th>
            </tr>
          </thead>
          <tbody>
            {LIMIT_KEYS.map((k) => (
              <tr key={k} className="border-b border-rule last:border-0">
                <td className="py-1.5">{t(`settings.plan.limits.${k}`)}</td>
                <td className="py-1.5 text-right tnum">{number(e.usage[k] ?? 0)}</td>
                <td className="py-1.5 text-right tnum">{e.limits[k] == null ? t("settings.plan.noLimit") : number(e.limits[k])}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-2 flex flex-wrap gap-2">
          {FEATURE_KEYS.map((k) => (
            <Badge key={k} tone={e.features[k] ? "good" : "neutral"}>
              {t(`settings.plan.features.${k}`)}: {e.features[k] ? t("common.yes") : t("common.no")}
            </Badge>
          ))}
        </div>
      </section>
      {o.local_servers.length ? (
        <section>
          <h3 className="mb-1 font-semibold">{t("admin.orgs.servers")}</h3>
          <ul className="text-sm">
            {o.local_servers.map((n) => (
              <li key={n.id}>
                {n.name} <Badge tone={n.health === "ok" ? "good" : n.health === "offline" ? "warn" : "neutral"}>{labelFor(t, "settings.sync.health", n.health)}</Badge>{" "}
                <span className="text-muted">
                  {n.app_version ? t("admin.overview.version", { v: n.app_version }) : null} {n.last_seen_at ? `· ${dateTime(n.last_seen_at)}` : null}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function StatusForm({ org, onDone }: { org: OrgDetail; onDone: () => void }) {
  const t = useT();
  const next = org.status === "active" ? "suspended" : "active";
  const [reason, setReason] = useState("");
  const save = useSave(() => post(`/admin/orgs/${org.id}/status`, { status: next, reason: reason.trim() }), [["admin"]], onDone);
  return (
    <div className="flex flex-col gap-4">
      <p className="max-w-prose">{next === "suspended" ? t("admin.orgs.suspendHint", { name: org.name }) : t("admin.orgs.reactivateHint", { name: org.name })}</p>
      {save.isError ? <ErrorNote error={save.error} /> : null}
      <Field label={t("common.reason")} required hint={t("admin.orgs.reasonHint")}>
        {(id) => <Textarea id={id} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />}
      </Field>
      <div>
        <Button variant={next === "suspended" ? "danger" : "primary"} busy={save.isPending} disabled={reason.trim().length < 3} onClick={() => save.mutate(undefined)}>
          {next === "suspended" ? t("admin.orgs.suspend") : t("admin.orgs.reactivate")}
        </Button>
      </div>
    </div>
  );
}

function SubscriptionForm({ org, onDone }: { org: OrgDetail; onDone: () => void }) {
  const t = useT();
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => get<PlanOpt[]>("/admin/plans") });
  const s = org.subscription;
  const [f, setF] = useState({
    plan_code: s?.plan?.code ?? "",
    billing_cycle: s?.billing_cycle ?? "monthly",
    status: s?.status ?? "active",
    current_period_start: s?.current_period_start ?? "",
    current_period_end: s?.current_period_end ?? "",
    trial_ends_on: s?.trial_ends_on ?? "",
    payment_reference: s?.payment_reference ?? "",
    notes: s?.notes ?? "",
  });
  const set = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });
  const save = useSave(() => put(`/admin/orgs/${org.id}/subscription`, nn(f)), [["admin"]], onDone);
  const active = (plans.data ?? []).filter((p) => p.is_active || p.code === f.plan_code);
  return (
    <div className="flex flex-col gap-4">
      <p className="max-w-prose text-sm text-muted">{t("admin.orgs.subscriptionHint")}</p>
      {save.isError ? <ErrorNote error={save.error} /> : null}
      <QueryState q={plans}>
        {active.length ? null : <p className="rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">{t("admin.orgs.noPlans")}</p>}
      </QueryState>
      <FormGrid>
        <Field label={t("settings.plan.planName")} required={!s}>
          {(id) => (
            <Select id={id} value={f.plan_code} onChange={(e) => set("plan_code", e.target.value)}>
              <option value="">{s ? t("admin.orgs.keepPlan") : t("common.choose")}</option>
              {active.map((p) => (
                <option key={p.code} value={p.code}>
                  {p.name} ({p.code})
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={t("settings.plan.cycle")}>
          {(id) => (
            <Select id={id} value={f.billing_cycle} onChange={(e) => set("billing_cycle", e.target.value)}>
              {["monthly", "yearly"].map((c) => (
                <option key={c} value={c}>
                  {t(`settings.plan.cycles.${c}`)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={t("common.status")}>
          {(id) => (
            <Select id={id} value={f.status} onChange={(e) => set("status", e.target.value)}>
              {["trialing", "active", "past_due", "cancelled", "expired"].map((c) => (
                <option key={c} value={c}>
                  {labelFor(t, "settings.plan.states", c)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={t("settings.plan.trialEnds")}>{(id) => <Input id={id} type="date" value={f.trial_ends_on} onChange={(e) => set("trial_ends_on", e.target.value)} />}</Field>
        <Field label={t("admin.orgs.periodStart")} hint={s ? undefined : t("admin.orgs.periodStartHint")}>
          {(id) => <Input id={id} type="date" value={f.current_period_start} onChange={(e) => set("current_period_start", e.target.value)} />}
        </Field>
        <Field label={t("admin.orgs.periodEnd")} hint={s ? undefined : t("admin.orgs.periodEndHint")}>
          {(id) => <Input id={id} type="date" value={f.current_period_end} onChange={(e) => set("current_period_end", e.target.value)} />}
        </Field>
        <Field label={t("admin.orgs.paymentRef")} hint={t("admin.orgs.paymentRefHint")}>
          {(id) => <Input id={id} maxLength={120} value={f.payment_reference} onChange={(e) => set("payment_reference", e.target.value)} />}
        </Field>
      </FormGrid>
      <Field label={t("common.notes")}>{(id) => <Textarea id={id} maxLength={2000} value={f.notes} onChange={(e) => set("notes", e.target.value)} />}</Field>
      <div>
        <Button variant="primary" busy={save.isPending} disabled={!s && !f.plan_code} onClick={() => save.mutate(undefined)}>
          {t("admin.orgs.saveSubscription")}
        </Button>
      </div>
    </div>
  );
}
