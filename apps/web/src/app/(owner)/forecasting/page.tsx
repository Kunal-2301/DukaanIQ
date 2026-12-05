"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { ForecastChart } from "@/components/charts";
import { DataTable, Empty, ErrorNote, QueryState } from "@/components/data";
import { useSave } from "@/components/kit";
import { Badge, Button, Dialog, PageHeader, Panel, Select, Stat, Tabs } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useCan, useTimezone } from "@/lib/auth";
import { date, dateTime, money, number, qty, shiftDate, todayIn } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type Point = { date: string; predicted: string; lower: string | null; upper: string | null; method: string; confidence: string };
type Run = {
  id: string;
  status: string;
  origin_date: string;
  horizon_days: number;
  history_days: number;
  data_sufficiency: string;
  data_source: string;
  selected_models: Record<string, Record<string, string>>;
  summary: {
    products_forecast?: number;
    stockout_days_excluded?: number;
    event_effects?: { event_type: string; change_pct?: number; ci95_pct?: number[]; event_days: number; comparable_days?: number; note: string }[];
  } | null;
  warnings: string[] | null;
  error: string | null;
  finished_at: string | null;
};
type Latest = { run: Run | null; series: { net_sales: Point[]; bills: Point[] } | null; label: string | null };
type ProductTotal = { product_id: string; name: string; unit_code: string; qty: string; lower: string | null; upper: string | null; method: string; confidence: string };
type Evaluation = { scope: string; algorithm: string; feature_set: string; folds: number; n_obs: number; wape: string | null; mae: string | null; bias: string | null; selected: boolean };
type Replenish = {
  total_cost: string;
  service_level: number;
  review_days: number;
  budget: string | null;
  budget_source: string | null;
  items: {
    product_id: string;
    name: string;
    unit_code: string;
    on_hand: string;
    on_order: string;
    avg_daily_demand: string;
    days_of_cover: string | null;
    suggested_qty: string;
    supplier_name: string | null;
    est_cost: string | null;
    urgency: string;
    confidence: string;
    budget_status: string;
    explanation: string[];
  }[];
  note: string | null;
};

const CONF_TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { high: "good", medium: "neutral", low: "warn", very_low: "bad" };

export default function ForecastingPage() {
  const t = useT();
  const { can } = useCan();
  const [tab, setTab] = useState<"sales" | "items" | "reorder" | "accuracy">("sales");
  const latest = useQuery({ queryKey: ["forecast-latest"], queryFn: () => get<Latest>("/intelligence/forecasts/latest") });
  const run = useSave(() => post("/intelligence/forecasts", { horizon_days: 30, wait: true }), [["forecast-latest"], ["forecast"], ["recs"]]);
  const r = latest.data?.run;
  return (
    <>
      <PageHeader
        title={t("forecast.title")}
        sub={t("forecast.sub")}
        actions={
          can("forecasting.run") ? (
            <Button variant="primary" busy={run.isPending} onClick={() => run.mutate(undefined)}>
              <RefreshCw className="size-4" />
              {run.isPending ? t("forecast.running") : t("forecast.runNow")}
            </Button>
          ) : null
        }
      />
      {run.isError ? (
        <div className="mb-4">
          <ErrorNote error={run.error} />
        </div>
      ) : null}
      <QueryState q={latest}>
        {!r ? (
          <Panel>
            <Empty title={t("forecast.none")}>{t("forecast.noneHint")}</Empty>
          </Panel>
        ) : (
          <>
            <RunBanner run={r} label={latest.data?.label ?? null} />
            <Panel>
              <Tabs
                className="-mx-4 -mt-4 mb-4 px-2"
                value={tab}
                onChange={setTab}
                items={[
                  { key: "sales", label: t("forecast.tabs.sales") },
                  { key: "items", label: t("forecast.tabs.items") },
                  ...(can("procurement.view") ? [{ key: "reorder" as const, label: t("forecast.tabs.reorder") }] : []),
                  { key: "accuracy", label: t("forecast.tabs.accuracy") },
                ]}
              />
              {tab === "sales" ? (
                <SalesForecast latest={latest.data!} />
              ) : tab === "items" ? (
                <ItemForecasts runId={r.id} />
              ) : tab === "reorder" ? (
                <ReorderPlan />
              ) : (
                <Accuracy runId={r.id} />
              )}
            </Panel>
          </>
        )}
      </QueryState>
    </>
  );
}

