"use client";

import { useState } from "react";
import { Sparkles } from "lucide-react";
import { Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { Toolbar, usePaged, useSave } from "@/components/kit";
import { RecommendationItem, type Rec } from "@/components/recommendation";
import { Button, PageHeader, Panel, Select, Tabs } from "@/components/ui";
import { post } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { useT } from "@/lib/i18n";

const VIEWS = {
  open: ["new", "accepted"],
  later: ["snoozed"],
  done: ["applied", "resolved"],
  dismissed: ["rejected", "expired"],
} as const;
type View = keyof typeof VIEWS;
const CATEGORIES = ["action", "opportunity", "risk", "data_quality"] as const;

type GenerateOut = { created: number; expired: number; errors: Record<string, string>; data_quality_score: number | null };

export default function RecommendationsPage() {
  const t = useT();
  const { can } = useCan();
  const [view, setView] = useState<View>("open");
  const [category, setCategory] = useState("");
  const [result, setResult] = useState<GenerateOut | null>(null);
  const { q, offset, setOffset, limit } = usePaged<Rec>(["recs", "list"], "/intelligence/recommendations", {
    status: [...VIEWS[view]],
    category: category || undefined,
  }, 20);
  const generate = useSave(() => post<GenerateOut>("/intelligence/recommendations/generate"), [["recs"], ["action-centre"]], (r) => setResult(r as GenerateOut));
  return (
    <>
      <PageHeader
        title={t("recsPage.title")}
        sub={t("recsPage.sub")}
        actions={
          can("recommendations.act") ? (
            <Button variant="primary" busy={generate.isPending} onClick={() => generate.mutate(undefined)}>
              <Sparkles className="size-4" />
              {generate.isPending ? t("recsPage.checking") : t("recsPage.checkNow")}
            </Button>
          ) : null
        }
      />
      {generate.isError ? (
        <div className="mb-4">
          <ErrorNote error={generate.error} />
        </div>
      ) : null}
      {result ? (
        <p className="mb-4 rounded-[var(--radius-ctl)] border border-rule bg-paper px-3 py-2 text-sm">
          {t("recsPage.result", { created: result.created, expired: result.expired })}
          {Object.keys(result.errors).length ? ` ${t("recsPage.partial", { parts: Object.keys(result.errors).join(", ") })}` : ""}
        </p>
      ) : null}
      <Panel>
        <Tabs
          className="-mx-4 -mt-4 mb-4 px-2"
          value={view}
          onChange={setView}
          items={(Object.keys(VIEWS) as View[]).map((k) => ({ key: k, label: t(`recsPage.views.${k}`) }))}
        />
        <Toolbar>
          <Select className="w-auto" value={category} onChange={(e) => setCategory(e.target.value)} aria-label={t("common.category")}>
            <option value="">{t("recsPage.allKinds")}</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {t(`recsPage.categories.${c}`)}
              </option>
            ))}
          </Select>
          {q.data ? <span className="text-sm text-muted">{t("recsPage.count", { n: q.data.total })}</span> : null}
        </Toolbar>
        <QueryState q={q}>
          {q.data?.items.length ? (
            <div className="flex flex-col divide-y divide-rule">
              {q.data.items.map((r) => (
                <div key={r.id} className="py-3 first:pt-0">
                  <RecommendationItem rec={r} />
                </div>
              ))}
            </div>
          ) : (
            <Empty title={t(`recsPage.empty.${view}`)}>{view === "open" ? t("recsPage.emptyHint") : null}</Empty>
          )}
          <Pager total={q.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
        </QueryState>
        <p className="mt-4 text-sm text-muted">{t("recsPage.note")}</p>
      </Panel>
    </>
  );
}
