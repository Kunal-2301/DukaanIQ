"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BarsChart, ChartFrame, Delta, SERIES, TrendChart } from "@/components/charts";
import { DataTable, Empty, QueryState } from "@/components/data";
import { Badge, Input, PageHeader, Panel, Select, Stat, Tabs, cx } from "@/components/ui";
import { get } from "@/lib/api";
import { useAnalyticsStore, useCan, useOrg, useTimezone } from "@/lib/auth";
import { date, money, number, qty, shiftDate, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Range = { start: string; end: string };
type Pnl = {
  period: { start: string; end: string; days: number };
  bills: number;
  gross_sales_incl_tax: string;
  discounts: string;
  returns: string;
  net_sales: string;
  tax_collected: string;
  cogs: string;
  gross_profit: string;
  gross_margin_pct: string | null;
  wastage: string;
  variable_expenses: string;
  contribution_margin: string;
  contribution_margin_pct: string | null;
  fixed_expenses: string;
  net_operating_profit: string;
  net_operating_margin_pct: string | null;
  avg_bill_value: string;
  expenses_by_category: { code: string; category: string; cost_behaviour: string; amount: string }[];
  disclosures: string[];
  shared_expenses: { total: string; charged: string };
  is_estimate: boolean;
  previous_period?: { period: { start: string; end: string }; net_sales: string; gross_profit: string; contribution_margin: string; net_operating_profit: string; bills: number };
  change_pct?: Record<string, string | null>;
  profit_hidden?: boolean;
};
type Bucket = { bucket: string; bills: number; net_sales: string; gross_profit: string };
type Hourly = { items: { weekday: number; hour: number; avg_bills: string; avg_net_sales: string }[]; note: string };
type Payments = { items: { method: string; verification_status: string; count: number; amount: string }[]; note: string };
type ProductRow = {
  product_id: string;
  name: string;
  category: string | null;
  qty: string;
  net_sales: string;
  gross_profit: string;
  margin_pct: string | null;
  bills: number;
  profit_share_pct: string | null;
  flag: "loss_making" | "low_margin" | null;
  cost_missing: boolean;
};
type CategoryRow = { category: string; net_sales: string; gross_profit: string; margin_pct: string | null };
type Customers = {
  bills: number;
  customer_capture_pct: string | null;
  unique_customers: number;
  repeat_customers: number;
  repeat_rate_pct: string | null;
  new_customers: number;
  avg_visits_per_customer: string | null;
  top_customers: { customer_id: string; name: string | null; bills: number; spent: string }[];
  retention: { month: string; active_customers: number; new_customers: number; returning_customers: number; returning_pct: string | null }[];
  note: string;
};
type Inventory = {
  stock_value: string;
  out_of_stock_items: number;
  negative_stock_items: number;
  low_stock_items: number;
  expiring_7d_value: string;
  wastage_value: string;
  count_discrepancy_value: string;
  annualised_turnover: string | null;
  days_of_inventory: string | null;
  turnover_note: string;
};

type TabKey = "pnl" | "sales" | "products" | "customers" | "stock";

export default function AnalyticsPage() {
  const t = useT();
  const tz = useTimezone();
  const org = useOrg();
  const { can } = useCan();
  const today = todayIn(tz);
  const [preset, setPreset] = useState("30");
  const [custom, setCustom] = useState<Range>({ start: shiftDate(today, -29), end: today });
  const [tab, setTab] = useState<TabKey>("pnl");
  const fyStartMonth = org.data?.financial_year_start_month ?? 4;
  const range: Range = useMemo(() => {
    if (preset === "custom") return custom;
    if (preset === "fy") {
      const [y, m] = today.split("-").map(Number);
      const fy = m >= fyStartMonth ? y : y - 1;
      return { start: `${fy}-${String(fyStartMonth).padStart(2, "0")}-01`, end: today };
    }
    return { start: shiftDate(today, -(Number(preset) - 1)), end: today };
  }, [preset, custom, today, fyStartMonth]);
  const tabs = [
    { key: "pnl" as const, label: t("analytics.tabs.pnl"), show: can("reports.financial") },
    { key: "sales" as const, label: t("analytics.tabs.sales"), show: can("reports.sales") },
    { key: "products" as const, label: t("analytics.tabs.products"), show: can("reports.financial") },
    { key: "customers" as const, label: t("analytics.tabs.customers"), show: can("customers.view") },
    { key: "stock" as const, label: t("analytics.tabs.stock"), show: can("inventory.view") },
  ].filter((x) => x.show);
  const active = tabs.some((x) => x.key === tab) ? tab : (tabs[0]?.key ?? "sales");
  return (
    <>
      <PageHeader title={t("analytics.title")} sub={t("analytics.sub")} />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select className="w-auto" value={preset} onChange={(e) => setPreset(e.target.value)} aria-label={t("analytics.period")}>
          <option value="7">{t("analytics.last", { n: 7 })}</option>
          <option value="30">{t("analytics.last", { n: 30 })}</option>
          <option value="90">{t("analytics.last", { n: 90 })}</option>
          <option value="fy">{t("analytics.thisFy")}</option>
          <option value="custom">{t("analytics.custom")}</option>
        </Select>
        {preset === "custom" ? (
          <>
            <Input type="date" className="w-auto" value={custom.start} max={custom.end} onChange={(e) => e.target.value && setCustom({ ...custom, start: e.target.value })} aria-label={t("common.from")} />
            <Input type="date" className="w-auto" value={custom.end} min={custom.start} max={today} onChange={(e) => e.target.value && setCustom({ ...custom, end: e.target.value })} aria-label={t("common.to")} />
          </>
        ) : (
          <span className="text-sm text-muted">
            {date(range.start)} – {date(range.end)}
          </span>
        )}
      </div>
      <Panel>
        <Tabs className="-mx-4 -mt-4 mb-4 px-2" value={active} onChange={setTab} items={tabs} />
        {active === "pnl" ? (
          <PnlTab range={range} />
        ) : active === "sales" ? (
          <SalesTab range={range} />
        ) : active === "products" ? (
          <ProductsTab range={range} />
        ) : active === "customers" ? (
          <CustomersTab range={range} />
        ) : (
          <StockTab range={range} />
        )}
      </Panel>
    </>
  );
}

function useScoped<T>(key: string, path: string, range: Range, extra: Record<string, string | number | boolean | undefined> = {}) {
  const store = useAnalyticsStore();
  return useQuery({
    queryKey: ["analytics", key, range, store, extra],
    queryFn: () => get<T>(path, { ...range, store_id: store, ...extra }),
  });
}

/* ------------------------------------------------------------------ profit and loss */

function PnlTab({ range }: { range: Range }) {
  const t = useT();
  const q = useScoped<Pnl>("pnl", "/analytics/pnl", range);
  const store = useAnalyticsStore(); // set only when there are several stores
  const p = q.data;
  const ch = p?.change_pct ?? {};
  const prev = p?.previous_period;
  const rows: { key: string; label: string; value: string; prev?: string; sign?: "minus"; total?: boolean; note?: string }[] = p
    ? [
        { key: "net_sales", label: t("analytics.pnl.netSales"), value: p.net_sales, prev: prev?.net_sales, note: t("analytics.pnl.netSalesNote") },
        { key: "cogs", label: t("analytics.pnl.cogs"), value: p.cogs, sign: "minus" },
        { key: "gross_profit", label: t("analytics.pnl.grossProfit"), value: p.gross_profit, prev: prev?.gross_profit, total: true, note: p.gross_margin_pct ? t("analytics.pnl.margin", { pct: number(p.gross_margin_pct) }) : undefined },
        { key: "wastage", label: t("analytics.pnl.wastage"), value: p.wastage, sign: "minus" },
        { key: "variable_expenses", label: t("analytics.pnl.variable"), value: p.variable_expenses, sign: "minus" },
        {
          key: "contribution_margin",
          label: t("analytics.pnl.contribution"),
          value: p.contribution_margin,
          prev: prev?.contribution_margin,
          total: true,
          note: p.contribution_margin_pct ? t("analytics.pnl.margin", { pct: number(p.contribution_margin_pct) }) : undefined,
        },
        { key: "fixed_expenses", label: t("analytics.pnl.fixed"), value: p.fixed_expenses, sign: "minus" },
        {
          key: "net_operating_profit",
          label: t("analytics.pnl.operating"),
          value: p.net_operating_profit,
          prev: prev?.net_operating_profit,
          total: true,
          note: p.net_operating_margin_pct ? t("analytics.pnl.margin", { pct: number(p.net_operating_margin_pct) }) : undefined,
        },
      ]
    : [];
  return (
    <QueryState q={q}>
      {p ? (
        p.profit_hidden ? (
          <Empty title={t("analytics.profitHidden")} />
        ) : (
          <div className="flex flex-col gap-6">
            {p.is_estimate ? <p className="rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">{t("analytics.estimate")}</p> : null}
            <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
              <Stat label={t("analytics.pnl.netSales")} value={money(p.net_sales)} note={<Delta value={ch.net_sales} />} />
              <Stat label={t("analytics.pnl.grossProfit")} value={money(p.gross_profit)} note={<Delta value={ch.gross_profit} />} />
              <Stat label={t("analytics.pnl.operating")} value={money(p.net_operating_profit)} note={<Delta value={ch.net_operating_profit} />} />
              <Stat label={t("analytics.bills")} value={number(p.bills)} note={t("analytics.avgBill", { amount: money(p.avg_bill_value) })} />
            </div>
            <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
              <table className="w-full text-[15px]">
                <thead>
                  <tr className="border-b border-rule text-left text-sm text-muted">
                    <td />
                    <th className="py-2 text-right font-medium">{t("analytics.thisPeriod")}</th>
                    {prev ? <th className="hidden py-2 text-right font-medium sm:table-cell">{t("analytics.previous")}</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.key} className={cx("border-b border-rule/70", r.total && "font-semibold")}>
                      <td className="py-2 pr-2">
                        {r.label}
                        {r.note ? <span className="block text-sm font-normal text-muted">{r.note}</span> : null}
                      </td>
                      <td className={cx("py-2 text-right tnum align-top", r.total && Number(r.value) < 0 && "text-khata")}>
                        {r.sign === "minus" && Number(r.value) !== 0 ? "−" : ""}
                        {money(r.value)}
                      </td>
                      {prev ? <td className="hidden py-2 text-right tnum align-top text-muted sm:table-cell">{r.prev ? money(r.prev) : ""}</td> : null}
                    </tr>
                  ))}
                </tbody>
              </table>
              <div>
                <h2 className="mb-2 font-heading">{t("analytics.expensesByCategory")}</h2>
                <DataTable
                  dense
                  rows={p.expenses_by_category}
                  rowKey={(r) => r.code}
                  empty={<Empty title={t("analytics.noExpenses")}>{t("analytics.noExpensesHint")}</Empty>}
                  columns={[
                    { key: "c", header: t("common.category"), cell: (r) => r.category },
                    { key: "b", header: t("expenses.behaviourLabel"), cell: (r) => t(`expenses.behaviour.${r.cost_behaviour}`) },
                    { key: "a", header: t("common.amount"), align: "right", cell: (r) => money(r.amount) },
                  ]}
                />
              </div>
            </div>
            {store && Number(p.shared_expenses.total) > 0 ? (
              <p className="text-sm">
                {t("analytics.sharedNote", { total: money(p.shared_expenses.total, true), charged: money(p.shared_expenses.charged, true) })}{" "}
                <Link href="/settings#planning" className="underline underline-offset-2">
                  {t("analytics.sharedChange")}
                </Link>
              </p>
            ) : null}
            {prev ? <p className="text-sm text-muted">{t("analytics.comparedWith", { start: date(prev.period.start), end: date(prev.period.end) })}</p> : null}
            <details className="text-sm text-muted">
              <summary className="cursor-pointer text-ink">{t("analytics.howCalculated")}</summary>
              <ul className="mt-2 list-disc pl-5">
                {p.disclosures.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </details>
          </div>
        )
      ) : null}
    </QueryState>
  );
}

