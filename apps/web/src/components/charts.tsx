"use client";

/* Charts: one y-axis each, thin marks, recessive grid, hover tooltips, a legend whenever there are two series, and a
   table view of the same numbers (series 2's orange is below 3:1 contrast on white, so the table is the relief).
   Series colours follow the validated reference order: blue, then orange. Text stays in ink/muted. */

import { useState, type ReactNode } from "react";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,

} from "recharts";
import { BarChart3, Table2 } from "lucide-react";
import { useT } from "@/lib/i18n";
import { moneyShort } from "@/lib/format";
import { cx } from "./ui";

export const SERIES = ["#257de0", "#f47230"] as const;
const AXIS = { fontSize: 12, fill: "#5b667a" };
const GRID = "#e7eaf0";

export type SeriesDef<T> = { key: string; label: string; value: (row: T) => number | null; format?: (v: number) => string };

function Legend({ items }: { items: { label: string; color: string; dashed?: boolean; band?: boolean }[] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-ink-soft">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-1.5">
          {i.band ? (
            <span className="h-2.5 w-4 rounded-sm" style={{ background: i.color, opacity: 0.22 }} />
          ) : (
            <span
              className="h-0 w-4 border-t-2"
              style={{ borderColor: i.color, borderStyle: i.dashed ? "dashed" : "solid" }}
            />
          )}
          {i.label}
        </li>
      ))}
    </ul>
  );
}

