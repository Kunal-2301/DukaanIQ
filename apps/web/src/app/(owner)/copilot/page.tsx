"use client";

import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Database, MessageSquarePlus, Send } from "lucide-react";
import { Empty, ErrorNote, QueryState } from "@/components/data";
import { useSave } from "@/components/kit";
import { Badge, Button, Dialog, PageHeader, Panel, Spinner, Textarea, cx } from "@/components/ui";
import { del, get } from "@/lib/api";
import { useCan, useTimezone } from "@/lib/auth";
import { streamChat } from "@/lib/copilot";
import { dateTime, number, time } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Status = { provider: string; model: string | null; is_ai: boolean; label: string; error: string | null; tools: string[] };
type Conversation = { id: string; title: string | null; messages: number; updated_at: string };
type Citation = { tool: string; source: string; tool_call_id: string };
type Message = {
  id: string;
  role: "user" | "assistant" | "tool" | "system";
  content: string;
  created_at: string;
  provider: string | null;
  model: string | null;
  is_ai: boolean | null;
  tools_used: string[] | null;
  citations: Citation[] | null;
  error: string | null;
};
type ToolCall = { id: string; tool: string; status: string; input: unknown; output: unknown; duration_ms: number | null; created_at: string };
type Usage = { budget_tokens: number | null; used_tokens: number; remaining_tokens: number | null };

const SUGGESTIONS = ["today", "profit", "reorder", "slow", "supplier"] as const;

export default function CopilotPage() {
  const t = useT();
  const { can } = useCan();
  const [cid, setCid] = useState<string | null>(null);
  const status = useQuery({ queryKey: ["copilot", "status"], queryFn: () => get<Status>("/copilot/status") });
  const convs = useQuery({ queryKey: ["copilot", "conversations"], queryFn: () => get<Conversation[]>("/copilot/conversations") });
  const usage = useQuery({ queryKey: ["copilot", "usage"], queryFn: () => get<Usage>("/copilot/usage"), enabled: can("org.manage") });
  const s = status.data;
  return (
    <>
      <PageHeader title={t("copilot.title")} sub={t("copilot.sub")} />
      {s ? (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
          <Badge tone={s.is_ai ? "info" : "warn"}>{s.is_ai ? t("copilot.aiOn", { model: s.model ?? s.provider }) : t("copilot.aiOff")}</Badge>
          {s.error ? <span className="text-khata">{t("copilot.providerError")}</span> : null}
          {usage.data?.budget_tokens ? (
            <span className="text-muted">{t("copilot.usage", { used: number(usage.data.used_tokens), budget: number(usage.data.budget_tokens) })}</span>
          ) : null}
        </div>
      ) : null}
      <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
        <Panel className="max-lg:hidden" bodyClassName="p-2">
          <Button className="mb-2 w-full" onClick={() => setCid(null)}>
            <MessageSquarePlus className="size-4" />
            {t("copilot.new")}
          </Button>
          <QueryState q={convs}>
            <ul className="flex flex-col gap-0.5">
              {(convs.data ?? []).map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => setCid(c.id)}
                    className={cx("w-full rounded-[var(--radius-ctl)] px-2 py-1.5 text-left text-sm hover:bg-sunk", cid === c.id && "bg-sunk font-medium")}
                  >
                    <span className="line-clamp-2">{c.title ?? t("copilot.untitled")}</span>
                  </button>
                </li>
              ))}
            </ul>
          </QueryState>
        </Panel>
        <Chat key={cid ?? "new"} cid={cid} onStarted={setCid} status={s} />
      </div>
    </>
  );
}

