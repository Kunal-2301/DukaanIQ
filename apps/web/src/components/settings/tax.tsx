"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Plus } from "lucide-react";
import { DataTable, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, decimalInput, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { get, post, put } from "@/lib/api";
import { useCan, useTimezone } from "@/lib/auth";
import { date, dateTime, todayIn } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type TaxConfig = {
  gst_status: "unregistered" | "regular" | "composition" | "unknown";
  gstin: string | null;
  legal_name: string | null;
  registration_state_code: string | null;
  composition_category: string | null;
  prices_include_tax: boolean;
  round_off_bills: boolean;
  verification_status: string;
  verified_at: string | null;
  effective_from: string;
  notes: string | null;
  document_type: string;
  document_title: string;
  guidance: string[];
};
type Rate = {
  id: string;
  code: string;
  name: string;
  rate_pct: string;
  cess_pct: string;
  effective_from: string;
  effective_to: string | null;
  platform: boolean;
  source_url: string | null;
  verified_on: string | null;
  notes: string | null;
};
type HistoryRow = { snapshot: Partial<TaxConfig>; changed_by: string | null; created_at: string };

const STATUSES = ["regular", "composition", "unregistered", "unknown"] as const;
const GSTIN = /^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
const pctText = (v: string) => `${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 3 })}%`;

export function TaxSection() {
  const { can } = useCan();
  const config = useQuery({ queryKey: ["tax-config"], queryFn: () => get<TaxConfig>("/tax/config") });
  return (
    <>
      <QueryState q={config}>{config.data ? <ConfigForm key={config.data.effective_from + config.data.gst_status} cfg={config.data} /> : null}</QueryState>
      <Rates />
      {can("tax.configure") ? <History /> : null}
    </>
  );
}

function ConfigForm({ cfg }: { cfg: TaxConfig }) {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const edit = can("tax.configure");
  const initial = {
    gst_status: cfg.gst_status,
    gstin: cfg.gstin ?? "",
    legal_name: cfg.legal_name ?? "",
    composition_category: cfg.composition_category ?? "",
    prices_include_tax: cfg.prices_include_tax,
    round_off_bills: cfg.round_off_bills,
    effective_from: todayIn(tz),
    notes: cfg.notes ?? "",
  };
  const [f, setF] = useState(initial);
  const dirty = JSON.stringify({ ...f, effective_from: "" }) !== JSON.stringify({ ...initial, effective_from: "" });
  const registered = f.gst_status === "regular" || f.gst_status === "composition";
  const valid =
    (!registered || GSTIN.test(f.gstin)) && (f.gst_status !== "unregistered" || !f.gstin) && (f.gst_status !== "composition" || !!f.composition_category);
  // a new registration (status, GSTIN or scheme) starts on a date and is self-declared until verified
  const registration = f.gst_status !== initial.gst_status || f.gstin !== initial.gstin || f.composition_category !== initial.composition_category;
  const save = useSave(
    () =>
      put<TaxConfig>("/tax/config", {
        ...(registration
          ? {
              gst_status: f.gst_status,
              gstin: registered ? f.gstin : null,
              composition_category: f.gst_status === "composition" ? f.composition_category : null,
              effective_from: f.effective_from,
            }
          : {}),
        legal_name: f.legal_name.trim() || null,
        prices_include_tax: f.prices_include_tax,
        round_off_bills: f.round_off_bills,
        notes: f.notes.trim() || null,
      }),
    [["tax-config"], ["tax-history"]],
  );
  return (
    <Panel
      title={t("settings.tax.title")}
      actions={
        <Badge tone={cfg.verification_status === "verified" ? "good" : "warn"}>{labelFor(t, "settings.tax.verification", cfg.verification_status)}</Badge>
      }
    >
      <div className="mb-4 rounded-[var(--radius-ctl)] border border-rule bg-canvas px-3 py-2 text-sm">
        <p>
          {t("settings.tax.billsAre")} <strong>{cfg.document_title}</strong>
          {cfg.gstin ? <span className="tnum"> · GSTIN {cfg.gstin}</span> : null}
          <span className="text-muted"> · {t("settings.tax.since", { date: date(cfg.effective_from, tz) })}</span>
        </p>
        {cfg.guidance.length ? (
          <ul className="mt-1 list-disc pl-5 text-muted">
            {cfg.guidance.map((g) => (
              <li key={g}>{g}</li>
            ))}
          </ul>
        ) : null}
      </div>
      <fieldset disabled={!edit} className="flex flex-col gap-4">
        <div role="radiogroup" aria-label={t("onboarding.gst")} className="grid gap-2 sm:grid-cols-2">
          {STATUSES.map((s) => (
            <label
              key={s}
              className={`flex cursor-pointer gap-2 rounded-[var(--radius-ctl)] border p-3 ${f.gst_status === s ? "border-ink bg-paper" : "border-rule"}`}
            >
              <input type="radio" name="gst_status" className="mt-1 accent-ink" checked={f.gst_status === s} onChange={() => setF({ ...f, gst_status: s })} />
              <span>
                <span className="block font-medium">{t(`gst.${s}`)}</span>
                <span className="block text-sm text-muted">{t(`gst.${s}Hint`)}</span>
              </span>
            </label>
          ))}
        </div>
        <FormGrid>
          {registered ? (
            <Field label="GSTIN" required hint={t("onboarding.gstinHint")} error={f.gstin && !GSTIN.test(f.gstin) ? t("settings.tax.gstinInvalid") : undefined}>
              {(id) => <Input id={id} maxLength={15} className="tnum" value={f.gstin} onChange={(e) => setF({ ...f, gstin: e.target.value.toUpperCase().replace(/\s/g, "") })} />}
            </Field>
          ) : null}
          {f.gst_status === "composition" ? (
            <Field label={t("settings.tax.compositionCategory")} required>
              {(id) => (
                <Select id={id} value={f.composition_category} onChange={(e) => setF({ ...f, composition_category: e.target.value })}>
                  <option value="">{t("common.choose")}</option>
                  {["trader", "manufacturer", "restaurant"].map((c) => (
                    <option key={c} value={c}>
                      {t(`settings.tax.compositionKinds.${c}`)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
          <Field label={t("settings.tax.legalName")} hint={t("settings.tax.legalNameHint")}>
            {(id) => <Input id={id} value={f.legal_name} onChange={(e) => setF({ ...f, legal_name: e.target.value })} />}
          </Field>
          {registration ? (
            <Field label={t("settings.tax.effectiveFrom")} hint={t("settings.tax.effectiveFromHint")}>
              {(id) => <Input id={id} type="date" value={f.effective_from} onChange={(e) => e.target.value && setF({ ...f, effective_from: e.target.value })} />}
            </Field>
          ) : null}
        </FormGrid>
        <div className="flex flex-col gap-2">
          <Check label={t("settings.tax.pricesIncludeTax")} checked={f.prices_include_tax} onChange={(v) => setF({ ...f, prices_include_tax: v })} />
          <p className="ml-6 -mt-1 text-sm text-muted">{t("settings.tax.pricesIncludeTaxHint")}</p>
          <Check label={t("settings.tax.roundOff")} checked={f.round_off_bills} onChange={(v) => setF({ ...f, round_off_bills: v })} />
        </div>
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}</Field>
      </fieldset>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      {edit ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button variant="primary" busy={save.isPending} disabled={!dirty || !valid} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
          {save.isSuccess && !dirty ? <span className="text-sm text-leaf">{t("common.saved")}</span> : null}
          <span className="text-sm text-muted">{t("settings.tax.selfDeclared")}</span>
        </div>
      ) : (
        <p className="mt-4 text-sm text-muted">{t("settings.readOnly")}</p>
      )}
    </Panel>
  );
}

function Rates() {
  const t = useT();
  const tz = useTimezone();
  const { can } = useCan();
  const rates = useQuery({ queryKey: ["tax-rates"], queryFn: () => get<Rate[]>("/tax/rates") });
  const [adding, setAdding] = useState(false);
  return (
    <Panel
      title={t("settings.tax.rates")}
      actions={
        can("tax.configure") ? (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            {t("settings.tax.addRate")}
          </Button>
        ) : null
      }
    >
      <QueryState q={rates}>
        <DataTable
          rows={rates.data ?? []}
          rowKey={(r) => r.id}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (r) => (
                <div>
                  <p className="font-medium">{r.name}</p>
                  <p className="text-sm text-muted tnum">{r.code}</p>
                </div>
              ),
            },
            { key: "r", header: "GST", align: "right", cell: (r) => <span className="tnum">{pctText(r.rate_pct)}</span> },
            { key: "c", header: t("settings.tax.cess"), align: "right", hideBelow: "sm", cell: (r) => <span className="tnum">{Number(r.cess_pct) ? pctText(r.cess_pct) : "—"}</span> },
            { key: "f", header: t("settings.tax.from"), hideBelow: "md", cell: (r) => date(r.effective_from, tz) },
            {
              key: "s",
              header: t("settings.tax.source"),
              cell: (r) => (
                <div className="text-sm">
                  {r.platform ? <Badge>{t("settings.tax.platformRate")}</Badge> : <Badge tone="info">{t("settings.tax.ownRate")}</Badge>}
                  {r.source_url ? (
                    <a href={r.source_url} target="_blank" rel="noreferrer" className="ml-2 inline-flex items-center gap-1 underline underline-offset-2">
                      {t("settings.tax.sourceLink")}
                      <ExternalLink className="size-3" />
                    </a>
                  ) : null}
                  <p className="mt-0.5 text-muted">{r.verified_on ? t("settings.tax.verifiedOn", { date: date(r.verified_on, tz) }) : t("settings.tax.notVerified")}</p>
                </div>
              ),
            },
          ]}
        />
      </QueryState>
      <p className="mt-3 text-sm text-muted">{t("settings.tax.ratesNote")}</p>
      {adding ? <RateForm onClose={() => setAdding(false)} /> : null}
    </Panel>
  );
}

function RateForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const tz = useTimezone();
  const [f, setF] = useState({ code: "", name: "", rate_pct: "", cess_pct: "0", effective_from: todayIn(tz), notes: "" });
  const save = useSave(() => post("/tax/rates", { ...f, notes: f.notes.trim() || null }), [["tax-rates"]], onClose);
  const valid = /^[A-Z0-9_]{2,30}$/.test(f.code) && f.name.trim() && f.rate_pct !== "" && Number(f.rate_pct) <= 100;
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("settings.tax.addRate")}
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
        <p className="text-sm text-muted">{t("settings.tax.addRateSub")}</p>
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("settings.tax.code")} required hint={t("settings.tax.codeHint")}>
            {(id) => <Input id={id} maxLength={30} value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "") })} />}
          </Field>
          <Field label={t("common.name")} required>
            {(id) => <Input id={id} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />}
          </Field>
          <Field label={t("settings.tax.ratePct")} required>
            {(id) => <Input id={id} inputMode="decimal" value={f.rate_pct} onChange={(e) => setF({ ...f, rate_pct: decimalInput(e.target.value) })} />}
          </Field>
          <Field label={t("settings.tax.cessPct")}>
            {(id) => <Input id={id} inputMode="decimal" value={f.cess_pct} onChange={(e) => setF({ ...f, cess_pct: decimalInput(e.target.value) || "0" })} />}
          </Field>
          <Field label={t("settings.tax.from")}>
            {(id) => <Input id={id} type="date" value={f.effective_from} onChange={(e) => e.target.value && setF({ ...f, effective_from: e.target.value })} />}
          </Field>
        </FormGrid>
        <Field label={t("common.notes")} hint={t("settings.tax.rateNotesHint")}>
          {(id) => <Textarea id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}
        </Field>
      </div>
    </Dialog>
  );
}

function History() {
  const t = useT();
  const tz = useTimezone();
  const history = useQuery({ queryKey: ["tax-history"], queryFn: () => get<HistoryRow[]>("/tax/history") });
  if (!history.data?.length) return null;
  return (
    <Panel title={t("settings.tax.history")}>
      <ul className="flex flex-col divide-y divide-rule text-sm">
        {history.data.map((h) => (
          <li key={h.created_at} className="flex flex-wrap justify-between gap-2 py-2 first:pt-0 last:pb-0">
            <span>
              {h.snapshot.gst_status ? t(`gst.${h.snapshot.gst_status}`) : "—"}
              {h.snapshot.gstin ? <span className="tnum text-muted"> · {h.snapshot.gstin}</span> : null}
              {h.snapshot.effective_from ? <span className="text-muted"> · {t("settings.tax.since", { date: date(h.snapshot.effective_from, tz) })}</span> : null}
            </span>
            <span className="text-muted">{t("settings.tax.replacedOn", { date: dateTime(h.created_at, tz) })}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
