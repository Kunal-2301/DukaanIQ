"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { DataTable, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, nn, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, Panel, Select } from "@/components/ui";
import { patch, post } from "@/lib/api";
import { useCan, useStores, type Store } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { STATES, stateName } from "@/lib/states";

export function StoresSection() {
  const t = useT();
  const { can } = useCan();
  const stores = useStores();
  const [open, setOpen] = useState<Store | "new" | null>(null);
  return (
    <Panel
      title={t("settings.stores.title")}
      actions={
        can("stores.manage") ? (
          <Button size="sm" onClick={() => setOpen("new")}>
            <Plus className="size-4" />
            {t("settings.stores.add")}
          </Button>
        ) : null
      }
    >
      <QueryState q={stores}>
        <DataTable
          rows={stores.data ?? []}
          rowKey={(s) => s.id}
          onRowClick={can("stores.manage") ? setOpen : undefined}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (s) => (
                <div>
                  <p className="font-medium">{s.name}</p>
                  <p className="text-sm text-muted">{[s.city, stateName(s.state_code)].filter(Boolean).join(", ") || "—"}</p>
                </div>
              ),
            },
            { key: "c", header: t("settings.stores.code"), cell: (s) => <span className="tnum">{s.code}</span> },
            { key: "k", header: t("settings.stores.kind"), hideBelow: "sm", cell: (s) => t(`settings.stores.kinds.${s.kind}`) },
            { key: "p", header: t("settings.stores.billPrefix"), hideBelow: "md", cell: (s) => <span className="tnum">{s.bill_prefix}</span> },
            {
              key: "a",
              header: t("common.status"),
              cell: (s) => (s.is_active ? <Badge tone="good">{t("common.active")}</Badge> : <Badge>{t("common.inactive")}</Badge>),
            },
          ]}
        />
      </QueryState>
      <p className="mt-3 text-sm text-muted">{t("settings.stores.note")}</p>
      {open ? <StoreForm store={open === "new" ? undefined : open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function StoreForm({ store, onClose }: { store?: Store; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({
    name: store?.name ?? "",
    code: store?.code ?? "",
    kind: store?.kind ?? "outlet",
    address_line: store?.address_line ?? "",
    city: store?.city ?? "",
    state_code: store?.state_code ?? "",
    pincode: store?.pincode ?? "",
    phone: store?.phone ?? "",
    bill_prefix: store?.bill_prefix ?? "B",
    is_active: store?.is_active ?? true,
  });
  const set = (k: keyof typeof f, v: string | boolean) => setF({ ...f, [k]: v });
  const save = useSave(
    () => {
      const state = STATES.find((s) => s.code === f.state_code)?.name ?? "";
      const { code, kind, is_active, ...rest } = f;
      const common = nn({ ...rest, state });
      return store ? patch(`/stores/${store.id}`, { ...common, is_active }) : post("/stores", { ...common, code: code.toUpperCase(), kind });
    },
    [["stores"], ["entitlements"]],
    onClose,
  );
  const valid = f.name.trim().length >= 2 && (store || /^[A-Za-z0-9_-]+$/.test(f.code)) && /^[A-Za-z0-9-]+$/.test(f.bill_prefix) && (!f.pincode || /^[1-9]\d{5}$/.test(f.pincode));
  return (
    <Dialog
      open
      onClose={onClose}
      title={store ? t("settings.stores.edit") : t("settings.stores.add")}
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
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("common.name")} required>
            {(id) => <Input id={id} value={f.name} onChange={(e) => set("name", e.target.value)} />}
          </Field>
          <Field label={t("settings.stores.code")} hint={store ? t("settings.stores.codeFixed") : t("settings.stores.codeHint")} required>
            {(id) => <Input id={id} maxLength={20} disabled={!!store} value={f.code} onChange={(e) => set("code", e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""))} />}
          </Field>
          {!store ? (
            <Field label={t("settings.stores.kind")}>
              {(id) => (
                <Select id={id} value={f.kind} onChange={(e) => set("kind", e.target.value)}>
                  <option value="outlet">{t("settings.stores.kinds.outlet")}</option>
                  <option value="warehouse">{t("settings.stores.kinds.warehouse")}</option>
                </Select>
              )}
            </Field>
          ) : null}
          <Field label={t("settings.stores.billPrefix")} hint={t("settings.stores.billPrefixHint")}>
            {(id) => <Input id={id} maxLength={10} value={f.bill_prefix} onChange={(e) => set("bill_prefix", e.target.value.replace(/[^A-Za-z0-9-]/g, ""))} />}
          </Field>
          <Field label={t("common.phone")}>{(id) => <Input id={id} inputMode="tel" value={f.phone} onChange={(e) => set("phone", e.target.value.replace(/[^\d+]/g, ""))} />}</Field>
          <Field label={t("settings.address")}>{(id) => <Input id={id} value={f.address_line} onChange={(e) => set("address_line", e.target.value)} />}</Field>
          <Field label={t("onboarding.city")}>{(id) => <Input id={id} value={f.city} onChange={(e) => set("city", e.target.value)} />}</Field>
          <Field label={t("onboarding.state")} hint={t("settings.stores.stateHint")}>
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
        </FormGrid>
        {store ? (
          <div>
            <Check label={t("settings.stores.activeLabel")} checked={f.is_active} onChange={(v) => set("is_active", v)} />
            <p className="ml-6 text-sm text-muted">{t("settings.stores.activeHint")}</p>
          </div>
        ) : null}
      </div>
    </Dialog>
  );
}
