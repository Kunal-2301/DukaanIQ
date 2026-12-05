"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { ErrorNote, QueryState } from "@/components/data";
import { FormGrid, nn, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Textarea } from "@/components/ui";
import { get, post, put } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { date } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";

type Link = { label: string; url: string; verified_on?: string };
type ItemRecord = {
  store_id: string | null;
  store_name?: string;
  status: string;
  reference_number?: string | null;
  issuing_authority?: string | null;
  issued_on?: string | null;
  valid_until?: string | null;
  applicability_note?: string | null;
  notes?: string | null;
};
type Requirement = {
  id: string;
  code: string;
  category: string;
  title: string;
  guidance: string | null;
  per_store: boolean;
  tracks_expiry: boolean;
  links: Link[];
  source_url: string | null;
  verified_on: string | null;
  custom: boolean;
  records?: ItemRecord[];
};
type Food = {
  store_id: string;
  store_name: string;
  recorded: boolean;
  status: string;
  licence_kind?: string;
  number?: string | null;
  issued_on?: string | null;
  valid_until?: string | null;
  kind_of_business?: string | null;
  premises_address?: string | null;
  application_reference?: string | null;
  status_note?: string | null;
  print_on_bills?: boolean;
};
type Alert = { id: string; store_id: string | null; kind: string; severity: string; title: string; message: string; due_on: string | null; status: string };
type Overview = {
  settings: { food_business: boolean; food_business_source: string; reminder_days: number };
  fssai: { applicable_by_settings: boolean; records: Food[]; guidance: { summary: string; links: Link[]; disclaimer: string } };
  checklist: Requirement[];
  alerts: Alert[];
  disclaimer: string;
};

const ITEM_TONE: Record<string, "good" | "warn" | "bad" | "neutral" | "info"> = {
  recorded: "good",
  in_progress: "info",
  not_started: "warn",
  needs_verification: "warn",
  not_applicable: "neutral",
  pending: "info",
  not_provided: "warn",
  deemed_category: "neutral",
};

