"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, nn, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { get, post } from "@/lib/api";
import { date, dateTime, number, todayIn } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";
import { usd, useStaff } from "./common";

type Usage = {
  month: string;
  items: { org_id: string; name: string; bills: number; ai_tokens: number; ai_cost_usd: string; ai_calls: number; storage_mb: number }[];
  totals: { bills: number; ai_tokens: number };
};
type EdgeNode = {
  id: string;
  name: string;
  org_name: string | null;
  health: string;
  app_version: string | null;
  last_seen_at: string | null;
  pending_reported: number | null;
  last_error: string | null;
};
type Release = { id: string; version: string; channel: string; released_on: string; notes: string | null; schema_rev: string | null; download_url: string | null; is_active: boolean };
type AuditRow = { action: string; actor_name: string | null; actor_email: string | null; entity_type: string | null; data: Record<string, unknown> | null; created_at: string };

const HEALTH_TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { ok: "good", backlog: "warn", offline: "bad", never_connected: "neutral", revoked: "neutral" };

export function ActivitySection() {
  const { isSuper } = useStaff();
  return (
    <>
      <UsagePanel />
      <ServersPanel />
      <ReleasesPanel />
      {isSuper ? <AuditPanel /> : null}
    </>
  );
}

function UsagePanel() {
  const t = useT();
  const [month, setMonth] = useState(todayIn().slice(0, 7));
  const [all, setAll] = useState(false);
  const q = useQuery({ queryKey: ["admin", "usage", month], queryFn: () => get<Usage>("/admin/usage", { month }) });
  const rows = (q.data?.items ?? []).filter((r) => all || r.bills || r.ai_tokens || r.storage_mb).sort((a, b) => b.bills - a.bills || b.ai_tokens - a.ai_tokens);
  const quiet = (q.data?.items.length ?? 0) - (q.data?.items ?? []).filter((r) => r.bills || r.ai_tokens || r.storage_mb).length;
  return (
    <Panel
      title={t("admin.usage.title")}
      actions={<Input type="month" aria-label={t("admin.usage.month")} value={month} max={todayIn().slice(0, 7)} onChange={(e) => e.target.value && setMonth(e.target.value)} className="w-auto" />}
    >
      <QueryState q={q}>
        {q.data ? (
          <>
            <p className="mb-3 text-sm">{t("admin.usage.totals", { bills: number(q.data.totals.bills), tokens: number(q.data.totals.ai_tokens) })}</p>
            <DataTable
              rows={rows}
              rowKey={(r) => r.org_id}
              empty={<p className="py-4 text-muted">{t("admin.usage.none")}</p>}
              columns={[
                { key: "n", header: t("admin.usage.business"), cell: (r) => r.name },
                { key: "b", header: t("admin.usage.bills"), align: "right", cell: (r) => <span className="tnum">{number(r.bills)}</span> },
                {
                  key: "a",
                  header: t("admin.usage.ai"),
                  align: "right",
                  hideBelow: "sm",
                  cell: (r) => (
                    <span className="tnum">
                      {number(r.ai_tokens)}
                      {r.ai_calls ? <span className="block text-sm text-muted">{t("admin.usage.aiCalls", { n: r.ai_calls, cost: usd(r.ai_cost_usd) })}</span> : null}
                    </span>
                  ),
                },
                { key: "s", header: t("admin.usage.storage"), align: "right", hideBelow: "md", cell: (r) => <span className="tnum">{number(r.storage_mb)}</span> },
              ]}
            />
            {quiet > 0 ? (
              <div className="mt-3">
                <Check label={t("admin.usage.showQuiet", { n: quiet })} checked={all} onChange={setAll} />
              </div>
            ) : null}
            <p className="mt-3 text-sm text-muted">{t("admin.usage.costNote")}</p>
          </>
        ) : null}
      </QueryState>
    </Panel>
  );
}

function ServersPanel() {
  const t = useT();
  const q = useQuery({ queryKey: ["admin", "edge-nodes"], queryFn: () => get<EdgeNode[]>("/admin/edge-nodes") });
  return (
    <Panel title={t("admin.servers.title")}>
      <QueryState q={q}>
        <DataTable
          rows={q.data ?? []}
          rowKey={(n) => n.id}
          empty={<p className="py-4 text-muted">{t("admin.servers.none")}</p>}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (n) => (
                <div>
                  <p className="font-medium">{n.name}</p>
                  <p className="text-sm text-muted">{n.org_name}</p>
                </div>
              ),
            },
            {
              key: "h",
              header: t("common.status"),
              cell: (n) => (
                <div>
                  <Badge tone={HEALTH_TONE[n.health] ?? "neutral"}>{labelFor(t, "settings.sync.health", n.health)}</Badge>
                  {n.last_error ? <p className="mt-1 max-w-xs text-sm text-khata">{n.last_error}</p> : null}
                </div>
              ),
            },
            { key: "v", header: t("admin.servers.version"), hideBelow: "sm", cell: (n) => <span className="tnum">{n.app_version ?? "—"}</span> },
            { key: "p", header: t("admin.servers.pending"), align: "right", hideBelow: "md", cell: (n) => <span className="tnum">{n.pending_reported ?? "—"}</span> },
            { key: "s", header: t("admin.servers.lastSeen"), hideBelow: "lg", cell: (n) => (n.last_seen_at ? dateTime(n.last_seen_at) : "—") },
          ]}
        />
      </QueryState>
    </Panel>
  );
}

