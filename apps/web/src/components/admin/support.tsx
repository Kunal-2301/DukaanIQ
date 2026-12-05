"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Empty, ErrorNote, QueryState } from "@/components/data";
import { Toolbar, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Panel, Select, Textarea, cx } from "@/components/ui";
import { get, patch, post } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type Request = {
  id: string;
  org_id: string;
  org_name: string | null;
  subject: string;
  category: string;
  priority: string;
  status: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
};
type Message = { id: string; author_kind: "customer" | "platform"; author_name: string | null; body: string; created_at: string };

const STATUSES = ["open", "in_progress", "waiting_on_customer", "resolved", "closed"];
const PRIORITIES = ["low", "normal", "high", "urgent"];
const TONE: Record<string, "good" | "warn" | "info" | "neutral"> = { open: "info", in_progress: "info", waiting_on_customer: "warn", resolved: "good", closed: "neutral" };
const PRIORITY_TONE: Record<string, "bad" | "warn" | "neutral"> = { urgent: "bad", high: "warn" };

/** The platform team's view of every business's support requests. */
export function SupportQueue() {
  const t = useT();
  const [status, setStatus] = useState("");
  const list = useQuery({ queryKey: ["admin", "support", status], queryFn: () => get<Request[]>("/admin/support", { status: status || undefined }) });
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Panel title={t("admin.support.title")}>
      <Toolbar>
        <Select aria-label={t("common.status")} value={status} onChange={(e) => setStatus(e.target.value)} className="w-auto">
          <option value="">{t("admin.support.allStatuses")}</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(`admin.support.statuses.${s}`)}
            </option>
          ))}
        </Select>
      </Toolbar>
      <QueryState q={list}>
        {list.data?.length ? (
          <ul className="flex flex-col divide-y divide-rule">
            {list.data.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => setOpen(r.id)} className="flex w-full flex-wrap items-center justify-between gap-2 py-2.5 text-left hover:bg-sunk">
                  <span className="min-w-0">
                    <span className="block font-medium">{r.subject}</span>
                    <span className="block text-sm text-muted">
                      {r.org_name ?? "—"} · {labelFor(t, "settings.support.categories", r.category)} · {t("settings.support.updated", { at: dateTime(r.updated_at) })}
                    </span>
                  </span>
                  <span className="flex gap-1.5">
                    {PRIORITY_TONE[r.priority] ? <Badge tone={PRIORITY_TONE[r.priority]}>{labelFor(t, "admin.support.priorities", r.priority)}</Badge> : null}
                    <Badge tone={TONE[r.status] ?? "neutral"}>{labelFor(t, "admin.support.statuses", r.status)}</Badge>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <Empty title={t("admin.support.none")} />
        )}
      </QueryState>
      {open ? <AdminThread id={open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function AdminThread({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useT();
  const q = useQuery({ queryKey: ["admin", "support", "one", id], queryFn: () => get<Request & { messages: Message[] }>(`/admin/support/${id}`) });
  const [reply, setReply] = useState("");
  const send = useSave(() => post(`/admin/support/${id}/messages`, { body: reply.trim() }), [["admin", "support"]], () => setReply(""));
  const update = useSave((body: { status?: string; priority?: string }) => patch(`/admin/support/${id}`, body), [["admin", "support"]]);
  const r = q.data;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={r?.subject ?? t("admin.support.title")}
      footer={
        <Button variant="primary" onClick={onClose}>
          {t("common.close")}
        </Button>
      }
    >
      <QueryState q={q}>
        {r ? (
          <div className="flex flex-col gap-3">
            <p className="text-sm text-muted">
              {r.org_name} · {labelFor(t, "settings.support.categories", r.category)} · {t("admin.support.opened", { at: dateTime(r.created_at) })}
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={t("common.status")}>
                {(fid) => (
                  <Select id={fid} value={r.status} disabled={update.isPending} onChange={(e) => update.mutate({ status: e.target.value })}>
                    {STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {t(`admin.support.statuses.${s}`)}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label={t("settings.support.priority")}>
                {(fid) => (
                  <Select id={fid} value={r.priority} disabled={update.isPending} onChange={(e) => update.mutate({ priority: e.target.value })}>
                    {PRIORITIES.map((p) => (
                      <option key={p} value={p}>
                        {t(`admin.support.priorities.${p}`)}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
            {update.isError ? <ErrorNote error={update.error} /> : null}
            <ol className="flex flex-col gap-2">
              {r.messages.map((m) => (
                <li
                  key={m.id}
                  className={cx(
                    "max-w-[85%] rounded-[var(--radius-panel)] border px-3 py-2",
                    m.author_kind === "platform" ? "self-end border-rule bg-canvas" : "self-start border-ink/20 bg-paper",
                  )}
                >
                  <p className="text-sm text-muted">
                    {m.author_name ?? (m.author_kind === "platform" ? t("settings.support.team") : r.org_name)} · {dateTime(m.created_at)}
                  </p>
                  <p className="whitespace-pre-wrap">{m.body}</p>
                </li>
              ))}
            </ol>
            {send.isError ? <ErrorNote error={send.error} /> : null}
            {r.status !== "closed" ? (
              <div className="flex flex-col gap-2">
                <Textarea value={reply} maxLength={5000} onChange={(e) => setReply(e.target.value)} aria-label={t("admin.support.reply")} placeholder={t("admin.support.replyPlaceholder")} />
                <div>
                  <Button busy={send.isPending} disabled={!reply.trim()} onClick={() => send.mutate(undefined)}>
                    {t("settings.support.sendReply")}
                  </Button>
                </div>
                <p className="text-sm text-muted">{t("admin.support.replyNote")}</p>
              </div>
            ) : (
              <p className="text-sm text-muted">{t("admin.support.closedNote")}</p>
            )}
          </div>
        ) : null}
      </QueryState>
    </Dialog>
  );
}