function TipBox({ title, rows }: { title: ReactNode; rows: { label: string; value: string; color?: string }[] }) {
  return (
    <div className="rounded-[var(--radius-ctl)] border border-rule bg-paper px-3 py-2 text-sm shadow-sm">
      <div className="mb-1 font-medium">{title}</div>
      {rows.map((r) => (
        <div key={r.label} className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-muted">
            {r.color ? <span className="size-2 rounded-full" style={{ background: r.color }} /> : null}
            {r.label}
          </span>
          <span className="tnum font-medium text-ink">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

/** Frame with a chart/table switch. `table` renders the same rows as the chart. */
export function ChartFrame({
  legend,
  chart,
  table,
  caption,
}: {
  legend?: ReactNode;
  chart: ReactNode;
  table: ReactNode;
  caption?: ReactNode;
}) {
  const t = useT();
  const [asTable, setAsTable] = useState(false);
  return (
    <figure className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>{legend}</div>
        <button
          type="button"
          onClick={() => setAsTable(!asTable)}
          className="inline-flex items-center gap-1.5 rounded px-2 py-1 text-sm text-muted hover:bg-sunk hover:text-ink"
        >
          {asTable ? <BarChart3 className="size-4" /> : <Table2 className="size-4" />}
          {asTable ? t("charts.showChart") : t("charts.showTable")}
        </button>
      </div>
      {asTable ? <div className="max-h-80 overflow-y-auto">{table}</div> : chart}
      {caption ? <figcaption className="text-sm text-muted">{caption}</figcaption> : null}
    </figure>
  );
}

function SimpleTable<T>({ rows, x, series }: { rows: T[]; x: { label: string; value: (r: T) => string }; series: SeriesDef<T>[] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b border-rule text-left text-muted">
          <th className="py-1.5 pr-3 font-medium">{x.label}</th>
          {series.map((s) => (
            <th key={s.key} className="py-1.5 pr-3 text-right font-medium">
              {s.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="border-b border-rule/60">
            <td className="py-1 pr-3">{x.value(r)}</td>
            {series.map((s) => {
              const v = s.value(r);
              return (
                <td key={s.key} className="tnum py-1 pr-3 text-right">
                  {v === null ? "—" : (s.format ?? moneyShort)(v)}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** One or two series over time, as lines on a shared rupee axis. */
export function TrendChart<T>({
  rows,
  x,
  series,
  height = 260,
}: {
  rows: T[];
  x: { label: string; value: (r: T) => string; tick?: (r: T) => string };
  series: SeriesDef<T>[];
  height?: number;
}) {
  const data = rows.map((r) => ({
    _x: x.value(r),
    _tick: (x.tick ?? x.value)(r),
    ...Object.fromEntries(series.map((s) => [s.key, s.value(r)])),
  }));
  const fmt = (k: string) => series.find((s) => s.key === k)?.format ?? moneyShort;
  return (
    <ChartFrame
      legend={series.length > 1 ? <Legend items={series.map((s, i) => ({ label: s.label, color: SERIES[i] }))} /> : null}
      table={<SimpleTable rows={rows} x={x} series={series} />}
      chart={
        <div style={{ height }} role="img" aria-label={series.map((s) => s.label).join(", ")}>
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke={GRID} />
              <XAxis dataKey="_tick" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} minTickGap={24} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} width={56} tickFormatter={(v: number) => fmt(series[0].key)(v)} />
              <Tooltip
                cursor={{ stroke: "#5b667a", strokeWidth: 1 }}
                content={(p) =>
                  p.active && p.payload?.length ? (
                    <TipBox
                      title={(p.payload[0].payload as { _x: string })._x}
                      rows={series.map((s, i) => {
                        const v = (p.payload[0].payload as Record<string, number | null>)[s.key];
                        return { label: s.label, value: v === null || v === undefined ? "—" : fmt(s.key)(v), color: SERIES[i] };
                      })}
                    />
                  ) : null
                }
              />
              {series.map((s, i) => (
                <Line
                  key={s.key}
                  type="monotone"
                  dataKey={s.key}
                  stroke={SERIES[i]}
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 4, stroke: "#fff", strokeWidth: 2 }}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              ))}
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      }
    />
  );
}

/** A single measure across categories or hours, as bars. */
export function BarsChart<T>({
  rows,
  x,
  value,
  label,
  format = moneyShort,
  height = 240,
  horizontal,
}: {
  rows: T[];
  x: { label: string; value: (r: T) => string };
  value: (r: T) => number;
  label: string;
  format?: (v: number) => string;
  height?: number;
  horizontal?: boolean;
}) {
  const data = rows.map((r) => ({ _x: x.value(r), v: value(r) }));
  const series: SeriesDef<T>[] = [{ key: "v", label, value, format }];
  return (
    <ChartFrame
      table={<SimpleTable rows={rows} x={x} series={series} />}
      chart={
        <div style={{ height: horizontal ? Math.max(120, rows.length * 30 + 30) : height }} role="img" aria-label={label}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={data}
              layout={horizontal ? "vertical" : "horizontal"}
              margin={{ top: 6, right: 12, bottom: 0, left: 0 }}
              barCategoryGap={horizontal ? 6 : "18%"}
            >
              <CartesianGrid vertical={!!horizontal} horizontal={!horizontal} stroke={GRID} />
              {horizontal ? (
                <>
                  <XAxis type="number" tick={AXIS} tickLine={false} axisLine={false} tickFormatter={(v: number) => format(v)} />
                  <YAxis type="category" dataKey="_x" tick={AXIS} tickLine={false} axisLine={false} width={120} />
                </>
              ) : (
                <>
                  <XAxis dataKey="_x" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} minTickGap={8} />
                  <YAxis tick={AXIS} tickLine={false} axisLine={false} width={56} tickFormatter={(v: number) => format(v)} />
                </>
              )}
              <Tooltip
                cursor={{ fill: "#f1f3f6" }}
                content={(p) =>
                  p.active && p.payload?.length ? (
                    <TipBox
                      title={(p.payload[0].payload as { _x: string })._x}
                      rows={[{ label, value: format((p.payload[0].payload as { v: number }).v) }]}
                    />
                  ) : null
                }
              />
              <Bar dataKey="v" fill={SERIES[0]} radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      }
    />
  );
}

/** Actuals (blue) then forecast (orange) with its prediction interval as a band. */
export function ForecastChart<T>({
  rows,
  x,
  actual,
  forecast,
  low,
  high,
  labels,
  format = moneyShort,
  height = 280,
}: {
  rows: T[];
  x: { label: string; value: (r: T) => string; tick?: (r: T) => string };
  actual: (r: T) => number | null;
  forecast: (r: T) => number | null;
  low: (r: T) => number | null;
  high: (r: T) => number | null;
  labels: { actual: string; forecast: string; interval: string };
  format?: (v: number) => string;
  height?: number;
}) {
  const data = rows.map((r) => {
    const lo = low(r);
    const hi = high(r);
    return {
      _x: x.value(r),
      _tick: (x.tick ?? x.value)(r),
      actual: actual(r),
      forecast: forecast(r),
      band: lo !== null && hi !== null ? [lo, hi] : null,
      lo,
      hi,
    };
  });
  const series: SeriesDef<T>[] = [
    { key: "a", label: labels.actual, value: actual, format },
    { key: "f", label: labels.forecast, value: forecast, format },
    { key: "l", label: `${labels.interval} ↓`, value: low, format },
    { key: "h", label: `${labels.interval} ↑`, value: high, format },
  ];
  return (
    <ChartFrame
      legend={
        <Legend
          items={[
            { label: labels.actual, color: SERIES[0] },
            { label: labels.forecast, color: SERIES[1], dashed: true },
            { label: labels.interval, color: SERIES[1], band: true },
          ]}
        />
      }
      table={<SimpleTable rows={rows} x={x} series={series} />}
      chart={
        <div style={{ height }} role="img" aria-label={`${labels.actual}, ${labels.forecast}`}>
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke={GRID} />
              <XAxis dataKey="_tick" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} minTickGap={24} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} width={56} tickFormatter={(v: number) => format(v)} />
              <Tooltip
                cursor={{ stroke: "#5b667a", strokeWidth: 1 }}
                content={(p) => {
                  if (!p.active || !p.payload?.length) return null;
                  const d = p.payload[0].payload as (typeof data)[number];
                  const rowsOut = [] as { label: string; value: string; color?: string }[];
                  if (d.actual !== null) rowsOut.push({ label: labels.actual, value: format(d.actual), color: SERIES[0] });
                  if (d.forecast !== null) rowsOut.push({ label: labels.forecast, value: format(d.forecast), color: SERIES[1] });
                  if (d.lo !== null && d.hi !== null) rowsOut.push({ label: labels.interval, value: `${format(d.lo)} – ${format(d.hi)}` });
                  return <TipBox title={d._x} rows={rowsOut} />;
                }}
              />
              <Area dataKey="band" stroke="none" fill={SERIES[1]} fillOpacity={0.16} isAnimationActive={false} connectNulls={false} />
              <Line dataKey="actual" stroke={SERIES[0]} strokeWidth={2} dot={false} isAnimationActive={false} connectNulls={false} />
              <Line
                dataKey="forecast"
                stroke={SERIES[1]}
                strokeWidth={2}
                strokeDasharray="5 4"
                dot={false}
                isAnimationActive={false}
                connectNulls={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      }
    />
  );
}

export function Delta({ value, inverse, className }: { value: string | number | null | undefined; inverse?: boolean; className?: string }) {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  const good = inverse ? n < 0 : n > 0;
  return (
    <span className={cx("tnum", n === 0 ? "text-muted" : good ? "text-leaf" : "text-khata", className)}>
      {n > 0 ? "▲" : n < 0 ? "▼" : ""} {Math.abs(n).toFixed(1)}%
    </span>
  );
}
