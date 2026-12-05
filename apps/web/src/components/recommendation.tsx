"use client";

/* One recommendation: what, why (explanation, evidence, assumptions), how sure, what it would change, and the owner's
   decision. Applying only ever happens on an explicit click and creates drafts (purchase orders, promotions) or a
   price change, as the API describes. */

import Link from "next/link";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, Clock, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { post } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { dateTime, money, number as fmtNumber } from "@/lib/format";
import { useT, type T } from "@/lib/i18n";
import { ErrorNote } from "./data";
import { Badge, Button, cx } from "./ui";

export type Rec = {
  id: string;
  store_id: string | null;
  kind: string;
  category: string;
  source: string;
  title: string;
  explanation: string;
  evidence: Record<string, unknown>;
  assumptions: string[];
  impact: Record<string, unknown>;
  proposal: Record<string, unknown>;
  severity: "info" | "warning" | "critical";
  priority: number;
  confidence: "low" | "medium" | "high";
  status: string;
  entity_type: string | null;
  entity_id: string | null;
  valid_until: string | null;
  snoozed_until: string | null;
  applied_ref: Record<string, unknown>;
  outcome: Record<string, unknown>;
  data_source: string;
  created_at: string;
  acted_at: string | null;
  can_apply: boolean;
};

const MONEY_HINT = /(cost|price|profit|sales|revenue|value|amount|margin|contribution|discount|spend|saving|loss)/;

export function fieldLabel(t: T, key: string): string {
  const k = `fields.${key}`;
  const s = t(k);
  return s === k ? key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()) : s;
}

function fmtValue(key: string, v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "boolean") return v ? "✓" : "✗";
  if (typeof v === "number" || (typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v))) {
    if (/pct|percent/.test(key)) return `${fmtNumber(v as string)}%`;
    if (MONEY_HINT.test(key) && !/pairs|orders|count|days/.test(key)) return money(v as string, true);
    return fmtNumber(v as string);
  }
  return String(v);
}

