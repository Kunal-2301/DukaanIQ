"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileDown, FileSpreadsheet, FileText } from "lucide-react";
import { ErrorNote, QueryState } from "@/components/data";
import { Button, Field, Input, PageHeader, Panel } from "@/components/ui";
import { download, get } from "@/lib/api";
import { useAnalyticsStore, useTimezone } from "@/lib/auth";
import { shiftDate, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Kind = { kind: string; permission: string; allowed: boolean; formats: ("csv" | "xlsx" | "pdf")[] };

const GROUPS: { key: string; kinds: string[] }[] = [
  { key: "sales", kinds: ["sales-daily", "sales-weekly", "sales-monthly"] },
  { key: "profit", kinds: ["profitability", "products", "categories"] },
  { key: "stock", kinds: ["inventory", "wastage"] },
  { key: "buying", kinds: ["purchases", "supplier-comparison", "expenses"] },
  { key: "intelligence", kinds: ["forecast", "forecast-products", "recommendation-impact"] },
];
const ICON = { csv: FileText, xlsx: FileSpreadsheet, pdf: FileDown } as const;

export default function ReportsPage() {
  const t = useT();
  const tz = useTimezone();
  const store = useAnalyticsStore();
  const today = todayIn(tz);
  const [range, setRange] = useState({ start: `${today.slice(0, 7)}-01`, end: today });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const kinds = useQuery({ queryKey: ["reports"], queryFn: () => get<Kind[]>("/reports") });
  const byKind = new Map((kinds.data ?? []).map((k) => [k.kind, k]));
  const go = async (kind: string, format: string) => {
    setBusy(`${kind}.${format}`);
    setError(null);
    try {
      await download(`/reports/${kind}`, { format, ...range, store_id: store }, `dukaaniq-${kind}.${format}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  const presets = [
    { key: "thisMonth", start: `${today.slice(0, 7)}-01`, end: today },
    { key: "lastMonth", start: `${shiftDate(`${today.slice(0, 7)}-01`, -1).slice(0, 7)}-01`, end: shiftDate(`${today.slice(0, 7)}-01`, -1) },
    { key: "last30", start: shiftDate(today, -29), end: today },
  ];
  return (
    <>
      <PageHeader title={t("reports.title")} sub={t("reports.sub")} />
      <Panel className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label={t("common.from")}>
            {(id) => <Input id={id} type="date" className="w-auto" value={range.start} max={range.end} onChange={(e) => e.target.value && setRange({ ...range, start: e.target.value })} />}
          </Field>
          <Field label={t("common.to")}>
            {(id) => <Input id={id} type="date" className="w-auto" value={range.end} min={range.start} max={today} onChange={(e) => e.target.value && setRange({ ...range, end: e.target.value })} />}
          </Field>
          <div className="flex flex-wrap gap-2">
            {presets.map((p) => (
              <Button key={p.key} size="sm" variant={range.start === p.start && range.end === p.end ? "primary" : "secondary"} onClick={() => setRange({ start: p.start, end: p.end })}>
                {t(`reports.presets.${p.key}`)}
              </Button>
            ))}
          </div>
        </div>
        {error ? (
          <div className="mt-3">
            <ErrorNote error={error} />
          </div>
        ) : null}
      </Panel>
      <QueryState q={kinds}>
        <div className="grid gap-4 lg:grid-cols-2">
          {GROUPS.map((g) => {
            const items = g.kinds.map((k) => byKind.get(k)).filter((k): k is Kind => !!k && k.allowed);
            if (!items.length) return null;
            return (
              <Panel key={g.key} title={t(`reports.groups.${g.key}`)}>
                <ul className="flex flex-col divide-y divide-rule">
                  {items.map((k) => (
                    <li key={k.kind} className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
                      <div className="min-w-0">
                        <p className="font-medium">{t(`reports.kinds.${k.kind}.name`)}</p>
                        <p className="text-sm text-muted">{t(`reports.kinds.${k.kind}.what`)}</p>
                      </div>
                      <div className="flex gap-1">
                        {k.formats.map((f) => {
                          const Icon = ICON[f];
                          return (
                            <Button key={f} size="sm" variant="ghost" busy={busy === `${k.kind}.${f}`} disabled={!!busy && busy !== `${k.kind}.${f}`} onClick={() => go(k.kind, f)}>
                              <Icon className="size-4" />
                              {t(`reports.formats.${f}`)}
                            </Button>
                          );
                        })}
                      </div>
                    </li>
                  ))}
                </ul>
              </Panel>
            );
          })}
        </div>
      </QueryState>
      <p className="mt-4 text-sm text-muted">{t("reports.note")}</p>
    </>
  );
}