function ReleasesPanel() {
  const t = useT();
  const { isSuper } = useStaff();
  const q = useQuery({ queryKey: ["admin", "releases"], queryFn: () => get<Release[]>("/admin/releases") });
  const [adding, setAdding] = useState(false);
  return (
    <Panel
      title={t("admin.releases.title")}
      actions={
        isSuper ? (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            {t("admin.releases.add")}
          </Button>
        ) : null
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("admin.releases.sub")}</p>
      <QueryState q={q}>
        {q.data?.length ? (
          <ul className="flex flex-col divide-y divide-rule">
            {q.data.map((r) => (
              <li key={r.id} className="py-2 text-sm">
                <p>
                  <span className="font-semibold tnum">{r.version}</span> <Badge tone={r.channel === "stable" ? "good" : "info"}>{t(`admin.releases.channels.${r.channel}`)}</Badge>{" "}
                  <span className="text-muted">{date(r.released_on)}</span>
                  {r.schema_rev ? <span className="text-muted tnum"> · {t("admin.releases.schema", { rev: r.schema_rev })}</span> : null}
                </p>
                {r.notes ? <p className="mt-1 max-w-prose whitespace-pre-wrap text-muted">{r.notes}</p> : null}
                {r.download_url ? (
                  <a href={r.download_url} target="_blank" rel="noreferrer" className="underline underline-offset-2">
                    {t("admin.releases.download")}
                  </a>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <Empty title={t("admin.releases.none")} />
        )}
      </QueryState>
      {adding ? <ReleaseForm onClose={() => setAdding(false)} /> : null}
    </Panel>
  );
}

function ReleaseForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({ version: "", channel: "stable", released_on: todayIn(), notes: "", schema_rev: "", download_url: "" });
  const set = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });
  const save = useSave(() => post("/admin/releases", nn({ ...f, notes: f.notes.trim() })), [["admin", "releases"]], onClose);
  const valid = /^\d+\.\d+\.\d+([-.][0-9A-Za-z.]+)?$/.test(f.version) && !!f.released_on && (!f.download_url || /^https:\/\/\S+$/.test(f.download_url));
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("admin.releases.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>
            {t("admin.releases.publish")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("admin.releases.version")} hint={t("admin.releases.versionHint")} required>
            {(id) => <Input id={id} className="tnum" maxLength={20} value={f.version} onChange={(e) => set("version", e.target.value.trim())} />}
          </Field>
          <Field label={t("admin.releases.channel")}>
            {(id) => (
              <Select id={id} value={f.channel} onChange={(e) => set("channel", e.target.value)}>
                {["stable", "beta"].map((c) => (
                  <option key={c} value={c}>
                    {t(`admin.releases.channels.${c}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("admin.releases.releasedOn")} required>
            {(id) => <Input id={id} type="date" value={f.released_on} onChange={(e) => set("released_on", e.target.value)} />}
          </Field>
          <Field label={t("admin.releases.schemaRev")} hint={t("admin.releases.schemaHint")}>
            {(id) => <Input id={id} className="tnum" maxLength={40} value={f.schema_rev} onChange={(e) => set("schema_rev", e.target.value.trim())} />}
          </Field>
        </FormGrid>
        <Field label={t("admin.releases.downloadUrl")}>
          {(id) => <Input id={id} type="url" maxLength={500} placeholder="https://" value={f.download_url} onChange={(e) => set("download_url", e.target.value.trim())} />}
        </Field>
        <Field label={t("admin.releases.notes")}>{(id) => <Textarea id={id} maxLength={5000} value={f.notes} onChange={(e) => set("notes", e.target.value)} />}</Field>
      </div>
    </Dialog>
  );
}

function AuditPanel() {
  const t = useT();
  const q = useQuery({ queryKey: ["admin", "audit"], queryFn: () => get<AuditRow[]>("/admin/audit", { limit: 200 }) });
  return (
    <Panel title={t("admin.audit.title")}>
      <p className="mb-3 max-w-prose text-sm text-muted">{t("admin.audit.sub")}</p>
      <QueryState q={q}>
        <DataTable
          rows={q.data ?? []}
          rowKey={(a) => `${a.created_at}-${a.action}`}
          dense
          empty={<p className="py-4 text-muted">{t("admin.audit.none")}</p>}
          columns={[
            { key: "w", header: t("admin.audit.when"), cell: (a) => <span className="tnum whitespace-nowrap">{dateTime(a.created_at)}</span> },
            { key: "a", header: t("admin.audit.action"), cell: (a) => labelFor(t, "admin.audit.actions", a.action.replace(/\./g, "_")) },
            { key: "u", header: t("admin.audit.who"), hideBelow: "sm", cell: (a) => a.actor_name ?? a.actor_email ?? "—" },
            {
              key: "d",
              header: t("common.details"),
              hideBelow: "md",
              cell: (a) => (
                <span className="text-sm text-muted">
                  {a.data
                    ? Object.entries(a.data)
                        .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
                        .join(", ")
                    : "—"}
                </span>
              ),
            },
          ]}
        />
      </QueryState>
    </Panel>
  );
}
