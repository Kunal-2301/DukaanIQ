"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ErrorNote, QueryState } from "@/components/data";
import { useSave } from "@/components/kit";
import { Badge, Button, Field, Input, Panel, Textarea } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useCan, useTimezone } from "@/lib/auth";
import { date, dateTime, money, number } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

const LIMIT_KEYS = ["branches", "employees", "pos_devices", "products", "monthly_transactions", "storage_mb", "ai_tokens_monthly"] as const;
const FEATURE_KEYS = ["forecasting", "advanced_analytics", "ai_assistant", "document_ai", "edge_server"] as const;

type Entitlements = {
  source: string;
  state: string;
  restricted: boolean;
  plan_code: string | null;
  plan_name: string | null;
  limits: Record<string, number | null>;
  features: Record<string, boolean | string | null>;
  period_end: string | null;
  warnings: string[];
  usage: Record<string, number>;
};
type Plan = { id: string; code: string; name: string; description: string | null; monthly_price: string | null; yearly_price: string | null; trial_days: number };
type Subscription = {
  subscription: {
    plan: { name?: string; code?: string } | null;
    billing_cycle: string;
    status: string;
    current_period_start: string;
    current_period_end: string;
    trial_ends_on: string | null;
    cancel_at_period_end: boolean;
    addons: { code: string; name: string }[] | null;
    payment_reference: string | null;
  } | null;
  history: { kind: string; created_at: string }[];
  commercial_model: string;
  payment: string;
};
type Licence = {
  state: string;
  restricted: boolean;
  licensee?: string;
  edition?: string;
  valid_until?: string | null;
  maintenance_until?: string | null;
  key_hint?: string | null;
  warnings: string[];
  installation_id: string;
  last_refresh_at: string | null;
  last_refresh_error: string | null;
};

const TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = {
  active: "good",
  trialing: "good",
  valid: "good",
  unmanaged: "neutral",
  past_due: "warn",
  grace: "warn",
  lapsed: "bad",
  expired: "bad",
  invalid: "bad",
  unlicensed: "bad",
  no_plan: "warn",
};

export function PlanSection() {
  const { can } = useCan();
  const ent = useQuery({ queryKey: ["entitlements"], queryFn: () => get<Entitlements>("/billing/entitlements") });
  return (
    <>
      <QueryState q={ent}>{ent.data ? <Usage e={ent.data} /> : null}</QueryState>
      {ent.data?.source === "licence" ? <LicencePanel /> : can("billing.subscription.manage") ? <SubscriptionPanel /> : null}
    </>
  );
}