function RunBanner({ run, label }: { run: Run; label: string | null }) {
  const t = useT();
  const tz = useTimezone();
  const effects = run.summary?.event_effects ?? [];
  return (
    <div className="mb-4 flex flex-col gap-2">
      <p className="text-sm text-muted">
        {t("forecast.runInfo", { date: dateTime(run.finished_at, tz), days: run.history_days, horizon: run.horizon_days })}{" "}
        <Badge tone={run.data_sufficiency === "sufficient" ? "good" : "warn"}>{t(`forecast.sufficiency.${run.data_sufficiency}`)}</Badge>
        {run.data_source === "synthetic" ? (
          <Badge className="ml-1" tone="accent">
            {t("forecast.synthetic")}
          </Badge>
        ) : null}
      </p>
      {run.status === "failed" ? <p className="rounded-[var(--radius-ctl)] bg-khata-wash px-3 py-2 text-sm">{run.error}</p> : null}
      {run.warnings?.length ? (
        <ul className="list-disc rounded-[var(--radius-ctl)] bg-amber-wash py-2 pl-8 pr-3 text-sm">
          {run.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
      {effects.length ? (
        <details className="text-sm">
          <summary className="cursor-pointer">{t("forecast.events", { n: effects.length })}</summary>
          <ul className="mt-2 flex flex-col gap-1 text-muted">
            {effects.map((e) => (
              <li key={e.event_type}>
                {e.change_pct !== undefined && e.ci95_pct
                  ? t("forecast.eventLine", {
                      event: labelFor(t, "forecast.eventTypes", e.event_type),
                      change: number(e.change_pct),
                      lo: number(e.ci95_pct[0]),
                      hi: number(e.ci95_pct[1]),
                      days: e.event_days,
                    })
                  : `${labelFor(t, "forecast.eventTypes", e.event_type)}: ${e.note}`}
              </li>
            ))}
            {effects.find((e) => e.ci95_pct) ? <li>{effects.find((e) => e.ci95_pct)!.note}</li> : null}
          </ul>
        </details>
      ) : null}
      {label ? <p className="text-sm text-muted">{label}</p> : null}
    </div>
  );
}

type Row = { date: string; actual: number | null; forecast: number | null; lo: number | null; hi: number | null };

function SalesForecast({ latest }: { latest: Latest }) {
  const t = useT();
  const tz = useTimezone();
  const [metric, setMetric] = useState<"net_sales" | "bills">("net_sales");
  const today = todayIn(tz);
  const start = shiftDate(today, -27);
  const actuals = useQuery({
    queryKey: ["analytics", "series-28", start],
    queryFn: () => get<{ items: { bucket: string; bills: number; net_sales: string }[] }>("/analytics/sales/series", { start, end: today, granularity: "day" }),
  });
  const points = useMemo(() => latest.series?.[metric] ?? [], [latest.series, metric]);
  const rows = useMemo(() => {
    const m = new Map<string, Row>();
    for (const a of actuals.data?.items ?? []) {
      const d = a.bucket.slice(0, 10);
      m.set(d, { date: d, actual: metric === "bills" ? a.bills : Number(a.net_sales), forecast: null, lo: null, hi: null });
    }
    for (const p of points) {
      const r = m.get(p.date) ?? { date: p.date, actual: null, forecast: null, lo: null, hi: null };
      r.forecast = Number(p.predicted);
      r.lo = p.lower !== null ? Number(p.lower) : null;
      r.hi = p.upper !== null ? Number(p.upper) : null;
      m.set(p.date, r);
    }
    return [...m.values()].sort((a, b) => a.date.localeCompare(b.date));
  }, [actuals.data, points, metric]);
  const sum = (n: number, k: "predicted" | "lower" | "upper") => points.slice(0, n).reduce((a, p) => a + Number(p[k] ?? 0), 0);
  const fmt = metric === "bills" ? (v: number) => number(Math.round(v)) : (v: number) => money(v);
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="grid flex-1 grid-cols-2 gap-4 sm:max-w-xl">
          <Stat label={t("forecast.next7")} value={fmt(sum(7, "predicted"))} note={t("forecast.range", { lo: fmt(sum(7, "lower")), hi: fmt(sum(7, "upper")) })} />
          <Stat label={t("forecast.next30")} value={fmt(sum(30, "predicted"))} note={t("forecast.range", { lo: fmt(sum(30, "lower")), hi: fmt(sum(30, "upper")) })} />
        </div>
        <Select className="w-auto" value={metric} onChange={(e) => setMetric(e.target.value as typeof metric)} aria-label={t("forecast.metric")}>
          <option value="net_sales">{t("forecast.metrics.net_sales")}</option>
          <option value="bills">{t("forecast.metrics.bills")}</option>
        </Select>
      </div>
      <QueryState q={actuals}>
        <ForecastChart
          rows={rows}
          x={{ label: t("common.date"), value: (r) => date(r.date), tick: (r) => r.date.slice(5) }}
          actual={(r) => r.actual}
          forecast={(r) => r.forecast}
          low={(r) => r.lo}
          high={(r) => r.hi}
          labels={{ actual: t("forecast.actual"), forecast: t("forecast.forecast"), interval: t("forecast.interval") }}
          format={metric === "bills" ? (v) => number(Math.round(v)) : undefined}
        />
      </QueryState>
      <p className="text-sm text-muted">{t("forecast.chartNote")}</p>
    </div>
  );
}

function ItemForecasts({ runId }: { runId: string }) {
  const t = useT();
  const [days, setDays] = useState("7");
  const [open, setOpen] = useState<ProductTotal | null>(null);
  const q = useQuery({ queryKey: ["forecast", runId, "products", days], queryFn: () => get<{ items: ProductTotal[]; note: string }>(`/intelligence/forecasts/${runId}/products`, { days }) });
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Select className="w-auto" value={days} onChange={(e) => setDays(e.target.value)} aria-label={t("inventory.window")}>
          {["7", "14", "30"].map((d) => (
            <option key={d} value={d}>
              {t("forecast.nextDays", { n: d })}
            </option>
          ))}
        </Select>
      </div>
      <QueryState q={q}>
        <DataTable
          rows={q.data?.items ?? []}
          rowKey={(r) => r.product_id}
          onRowClick={setOpen}
          empty={<Empty title={t("forecast.noItems")} />}
          columns={[
            { key: "n", header: t("inventory.item"), cell: (r) => r.name },
            { key: "q", header: t("forecast.expected"), align: "right", cell: (r) => qty(r.qty, r.unit_code) },
            { key: "r", header: t("forecast.likelyRange"), align: "right", hideBelow: "sm", cell: (r) => (r.lower !== null && r.upper !== null ? `${number(r.lower)} – ${number(r.upper)}` : "—") },
            { key: "c", header: t("forecast.confidence"), cell: (r) => <Badge tone={CONF_TONE[r.confidence] ?? "neutral"}>{t(`forecast.conf.${r.confidence}`)}</Badge> },
            { key: "m", header: t("forecast.method"), hideBelow: "lg", cell: (r) => <span className="text-sm text-muted">{labelFor(t, "forecast.methods", r.method)}</span> },
          ]}
        />
        {q.data ? <p className="mt-2 text-sm text-muted">{q.data.note}</p> : null}
      </QueryState>
      {open ? <ItemDialog runId={runId} item={open} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

function ItemDialog({ runId, item, onClose }: { runId: string; item: ProductTotal; onClose: () => void }) {
  const t = useT();
  const q = useQuery({ queryKey: ["forecast", runId, "product", item.product_id], queryFn: () => get<Point[]>(`/intelligence/forecasts/${runId}/products/${item.product_id}`) });
  return (
    <Dialog open wide onClose={onClose} title={item.name}>
      <QueryState q={q}>
        {q.data ? (
          <ForecastChart
            rows={q.data}
            x={{ label: t("common.date"), value: (r) => date(r.date), tick: (r) => r.date.slice(5) }}
            actual={() => null}
            forecast={(r) => Number(r.predicted)}
            low={(r) => (r.lower !== null ? Number(r.lower) : null)}
            high={(r) => (r.upper !== null ? Number(r.upper) : null)}
            labels={{ actual: t("forecast.actual"), forecast: t("forecast.forecast"), interval: t("forecast.interval") }}
            format={(v) => qty(v, item.unit_code)}
          />
        ) : null}
      </QueryState>
      <p className="mt-3 text-sm text-muted">{t("forecast.itemNote", { method: labelFor(t, "forecast.methods", item.method) })}</p>
    </Dialog>
  );
}

function ReorderPlan() {
  const t = useT();
  const q = useQuery({ queryKey: ["replenishment"], queryFn: () => get<Replenish>("/intelligence/replenishment") });
  const rows = (q.data?.items ?? []).filter((i) => Number(i.suggested_qty) > 0);
  const waiting = rows.filter((r) => r.budget_status !== "within_budget").length;
  return (
    <QueryState q={q}>
      {q.data ? (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="max-w-[70ch] text-sm text-muted">
              <p>{t("forecast.reorderHint", { level: Math.round(q.data.service_level * 100) })}</p>
              {q.data.budget !== null ? (
                <p className="mt-1 text-ink">
                  {t(`forecast.budget.${q.data.budget_source ?? "given"}`, { amount: money(q.data.budget), days: q.data.review_days })}
                  {waiting ? ` ${t("forecast.budget.waiting", { n: waiting })}` : ""}{" "}
                  <Link href="/settings#planning" className="underline underline-offset-2">
                    {t("forecast.budget.change")}
                  </Link>
                </p>
              ) : null}
            </div>
            <Stat className="text-right" label={q.data.budget !== null ? t("forecast.planCostBudget") : t("forecast.planCost")} value={money(q.data.total_cost)} />
          </div>
          <DataTable
            rows={rows}
            rowKey={(r) => r.product_id}
            empty={<Empty title={t("forecast.nothingToOrder")} />}
            columns={[
              {
                key: "n",
                header: t("inventory.item"),
                cell: (r) => (
                  <details>
                    <summary className="cursor-pointer font-medium">{r.name}</summary>
                    <ul className="mt-1 list-disc pl-5 text-sm text-muted">
                      {r.explanation.map((e) => (
                        <li key={e}>{e}</li>
                      ))}
                    </ul>
                  </details>
                ),
              },
              {
                key: "u",
                header: t("forecast.urgency"),
                cell: (r) => (
                  <div className="flex flex-wrap gap-1">
                    <Badge tone={r.urgency === "order_now" ? "bad" : r.urgency === "order_soon" ? "warn" : "neutral"}>{t(`forecast.urgencies.${r.urgency}`)}</Badge>
                    {r.budget_status !== "within_budget" ? <Badge>{t("forecast.budget.waits")}</Badge> : null}
                  </div>
                ),
              },
              { key: "h", header: t("inventory.onHand"), align: "right", hideBelow: "md", cell: (r) => qty(r.on_hand, r.unit_code) },
              { key: "d", header: t("forecast.cover"), align: "right", hideBelow: "lg", cell: (r) => (r.days_of_cover !== null ? t("suppliers.days", { n: number(r.days_of_cover) }) : "—") },
              { key: "q", header: t("forecast.orderQty"), align: "right", cell: (r) => qty(r.suggested_qty, r.unit_code) },
              { key: "s", header: t("purchases.supplier"), hideBelow: "md", cell: (r) => r.supplier_name ?? "—" },
              { key: "c", header: t("forecast.estCost"), align: "right", hideBelow: "sm", cell: (r) => (r.est_cost ? money(r.est_cost) : "—") },
            ]}
          />
          <p className="text-sm text-muted">{t("forecast.reorderNote")}</p>
        </div>
      ) : null}
    </QueryState>
  );
}

function Accuracy({ runId }: { runId: string }) {
  const t = useT();
  const q = useQuery({ queryKey: ["forecast", runId, "evaluations"], queryFn: () => get<{ items: Evaluation[]; metric_notes: string }>(`/intelligence/forecasts/${runId}/evaluations`) });
  const rows = [...(q.data?.items ?? [])].sort((a, b) => a.scope.localeCompare(b.scope) || Number(b.selected) - Number(a.selected) || Number(a.wape ?? 9) - Number(b.wape ?? 9));
  return (
    <QueryState q={q}>
      <p className="mb-3 max-w-[70ch] text-sm text-muted">{t("forecast.accuracyHint")}</p>
      <DataTable
        dense
        rows={rows}
        rowKey={(r) => `${r.scope}-${r.algorithm}-${r.feature_set}`}
        empty={<Empty title={t("forecast.noEval")} />}
        columns={[
          { key: "s", header: t("forecast.what"), cell: (r) => labelFor(t, "forecast.scopes", r.scope) },
          {
            key: "a",
            header: t("forecast.method"),
            cell: (r) => (
              <span className={r.selected ? "font-medium" : "text-muted"}>
                {labelFor(t, "forecast.methods", r.algorithm)}
                {r.feature_set === "with_events" ? ` ${t("forecast.withEvents")}` : ""}
                {r.selected ? (
                  <Badge className="ml-2" tone="good">
                    {t("forecast.used")}
                  </Badge>
                ) : null}
              </span>
            ),
          },
          { key: "w", header: t("forecast.typicalError"), align: "right", cell: (r) => (r.wape !== null ? `${(Number(r.wape) * 100).toFixed(1)}%` : "—") },
          { key: "b", header: t("forecast.bias"), align: "right", hideBelow: "sm", cell: (r) => (r.bias === null ? "—" : Math.abs(Number(r.bias)) < 0.005 ? "0" : Number(r.bias).toFixed(2)) },
          { key: "n", header: t("forecast.tested"), align: "right", hideBelow: "md", cell: (r) => t("forecast.testedN", { folds: r.folds, n: number(r.n_obs) }) },
        ]}
      />
      {q.data ? <p className="mt-3 text-sm text-muted">{q.data.metric_notes}</p> : null}
    </QueryState>
  );
}
