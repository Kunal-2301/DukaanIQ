"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, decimalInput, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { get, patch, post } from "@/lib/api";
import { money, number } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { FEATURE_KEYS, LIMIT_KEYS, SUPPORT_LEVELS, useStaff } from "./common";

export type Plan = {
  id: string;
  code: string;
  name: string;
  description: string | null;
  monthly_price: string | null;
  yearly_price: string | null;
  limits: Record<string, number | null>;
  features: Record<string, boolean | string | null>;
  trial_days: number;
  is_default: boolean;
  is_public: boolean;
  is_active: boolean;
  sort_order: number;
  version: number;
};

export function PlansSection() {
  const t = useT();
  const { isSuper } = useStaff();
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => get<Plan[]>("/admin/plans") });
  const [open, setOpen] = useState<Plan | "new" | null>(null);
  return (
    <Panel
      title={t("admin.plans.title")}
      actions={
        isSuper ? (
          <Button size="sm" onClick={() => setOpen("new")}>
            <Plus className="size-4" />
            {t("admin.plans.add")}
          </Button>
        ) : null
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("admin.plans.sub")}</p>
      <QueryState q={plans}>
        <DataTable
          rows={plans.data ?? []}
          rowKey={(p) => p.id}
          onRowClick={isSuper ? setOpen : undefined}
          empty={<Empty title={t("admin.plans.none")}>{t("admin.plans.noneHint")}</Empty>}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (p) => (
                <div>
                  <p className="font-medium">
                    {p.name} <span className="text-sm font-normal text-muted tnum">{p.code}</span>
                  </p>
                  <p className="text-sm text-muted">{t("admin.plans.version", { v: p.version })}</p>
                </div>
              ),
            },
            {
              key: "pr",
              header: t("common.price"),
              cell: (p) => (
                <div className="text-sm">
                  {p.monthly_price != null ? <p>{t("settings.plan.perMonth", { price: money(p.monthly_price) })}</p> : null}
                  {p.yearly_price != null ? <p>{t("settings.plan.perYear", { price: money(p.yearly_price) })}</p> : null}
                  {p.monthly_price == null && p.yearly_price == null ? "—" : null}
                </div>
              ),
            },
            { key: "tr", header: t("admin.plans.trialDays"), hideBelow: "md", align: "right", cell: (p) => <span className="tnum">{p.trial_days}</span> },
            {
              key: "f",
              header: t("common.status"),
              cell: (p) => (
                <span className="flex flex-wrap gap-1">
                  {p.is_active ? <Badge tone="good">{t("common.active")}</Badge> : <Badge>{t("common.inactive")}</Badge>}
                  {p.is_default ? <Badge tone="accent">{t("admin.plans.default")}</Badge> : null}
                  {p.is_public ? null : <Badge>{t("admin.plans.hidden")}</Badge>}
                </span>
              ),
            },
          ]}
        />
      </QueryState>
      {open ? <PlanForm plan={open === "new" ? undefined : open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

const limitText = (v: number | null | undefined) => (v == null ? "" : String(v));

function PlanForm({ plan, onClose }: { plan?: Plan; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({
    code: plan?.code ?? "",
    name: plan?.name ?? "",
    description: plan?.description ?? "",
    monthly_price: plan?.monthly_price ?? "",
    yearly_price: plan?.yearly_price ?? "",
    trial_days: String(plan?.trial_days ?? 14),
    sort_order: String(plan?.sort_order ?? 0),
    is_default: plan?.is_default ?? false,
    is_public: plan?.is_public ?? true,
    is_active: plan?.is_active ?? true,
  });
  const [limits, setLimits] = useState<Record<string, string>>(Object.fromEntries(LIMIT_KEYS.map((k) => [k, limitText(plan?.limits[k])])));
  const [features, setFeatures] = useState<Record<string, boolean>>(Object.fromEntries(FEATURE_KEYS.map((k) => [k, !!plan?.features[k]])));
  const [supportLevel, setSupportLevel] = useState(typeof plan?.features.support_level === "string" ? plan.features.support_level : "");
  const [applyAll, setApplyAll] = useState(false);
  const [result, setResult] = useState<number | null>(null);
  const set = (k: keyof typeof f, v: string | boolean) => setF({ ...f, [k]: v });
  const save = useSave(
    () => {
      const body = {
        name: f.name.trim(),
        description: f.description.trim() || null,
        monthly_price: f.monthly_price || null,
        yearly_price: f.yearly_price || null,
        trial_days: Number(f.trial_days || 0),
        sort_order: Number(f.sort_order || 0),
        is_default: f.is_default,
        is_public: f.is_public,
        is_active: f.is_active,
        limits: Object.fromEntries(LIMIT_KEYS.map((k) => [k, limits[k] === "" ? null : Number(limits[k])])),
        features: { ...features, support_level: supportLevel || null },
      };
      if (!plan) return post(`/admin/plans`, { ...body, code: f.code });
      // send only what changed: editing the name, limits or features creates a new plan version
      const before: Record<string, unknown> = { ...plan, features: { ...Object.fromEntries(FEATURE_KEYS.map((k) => [k, !!plan.features[k]])), support_level: plan.features.support_level ?? null } };
      const changes = Object.fromEntries(Object.entries(body).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(before[k])));
      return patch<{ subscribers_updated: number }>(`/admin/plans/${plan.id}`, { ...changes, apply_to_subscribers: applyAll });
    },
    [["admin", "plans"], ["admin", "overview"]],
    (r) => (plan && applyAll ? setResult((r as { subscribers_updated: number }).subscribers_updated) : onClose()),
  );
  const trial = Number(f.trial_days || 0);
  const valid = f.name.trim().length >= 2 && (plan || /^[a-z0-9_]{2,40}$/.test(f.code)) && trial <= 90;
  if (result !== null)
    return (
      <Dialog
        open
        onClose={onClose}
        title={t("common.saved")}
        footer={
          <Button variant="primary" onClick={onClose}>
            {t("common.close")}
          </Button>
        }
      >
        <p>{t("admin.plans.applied", { n: result })}</p>
      </Dialog>
    );
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={plan ? t("admin.plans.edit", { name: plan.name }) : t("admin.plans.add")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("common.name")} required>
            {(id) => <Input id={id} maxLength={100} value={f.name} onChange={(e) => set("name", e.target.value)} />}
          </Field>
          <Field label={t("admin.plans.code")} hint={plan ? t("admin.plans.codeFixed") : t("admin.plans.codeHint")} required>
            {(id) => <Input id={id} maxLength={40} disabled={!!plan} value={f.code} onChange={(e) => set("code", e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))} />}
          </Field>
          <Field label={t("admin.plans.monthly")} hint={t("admin.plans.priceHint")}>
            {(id) => <Input id={id} inputMode="decimal" value={f.monthly_price} onChange={(e) => set("monthly_price", decimalInput(e.target.value))} />}
          </Field>
          <Field label={t("admin.plans.yearly")}>
            {(id) => <Input id={id} inputMode="decimal" value={f.yearly_price} onChange={(e) => set("yearly_price", decimalInput(e.target.value))} />}
          </Field>
          <Field label={t("admin.plans.trialDays")} hint={t("admin.plans.trialHint")}>
            {(id) => <Input id={id} inputMode="numeric" maxLength={2} value={f.trial_days} onChange={(e) => set("trial_days", e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <Field label={t("admin.plans.sortOrder")}>
            {(id) => <Input id={id} inputMode="numeric" maxLength={4} value={f.sort_order} onChange={(e) => set("sort_order", e.target.value.replace(/\D/g, ""))} />}
          </Field>
        </FormGrid>
        <Field label={t("admin.plans.description")}>{(id) => <Textarea id={id} maxLength={2000} value={f.description} onChange={(e) => set("description", e.target.value)} />}</Field>
        <fieldset>
          <legend className="mb-1 font-semibold">{t("admin.plans.limits")}</legend>
          <p className="mb-2 text-sm text-muted">{t("admin.plans.limitsHint")}</p>
          <FormGrid cols={3}>
            {LIMIT_KEYS.map((k) => (
              <Field key={k} label={t(`settings.plan.limits.${k}`)}>
                {(id) => (
                  <Input
                    id={id}
                    inputMode="numeric"
                    placeholder={t("settings.plan.noLimit")}
                    value={limits[k]}
                    onChange={(e) => setLimits({ ...limits, [k]: e.target.value.replace(/\D/g, "") })}
                  />
                )}
              </Field>
            ))}
          </FormGrid>
        </fieldset>
        <fieldset>
          <legend className="mb-2 font-semibold">{t("admin.plans.features")}</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {FEATURE_KEYS.map((k) => (
              <Check key={k} label={t(`settings.plan.features.${k}`)} checked={features[k]} onChange={(v) => setFeatures({ ...features, [k]: v })} />
            ))}
          </div>
          <div className="mt-3 max-w-xs">
            <Field label={t("admin.plans.supportLevel")}>
              {(id) => (
                <Select id={id} value={supportLevel} onChange={(e) => setSupportLevel(e.target.value)}>
                  {SUPPORT_LEVELS.map((s) => (
                    <option key={s} value={s}>
                      {t(`admin.plans.supportLevels.${s || "none"}`)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
        </fieldset>
        <div className="flex flex-col gap-2">
          <Check label={t("admin.plans.activeLabel")} checked={f.is_active} onChange={(v) => set("is_active", v)} />
          <Check label={t("admin.plans.publicLabel")} checked={f.is_public} onChange={(v) => set("is_public", v)} />
          <div>
            <Check label={t("admin.plans.defaultLabel")} checked={f.is_default} onChange={(v) => set("is_default", v)} />
            <p className="ml-6 text-sm text-muted">{t("admin.plans.defaultHint")}</p>
          </div>
          {plan ? (
            <div>
              <Check label={t("admin.plans.applyLabel")} checked={applyAll} onChange={setApplyAll} />
              <p className="ml-6 text-sm text-muted">{t("admin.plans.applyHint")}</p>
            </div>
          ) : null}
        </div>
        {plan ? <p className="text-sm text-muted">{t("admin.plans.versionNote", { v: number(plan.version), next: number(plan.version + 1) })}</p> : null}
      </div>
    </Dialog>
  );
}
