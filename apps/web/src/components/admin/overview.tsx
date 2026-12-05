"use client";

import { useQuery } from "@tanstack/react-query";
import { QueryState } from "@/components/data";
import { Badge, Panel, Stat } from "@/components/ui";
import { get } from "@/lib/api";
import { money, number } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";
import { Counts, usd } from "./common";

type Overview = {
  businesses: { by_status: Record<string, number>; by_type: Record<string, number>; demo: number };
  subscriptions: { by_state: Record<string, number>; by_plan: Record<string, number>; estimated_mrr_inr: string; mrr_basis: string };
  licences: { active: number; activations: number };
  ai_this_month: { month: string; tokens: number; estimated_cost_usd: string; calls: number };
  local_servers: { by_health: Record<string, number>; open_sync_conflicts: number };
  app_versions: Record<string, number>;
  support: Record<string, number>;
};
type Health = {
  ok: boolean;
  database: { ok: boolean; schema_rev?: string; error?: string };
  redis: { ok: boolean; job_queue_length?: number; error?: string };
  sync: { nodes_reported_backlog: number; nodes_with_errors: number };
  ai_errors_24h: number;
  config: Record<string, string | boolean>;
};

const sum = (o: Record<string, number>) => Object.values(o).reduce((a, b) => a + b, 0);

export function OverviewSection() {
  const t = useT();
  const ov = useQuery({ queryKey: ["admin", "overview"], queryFn: () => get<Overview>("/admin/overview", undefined, { noStore: true }) });
  const health = useQuery({ queryKey: ["admin", "health"], queryFn: () => get<Health>("/admin/health", undefined, { noStore: true }), refetchInterval: 60_000 });
  const o = ov.data;
  const h = health.data;
  return (
    <>
      <QueryState q={health}>
        {h ? (
          <Panel title={t("admin.health.title")} actions={<Badge tone={h.ok ? "good" : "bad"}>{h.ok ? t("admin.health.ok") : t("admin.health.problem")}</Badge>}>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Stat label={t("admin.health.database")} value={h.database.ok ? t("admin.health.up") : t("admin.health.down")} note={h.database.error ?? h.database.schema_rev} tone={h.database.ok ? "neutral" : "bad"} />
              <Stat label={t("admin.health.redis")} value={h.redis.ok ? t("admin.health.up") : t("admin.health.down")} note={h.redis.error ?? t("admin.health.queue", { n: h.redis.job_queue_length ?? 0 })} tone={h.redis.ok ? "neutral" : "bad"} />
              <Stat label={t("admin.health.sync")} value={number(h.sync.nodes_with_errors)} note={t("admin.health.backlog", { n: h.sync.nodes_reported_backlog })} />
              <Stat label={t("admin.health.aiErrors")} value={number(h.ai_errors_24h)} />
            </div>
            <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr_auto_1fr]">
              {Object.entries(h.config).map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="text-muted">{labelFor(t, "admin.health.config", k)}</dt>
                  <dd className="tnum">{typeof v === "boolean" ? (v ? t("common.yes") : t("common.no")) : v}</dd>
                </div>
              ))}
            </dl>
          </Panel>
        ) : null}
      </QueryState>
      <QueryState q={ov}>
        {o ? (
          <>
            <Panel title={t("admin.overview.title")}>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Stat label={t("admin.overview.businesses")} value={number(sum(o.businesses.by_status))} note={t("admin.overview.demo", { n: o.businesses.demo })} />
                <Stat label={t("admin.overview.mrr")} value={money(o.subscriptions.estimated_mrr_inr)} note={t("admin.overview.subscriptions", { n: sum(o.subscriptions.by_state) })} />
                <Stat label={t("admin.overview.ai")} value={t("admin.overview.tokens", { n: number(o.ai_this_month.tokens) })} note={t("admin.overview.aiNote", { calls: o.ai_this_month.calls, cost: usd(o.ai_this_month.estimated_cost_usd) })} />
                <Stat label={t("admin.overview.licences")} value={number(o.licences.active)} note={t("admin.overview.activations", { n: o.licences.activations })} />
              </div>
              <p className="mt-3 text-sm text-muted">{t("admin.overview.mrrBasis")}</p>
            </Panel>
            <div className="grid gap-4 lg:grid-cols-2">
              <Panel title={t("admin.overview.byStatus")}>
                <Counts data={o.businesses.by_status} label={(k) => labelFor(t, "admin.orgStatus", k)} />
                <div className="mt-3">
                  <Counts data={o.businesses.by_type} label={(k) => labelFor(t, "verticals", k)} />
                </div>
              </Panel>
              <Panel title={t("admin.overview.plans")}>
                <Counts data={o.subscriptions.by_state} label={(k) => labelFor(t, "settings.plan.states", k)} empty={t("admin.overview.noSubscriptions")} />
                {Object.keys(o.subscriptions.by_plan).length ? (
                  <div className="mt-3">
                    <Counts data={o.subscriptions.by_plan} label={(k) => k} />
                  </div>
                ) : null}
              </Panel>
              <Panel title={t("admin.overview.servers")}>
                <Counts data={o.local_servers.by_health} label={(k) => labelFor(t, "settings.sync.health", k)} empty={t("admin.servers.none")} />
                <p className="mt-3 text-sm">{t("admin.overview.conflicts", { n: o.local_servers.open_sync_conflicts })}</p>
                <div className="mt-3">
                  <Counts data={o.app_versions} label={(k) => t("admin.overview.version", { v: k })} />
                </div>
              </Panel>
              <Panel title={t("admin.overview.support")}>
                <Counts data={o.support} label={(k) => labelFor(t, "admin.support.statuses", k)} empty={t("admin.overview.noSupport")} />
              </Panel>
            </div>
          </>
        ) : null}
      </QueryState>
    </>
  );
}