function Chat({ cid, onStarted, status }: { cid: string | null; onStarted: (id: string | null) => void; status?: Status }) {
  const t = useT();
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [draft, setDraft] = useState(""); // the answer so far, as it is written
  const [lookingUp, setLookingUp] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [sources, setSources] = useState<string[] | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  const loadConversation = (id: string) => get<{ id: string; title: string | null; messages: Message[] }>(`/copilot/conversations/${id}`);
  const conv = useQuery({ queryKey: ["copilot", "conversation", cid], queryFn: () => loadConversation(cid!), enabled: !!cid });
  const archive = useSave(() => del(`/copilot/conversations/${cid}`), [["copilot", "conversations"]], () => onStarted(null));
  const messages = (conv.data?.messages ?? []).filter((m) => m.role === "user" || m.role === "assistant");
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages.length, pending, draft]);
  const submit = (msg: string) => {
    const m = msg.trim();
    if (!m || busy) return;
    setPending(m);
    setText("");
    setDraft("");
    setLookingUp(false);
    setError(null);
    setBusy(true);
    abort.current = new AbortController();
    streamChat(
      { message: m, conversation_id: cid },
      (e) => {
        if (e.type === "delta") {
          setLookingUp(false);
          setDraft((d) => d + e.text);
        } else if (e.type === "reset") setDraft("");
        else if (e.type === "tool") {
          setDraft("");
          setLookingUp(true);
        }
      },
      abort.current.signal,
    )
      .then(async (done) => {
        qc.invalidateQueries({ queryKey: ["copilot", "conversations"] });
        qc.invalidateQueries({ queryKey: ["copilot", "usage"] });
        // load the saved conversation before the draft goes, so the answer never disappears for a moment
        if (done.conversation_id !== cid) {
          await qc.prefetchQuery({ queryKey: ["copilot", "conversation", done.conversation_id], queryFn: () => loadConversation(done.conversation_id) });
          onStarted(done.conversation_id);
        } else {
          await qc.invalidateQueries({ queryKey: ["copilot", "conversation", cid] });
        }
        setPending(null);
        setDraft("");
      })
      .catch((e: unknown) => {
        if ((e as Error)?.name === "AbortError") return;
        setError(e);
        setPending(null);
        setDraft("");
      })
      .finally(() => {
        setBusy(false);
        setLookingUp(false);
      });
  };
  return (
    <Panel bodyClassName="flex min-h-[60dvh] flex-col p-0">
      <div className="flex-1 overflow-y-auto px-4 py-4">
        {cid && conv.isLoading ? <Spinner /> : null}
        {!cid && !pending ? (
          <div className="mx-auto flex max-w-xl flex-col gap-3 py-6">
            <p className="text-muted">{t("copilot.intro")}</p>
            <div className="flex flex-wrap gap-2">
              {SUGGESTIONS.map((k) => (
                <Button key={k} size="sm" onClick={() => submit(t(`copilot.suggest.${k}`))}>
                  {t(`copilot.suggest.${k}`)}
                </Button>
              ))}
            </div>
            {status && !status.is_ai ? <p className="text-sm text-muted">{t("copilot.ruleBasedNote")}</p> : null}
          </div>
        ) : null}
        <ol className="flex flex-col gap-4">
          {messages.map((m) => (
            <li key={m.id} className={cx("flex flex-col gap-1", m.role === "user" ? "items-end" : "items-start")}>
              <Bubble m={m} onSources={(ids) => setSources(ids)} />
            </li>
          ))}
          {pending ? (
            <>
              <li className="flex flex-col items-end">
                <div className="max-w-[85%] whitespace-pre-wrap rounded-[var(--radius-panel)] bg-ink px-3 py-2 text-paper">{pending}</div>
              </li>
              {draft ? (
                <li className="flex flex-col items-start" aria-live="polite">
                  <div className="max-w-[92%] rounded-[var(--radius-panel)] border border-rule bg-paper px-3 py-2">
                    <RichText text={draft} />
                  </div>
                </li>
              ) : (
                <li className="flex items-center gap-2 text-sm text-muted" aria-live="polite">
                  <Spinner />
                  {lookingUp ? t("copilot.lookingUp") : t("copilot.thinking")}
                </li>
              )}
            </>
          ) : null}
        </ol>
        {error ? (
          <div className="mt-3">
            <ErrorNote error={error} />
          </div>
        ) : null}
        <div ref={end} />
      </div>
      <form
        className="flex items-end gap-2 border-t border-rule p-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit(text);
        }}
      >
        <Textarea
          className="min-h-11 flex-1 resize-none"
          rows={1}
          value={text}
          maxLength={2000}
          placeholder={t("copilot.placeholder")}
          aria-label={t("copilot.placeholder")}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit(text);
            }
          }}
        />
        <Button type="submit" variant="primary" busy={busy} disabled={!text.trim()} aria-label={t("copilot.send")}>
          <Send className="size-4" />
        </Button>
        {cid ? (
          <Button variant="ghost" aria-label={t("copilot.archive")} title={t("copilot.archive")} busy={archive.isPending} onClick={() => archive.mutate(undefined)}>
            <Archive className="size-4" />
          </Button>
        ) : null}
      </form>
      {sources && cid ? <SourcesDialog cid={cid} ids={sources} onClose={() => setSources(null)} /> : null}
    </Panel>
  );
}