function Usage({ e }: { e: Entitlements }) {
  const t = useT();
  const tz = useTimezone();
  return (
    <Panel
      title={e.plan_name ?? t(`settings.plan.source.${e.source === "unconfigured" ? "unconfigured" : "none"}`)}
      actions={<Badge tone={TONE[e.state] ?? "neutral"}>{labelFor(t, "settings.plan.states", e.state)}</Badge>}
    >
      {e.source === "unconfigured" ? <p className="mb-4 max-w-prose text-sm text-muted">{t("settings.plan.unconfigured")}</p> : null}
      {e.warnings.length ? (
        <ul className="mb-4 flex flex-col gap-1">
          {e.warnings.map((w) => (
            <li key={w} className="rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">
              {w}
            </li>
          ))}
        </ul>
      ) : null}
      {e.restricted ? <p className="mb-4 rounded-[var(--radius-ctl)] bg-khata-wash px-3 py-2 text-sm">{t("settings.plan.restricted")}</p> : null}
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-rule text-left text-muted">
            <th className="py-1.5 font-medium">{t("settings.plan.what")}</th>
            <th className="py-1.5 text-right font-medium">{t("settings.plan.used")}</th>
            <th className="py-1.5 text-right font-medium">{t("settings.plan.allowed")}</th>
          </tr>
        </thead>
        <tbody>
          {LIMIT_KEYS.map((k) => {
            const limit = e.limits[k];
            const used = e.usage[k] ?? 0;
            const over = limit !== null && limit !== undefined && used >= limit;
            return (
              <tr key={k} className="border-b border-rule last:border-0">
                <td className="py-1.5">{t(`settings.plan.limits.${k}`)}</td>
                <td className={`py-1.5 text-right tnum ${over ? "font-semibold text-khata" : ""}`}>{number(used)}</td>
                <td className="py-1.5 text-right tnum">{limit === null || limit === undefined ? t("settings.plan.noLimit") : number(limit)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="mt-4 flex flex-wrap gap-2">
        {FEATURE_KEYS.map((k) => (
          <Badge key={k} tone={e.features[k] ? "good" : "neutral"}>
            {t(`settings.plan.features.${k}`)}: {e.features[k] ? t("common.yes") : t("common.no")}
          </Badge>
        ))}
      </div>
      {e.period_end ? <p className="mt-3 text-sm text-muted">{t("settings.plan.periodEnd", { date: date(e.period_end, tz) })}</p> : null}
      <p className="mt-3 text-sm text-muted">{t("settings.plan.neverBlocked")}</p>
    </Panel>
  );
}

function SubscriptionPanel() {
  const t = useT();
  const tz = useTimezone();
  const sub = useQuery({ queryKey: ["subscription"], queryFn: () => get<Subscription>("/billing/subscription") });
  const plans = useQuery({ queryKey: ["plans"], queryFn: () => get<Plan[]>("/billing/plans") });
  const s = sub.data?.subscription;
  return (
    <Panel title={t("settings.plan.subscription")}>
      <QueryState q={sub}>
        {s ? (
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm">
            <dt className="text-muted">{t("settings.plan.planName")}</dt>
            <dd className="font-medium">{s.plan?.name ?? "—"}</dd>
            <dt className="text-muted">{t("common.status")}</dt>
            <dd>{labelFor(t, "settings.plan.states", s.status)}</dd>
            <dt className="text-muted">{t("settings.plan.cycle")}</dt>
            <dd>{labelFor(t, "settings.plan.cycles", s.billing_cycle)}</dd>
            <dt className="text-muted">{t("settings.plan.period")}</dt>
            <dd>
              {date(s.current_period_start, tz)} – {date(s.current_period_end, tz)}
            </dd>
            {s.trial_ends_on ? (
              <>
                <dt className="text-muted">{t("settings.plan.trialEnds")}</dt>
                <dd>{date(s.trial_ends_on, tz)}</dd>
              </>
            ) : null}
            {s.addons?.length ? (
              <>
                <dt className="text-muted">{t("settings.plan.addons")}</dt>
                <dd>{s.addons.map((a) => a.name).join(", ")}</dd>
              </>
            ) : null}
          </dl>
        ) : (
          <p className="text-sm text-muted">{t("settings.plan.noSubscription")}</p>
        )}
        {sub.data ? <p className="mt-3 rounded-[var(--radius-ctl)] bg-canvas px-3 py-2 text-sm">{t("settings.plan.payment")}</p> : null}
      </QueryState>
      {plans.data?.length ? (
        <div className="mt-4">
          <h3 className="mb-2 font-semibold">{t("settings.plan.available")}</h3>
          <ul className="grid gap-3 sm:grid-cols-2">
            {plans.data.map((p) => (
              <li key={p.id} className="rounded-[var(--radius-ctl)] border border-rule p-3">
                <p className="font-medium">{p.name}</p>
                {p.description ? <p className="text-sm text-muted">{p.description}</p> : null}
                <p className="mt-1 text-sm tnum">
                  {p.monthly_price ? t("settings.plan.perMonth", { price: money(p.monthly_price) }) : null}
                  {p.monthly_price && p.yearly_price ? " · " : null}
                  {p.yearly_price ? t("settings.plan.perYear", { price: money(p.yearly_price) }) : null}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {sub.data?.history.length ? (
        <div className="mt-4">
          <h3 className="mb-2 font-semibold">{t("settings.plan.history")}</h3>
          <ul className="flex flex-col gap-1 text-sm">
            {sub.data.history.map((h) => (
              <li key={h.created_at + h.kind} className="flex justify-between gap-3">
                <span>{labelFor(t, "settings.plan.events", h.kind)}</span>
                <span className="text-muted">{dateTime(h.created_at, tz)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </Panel>
  );
}

function LicencePanel() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const status = useQuery({ queryKey: ["licence"], queryFn: () => get<Licence>("/licence/status") });
  const [key, setKey] = useState("");
  const [token, setToken] = useState("");
  const activate = useSave(() => post("/licence/activate", { licence_key: key.trim() }), [["licence"], ["entitlements"]], () => setKey(""));
  const install = useSave(() => post("/licence/install-token", { token: token.trim() }), [["licence"], ["entitlements"]], () => setToken(""));
  const refresh = useSave(() => post("/licence/refresh"), [["licence"], ["entitlements"]]);
  const l = status.data;
  const manage = can("billing.subscription.manage");
  return (
    <Panel
      title={t("settings.licence.title")}
      actions={l ? <Badge tone={TONE[l.state] ?? "neutral"}>{labelFor(t, "settings.plan.states", l.state)}</Badge> : null}
    >
      <QueryState q={status}>
        {l ? (
          <>
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm">
              {l.licensee ? (
                <>
                  <dt className="text-muted">{t("settings.licence.licensee")}</dt>
                  <dd className="font-medium">{l.licensee}</dd>
                  <dt className="text-muted">{t("settings.licence.edition")}</dt>
                  <dd>{l.edition ?? "—"}</dd>
                  <dt className="text-muted">{t("settings.licence.validUntil")}</dt>
                  <dd>{l.valid_until ? date(l.valid_until, tz) : t("settings.licence.perpetual")}</dd>
                  <dt className="text-muted">{t("settings.licence.key")}</dt>
                  <dd className="tnum">{l.key_hint ?? "—"}</dd>
                </>
              ) : null}
              <dt className="text-muted">{t("settings.licence.installation")}</dt>
              <dd className="break-all tnum">{l.installation_id}</dd>
              <dt className="text-muted">{t("settings.licence.lastCheck")}</dt>
              <dd>{l.last_refresh_at ? dateTime(l.last_refresh_at, tz) : "—"}</dd>
            </dl>
            {l.last_refresh_error ? <p className="mt-3 text-sm text-khata">{l.last_refresh_error}</p> : null}
            {l.warnings.length ? (
              <ul className="mt-3 flex flex-col gap-1">
                {l.warnings.map((w) => (
                  <li key={w} className="rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">
                    {w}
                  </li>
                ))}
              </ul>
            ) : null}
          </>
        ) : null}
      </QueryState>
      {manage ? (
        <div className="mt-4 flex flex-col gap-4 border-t border-rule pt-4">
          {l?.licensee ? (
            <div className="flex flex-wrap items-center gap-3">
              <Button busy={refresh.isPending} onClick={() => refresh.mutate(undefined)}>
                {t("settings.licence.refresh")}
              </Button>
              {refresh.isError ? <ErrorNote error={refresh.error} /> : null}
            </div>
          ) : null}
          <div className="flex flex-wrap items-end gap-3">
            <Field label={t("settings.licence.enterKey")} className="min-w-60 flex-1">
              {(id) => <Input id={id} value={key} autoComplete="off" onChange={(e) => setKey(e.target.value)} />}
            </Field>
            <Button variant="primary" busy={activate.isPending} disabled={key.trim().length < 10} onClick={() => activate.mutate(undefined)}>
              {t("settings.licence.activate")}
            </Button>
          </div>
          {activate.isError ? <ErrorNote error={activate.error} /> : null}
          <details>
            <summary className="cursor-pointer text-sm font-medium">{t("settings.licence.offline")}</summary>
            <p className="my-2 text-sm text-muted">{t("settings.licence.offlineHint")}</p>
            <Textarea value={token} onChange={(e) => setToken(e.target.value)} aria-label={t("settings.licence.token")} className="tnum" />
            <Button className="mt-2" busy={install.isPending} disabled={token.trim().length < 20} onClick={() => install.mutate(undefined)}>
              {t("settings.licence.install")}
            </Button>
            {install.isError ? <ErrorNote error={install.error} /> : null}
          </details>
        </div>
      ) : null}
    </Panel>
  );
}