/* ------------------------------------------------------------------ sales */

function SalesTab({ range }: { range: Range }) {
  const t = useT();
  const days = Math.round((Date.parse(range.end) - Date.parse(range.start)) / 86_400_000) + 1;
  const granularity = days > 120 ? "month" : days > 45 ? "week" : "day";
  const series = useScoped<{ items: Bucket[] }>("series", "/analytics/sales/series", range, { granularity });
  const hourly = useScoped<Hourly>("hourly", "/analytics/sales/hourly-pattern", range);
  const pay = useScoped<Payments>("payments", "/analytics/sales/payments", range);
  const { can } = useCan();
  const showProfit = can("reports.financial");
  return (
    <div className="flex flex-col gap-8">
      <section>
        <h2 className="mb-3 font-heading text-[17px]">{t(`analytics.salesBy.${granularity}`)}</h2>
        <QueryState q={series}>
          {series.data?.items.length ? (
            <TrendChart
              rows={series.data.items}
              x={{
                label: t("common.date"),
                value: (r) => (granularity === "month" ? r.bucket.slice(0, 7) : date(r.bucket.slice(0, 10))),
                tick: (r) => (granularity === "month" ? r.bucket.slice(0, 7) : r.bucket.slice(5, 10)),
              }}
              series={[
                { key: "net", label: t("analytics.pnl.netSales"), value: (r) => Number(r.net_sales) },
                ...(showProfit ? [{ key: "gp", label: t("analytics.pnl.grossProfit"), value: (r: Bucket) => Number(r.gross_profit) }] : []),
              ]}
            />
          ) : (
            <Empty title={t("analytics.noSales")} />
          )}
        </QueryState>
      </section>
      <section>
        <h2 className="mb-1 font-heading text-[17px]">{t("analytics.busyHours")}</h2>
        <p className="mb-3 text-sm text-muted">{t("analytics.busyHoursHint")}</p>
        <QueryState q={hourly}>{hourly.data ? <Heatmap data={hourly.data} /> : null}</QueryState>
      </section>
      <section>
        <h2 className="mb-3 font-heading text-[17px]">{t("analytics.paymentMethods")}</h2>
        <QueryState q={pay}>
          {pay.data?.items.length ? (
            <>
              <BarsChart
                horizontal
                rows={pay.data.items}
                x={{ label: t("suppliers.method"), value: (r) => `${t(`pos.methods.${r.method}`)}${r.verification_status === "recorded" ? "" : ` (${r.verification_status})`}` }}
                value={(r) => Number(r.amount)}
                label={t("common.amount")}
              />
              <p className="mt-2 text-sm text-muted">{pay.data.note}</p>
            </>
          ) : (
            <Empty title={t("analytics.noSales")} />
          )}
        </QueryState>
      </section>
    </div>
  );
}

