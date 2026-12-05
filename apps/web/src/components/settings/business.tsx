"use client";

import { useMemo, useState } from "react";
import { ErrorNote, QueryState } from "@/components/data";
import { FormGrid, nn, useSave } from "@/components/kit";
import { Badge, Button, Check, Field, Input, Panel, Select } from "@/components/ui";
import { patch, put } from "@/lib/api";
import { useCan, useOrg, type Org } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { STATES } from "@/lib/states";

/** Modules that decide which screens appear in the menu. Billing, products, stock and sales are always on. */
const MENU_MODULES = ["procurement", "documents", "suppliers", "customers", "expenses", "analytics", "forecasting", "recommendations", "copilot", "reports", "compliance", "kot"];
const ALWAYS_ON = ["pos", "products", "inventory", "sales"];
const FOOD = ["qsr", "restaurant"];

export function BusinessSection() {
  const org = useOrg();
  return (
    <QueryState q={org}>
      {org.data ? (
        <>
          <Profile key={`${org.data.id}-p`} org={org.data} />
          <Modules key={`${org.data.id}-m`} org={org.data} />
        </>
      ) : null}
    </QueryState>
  );
}

function Profile({ org }: { org: Org }) {
  const t = useT();
  const { can } = useCan();
  const edit = can("org.manage");
  const initial = {
    name: org.name,
    legal_name: org.legal_name ?? "",
    business_category: org.business_category ?? "",
    phone: org.phone ?? "",
    email: org.email ?? "",
    address_line: org.address_line ?? "",
    city: org.city ?? "",
    state_code: org.state_code ?? "",
    pincode: org.pincode ?? "",
    timezone: org.timezone,
    locale: org.locale,
    financial_year_start_month: String(org.financial_year_start_month),
  };
  const [f, setF] = useState(initial);
  const set = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });
  const dirty = JSON.stringify(f) !== JSON.stringify(initial);
  const zones = useMemo(() => (typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : ["Asia/Kolkata"]), []);
  const months = useMemo(
    () => Array.from({ length: 12 }, (_, i) => new Intl.DateTimeFormat("en-IN", { month: "long", timeZone: "UTC" }).format(new Date(Date.UTC(2024, i, 1)))),
    [],
  );
  const save = useSave(
    () => {
      const st = STATES.find((s) => s.code === f.state_code);
      return patch<Org>(
        "/orgs/current",
        nn({ ...f, state: st?.name ?? "", financial_year_start_month: Number(f.financial_year_start_month) }),
      );
    },
    [["org"], ["me"]],
  );
  return (
    <Panel
      title={t("settings.business.title")}
      actions={<Badge>{t(`verticals.${org.business_type}`)}</Badge>}
    >
      <fieldset disabled={!edit} className="flex flex-col gap-4">
        <FormGrid>
          <Field label={t("onboarding.name")} required>
            {(id) => <Input id={id} value={f.name} onChange={(e) => set("name", e.target.value)} />}
          </Field>
          <Field label={t("settings.business.legalName")} hint={t("settings.business.legalNameHint")}>
            {(id) => <Input id={id} value={f.legal_name} onChange={(e) => set("legal_name", e.target.value)} />}
          </Field>
          <Field label={t("settings.business.category")} hint={t("settings.business.categoryHint")}>
            {(id) => <Input id={id} value={f.business_category} onChange={(e) => set("business_category", e.target.value)} />}
          </Field>
          <Field label={t("onboarding.phone")}>
            {(id) => <Input id={id} inputMode="tel" value={f.phone} onChange={(e) => set("phone", e.target.value.replace(/[^\d+]/g, ""))} />}
          </Field>
          <Field label={t("common.email")}>{(id) => <Input id={id} type="email" value={f.email} onChange={(e) => set("email", e.target.value)} />}</Field>
          <Field label={t("settings.address")}>{(id) => <Input id={id} value={f.address_line} onChange={(e) => set("address_line", e.target.value)} />}</Field>
          <Field label={t("onboarding.city")}>{(id) => <Input id={id} value={f.city} onChange={(e) => set("city", e.target.value)} />}</Field>
          <Field label={t("onboarding.state")} hint={t("settings.business.stateHint")}>
            {(id) => (
              <Select id={id} value={f.state_code} onChange={(e) => set("state_code", e.target.value)}>
                <option value="">{t("common.choose")}</option>
                {STATES.map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("settings.pincode")}>
            {(id) => <Input id={id} inputMode="numeric" maxLength={6} value={f.pincode} onChange={(e) => set("pincode", e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <Field label={t("settings.business.timezone")} hint={t("settings.business.timezoneHint")}>
            {(id) => (
              <Select id={id} value={f.timezone} onChange={(e) => set("timezone", e.target.value)}>
                {(zones.includes(f.timezone) ? zones : [f.timezone, ...zones]).map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("settings.business.fyStart")} hint={t("settings.business.fyStartHint")}>
            {(id) => (
              <Select id={id} value={f.financial_year_start_month} onChange={(e) => set("financial_year_start_month", e.target.value)}>
                {months.map((m, i) => (
                  <option key={m} value={String(i + 1)}>
                    {m}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("settings.business.locale")} hint={t("settings.business.localeHint")}>
            {(id) => (
              <Select id={id} value={f.locale} onChange={(e) => set("locale", e.target.value)}>
                <option value="en-IN">English (India)</option>
                <option value="hi-IN">हिन्दी (भारत)</option>
              </Select>
            )}
          </Field>
        </FormGrid>
      </fieldset>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      {edit ? (
        <div className="mt-4 flex items-center gap-3">
          <Button variant="primary" busy={save.isPending} disabled={!dirty || f.name.trim().length < 2} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
          {save.isSuccess && !dirty ? <span className="text-sm text-leaf">{t("common.saved")}</span> : null}
          {dirty ? (
            <Button variant="ghost" onClick={() => setF(initial)}>
              {t("settings.undo")}
            </Button>
          ) : null}
        </div>
      ) : (
        <p className="mt-4 text-sm text-muted">{t("settings.readOnly")}</p>
      )}
    </Panel>
  );
}

function Modules({ org }: { org: Org }) {
  const t = useT();
  const { can } = useCan();
  const edit = can("org.manage");
  const offered = MENU_MODULES.filter((m) => m !== "kot" || FOOD.includes(org.business_type) || org.enabled_modules.includes(m));
  const [on, setOn] = useState(() => new Set(org.enabled_modules));
  const dirty = offered.some((m) => on.has(m) !== org.enabled_modules.includes(m));
  const save = useSave(
    () => {
      const keep = org.enabled_modules.filter((m) => !MENU_MODULES.includes(m));
      return put<Org>("/orgs/current/modules", { enabled_modules: [...keep, ...offered.filter((m) => on.has(m))] });
    },
    [["org"], ["me"]],
  );
  const toggle = (m: string, v: boolean) => {
    const next = new Set(on);
    if (v) next.add(m);
    else next.delete(m);
    setOn(next);
  };
  return (
    <Panel title={t("settings.modules.title")}>
      <p className="mb-4 max-w-prose text-sm text-muted">{t("settings.modules.sub")}</p>
      <ul className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
        {ALWAYS_ON.map((m) => (
          <li key={m}>
            <Check label={t(`settings.modules.names.${m}`)} checked disabled onChange={() => undefined} />
            <p className="ml-6 text-sm text-muted">{t("settings.modules.alwaysOn")}</p>
          </li>
        ))}
        {offered.map((m) => (
          <li key={m}>
            <Check label={t(`settings.modules.names.${m}`)} checked={on.has(m)} disabled={!edit} onChange={(v) => toggle(m, v)} />
            <p className="ml-6 text-sm text-muted">{t(`settings.modules.what.${m}`)}</p>
          </li>
        ))}
      </ul>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      {edit ? (
        <div className="mt-4 flex items-center gap-3">
          <Button variant="primary" busy={save.isPending} disabled={!dirty} onClick={() => save.mutate(undefined)}>
            {t("settings.modules.save")}
          </Button>
          {save.isSuccess && !dirty ? <span className="text-sm text-leaf">{t("common.saved")}</span> : null}
        </div>
      ) : null}
    </Panel>
  );
}