export default function CompliancePage() {
  const t = useT();
  const { can } = useCan();
  const q = useQuery({ queryKey: ["compliance"], queryFn: () => get<Overview>("/compliance/overview") });
  const [food, setFood] = useState<Food | null>(null);
  const [item, setItem] = useState<{ req: Requirement; rec: ItemRecord } | null>(null);
  const [settings, setSettings] = useState(false);
  const ack = useSave((id: string) => post(`/compliance/alerts/${id}/acknowledge`), [["compliance"]]);
  const o = q.data;
  const manage = can("compliance.manage");
  return (
    <>
      <PageHeader
        title={t("compliance.title")}
        sub={t("compliance.sub")}
        actions={manage ? <Button onClick={() => setSettings(true)}>{t("compliance.settings")}</Button> : null}
      />
      <QueryState q={q}>
        {o ? (
          <div className="flex flex-col gap-4">
            <p className="rounded-[var(--radius-ctl)] border border-rule bg-paper px-3 py-2 text-sm text-muted">{o.disclaimer}</p>
            {o.alerts.filter((a) => a.status === "open").length ? (
              <Panel title={t("compliance.alerts")}>
                <ul className="flex flex-col divide-y divide-rule">
                  {o.alerts
                    .filter((a) => a.status === "open")
                    .map((a) => (
                      <li key={a.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
                        <div className="min-w-0 flex-1">
                          <p className="font-medium">
                            <Badge className="mr-2" tone={a.severity === "critical" ? "bad" : "warn"}>
                              {t(`compliance.severity.${a.severity}`)}
                            </Badge>
                            {a.title}
                          </p>
                          <p className="text-sm text-muted">
                            {a.message}
                            {a.due_on ? ` ${t("compliance.due", { date: date(a.due_on) })}` : ""}
                          </p>
                        </div>
                        <Button size="sm" variant="ghost" busy={ack.isPending && ack.variables === a.id} onClick={() => ack.mutate(a.id)}>
                          {t("compliance.acknowledge")}
                        </Button>
                      </li>
                    ))}
                </ul>
              </Panel>
            ) : null}
            {o.settings.food_business ? (
              <Panel title={t("compliance.fssai")}>
                <p className="mb-3 max-w-[75ch] text-sm text-muted">{o.fssai.guidance.summary}</p>
                <ul className="flex flex-col gap-2">
                  {o.fssai.records.map((r) => (
                    <li key={r.store_id} className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-ctl)] border border-rule px-3 py-2">
                      <div className="min-w-0">
                        <p className="font-medium">{r.store_name}</p>
                        <p className="text-sm text-muted">
                          <Badge className="mr-2" tone={ITEM_TONE[r.status] ?? "neutral"}>
                            {t(`compliance.foodStatus.${r.status}`)}
                          </Badge>
                          {r.number ? `${t(`compliance.licenceKind.${r.licence_kind ?? "unknown"}`)} ${r.number}` : ""}
                          {r.valid_until ? `, ${t("compliance.validUntil", { date: date(r.valid_until) })}` : ""}
                          {r.number && r.print_on_bills ? `, ${t("compliance.onBills")}` : ""}
                        </p>
                      </div>
                      {manage ? (
                        <Button size="sm" onClick={() => setFood(r)}>
                          {r.recorded ? t("common.edit") : t("compliance.addDetails")}
                        </Button>
                      ) : null}
                    </li>
                  ))}
                </ul>
                <Links links={o.fssai.guidance.links} />
              </Panel>
            ) : null}
            <Panel title={t("compliance.checklist")}>
              <ul className="flex flex-col divide-y divide-rule">
                {o.checklist.map((req) => (
                  <li key={req.id} className="py-3 first:pt-0 last:pb-0">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <p className="font-medium">{req.title}</p>
                      <span className="text-sm text-muted">{labelFor(t, "compliance.categories", req.category)}</span>
                    </div>
                    {req.guidance ? (
                      <details className="mt-1 text-sm">
                        <summary className="cursor-pointer text-muted">{t("compliance.whatToDo")}</summary>
                        <p className="mt-1 max-w-[75ch] whitespace-pre-line">{req.guidance}</p>
                        <Links links={req.links} />
                        {req.source_url ? (
                          <p className="mt-1 text-muted">
                            {t("compliance.source")}{" "}
                            <a href={req.source_url} target="_blank" rel="noreferrer" className="underline">
                              {new URL(req.source_url).hostname}
                            </a>
                            {req.verified_on ? `, ${t("compliance.checkedOn", { date: date(req.verified_on) })}` : ""}
                          </p>
                        ) : null}
                      </details>
                    ) : null}
                    <ul className="mt-2 flex flex-wrap gap-2">
                      {(req.records ?? []).map((r) => (
                        <li key={r.store_id ?? "org"}>
                          <button
                            type="button"
                            disabled={!manage}
                            onClick={() => setItem({ req, rec: r })}
                            className="inline-flex items-center gap-2 rounded-[var(--radius-ctl)] border border-rule px-2 py-1 text-sm enabled:hover:border-ink/40"
                          >
                            {req.per_store && r.store_name ? <span>{r.store_name}</span> : null}
                            <Badge tone={ITEM_TONE[r.status] ?? "neutral"}>{t(`compliance.itemStatus.${r.status}`)}</Badge>
                            {r.valid_until ? <span className="text-muted">{t("compliance.validUntil", { date: date(r.valid_until) })}</span> : null}
                          </button>
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </Panel>
          </div>
        ) : null}
      </QueryState>
      {food ? <FoodForm rec={food} onClose={() => setFood(null)} /> : null}
      {item ? <ItemForm req={item.req} rec={item.rec} onClose={() => setItem(null)} /> : null}
      {settings && o ? <SettingsForm current={o.settings} onClose={() => setSettings(false)} /> : null}
    </>
  );
}

function Links({ links }: { links: Link[] }) {
  if (!links.length) return null;
  return (
    <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm">
      {links.map((l) => (
        <li key={l.url}>
          <a href={l.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 underline underline-offset-2">
            {l.label}
            <ExternalLink className="size-3.5" />
          </a>
        </li>
      ))}
    </ul>
  );
}

function FoodForm({ rec, onClose }: { rec: Food; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({
    status: rec.recorded ? rec.status : "recorded",
    licence_kind: rec.licence_kind ?? "registration",
    number: rec.number ?? "",
    issued_on: rec.issued_on ?? "",
    valid_until: rec.valid_until ?? "",
    kind_of_business: rec.kind_of_business ?? "",
    premises_address: rec.premises_address ?? "",
    application_reference: rec.application_reference ?? "",
    status_note: rec.status_note ?? "",
    print_on_bills: rec.print_on_bills ?? true,
  });
  const [warnings, setWarnings] = useState<string[]>([]);
  const save = useSave(
    () => put<{ warnings?: string[] }>(`/compliance/fssai/${rec.store_id}`, nn(f)),
    [["compliance"]],
    (r) => {
      const w = (r as { warnings?: string[] }).warnings ?? [];
      if (w.length) setWarnings(w);
      else onClose();
    },
  );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={t("compliance.fssaiFor", { store: rec.store_name })}
      footer={
        <>
          <Button onClick={onClose}>{warnings.length ? t("common.close") : t("common.cancel")}</Button>
          {!warnings.length ? (
            <Button variant="primary" busy={save.isPending} onClick={() => save.mutate(undefined)}>
              {t("common.save")}
            </Button>
          ) : null}
        </>
      }
    >
      {warnings.length ? (
        <div className="flex flex-col gap-2">
          <p className="font-medium">{t("compliance.savedWithWarnings")}</p>
          <ul className="list-disc rounded-[var(--radius-ctl)] bg-amber-wash py-2 pl-8 pr-3 text-sm">
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <FormGrid>
            <Field label={t("common.status")}>
              {(id) => (
                <Select id={id} value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
                  {["recorded", "pending", "not_provided", "needs_verification", "deemed_category", "not_applicable"].map((s) => (
                    <option key={s} value={s}>
                      {t(`compliance.foodStatus.${s}`)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label={t("compliance.licenceType")}>
              {(id) => (
                <Select id={id} value={f.licence_kind} onChange={(e) => setF({ ...f, licence_kind: e.target.value })}>
                  {["registration", "state_licence", "central_licence", "unknown"].map((s) => (
                    <option key={s} value={s}>
                      {t(`compliance.licenceKind.${s}`)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label={t("compliance.number")} hint={t("compliance.numberHint")}>
              {(id) => <Input id={id} inputMode="numeric" maxLength={14} value={f.number} onChange={(e) => setF({ ...f, number: e.target.value.replace(/\D/g, "") })} />}
            </Field>
            <Field label={t("compliance.validUntilLabel")}>{(id) => <Input id={id} type="date" value={f.valid_until} onChange={(e) => setF({ ...f, valid_until: e.target.value })} />}</Field>
            <Field label={t("compliance.issuedOn")}>{(id) => <Input id={id} type="date" value={f.issued_on} onChange={(e) => setF({ ...f, issued_on: e.target.value })} />}</Field>
            <Field label={t("compliance.applicationRef")}>
              {(id) => <Input id={id} value={f.application_reference} onChange={(e) => setF({ ...f, application_reference: e.target.value })} />}
            </Field>
          </FormGrid>
          <Field label={t("compliance.kindOfBusiness")}>{(id) => <Input id={id} value={f.kind_of_business} onChange={(e) => setF({ ...f, kind_of_business: e.target.value })} />}</Field>
          <Field label={t("compliance.premises")}>{(id) => <Textarea id={id} value={f.premises_address} onChange={(e) => setF({ ...f, premises_address: e.target.value })} />}</Field>
          <Check label={t("compliance.printOnBills")} checked={f.print_on_bills} onChange={(v) => setF({ ...f, print_on_bills: v })} />
          {save.isError ? <ErrorNote error={save.error} /> : null}
        </div>
      )}
    </Dialog>
  );
}

function ItemForm({ req, rec, onClose }: { req: Requirement; rec: ItemRecord; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({
    status: rec.status,
    reference_number: rec.reference_number ?? "",
    issuing_authority: rec.issuing_authority ?? "",
    issued_on: rec.issued_on ?? "",
    valid_until: rec.valid_until ?? "",
    applicability_note: rec.applicability_note ?? "",
    notes: rec.notes ?? "",
  });
  const save = useSave(
    () => put(`/compliance/requirements/${req.id}/record${rec.store_id ? `?store_id=${rec.store_id}` : ""}`, nn(f)),
    [["compliance"]],
    onClose,
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={rec.store_name && req.per_store ? `${req.title}: ${rec.store_name}` : req.title}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <Field label={t("common.status")}>
          {(id) => (
            <Select id={id} value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
              {["not_started", "in_progress", "recorded", "needs_verification", "not_applicable"].map((s) => (
                <option key={s} value={s}>
                  {t(`compliance.itemStatus.${s}`)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {f.status === "not_applicable" ? (
          <Field label={t("compliance.whyNotApplicable")}>
            {(id) => <Textarea id={id} value={f.applicability_note} onChange={(e) => setF({ ...f, applicability_note: e.target.value })} />}
          </Field>
        ) : (
          <FormGrid>
            <Field label={t("compliance.referenceNo")}>{(id) => <Input id={id} value={f.reference_number} onChange={(e) => setF({ ...f, reference_number: e.target.value })} />}</Field>
            <Field label={t("compliance.issuedBy")}>{(id) => <Input id={id} value={f.issuing_authority} onChange={(e) => setF({ ...f, issuing_authority: e.target.value })} />}</Field>
            <Field label={t("compliance.issuedOn")}>{(id) => <Input id={id} type="date" value={f.issued_on} onChange={(e) => setF({ ...f, issued_on: e.target.value })} />}</Field>
            {req.tracks_expiry ? (
              <Field label={t("compliance.validUntilLabel")} hint={t("compliance.reminderHint")}>
                {(id) => <Input id={id} type="date" value={f.valid_until} onChange={(e) => setF({ ...f, valid_until: e.target.value })} />}
              </Field>
            ) : null}
          </FormGrid>
        )}
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />}</Field>
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}

function SettingsForm({ current, onClose }: { current: Overview["settings"]; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({ food_business: current.food_business, reminder_days: String(current.reminder_days) });
  const save = useSave(() => put("/compliance/settings", { food_business: f.food_business, reminder_days: Number(f.reminder_days) || 60 }), [["compliance"]], onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("compliance.settings")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <Check label={t("compliance.foodBusiness")} checked={f.food_business} onChange={(v) => setF({ ...f, food_business: v })} />
        <Field label={t("compliance.reminderDays")} hint={t("compliance.reminderDaysHint")}>
          {(id) => <Input id={id} className="w-32" inputMode="numeric" value={f.reminder_days} onChange={(e) => setF({ ...f, reminder_days: e.target.value.replace(/\D/g, "") })} />}
        </Field>
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}