const HOURS = Array.from({ length: 24 }, (_, h) => h);

/** Weekday x hour grid. One hue, light to dark, so busier hours read darker; every cell's figure is in its tooltip and
    the table view. */
function Heatmap({ data }: { data: Hourly }) {
  const t = useT();
  const days = [0, 1, 2, 3, 4, 5, 6];
  const cell = new Map(data.items.map((i) => [`${i.weekday}-${i.hour}`, i]));
  const max = Math.max(1, ...data.items.map((i) => Number(i.avg_net_sales)));
  const active = HOURS.filter((h) => data.items.some((i) => i.hour === h && Number(i.avg_net_sales) > 0));
  const hours = active.length ? HOURS.slice(Math.min(...active), Math.max(...active) + 1) : [];
  if (!hours.length) return <Empty title={t("analytics.noSales")} />;
  const byHour = hours.map((h) => ({
    hour: h,
    total: days.reduce((a, d) => a + Number(cell.get(`${d}-${h}`)?.avg_net_sales ?? 0), 0),
  }));
  return (
    <ChartFrame
      legend={
        <span className="inline-flex items-center gap-2 text-sm text-muted">
          {t("analytics.quiet")}
          <span className="h-3 w-24 rounded-sm" style={{ background: `linear-gradient(to right, ${SERIES[0]}14, ${SERIES[0]})` }} />
          {t("analytics.busy")}
        </span>
      }
      caption={data.note}
      table={
        <DataTable
          dense
          rows={byHour}
          rowKey={(r) => String(r.hour)}
          columns={[
            { key: "h", header: t("analytics.hour"), cell: (r) => `${String(r.hour).padStart(2, "0")}:00` },
            { key: "v", header: t("analytics.avgWeekSales"), align: "right", cell: (r) => money(r.total) },
          ]}
        />
      }
      chart={
        <div className="overflow-x-auto">
          <table className="border-separate border-spacing-[2px] text-xs">
            <thead>
              <tr>
                <td />
                {hours.map((h) => (
                  <th key={h} className="w-9 font-normal text-muted tnum">
                    {h % 2 === 0 ? String(h).padStart(2, "0") : <span className="sr-only">{String(h).padStart(2, "0")}</span>}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {days.map((d) => (
                <tr key={d}>
                  <th className="pr-2 text-left font-normal text-muted">{t(`analytics.weekdays.${d}`)}</th>
                  {hours.map((h) => {
                    const c = cell.get(`${d}-${h}`);
                    const v = Number(c?.avg_net_sales ?? 0);
                    const a = v / max;
                    return (
                      <td
                        key={h}
                        title={`${t(`analytics.weekdays.${d}`)} ${String(h).padStart(2, "0")}:00: ${money(v)}, ${t("analytics.billsN", { n: number(c?.avg_bills ?? 0) })}`}
                        className="h-7 w-9 rounded-[3px]"
                        style={{ background: v > 0 ? `color-mix(in oklab, ${SERIES[0]} ${Math.round(8 + a * 92)}%, white)` : "var(--color-sunk)" }}
                      />
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      }
    />
  );
}

/* ------------------------------------------------------------------ products */

function ProductsTab({ range }: { range: Range }) {
  const t = useT();
  const [sort, setSort] = useState<"gross_profit" | "net_sales" | "margin_pct">("gross_profit");
  const [flagged, setFlagged] = useState(false);
  const products = useScoped<{ items: ProductRow[]; note: string }>("products", "/analytics/products", range, { limit: 500 });
  const cats = useScoped<{ items: CategoryRow[] }>("categories", "/analytics/categories", range);
  const rows = useMemo(() => {
    const r = (products.data?.items ?? []).filter((x) => !flagged || x.flag);
    return [...r].sort((a, b) => Number(b[sort] ?? -1e12) - Number(a[sort] ?? -1e12));
  }, [products.data, sort, flagged]);
  return (
    <div className="flex flex-col gap-8">
      <section>
        <h2 className="mb-3 font-heading text-[17px]">{t("analytics.categoryProfit")}</h2>
        <QueryState q={cats}>
          {cats.data?.items.length ? (
            <BarsChart horizontal rows={cats.data.items} x={{ label: t("common.category"), value: (r) => r.category }} value={(r) => Number(r.gross_profit)} label={t("analytics.pnl.grossProfit")} />
          ) : (
            <Empty title={t("analytics.noSales")} />
          )}
        </QueryState>
      </section>
      <section>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h2 className="mr-auto font-heading text-[17px]">{t("analytics.productTable")}</h2>
          <label className="inline-flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-ink" checked={flagged} onChange={(e) => setFlagged(e.target.checked)} />
            {t("analytics.onlyFlagged")}
          </label>
          <Select className="w-auto" value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} aria-label={t("analytics.sortBy")}>
            <option value="gross_profit">{t("analytics.sort.gross_profit")}</option>
            <option value="net_sales">{t("analytics.sort.net_sales")}</option>
            <option value="margin_pct">{t("analytics.sort.margin_pct")}</option>
          </Select>
        </div>
        <QueryState q={products}>
          <DataTable
            rows={rows}
            rowKey={(r) => r.product_id}
            empty={<Empty title={flagged ? t("analytics.noneFlagged") : t("analytics.noSales")} />}
            columns={[
              {
                key: "n",
                header: t("inventory.item"),
                cell: (r) => (
                  <div>
                    <p className="font-medium">
                      {r.name}
                      {r.flag ? (
                        <Badge className="ml-2" tone={r.flag === "loss_making" ? "bad" : "warn"}>
                          {t(`analytics.flags.${r.flag}`)}
                        </Badge>
                      ) : null}
                      {r.cost_missing ? (
                        <Badge className="ml-2" tone="info">
                          {t("analytics.costMissing")}
                        </Badge>
                      ) : null}
                    </p>
                    <p className="text-sm text-muted">{r.category ?? ""}</p>
                  </div>
                ),
              },
              { key: "q", header: t("analytics.qtySold"), align: "right", hideBelow: "md", cell: (r) => qty(r.qty) },
              { key: "s", header: t("analytics.pnl.netSales"), align: "right", cell: (r) => money(r.net_sales) },
              { key: "g", header: t("analytics.pnl.grossProfit"), align: "right", cell: (r) => <span className={Number(r.gross_profit) < 0 ? "text-khata" : ""}>{money(r.gross_profit)}</span> },
              { key: "m", header: t("analytics.marginCol"), align: "right", hideBelow: "sm", cell: (r) => (r.margin_pct !== null ? `${number(r.margin_pct)}%` : "—") },
              { key: "sh", header: t("analytics.profitShare"), align: "right", hideBelow: "lg", cell: (r) => (r.profit_share_pct !== null ? `${number(r.profit_share_pct)}%` : "—") },
            ]}
          />
          {products.data ? <p className="mt-2 text-sm text-muted">{products.data.note}</p> : null}
        </QueryState>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ customers and stock */

function CustomersTab({ range }: { range: Range }) {
  const t = useT();
  const q = useScoped<Customers>("customers", "/analytics/customers", range);
  const c = q.data;
  return (
    <QueryState q={q}>
      {c ? (
        <div className="flex flex-col gap-6">
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Stat label={t("analytics.cust.capture")} value={c.customer_capture_pct !== null ? `${number(c.customer_capture_pct)}%` : "—"} note={t("analytics.cust.captureNote", { n: number(c.bills) })} />
            <Stat label={t("analytics.cust.unique")} value={number(c.unique_customers)} note={t("analytics.cust.new", { n: c.new_customers })} />
            <Stat label={t("analytics.cust.repeat")} value={c.repeat_rate_pct !== null ? `${number(c.repeat_rate_pct)}%` : "—"} note={t("analytics.cust.repeatNote", { n: c.repeat_customers })} />
            <Stat label={t("analytics.cust.visits")} value={c.avg_visits_per_customer !== null ? number(c.avg_visits_per_customer) : "—"} />
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 font-heading">{t("analytics.cust.top")}</h3>
              <DataTable
                dense
                rows={c.top_customers}
                rowKey={(r) => r.customer_id}
                empty={<Empty title={t("analytics.cust.none")} />}
                columns={[
                  { key: "n", header: t("common.name"), cell: (r) => r.name ?? t("customers.noName") },
                  { key: "b", header: t("sales.bills"), align: "right", cell: (r) => number(r.bills) },
                  { key: "s", header: t("customers.spent"), align: "right", cell: (r) => money(r.spent) },
                ]}
              />
            </div>
            <div>
              <h3 className="mb-2 font-heading">{t("analytics.cust.retention")}</h3>
              <DataTable
                dense
                rows={c.retention}
                rowKey={(r) => r.month}
                columns={[
                  { key: "m", header: t("expenses.month"), cell: (r) => r.month },
                  { key: "a", header: t("analytics.cust.active"), align: "right", cell: (r) => number(r.active_customers) },
                  { key: "n", header: t("analytics.cust.newCol"), align: "right", cell: (r) => number(r.new_customers) },
                  { key: "r", header: t("analytics.cust.returning"), align: "right", cell: (r) => (r.returning_pct !== null ? `${number(r.returning_pct)}%` : "—") },
                ]}
              />
            </div>
          </div>
          <p className="text-sm text-muted">{c.note}</p>
        </div>
      ) : null}
    </QueryState>
  );
}

function StockTab({ range }: { range: Range }) {
  const t = useT();
  const q = useScoped<Inventory>("inventory", "/analytics/inventory", range);
  const s = q.data;
  return (
    <QueryState q={q}>
      {s ? (
        <div className="flex flex-col gap-6">
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Stat label={t("inventory.totalValue")} value={money(s.stock_value)} />
            <Stat label={t("analytics.stock.days")} value={s.days_of_inventory !== null ? t("suppliers.days", { n: number(s.days_of_inventory) }) : "—"} />
            <Stat label={t("analytics.stock.turnover")} value={s.annualised_turnover !== null ? `${number(s.annualised_turnover)}×` : "—"} />
            <Stat label={t("analytics.stock.wastage")} value={money(s.wastage_value)} tone={Number(s.wastage_value) > 0 ? "bad" : "neutral"} />
          </div>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Stat label={t("analytics.stock.out")} value={number(s.out_of_stock_items)} tone={s.out_of_stock_items ? "bad" : "neutral"} />
            <Stat label={t("analytics.stock.low")} value={number(s.low_stock_items)} />
            <Stat label={t("analytics.stock.expiring")} value={money(s.expiring_7d_value)} />
            <Stat label={t("analytics.stock.countGap")} value={money(s.count_discrepancy_value)} note={s.negative_stock_items ? t("analytics.stock.negative", { n: s.negative_stock_items }) : undefined} />
          </div>
          <p className="text-sm text-muted">{s.turnover_note}</p>
        </div>
      ) : null}
    </QueryState>
  );
}
