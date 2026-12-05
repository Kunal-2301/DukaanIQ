"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, nn, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { get, patch, post } from "@/lib/api";
import { date, dateTime, todayIn } from "@/lib/format";
import { labelFor, useT } from "@/lib/i18n";
import { Secret, useStaff } from "./common";
import type { Plan } from "./plans";

type Licence = {
  id: string;
  key_hint: string;
  licensee_name: string;
  licensee_email: string | null;
  edition: string;
  max_installations: number;
  active_installations: number | null;
  valid_until: string | null;
  maintenance_until: string;
  offline_grace_days: number | null;
  refresh_interval_days: number;
  status: string;
  notes: string | null;
  created_at: string | null;
};
type Activation = {
  id: string;
  installation_id: string;
  installation_name: string | null;
  app_version: string | null;
  status: string;
  method: string;
  activated_at: string;
  last_seen_at: string | null;
  tokens_issued: number;
};

const TONE: Record<string, "good" | "warn" | "bad"> = { active: "good", suspended: "warn", revoked: "bad" };

export function LicencesSection() {
  const t = useT();
  const { isSuper } = useStaff();
  const list = useQuery({ queryKey: ["admin", "licences"], queryFn: () => get<Licence[]>("/admin/licences") });
  const [open, setOpen] = useState<Licence | "new" | null>(null);
  return (
    <Panel
      title={t("admin.licences.title")}
      actions={
        isSuper ? (
          <Button size="sm" onClick={() => setOpen("new")}>
            <Plus className="size-4" />
            {t("admin.licences.issue")}
          </Button>
        ) : null
      }
    >
      <p className="mb-3 max-w-prose text-sm text-muted">{t("admin.licences.sub")}</p>
      <QueryState q={list}>
        <DataTable
          rows={list.data ?? []}
          rowKey={(l) => l.id}
          onRowClick={setOpen}
          empty={<Empty title={t("admin.licences.none")} />}
          columns={[
            {
              key: "n",
              header: t("admin.licences.licensee"),
              cell: (l) => (
                <div>
                  <p className="font-medium">{l.licensee_name}</p>
                  <p className="text-sm text-muted">
                    {l.edition} · <span className="tnum">…{l.key_hint}</span>
                  </p>
                </div>
              ),
            },
            {
              key: "i",
              header: t("admin.licences.installations"),
              align: "right",
              hideBelow: "sm",
              cell: (l) => <span className="tnum">{t("admin.licences.used", { n: l.active_installations ?? 0, max: l.max_installations })}</span>,
            },
            { key: "v", header: t("admin.licences.validUntil"), hideBelow: "md", cell: (l) => (l.valid_until ? date(l.valid_until) : t("admin.licences.perpetual")) },
            { key: "m", header: t("admin.licences.maintenance"), hideBelow: "lg", cell: (l) => date(l.maintenance_until) },
            { key: "s", header: t("common.status"), cell: (l) => <Badge tone={TONE[l.status] ?? "neutral"}>{labelFor(t, "admin.licences.statuses", l.status)}</Badge> },
          ]}
        />
      </QueryState>
      {open === "new" ? <IssueForm onClose={() => setOpen(null)} /> : open ? <LicenceDialog licence={open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function IssueForm({ onClose }: { onClose: () => void }) {
  const t = useT();
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => get<Plan[]>("/admin/plans") });
  const yearOut = todayIn(undefined, 365);
  const [f, setF] = useState({
    licensee_name: "",
    licensee_email: "",
    edition: "",
    max_installations: "1",
    valid_until: "",
    maintenance_until: yearOut,
    offline_grace_days: "",
    refresh_interval_days: "30",
    notes: "",
  });
  const set = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });
  const [issued, setIssued] = useState<{ licence_key: string } | null>(null);
  const save = useSave(
    () =>
      post<{ licence_key: string }>(
        "/admin/licences",
        nn({
          ...f,
          licensee_name: f.licensee_name.trim(),
          max_installations: Number(f.max_installations || 1),
          refresh_interval_days: Number(f.refresh_interval_days || 30),
          offline_grace_days: f.offline_grace_days ? Number(f.offline_grace_days) : "",
        }),
      ),
    [["admin", "licences"], ["admin", "overview"]],
    (r) => setIssued(r as { licence_key: string }),
  );
  if (issued)
    return (
      <Dialog
        open
        onClose={onClose}
        title={t("admin.licences.issued")}
        footer={
          <Button variant="primary" onClick={onClose}>
            {t("admin.licences.keySaved")}
          </Button>
        }
      >
        <p className="mb-3">{t("admin.licences.issuedBody", { name: f.licensee_name.trim() })}</p>
        <Secret value={issued.licence_key} label={t("admin.licences.key")} note={t("admin.licences.keyOnce")} />
      </Dialog>
    );
  const valid = f.licensee_name.trim().length >= 2 && !!f.edition && !!f.maintenance_until && Number(f.max_installations) >= 1;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={t("admin.licences.issue")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>
            {t("admin.licences.issue")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("admin.licences.licensee")} required>
            {(id) => <Input id={id} maxLength={200} value={f.licensee_name} onChange={(e) => set("licensee_name", e.target.value)} />}
          </Field>
          <Field label={t("common.email")}>{(id) => <Input id={id} type="email" maxLength={320} value={f.licensee_email} onChange={(e) => set("licensee_email", e.target.value)} />}</Field>
          <Field label={t("admin.licences.edition")} hint={t("admin.licences.editionHint")} required>
            {(id) => (
              <Select id={id} value={f.edition} onChange={(e) => set("edition", e.target.value)}>
                <option value="">{t("common.choose")}</option>
                {(plans.data ?? []).map((p) => (
                  <option key={p.code} value={p.code}>
                    {p.name} ({p.code})
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("admin.licences.maxInstallations")}>
            {(id) => <Input id={id} inputMode="numeric" maxLength={3} value={f.max_installations} onChange={(e) => set("max_installations", e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <Field label={t("admin.licences.validUntil")} hint={t("admin.licences.validHint")}>
            {(id) => <Input id={id} type="date" value={f.valid_until} onChange={(e) => set("valid_until", e.target.value)} />}
          </Field>
          <Field label={t("admin.licences.maintenance")} hint={t("admin.licences.maintenanceHint")} required>
            {(id) => <Input id={id} type="date" value={f.maintenance_until} onChange={(e) => set("maintenance_until", e.target.value)} />}
          </Field>
          <Field label={t("admin.licences.refreshDays")} hint={t("admin.licences.refreshHint")}>
            {(id) => <Input id={id} inputMode="numeric" maxLength={3} value={f.refresh_interval_days} onChange={(e) => set("refresh_interval_days", e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <Field label={t("admin.licences.graceDays")} hint={t("admin.licences.graceHint")}>
            {(id) => <Input id={id} inputMode="numeric" maxLength={3} value={f.offline_grace_days} onChange={(e) => set("offline_grace_days", e.target.value.replace(/\D/g, ""))} />}
          </Field>
        </FormGrid>
        {plans.data && !plans.data.length ? <p className="rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">{t("admin.licences.needPlan")}</p> : null}
        <Field label={t("common.notes")}>{(id) => <Textarea id={id} maxLength={2000} value={f.notes} onChange={(e) => set("notes", e.target.value)} />}</Field>
      </div>
    </Dialog>
  );
}

function LicenceDialog({ licence: l, onClose }: { licence: Licence; onClose: () => void }) {
  const t = useT();
  const { isSuper } = useStaff();
  const acts = useQuery({ queryKey: ["admin", "licences", l.id, "activations"], queryFn: () => get<Activation[]>(`/admin/licences/${l.id}/activations`) });
  const setStatus = useSave((status: string) => patch(`/admin/licences/${l.id}`, { status }), [["admin", "licences"]], onClose);
  const deactivate = useSave((aid: string) => post(`/admin/licences/${l.id}/activations/${aid}/deactivate`), [["admin", "licences"]]);
  const [tokenFor, setTokenFor] = useState(false);
  const revoked = l.status === "revoked";
  const changeStatus = (s: string) => {
    if (s === "revoked" && !window.confirm(t("admin.licences.confirmRevoke", { name: l.licensee_name }))) return;
    setStatus.mutate(s);
  };
  if (tokenFor) return <OfflineToken licence={l} onClose={() => setTokenFor(false)} />;
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={l.licensee_name}
      footer={
        <>
          {isSuper && !revoked ? (
            <>
              <Button variant="danger" busy={setStatus.isPending && setStatus.variables === "revoked"} onClick={() => changeStatus("revoked")}>
                {t("admin.licences.revoke")}
              </Button>
              <Button busy={setStatus.isPending && setStatus.variables !== "revoked"} onClick={() => changeStatus(l.status === "active" ? "suspended" : "active")}>
                {l.status === "active" ? t("admin.licences.suspend") : t("admin.licences.reinstate")}
              </Button>
              <Button onClick={() => setTokenFor(true)}>{t("admin.licences.offlineToken")}</Button>
            </>
          ) : null}
          <Button variant="primary" onClick={onClose}>
            {t("common.close")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {setStatus.isError ? <ErrorNote error={setStatus.error} /> : null}
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1 text-sm">
          <dt className="text-muted">{t("common.status")}</dt>
          <dd>
            <Badge tone={TONE[l.status] ?? "neutral"}>{labelFor(t, "admin.licences.statuses", l.status)}</Badge>
          </dd>
          <dt className="text-muted">{t("admin.licences.key")}</dt>
          <dd className="tnum">…{l.key_hint}</dd>
          <dt className="text-muted">{t("admin.licences.edition")}</dt>
          <dd>{l.edition}</dd>
          {l.licensee_email ? (
            <>
              <dt className="text-muted">{t("common.email")}</dt>
              <dd>{l.licensee_email}</dd>
            </>
          ) : null}
          <dt className="text-muted">{t("admin.licences.validUntil")}</dt>
          <dd>{l.valid_until ? date(l.valid_until) : t("admin.licences.perpetual")}</dd>
          <dt className="text-muted">{t("admin.licences.maintenance")}</dt>
          <dd>{date(l.maintenance_until)}</dd>
          <dt className="text-muted">{t("admin.licences.refreshDays")}</dt>
          <dd className="tnum">{l.refresh_interval_days}</dd>
          {l.notes ? (
            <>
              <dt className="text-muted">{t("common.notes")}</dt>
              <dd className="whitespace-pre-wrap">{l.notes}</dd>
            </>
          ) : null}
        </dl>
        {revoked ? <p className="rounded-[var(--radius-ctl)] bg-khata-wash px-3 py-2 text-sm">{t("admin.licences.revokedNote")}</p> : null}
        <section>
          <h3 className="mb-1 font-semibold">{t("admin.licences.installations")}</h3>
          {deactivate.isError ? <ErrorNote error={deactivate.error} /> : null}
          <QueryState q={acts}>
            {acts.data?.length ? (
              <ul className="flex flex-col divide-y divide-rule">
                {acts.data.map((a) => (
                  <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                    <span>
                      <span className="font-medium">{a.installation_name ?? a.installation_id}</span>{" "}
                      <Badge tone={a.status === "active" ? "good" : "neutral"}>{labelFor(t, "admin.licences.activation", a.status)}</Badge>
                      <span className="block text-muted">
                        {t("admin.licences.activatedAt", { at: dateTime(a.activated_at), method: labelFor(t, "admin.licences.methods", a.method) })}
                        {a.last_seen_at ? ` · ${t("admin.licences.lastSeen", { at: dateTime(a.last_seen_at) })}` : ""}
                        {a.app_version ? ` · ${t("admin.overview.version", { v: a.app_version })}` : ""}
                      </span>
                    </span>
                    {isSuper && a.status === "active" ? (
                      <Button size="sm" variant="ghost" busy={deactivate.isPending && deactivate.variables === a.id} onClick={() => deactivate.mutate(a.id)}>
                        {t("admin.licences.deactivate")}
                      </Button>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted">{t("admin.licences.noInstallations")}</p>
            )}
          </QueryState>
          {isSuper ? <p className="mt-2 text-sm text-muted">{t("admin.licences.deactivateHint")}</p> : null}
        </section>
      </div>
    </Dialog>
  );
}

function OfflineToken({ licence, onClose }: { licence: Licence; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({ installation_id: "", installation_name: "" });
  const [token, setToken] = useState<string | null>(null);
  const save = useSave(
    () => post<{ token: string }>(`/admin/licences/${licence.id}/offline-token`, nn({ installation_id: f.installation_id.trim(), installation_name: f.installation_name.trim() })),
    [["admin", "licences"]],
    (r) => setToken((r as { token: string }).token),
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("admin.licences.offlineToken")}
      footer={
        token ? (
          <Button variant="primary" onClick={onClose}>
            {t("common.close")}
          </Button>
        ) : (
          <>
            <Button onClick={onClose}>{t("common.cancel")}</Button>
            <Button variant="primary" busy={save.isPending} disabled={f.installation_id.trim().length < 8} onClick={() => save.mutate(undefined)}>
              {t("admin.licences.makeToken")}
            </Button>
          </>
        )
      }
    >
      {token ? (
        <>
          <p className="mb-3">{t("admin.licences.tokenBody")}</p>
          <Secret value={token} label={t("admin.licences.offlineToken")} note={t("admin.licences.tokenNote")} />
        </>
      ) : (
        <div className="flex flex-col gap-4">
          <p className="max-w-prose text-sm text-muted">{t("admin.licences.offlineHint")}</p>
          {save.isError ? <ErrorNote error={save.error} /> : null}
          <Field label={t("admin.licences.installationId")} hint={t("admin.licences.installationIdHint")} required>
            {(id) => <Input id={id} maxLength={64} className="tnum" value={f.installation_id} onChange={(e) => setF({ ...f, installation_id: e.target.value })} />}
          </Field>
          <Field label={t("admin.licences.installationName")}>
            {(id) => <Input id={id} maxLength={120} value={f.installation_name} onChange={(e) => setF({ ...f, installation_name: e.target.value })} />}
          </Field>
        </div>
      )}
    </Dialog>
  );
}
