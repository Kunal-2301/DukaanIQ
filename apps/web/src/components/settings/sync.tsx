"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Copy, Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, QueryState } from "@/components/data";
import { useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, Panel, Select, Stat, Textarea } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useStores, useTimezone } from "@/lib/auth";
import { dateTime, number } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type Node = {
  id: string;
  store_id: string;
  name: string;
  status: string;
  health: "ok" | "backlog" | "offline" | "never_connected" | "revoked";
  app_version: string | null;
  last_seen_at: string | null;
  last_push_at: string | null;
  pending_reported: number;
  last_error: string | null;
  created_at: string;
};
type Conflict = { id: string; table: string; pk: string; description: string; status: string; created_at: string; edge: unknown; cloud: unknown };
type LocalStatus = { role: string; pending: number; sent: number; dead: number; oldest_pending_at: string | null; last_sent_at: string | null; last_error: string | null };

const HEALTH_TONE = { ok: "good", backlog: "warn", offline: "bad", never_connected: "neutral", revoked: "neutral" } as const;

export function SyncSection() {
  const local = useQuery({ queryKey: ["sync-local"], queryFn: () => get<LocalStatus>("/sync/local-status"), refetchInterval: 30_000 });
  return (
    <>
      {local.data?.role === "edge" ? <ThisServer s={local.data} /> : null}
      <Nodes />
      <Conflicts />
    </>
  );
}

function ThisServer({ s }: { s: LocalStatus }) {
  const t = useT();
  const tz = useTimezone();
  return (
    <Panel title={t("settings.sync.thisServer")}>
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label={t("settings.sync.waiting")} value={number(s.pending)} />
        <Stat label={t("settings.sync.sent")} value={number(s.sent)} />
        <Stat label={t("settings.sync.failed")} value={number(s.dead)} />
      </div>
      <p className="mt-3 text-sm text-muted">
        {s.last_sent_at ? t("settings.sync.lastSent", { at: dateTime(s.last_sent_at, tz) }) : t("settings.sync.neverSent")}
        {s.oldest_pending_at ? ` · ${t("settings.sync.oldest", { at: dateTime(s.oldest_pending_at, tz) })}` : ""}
      </p>
      {s.last_error ? <p className="mt-2 text-sm text-khata">{s.last_error}</p> : null}
    </Panel>
  );
}

function Nodes() {
  const t = useT();
  const tz = useTimezone();
  const stores = useStores().data ?? [];
  const nodes = useQuery({ queryKey: ["sync-nodes"], queryFn: () => get<Node[]>("/sync/nodes"), refetchInterval: 60_000 });
  const [adding, setAdding] = useState(false);
  const revoke = useSave((id: string) => post(`/sync/nodes/${id}/revoke`), [["sync-nodes"]]);
  return (
    <Panel
      title={t("settings.sync.title")}
      actions={
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus className="size-4" />
          {t("settings.sync.add")}
        </Button>
      }
    >
      <p className="mb-3 text-sm text-muted">{t("settings.sync.sub")}</p>
      {revoke.isError ? (
        <div className="mb-3">
          <ErrorNote error={revoke.error} />
        </div>
      ) : null}
      <QueryState q={nodes}>
        <DataTable
          rows={nodes.data ?? []}
          rowKey={(n) => n.id}
          empty={<Empty title={t("settings.sync.none")}>{t("settings.sync.noneHint")}</Empty>}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (n) => (
                <div>
                  <p className="font-medium">{n.name}</p>
                  <p className="text-sm text-muted">{stores.find((s) => s.id === n.store_id)?.name ?? "—"}</p>
                </div>
              ),
            },
            {
              key: "h",
              header: t("common.status"),
              cell: (n) => (
                <div>
                  <Badge tone={HEALTH_TONE[n.health] ?? "neutral"}>{labelFor(t, "settings.sync.health", n.health)}</Badge>
                  {n.pending_reported ? <p className="mt-0.5 text-sm text-muted">{t("settings.sync.pending", { n: number(n.pending_reported) })}</p> : null}
                  {n.last_error ? <p className="mt-0.5 text-sm text-khata">{n.last_error}</p> : null}
                </div>
              ),
            },
            { key: "s", header: t("settings.sync.lastSeen"), hideBelow: "sm", cell: (n) => (n.last_seen_at ? dateTime(n.last_seen_at, tz) : "—") },
            { key: "v", header: t("settings.sync.version"), hideBelow: "md", cell: (n) => n.app_version ?? "—" },
            {
              key: "a",
              header: <span className="sr-only">{t("common.actions")}</span>,
              align: "right",
              cell: (n) =>
                n.status === "active" ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    busy={revoke.isPending && revoke.variables === n.id}
                    onClick={() => window.confirm(t("settings.sync.confirmRevoke", { name: n.name })) && revoke.mutate(n.id)}
                  >
                    {t("settings.sync.revoke")}
                  </Button>
                ) : null,
            },
          ]}
        />
      </QueryState>
      {adding ? <NodeForm onClose={() => setAdding(false)} /> : null}
    </Panel>
  );
}

function NodeForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const stores = useStores().data ?? [];
  const [f, setF] = useState({ store_id: stores[0]?.id ?? "", name: "" });
  const [created, setCreated] = useState<(Node & { secret: string }) | null>(null);
  const save = useSave(() => post<Node & { secret: string }>("/sync/nodes", { ...f, name: f.name.trim() }), [["sync-nodes"]], (n) => setCreated(n as Node & { secret: string }));
  if (created) {
    const env = `CLOUD_SYNC_URL=${window.location.origin}\nEDGE_NODE_ID=${created.id}\nEDGE_NODE_SECRET=${created.secret}`;
    return (
      <Dialog open onClose={onClose} title={t("settings.sync.registered")} footer={<Button variant="primary" onClick={onClose}>{t("settings.sync.saved")}</Button>}>
        <p className="mb-3">{t("settings.sync.registeredBody")}</p>
        <Textarea readOnly value={env} className="tnum min-h-24 text-sm" aria-label={t("settings.sync.envLabel")} />
        <Button className="mt-2" size="sm" onClick={() => void navigator.clipboard?.writeText(env)}>
          <Copy className="size-4" />
          {t("settings.copy")}
        </Button>
        <p className="mt-3 rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">{t("settings.sync.secretOnce")}</p>
      </Dialog>
    );
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("settings.sync.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!f.store_id || !f.name.trim()} onClick={() => save.mutate(undefined)}>
            {t("settings.sync.register")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-sm text-muted">{t("settings.sync.addSub")}</p>
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <Field label={t("common.store")}>
          {(id) => (
            <Select id={id} value={f.store_id} onChange={(e) => setF({ ...f, store_id: e.target.value })}>
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={t("common.name")} hint={t("settings.sync.nameHint")}>
          {(id) => <Input id={id} value={f.name} maxLength={120} onChange={(e) => setF({ ...f, name: e.target.value })} />}
        </Field>
      </div>
    </Dialog>
  );
}

function Conflicts() {
  const t = useT();
  const tz = useTimezone();
  const conflicts = useQuery({ queryKey: ["sync-conflicts"], queryFn: () => get<Conflict[]>("/sync/conflicts") });
  const [open, setOpen] = useState<Conflict | null>(null);
  if (!conflicts.data?.length) return null;
  return (
    <Panel title={t("settings.sync.conflicts", { n: conflicts.data.length })}>
      <p className="mb-3 max-w-prose text-sm text-muted">{t("settings.sync.conflictsSub")}</p>
      <ul className="flex flex-col divide-y divide-rule">
        {conflicts.data.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
            <div className="min-w-0">
              <p className="font-medium">{c.description}</p>
              <p className="text-sm text-muted">
                {labelFor(t, "settings.sync.tables", c.table)} · {dateTime(c.created_at, tz)}
              </p>
            </div>
            <Button size="sm" onClick={() => setOpen(c)}>
              {t("settings.sync.review")}
            </Button>
          </li>
        ))}
      </ul>
      {open ? <ConflictDialog c={open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function ConflictDialog({ c, onClose }: { c: Conflict; onClose: () => void }) {
  const t = useT();
  const [note, setNote] = useState("");
  const resolve = useSave(
    (resolution: string) => post(`/sync/conflicts/${c.id}/resolve`, { resolution, note: note.trim() || null }),
    [["sync-conflicts"]],
    onClose,
  );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={c.description}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          {(["dismissed", "fixed_manually", "accepted_cloud"] as const).map((r) => (
            <Button key={r} variant={r === "accepted_cloud" ? "primary" : "secondary"} busy={resolve.isPending && resolve.variables === r} onClick={() => resolve.mutate(r)}>
              {t(`settings.sync.resolutions.${r}`)}
            </Button>
          ))}
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {resolve.isError ? <ErrorNote error={resolve.error} /> : null}
        <p className="text-sm text-muted">{t("settings.sync.reviewSub")}</p>
        <div className="grid gap-3 sm:grid-cols-2">
          {(["edge", "cloud"] as const).map((side) => (
            <div key={side}>
              <p className="mb-1 text-sm font-semibold">{t(`settings.sync.side.${side}`)}</p>
              <pre className="max-h-64 overflow-auto rounded-[var(--radius-ctl)] bg-canvas p-2 text-xs">{JSON.stringify(c[side], null, 2) ?? "—"}</pre>
            </div>
          ))}
        </div>
        <Field label={t("common.notes")}>{(id) => <Input id={id} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />}</Field>
      </div>
    </Dialog>
  );
}
