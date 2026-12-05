"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Empty, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, Panel, Select, Textarea, cx } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useStores, useTimezone } from "@/lib/auth";
import { dateTime } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type Request = { id: string; subject: string; category: string; priority: string; status: string; created_at: string; updated_at: string; resolved_at: string | null };
type Message = { id: string; author_kind: "customer" | "platform"; author_name: string | null; body: string; created_at: string };

const CATEGORIES = ["technical", "billing", "sync", "data", "compliance", "other"];
const PRIORITIES = ["low", "normal", "high", "urgent"];
const TONE: Record<string, "good" | "warn" | "info" | "neutral"> = { open: "info", in_progress: "info", waiting_on_customer: "warn", resolved: "good", closed: "neutral" };

export function SupportSection() {
  const t = useT();
  const tz = useTimezone();
  const list = useQuery({ queryKey: ["support"], queryFn: () => get<Request[]>("/support/requests") });
  const [open, setOpen] = useState<Request | "new" | null>(null);
  return (
    <Panel
      title={t("settings.support.title")}
      actions={
        <Button size="sm" onClick={() => setOpen("new")}>
          <Plus className="size-4" />
          {t("settings.support.new")}
        </Button>
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("settings.support.sub")}</p>
      <QueryState q={list}>
        {list.data?.length ? (
          <ul className="flex flex-col divide-y divide-rule">
            {list.data.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => setOpen(r)} className="flex w-full flex-wrap items-center justify-between gap-2 py-2.5 text-left hover:bg-sunk">
                  <span className="min-w-0">
                    <span className="block font-medium">{r.subject}</span>
                    <span className="block text-sm text-muted">
                      {labelFor(t, "settings.support.categories", r.category)} · {t("settings.support.updated", { at: dateTime(r.updated_at, tz) })}
                    </span>
                  </span>
                  <Badge tone={TONE[r.status] ?? "neutral"}>{labelFor(t, "settings.support.statuses", r.status)}</Badge>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <Empty title={t("settings.support.none")}>{t("settings.support.noneHint")}</Empty>
        )}
      </QueryState>
      {open === "new" ? <NewRequest onClose={() => setOpen(null)} onCreated={(r) => setOpen(r)} /> : open ? <Thread id={open.id} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function NewRequest({ onClose, onCreated }: { onClose: () => void; onCreated: (r: Request) => void }) {
  const t = useT();
  const stores = useStores().data ?? [];
  const [f, setF] = useState({ subject: "", body: "", category: "technical", priority: "normal", store_id: "" });
  const save = useSave(
    () => post<Request>("/support/requests", { ...f, subject: f.subject.trim(), body: f.body.trim(), store_id: f.store_id || null }),
    [["support"]],
    (r) => onCreated(r as Request),
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("settings.support.new")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={f.subject.trim().length < 3 || f.body.trim().length < 3} onClick={() => save.mutate(undefined)}>
            {t("settings.support.send")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <Field label={t("settings.support.subject")} required>
          {(id) => <Input id={id} maxLength={200} value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} />}
        </Field>
        <FormGrid>
          <Field label={t("common.category")}>
            {(id) => (
              <Select id={id} value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {t(`settings.support.categories.${c}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("settings.support.priority")}>
            {(id) => (
              <Select id={id} value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })}>
                {PRIORITIES.map((p) => (
                  <option key={p} value={p}>
                    {t(`settings.support.priorities.${p}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {stores.length > 1 ? (
            <Field label={t("common.store")}>
              {(id) => (
                <Select id={id} value={f.store_id} onChange={(e) => setF({ ...f, store_id: e.target.value })}>
                  <option value="">{t("settings.team.allStores")}</option>
                  {stores.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
        </FormGrid>
        <Field label={t("settings.support.body")} required hint={t("settings.support.bodyHint")}>
          {(id) => <Textarea id={id} className="min-h-32" maxLength={5000} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} />}
        </Field>
      </div>
    </Dialog>
  );
}

function Thread({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const q = useQuery({ queryKey: ["support", id], queryFn: () => get<Request & { messages: Message[] }>(`/support/requests/${id}`) });
  const [reply, setReply] = useState("");
  const send = useSave(() => post(`/support/requests/${id}/messages`, { body: reply.trim() }), [["support"]], () => setReply(""));
  const close = useSave(() => post(`/support/requests/${id}/close`), [["support"]]);
  const r = q.data;
  const canClose = !!r && r.status !== "closed";
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={r?.subject ?? t("settings.support.title")}
      footer={
        <>
          {canClose ? (
            <Button busy={close.isPending} onClick={() => close.mutate(undefined)}>
              {t("settings.support.close")}
            </Button>
          ) : null}
          <Button variant="primary" onClick={onClose}>
            {t("common.close")}
          </Button>
        </>
      }
    >
      <QueryState q={q}>
        {r ? (
          <div className="flex flex-col gap-3">
            <p className="text-sm text-muted">
              <Badge tone={TONE[r.status] ?? "neutral"}>{labelFor(t, "settings.support.statuses", r.status)}</Badge> {labelFor(t, "settings.support.categories", r.category)} ·{" "}
              {labelFor(t, "settings.support.priorities", r.priority)}
            </p>
            <ol className="flex flex-col gap-2">
              {r.messages.map((m) => (
                <li
                  key={m.id}
                  className={cx(
                    "max-w-[85%] rounded-[var(--radius-panel)] border px-3 py-2",
                    m.author_kind === "customer" ? "self-end border-rule bg-canvas" : "self-start border-ink/20 bg-paper",
                  )}
                >
                  <p className="text-sm text-muted">
                    {m.author_kind === "platform" ? t("settings.support.team") : (m.author_name ?? t("settings.team.you"))} · {dateTime(m.created_at, tz)}
                  </p>
                  <p className="whitespace-pre-wrap">{m.body}</p>
                </li>
              ))}
            </ol>
            {send.isError ? <ErrorNote error={send.error} /> : null}
            {close.isError ? <ErrorNote error={close.error} /> : null}
            {r.status !== "closed" ? (
              <div className="flex flex-col gap-2">
                <Textarea value={reply} maxLength={5000} onChange={(e) => setReply(e.target.value)} aria-label={t("settings.support.reply")} placeholder={t("settings.support.replyPlaceholder")} />
                <div>
                  <Button busy={send.isPending} disabled={!reply.trim()} onClick={() => send.mutate(undefined)}>
                    {t("settings.support.sendReply")}
                  </Button>
                </div>
              </div>
            ) : null}
          </div>
        ) : null}
      </QueryState>
    </Dialog>
  );
}