function Bubble({ m, onSources }: { m: Message; onSources: (ids: string[]) => void }) {
  const t = useT();
  const tz = useTimezone();
  if (m.role === "user") {
    return <div className="max-w-[85%] whitespace-pre-wrap rounded-[var(--radius-panel)] bg-ink px-3 py-2 text-paper">{m.content}</div>;
  }
  const cites = m.citations ?? [];
  return (
    <div className="max-w-[92%]">
      <div className={cx("rounded-[var(--radius-panel)] border px-3 py-2", m.error ? "border-khata/40 bg-khata-wash" : "border-rule bg-paper")}>
        <RichText text={m.content} />
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{time(m.created_at, tz)}</span>
        <span>{m.is_ai ? (m.model ?? m.provider) : t("copilot.builtIn")}</span>
        {cites.length ? (
          <button type="button" className="inline-flex items-center gap-1 underline underline-offset-2 hover:text-ink" onClick={() => onSources(cites.map((c) => c.tool_call_id))}>
            <Database className="size-3.5" />
            {t("copilot.sources", { n: cites.length })}
          </button>
        ) : null}
      </div>
    </div>
  );
}

/** Minimal formatting for assistant replies: paragraphs, "- " bullet lists and **bold**. Rendered as text nodes only
    (never as HTML), so a reply cannot inject markup. */
function RichText({ text }: { text: string }) {
  const blocks = text.trim().split(/\n{2,}/);
  const inline = (s: string): ReactNode[] =>
    s.split(/(\*\*[^*]+\*\*)/g).map((part, i) => (part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : <Fragment key={i}>{part}</Fragment>));
  return (
    <div className="flex flex-col gap-2 text-[15px] leading-relaxed">
      {blocks.map((b, i) => {
        const lines = b.split("\n");
        if (lines.every((l) => /^\s*([-*•]|\d+[.)])\s+/.test(l))) {
          return (
            <ul key={i} className="list-disc pl-5">
              {lines.map((l, j) => (
                <li key={j}>{inline(l.replace(/^\s*([-*•]|\d+[.)])\s+/, ""))}</li>
              ))}
            </ul>
          );
        }
        return (
          <p key={i} className="whitespace-pre-wrap">
            {inline(b)}
          </p>
        );
      })}
    </div>
  );
}

function SourcesDialog({ cid, ids, onClose }: { cid: string; ids: string[]; onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const q = useQuery({ queryKey: ["copilot", "tool-calls", cid], queryFn: () => get<ToolCall[]>(`/copilot/conversations/${cid}/tool-calls`) });
  const rows = (q.data ?? []).filter((c) => ids.includes(c.id));
  return (
    <Dialog open wide onClose={onClose} title={t("copilot.sourcesTitle")}>
      <p className="mb-3 text-sm text-muted">{t("copilot.sourcesHint")}</p>
      <QueryState q={q}>
        {rows.length ? (
          <div className="flex flex-col gap-4">
            {rows.map((c) => (
              <section key={c.id} className="rounded-[var(--radius-ctl)] border border-rule">
                <header className="flex flex-wrap items-center gap-2 border-b border-rule px-3 py-2 text-sm">
                  <span className="font-medium">{c.tool}</span>
                  <Badge tone={c.status === "ok" ? "good" : "bad"}>{c.status}</Badge>
                  <span className="text-muted">{dateTime(c.created_at, tz)}</span>
                </header>
                <div className="grid gap-2 p-3 text-xs sm:grid-cols-2">
                  <div>
                    <p className="mb-1 font-medium text-muted">{t("copilot.asked")}</p>
                    <pre className="max-h-48 overflow-auto rounded bg-canvas p-2">{JSON.stringify(c.input, null, 2)}</pre>
                  </div>
                  <div>
                    <p className="mb-1 font-medium text-muted">{t("copilot.got")}</p>
                    <pre className="max-h-48 overflow-auto rounded bg-canvas p-2">{JSON.stringify(c.output, null, 2)}</pre>
                  </div>
                </div>
              </section>
            ))}
          </div>
        ) : (
          <Empty title={t("copilot.noSources")} />
        )}
      </QueryState>
    </Dialog>
  );
}
