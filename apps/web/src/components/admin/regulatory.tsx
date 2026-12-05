"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Empty, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, nn, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, Panel, Textarea } from "@/components/ui";
import { get, post } from "@/lib/api";
import { date, shiftDate, todayIn } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { Json, useStaff } from "./common";

type Param = {
  id: string;
  key: string;
  jurisdiction: string;
  value: Record<string, unknown>;
  effective_from: string;
  effective_to: string | null;
  source_url: string;
  verified_on: string;
  rule_version: string;
  notes: string | null;
};

/** Regulatory figures (thresholds, formats) are versioned data with a source, never constants in code. */
export function RegulatorySection() {
  const t = useT();
  const { isSuper } = useStaff();
  const list = useQuery({ queryKey: ["admin", "regulatory"], queryFn: () => get<Param[]>("/admin/regulatory-parameters") });
  const [open, setOpen] = useState<Param | "new" | null>(null);
  const groups = useMemo(() => {
    const m = new Map<string, Param[]>();
    for (const p of list.data ?? []) m.set(`${p.key}|${p.jurisdiction}`, [...(m.get(`${p.key}|${p.jurisdiction}`) ?? []), p]);
    return [...m.values()];
  }, [list.data]);
  return (
    <Panel
      title={t("admin.reg.title")}
      actions={
        isSuper ? (
          <Button size="sm" onClick={() => setOpen("new")}>
            <Plus className="size-4" />
            {t("admin.reg.add")}
          </Button>
        ) : null
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("admin.reg.sub")}</p>
      <QueryState q={list}>
        {groups.length ? (
          <ul className="flex flex-col gap-5">
            {groups.map((versions) => {
              const cur = versions.find((v) => v.effective_to === null) ?? versions[0];
              return (
                <li key={cur.id} className="border-t border-rule pt-4 first:border-0 first:pt-0">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <h3 className="font-semibold tnum">
                      {cur.key} <span className="font-normal text-muted">{cur.jurisdiction}</span>
                    </h3>
                    {isSuper ? (
                      <Button size="sm" variant="ghost" onClick={() => setOpen(cur)}>
                        {t("admin.reg.newVersion")}
                      </Button>
                    ) : null}
                  </div>
                  <ol className="mt-2 flex flex-col gap-3">
                    {versions.map((v) => (
                      <li key={v.id} className="text-sm">
                        <p>
                          {v.effective_to === null ? <Badge tone="good">{t("admin.reg.current")}</Badge> : <Badge>{t("admin.reg.past")}</Badge>}{" "}
                          {v.effective_to ? t("admin.reg.between", { from: date(v.effective_from), to: date(v.effective_to) }) : t("admin.reg.since", { from: date(v.effective_from) })} ·{" "}
                          {v.rule_version}
                        </p>
                        <p className="text-muted">
                          <a href={v.source_url} target="_blank" rel="noreferrer" className="underline underline-offset-2">
                            {t("admin.reg.source")}
                          </a>{" "}
                          · {t("admin.reg.verified", { date: date(v.verified_on) })}
                        </p>
                        {v.notes ? <p className="mt-1 max-w-prose text-muted">{v.notes}</p> : null}
                        <div className="mt-1">
                          <Json value={v.value} />
                        </div>
                      </li>
                    ))}
                  </ol>
                </li>
              );
            })}
          </ul>
        ) : (
          <Empty title={t("admin.reg.none")} />
        )}
      </QueryState>
      {open ? <VersionForm base={open === "new" ? undefined : open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function parseObject(s: string): Record<string, unknown> | null {
  try {
    const v: unknown = JSON.parse(s);
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function VersionForm({ base, onClose }: { base?: Param; onClose: () => void }) {
  const t = useT();
  const today = todayIn();
  const [f, setF] = useState({
    key: base?.key ?? "",
    jurisdiction: base?.jurisdiction ?? "IN",
    value: base ? JSON.stringify(base.value, null, 2) : "{\n  \n}",
    effective_from: base && base.effective_from >= today ? shiftDate(base.effective_from, 1) : today,
    source_url: "",
    verified_on: today,
    rule_version: "",
    notes: "",
  });
  const set = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });
  const value = parseObject(f.value);
  const save = useSave(() => post("/admin/regulatory-parameters", nn({ ...f, value, notes: f.notes.trim() })), [["admin", "regulatory"]], onClose);
  const valid = /^[a-z0-9_.]{3,80}$/.test(f.key) && !!value && /^https:\/\/\S+$/.test(f.source_url) && !!f.rule_version.trim() && !!f.effective_from && !!f.verified_on;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={base ? t("admin.reg.newVersionOf", { key: base.key }) : t("admin.reg.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {base ? <p className="max-w-prose text-sm text-muted">{t("admin.reg.versionHint", { from: date(base.effective_from) })}</p> : null}
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("admin.reg.key")} hint={t("admin.reg.keyHint")} required>
            {(id) => <Input id={id} className="tnum" maxLength={80} disabled={!!base} value={f.key} onChange={(e) => set("key", e.target.value.toLowerCase().replace(/[^a-z0-9_.]/g, ""))} />}
          </Field>
          <Field label={t("admin.reg.jurisdiction")} hint={t("admin.reg.jurisdictionHint")}>
            {(id) => <Input id={id} maxLength={40} disabled={!!base} value={f.jurisdiction} onChange={(e) => set("jurisdiction", e.target.value)} />}
          </Field>
          <Field label={t("admin.reg.effectiveFrom")} required>
            {(id) => <Input id={id} type="date" value={f.effective_from} onChange={(e) => set("effective_from", e.target.value)} />}
          </Field>
          <Field label={t("admin.reg.verifiedOn")} required>
            {(id) => <Input id={id} type="date" max={today} value={f.verified_on} onChange={(e) => set("verified_on", e.target.value)} />}
          </Field>
          <Field label={t("admin.reg.sourceUrl")} hint={t("admin.reg.sourceHint")} required>
            {(id) => <Input id={id} type="url" maxLength={500} placeholder="https://" value={f.source_url} onChange={(e) => set("source_url", e.target.value.trim())} />}
          </Field>
          <Field label={t("admin.reg.ruleVersion")} hint={t("admin.reg.ruleVersionHint")} required>
            {(id) => <Input id={id} maxLength={40} value={f.rule_version} onChange={(e) => set("rule_version", e.target.value)} />}
          </Field>
        </FormGrid>
        <Field label={t("admin.reg.value")} hint={value ? t("admin.reg.valueHint") : t("admin.reg.valueBad")} required>
          {(id) => <Textarea id={id} className="tnum min-h-40 text-sm" spellCheck={false} value={f.value} onChange={(e) => set("value", e.target.value)} aria-invalid={!value} />}
        </Field>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} maxLength={2000} value={f.notes} onChange={(e) => set("notes", e.target.value)} />}</Field>
      </div>
    </Dialog>
  );
}