/** Key figures and small tables from a free-form object (impact, evidence). */
export function Facts({ data, skip = [] }: { data: Record<string, unknown>; skip?: string[] }) {
  const t = useT();
  const entries = Object.entries(data).filter(([k, v]) => !skip.includes(k) && !k.endsWith("_id") && v !== null && v !== "");
  const scalars = entries.filter(([, v]) => typeof v !== "object");
  const tables = entries.filter(([, v]) => Array.isArray(v) && v.length && typeof v[0] === "object") as [string, Record<string, unknown>[]][];
  if (!scalars.length && !tables.length) return null;
  return (
    <div className="flex flex-col gap-3">
      {scalars.length ? (
        <dl className="grid grid-cols-[repeat(auto-fill,minmax(160px,1fr))] gap-x-4 gap-y-2">
          {scalars.map(([k, v]) => (
            <div key={k}>
              <dt className="text-sm text-muted">{fieldLabel(t, k)}</dt>
              <dd className="tnum font-medium">{fmtValue(k, v)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {tables.map(([k, rows]) => {
        const cols = Object.keys(rows[0]).filter((c) => !c.endsWith("_id") && c !== "explanation" && typeof rows[0][c] !== "object");
        return (
          <div key={k} className="overflow-x-auto">
            <p className="mb-1 text-sm text-muted">{fieldLabel(t, k)}</p>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-rule text-left text-muted">
                  {cols.map((c) => (
                    <th key={c} className="py-1 pr-3 font-medium">
                      {fieldLabel(t, c)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i} className="border-b border-rule/60 align-top">
                    {cols.map((c) => (
                      <td key={c} className="tnum py-1 pr-3">
                        {fmtValue(c, r[c])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {rows.some((r) => Array.isArray(r.explanation)) ? (
              <ul className="mt-2 list-disc pl-5 text-sm text-ink-soft">
                {rows.flatMap((r, i) =>
                  ((r.explanation as string[]) ?? []).map((e, j) => <li key={`${i}-${j}`}>{e}</li>),
                )}
              </ul>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

const SEV_TONE = { info: "info", warning: "warn", critical: "bad" } as const;

/** `compact` (Action centre): no routine badges, shorter text, the same decisions. */
export function RecommendationItem({ rec, defaultOpen = false, compact }: { rec: Rec; defaultOpen?: boolean; compact?: boolean }) {
  const t = useT();
  const { can } = useCan();
  const qc = useQueryClient();
  const [open, setOpen] = useState(defaultOpen);
  const [done, setDone] = useState<string | null>(null);
  const act = useMutation({
    mutationFn: (v: { action: string; body?: Record<string, unknown> }) =>
      post<Rec>(`/intelligence/recommendations/${rec.id}/${v.action}`, v.body ?? {}),
    onSuccess: (r, v) => {
      setDone(v.action);
      qc.invalidateQueries({ queryKey: ["recs"] });
      qc.invalidateQueries({ queryKey: ["action-centre"] });
      qc.setQueryData(["rec", rec.id], r);
    },
  });
  const isOpen = ["new", "viewed", "accepted"].includes(rec.status) && !done;
  const mayAct = can("recommendations.act");
  const applied = (act.data?.applied_ref ?? rec.applied_ref) as Record<string, string>;

  return (
    <article className="py-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex flex-wrap items-center gap-1.5">
            {!compact || rec.severity !== "info" ? <Badge tone={SEV_TONE[rec.severity]}>{t(`recs.severity.${rec.severity}`)}</Badge> : null}
            {compact ? null : <Badge>{t(`recs.kind.${rec.kind}`)}</Badge>}
            <span className="text-sm text-muted">{t("recs.confidence", { level: t(`recs.level.${rec.confidence}`) })}</span>
            {rec.data_source === "synthetic" && !compact ? <Badge tone="accent">{t("recs.synthetic")}</Badge> : null}
            {!isOpen ? <Badge tone={rec.status === "applied" || done === "apply" ? "good" : "neutral"}>{t(`recs.status.${done ? doneStatus(done) : rec.status}`)}</Badge> : null}
          </div>
          <h3 className="font-heading text-[17px] leading-snug">{rec.title}</h3>
          <p className={cx("mt-1 max-w-[75ch] text-ink-soft", compact && !open && "line-clamp-2")}>{rec.explanation}</p>
        </div>
      </div>

      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="mt-2 inline-flex items-center gap-1 text-sm font-medium text-ink hover:underline"
      >
        <ChevronDown className={cx("size-4 transition-transform", open && "rotate-180")} />
        {open ? t("recs.hideWhy") : t("recs.showWhy")}
      </button>

      {open ? (
        <div className="mt-3 flex flex-col gap-4 rounded-[var(--radius-ctl)] bg-canvas p-3">
          {Object.keys(rec.impact).length ? (
            <section>
              <h4 className="mb-1.5 text-sm font-semibold">
                {t("recs.impact")}
                {rec.impact.is_estimate ? <span className="font-normal text-muted"> · {t("recs.estimate")}</span> : null}
              </h4>
              <Facts data={rec.impact} skip={["is_estimate"]} />
            </section>
          ) : null}
          {Object.keys(rec.evidence).length ? (
            <section>
              <h4 className="mb-1.5 text-sm font-semibold">{t("recs.evidence")}</h4>
              <Facts data={rec.evidence} />
            </section>
          ) : null}
          {rec.assumptions.length ? (
            <section>
              <h4 className="mb-1.5 text-sm font-semibold">{t("recs.assumptions")}</h4>
              <ul className="list-disc pl-5 text-sm text-ink-soft">
                {rec.assumptions.map((a) => (
                  <li key={a}>{a}</li>
                ))}
              </ul>
            </section>
          ) : null}
          <p className="text-xs text-muted">
            {t("recs.generated", { when: dateTime(rec.created_at), source: rec.source })}
            {rec.valid_until ? ` · ${t("recs.validUntil", { when: dateTime(rec.valid_until) })}` : ""}
          </p>
        </div>
      ) : null}

      {applied && Object.keys(applied).length ? (
        <p className="mt-2 text-sm text-leaf">
          {applied.po_number ? (
            <Link href="/purchases" className="underline">
              {t("recs.appliedPo", { number: applied.po_number })}
            </Link>
          ) : applied.new_price ? (
            t("recs.appliedPrice", { old: money(applied.old_price, true), new: money(applied.new_price, true) })
          ) : applied.promotion_id ? (
            t("recs.appliedPromo")
          ) : null}
        </p>
      ) : null}

      {act.isError ? (
        <div className="mt-2">
          <ErrorNote error={act.error} />
        </div>
      ) : null}

      {isOpen && mayAct ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {rec.can_apply ? (
            <Button
              size="sm"
              variant="primary"
              busy={act.isPending && act.variables?.action === "apply"}
              onClick={() => {
                if (window.confirm(t(`recs.confirmApply.${applyKind(rec.kind)}`))) act.mutate({ action: "apply" });
              }}
            >
              <Check className="size-4" />
              {t(`recs.apply.${applyKind(rec.kind)}`)}
            </Button>
          ) : rec.status !== "accepted" ? (
            <Button size="sm" variant="primary" busy={act.isPending && act.variables?.action === "accept"} onClick={() => act.mutate({ action: "accept" })}>
              <Check className="size-4" />
              {t("recs.accept")}
            </Button>
          ) : null}
          {rec.status !== "accepted" ? (
            <Button
              size="sm"
              variant={compact ? "ghost" : "secondary"}
              busy={act.isPending && act.variables?.action === "snooze"}
              onClick={() => act.mutate({ action: "snooze", body: { snooze_days: 7 } })}
            >
              <Clock className="size-4" />
              {compact ? t("recs.later") : t("recs.snooze")}
            </Button>
          ) : (
            <Button size="sm" busy={act.isPending && act.variables?.action === "resolve"} onClick={() => act.mutate({ action: "resolve" })}>
              <Check className="size-4" />
              {t("recs.resolve")}
            </Button>
          )}
          <Button size="sm" variant="ghost" busy={act.isPending && act.variables?.action === "reject"} onClick={() => act.mutate({ action: "reject", body: { reason: "not_relevant" } })}>
            <X className="size-4" />
            {t("recs.reject")}
          </Button>
        </div>
      ) : null}

      {!isOpen && mayAct && !rec.outcome?.feedback ? <Feedback id={rec.id} /> : null}
    </article>
  );
}

function applyKind(kind: string): "po" | "price" | "promo" | "other" {
  if (kind === "reorder") return "po";
  if (kind === "price_change") return "price";
  if (["bundle", "clearance", "happy_hour"].includes(kind)) return "promo";
  return "other";
}

function doneStatus(action: string): string {
  return { apply: "applied", accept: "accepted", reject: "rejected", snooze: "snoozed", resolve: "resolved" }[action] ?? action;
}

function Feedback({ id }: { id: string }) {
  const t = useT();
  const [sent, setSent] = useState<boolean | null>(null);
  const m = useMutation({
    mutationFn: (useful: boolean) => post(`/intelligence/recommendations/${id}/feedback`, { useful }),
    onSuccess: (_d, useful) => setSent(useful),
  });
  if (sent !== null) return <p className="mt-2 text-sm text-muted">{t("recs.thanks")}</p>;
  return (
    <div className="mt-2 flex items-center gap-2 text-sm text-muted">
      {t("recs.wasUseful")}
      <Button size="sm" variant="ghost" onClick={() => m.mutate(true)} aria-label={t("common.yes")}>
        <ThumbsUp className="size-4" />
      </Button>
      <Button size="sm" variant="ghost" onClick={() => m.mutate(false)} aria-label={t("common.no")}>
        <ThumbsDown className="size-4" />
      </Button>
    </div>
  );
}
