"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Circle } from "lucide-react";
import { Delta, TrendChart } from "@/components/charts";
import { Empty, QueryState } from "@/components/data";
import { RecommendationItem, type Rec } from "@/components/recommendation";
import { Button, PageHeader, Panel, Stat, cx } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useAnalyticsStore, useCan, useOrg, useTimezone } from "@/lib/auth";
import { date, dateTime, money, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Period = {
  bills: number;
  gross_sales_incl_tax: string;
  net_sales: string;
  gross_profit: string;
  contribution_margin: string;
  net_operating_profit: string;
  avg_bill_value: string;
  discounts: string;
  wastage: string;
};
type Overview = {
  date: string;
  today: Period;
  yesterday: Period;
  same_day_last_week: Period;
  today_vs_last_week_pct: string | null;
  last_7_days: Period;
  previous_7_days: Period;
  week_on_week_pct: string | null;
  month_to_date: Period;
  last_month_same_period: Period;
  month_on_month_pct: string | null;
  estimated_operating_profit_note: string;
  disclosures: string[];
  compared_until: string | null;
  profit_hidden?: boolean;
};
type ActionCentre = {
  important_alerts: Rec[];
  sections: Record<string, Rec[]>;
  open_count: number;
  last_forecast: { id: string; origin_date: string; finished_at: string | null; data_sufficiency: string; data_source: string } | null;
  note: string;
};
type Series = { items: { bucket: string; bills: number; net_sales: string; gross_profit: string }[] };

const STEPS = [
  { step: "profile", href: "/settings" },
  { step: "store", href: "/settings?tab=stores" },
  { step: "tax", href: "/settings?tab=tax" },
  { step: "compliance", href: "/compliance" },
  { step: "products", href: "/products" },
  { step: "suppliers", href: "/suppliers" },
  { step: "inventory", href: "/inventory" },
  { step: "team", href: "/settings?tab=team" },
] as const;

function Onboarding() {
  const t = useT();
  const org = useOrg().data;
  const qc = useQueryClient();
  const { can } = useCan();
  const mark = useMutation({
    mutationFn: (step: string) => post("/orgs/current/onboarding", { step }, { noStore: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["org"] }),
  });
  if (!org || org.onboarding_status === "completed" || !can("org.manage")) return null;
  const done = new Set(org.onboarding_completed_steps);
  return (
    <Panel
      title={t("overview.setupTitle")}
      actions={
        <Button size="sm" variant="ghost" onClick={() => mark.mutate("done")} busy={mark.isPending && mark.variables === "done"}>
          {t("overview.setupFinish")}
        </Button>
      }
      className="mb-5"
    >
      <p className="mb-3 text-muted">{t("overview.setupSub")}</p>
      <ol className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {STEPS.map((s) => {
          const ok = done.has(s.step);
          return (
            <li key={s.step} className="flex items-center gap-2 py-1">
              {ok ? <CheckCircle2 className="size-5 text-leaf" /> : <Circle className="size-5 text-muted" />}
              <Link href={s.href} className={cx("flex-1", ok ? "text-muted line-through" : "underline-offset-2 hover:underline")}>
                {t(`overview.step.${s.step}`)}
                {ok ? <span className="sr-only">: {t("overview.stepDone")}</span> : null}
              </Link>
              {!ok ? (
                <button type="button" className="text-sm text-muted hover:text-ink" onClick={() => mark.mutate(s.step)}>
                  {t("overview.markDone")}
                </button>
              ) : null}
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

const SECTION_ORDER = [
  "suggested_purchases",
  "predicted_shortages",
  "supplier_price_increases",
  "business_risks",
  "recommended_actions",
  "potential_offers",
  "low_demand_periods",
  "unusual_expenses",
  "data_quality",
];

export default function OverviewPage() {
  const t = useT();
  const tz = useTimezone();
  const store = useAnalyticsStore();
  const { can } = useCan();
  const ov = useQuery({ queryKey: ["overview", store], queryFn: () => get<Overview>("/analytics/overview", { store_id: store }) });
  const ac = useQuery({
    queryKey: ["action-centre", store],
    queryFn: () => get<ActionCentre>("/intelligence/action-centre"),
    enabled: can("recommendations.view"),
  });
  const end = todayIn(tz);
  const series = useQuery({
    queryKey: ["series", "day", store, end],
    queryFn: () => get<Series>("/analytics/sales/series", { granularity: "day", store_id: store }),
  });

  const o = ov.data;
  return (
    <>
      <PageHeader
        title={t("overview.title")}
        sub={o ? t("overview.asOf", { date: date(o.date) }) : undefined}
      />
      <Onboarding />

      <Panel className="mb-5" bodyClassName="p-0">
        <QueryState q={ov} rows={2}>
          {o ? (
            <div className="grid divide-rule max-md:divide-y md:grid-cols-4 md:divide-x">
              <Stat
                className="p-4"
                label={t("overview.netSalesToday")}
                value={money(o.today.net_sales)}
                note={
                  <>
                    <Delta value={o.today_vs_last_week_pct} />{" "}
                    {o.compared_until
                      ? t("overview.vsLastWeekSoFar", { amount: money(o.same_day_last_week.net_sales), time: o.compared_until })
                      : t("overview.vsLastWeekDay", { amount: money(o.same_day_last_week.net_sales) })}
                  </>
                }
              />
              <Stat className="p-4" label={t("overview.billsToday")} value={o.today.bills} note={t("overview.avgBill", { amount: money(o.today.avg_bill_value) })} />
              {o.profit_hidden ? (
                <Stat className="p-4" label={t("overview.discountsToday")} value={money(o.today.discounts)} />
              ) : (
                <Stat
                  className="p-4"
                  label={t("overview.grossProfitToday")}
                  value={money(o.today.gross_profit)}
                  note={t("overview.grossProfitNote")}
                />
              )}
              <Stat
                className="p-4"
                label={t("overview.yesterday")}
                value={money(o.yesterday.net_sales)}
                note={
                  o.profit_hidden
                    ? t("overview.yesterdayBills", { bills: o.yesterday.bills })
                    : t("overview.yesterdayNote", { bills: o.yesterday.bills, profit: money(o.yesterday.gross_profit) })
                }
              />
            </div>
          ) : null}
        </QueryState>
        {o ? (
          <div className={cx("grid divide-rule border-t border-rule max-md:divide-y md:divide-x", o.profit_hidden ? "md:grid-cols-2" : "md:grid-cols-3")}>
            <div className="p-4">
              <p className="text-sm text-muted">{t("overview.last7")}</p>
              <p className="font-figure text-xl">{money(o.last_7_days.net_sales)}</p>
              <p className="text-sm">
                <Delta value={o.week_on_week_pct} /> <span className="text-muted">{t("overview.vsPrev7")}</span>
              </p>
            </div>
            <div className="p-4">
              <p className="text-sm text-muted">{t("overview.mtd")}</p>
              <p className="font-figure text-xl">{money(o.month_to_date.net_sales)}</p>
              <p className="text-sm">
                <Delta value={o.month_on_month_pct} /> <span className="text-muted">{t("overview.vsLastMonth")}</span>
              </p>
            </div>
            {o.profit_hidden ? null : <div className="p-4">
              <p className="text-sm text-muted">{t("overview.operatingProfitMtd")}</p>
              <p className={cx("font-figure text-xl", Number(o.month_to_date.net_operating_profit) < 0 && "text-khata")}>
                {money(o.month_to_date.net_operating_profit)}
              </p>
              <p className="text-sm text-muted">{t("overview.afterExpenses")}</p>
            </div>}
          </div>
        ) : null}
      </Panel>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        {can("recommendations.view") ? (
          <Panel
            title={t("overview.actionCentre")}
            actions={
              <Link href="/recommendations" className="text-sm font-medium underline-offset-2 hover:underline">
                {t("overview.allRecommendations")}
              </Link>
            }
            bodyClassName="p-0"
          >
            <QueryState q={ac}>
              {ac.data ? <ActionList data={ac.data} /> : null}
            </QueryState>
          </Panel>
        ) : null}

        <Panel title={t("overview.trendTitle")}>
          <QueryState q={series}>
            {series.data?.items.length ? (
              <TrendChart
                rows={series.data.items}
                x={{ label: t("common.date"), value: (r) => date(r.bucket), tick: (r) => r.bucket.slice(8) }}
                series={[
                  { key: "net", label: t("overview.netSales"), value: (r) => Number(r.net_sales) },
                  ...(o?.profit_hidden ? [] : [{ key: "gp", label: t("overview.grossProfit"), value: (r: { gross_profit: string }) => Number(r.gross_profit) }]),
                ]}
              />
            ) : (
              <Empty title={t("overview.noSalesYet")}>{t("overview.noSalesYetHint")}</Empty>
            )}
          </QueryState>
        </Panel>
      </div>

      {o?.disclosures.length ? (
        <details className="mt-5 text-sm text-muted">
          <summary className="cursor-pointer">{t("overview.howCalculated")}</summary>
          <ul className="mt-2 list-disc pl-5">
            {[o.estimated_operating_profit_note, ...o.disclosures].map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </>
  );
}

function ActionList({ data }: { data: ActionCentre }) {
  const t = useT();
  const sections = SECTION_ORDER.filter((s) => data.sections[s]?.length);
  const extra = Object.keys(data.sections).filter((s) => !SECTION_ORDER.includes(s) && data.sections[s].length);
  const all = [...sections, ...extra];
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-rule px-4 py-2 text-sm text-muted">
        <span>{t("overview.openItems", { count: data.open_count })}</span>
        {data.last_forecast ? (
          <span>
            {t("overview.lastForecast", { when: dateTime(data.last_forecast.finished_at), quality: t(`forecast.sufficiency.${data.last_forecast.data_sufficiency}`) })}
          </span>
        ) : (
          <span>{t("overview.noForecast")}</span>
        )}
      </div>
      {all.length ? (
        <div className="khata-margin pl-10 pr-4">
          {all.map((s) => (
            <section key={s} className="border-b border-rule last:border-0">
              <h3 className="pt-3 text-sm font-semibold text-muted">{t(`overview.section.${s}`)}</h3>
              <div className="divide-y divide-rule/70">
                {data.sections[s].slice(0, 3).map((r) => (
                  <RecommendationItem key={r.id} rec={r} compact />
                ))}
              </div>
              {data.sections[s].length > 3 ? (
                <Link href="/recommendations" className="mb-3 inline-block text-sm underline">
                  {t("overview.more", { count: data.sections[s].length - 3 })}
                </Link>
              ) : null}
            </section>
          ))}
        </div>
      ) : (
        <div className="px-4">
          <Empty title={t("overview.nothingOpen")}>{t("overview.nothingOpenHint")}</Empty>
        </div>
      )}
    </div>
  );
}
