"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Copy, Plus, RefreshCw } from "lucide-react";
import { DataTable, ErrorNote, QueryState } from "@/components/data";
import { FormGrid, decimalInput, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, Panel, Select, Textarea } from "@/components/ui";
import { get, patch, post } from "@/lib/api";
import { useCan, useStores, type Store } from "@/lib/auth";
import { labelFor, useT, type T } from "@/lib/i18n";

type Member = { id: string; user_id: string; email: string; full_name: string; role_code: string; role_name: string; store_ids: string[] | null; status: string };
type Role = { id: string; code: string; name: string; description: string | null; is_system: boolean; limits: Record<string, string>; permissions: string[] };
const LIMITS = ["discount_max_percent", "inventory_adjust_max_value"] as const;

function roleLabel(t: T, code: string, name: string): string {
  const key = `settings.roles.names.${code}`;
  const s = t(key);
  return s === key ? name : s;
}

function storeNames(ids: string[] | null, stores: Store[], t: T): string {
  if (ids === null) return t("settings.team.allStores");
  return ids.map((id) => stores.find((s) => s.id === id)?.name ?? "?").join(", ") || "—";
}

export function TeamSection() {
  const { can } = useCan();
  return (
    <>
      {can("users.manage") ? <Members /> : null}
      <Roles />
    </>
  );
}

function Members() {
  const t = useT();
  const { me } = useCan();
  const stores = useStores().data ?? [];
  const members = useQuery({ queryKey: ["members"], queryFn: () => get<Member[]>("/members") });
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => get<Role[]>("/roles") });
  const [open, setOpen] = useState<Member | "new" | null>(null);
  return (
    <Panel
      title={t("settings.team.title")}
      actions={
        <Button size="sm" onClick={() => setOpen("new")}>
          <Plus className="size-4" />
          {t("settings.team.invite")}
        </Button>
      }
    >
      <QueryState q={members}>
        <DataTable
          rows={members.data ?? []}
          rowKey={(m) => m.id}
          onRowClick={setOpen}
          columns={[
            {
              key: "n",
              header: t("common.name"),
              cell: (m) => (
                <div>
                  <p className="font-medium">
                    {m.full_name}
                    {m.user_id === me?.user.id ? <span className="ml-2 text-sm font-normal text-muted">{t("settings.team.you")}</span> : null}
                  </p>
                  <p className="text-sm text-muted">{m.email}</p>
                </div>
              ),
            },
            { key: "r", header: t("settings.team.role"), cell: (m) => roleLabel(t, m.role_code, m.role_name) },
            { key: "s", header: t("settings.team.stores"), hideBelow: "md", cell: (m) => storeNames(m.store_ids, stores, t) },
            {
              key: "st",
              header: t("common.status"),
              cell: (m) => (m.status === "active" ? <Badge tone="good">{t("common.active")}</Badge> : <Badge>{t("settings.team.disabled")}</Badge>),
            },
          ]}
        />
      </QueryState>
      {open === "new" ? (
        <InviteForm roles={roles.data ?? []} stores={stores} onClose={() => setOpen(null)} />
      ) : open ? (
        <MemberForm member={open} self={open.user_id === me?.user.id} roles={roles.data ?? []} stores={stores} onClose={() => setOpen(null)} />
      ) : null}
    </Panel>
  );
}

function tempPassword(): string {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789";
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => chars[b % chars.length]).join("") + "7";
}

/** Store access: every store (null) or a chosen list. */
function StoreAccess({ value, onChange, stores }: { value: string[] | null; onChange: (v: string[] | null) => void; stores: Store[] }) {
  const t = useT();
  if (stores.length < 2) return null;
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-1.5 text-sm font-medium">{t("settings.team.stores")}</legend>
      <Check label={t("settings.team.allStores")} checked={value === null} onChange={(v) => onChange(v ? null : [])} />
      {value !== null
        ? stores.map((s) => (
            <div key={s.id} className="ml-6">
              <Check label={s.name} checked={value.includes(s.id)} onChange={(v) => onChange(v ? [...value, s.id] : value.filter((x) => x !== s.id))} />
            </div>
          ))
        : null}
    </fieldset>
  );
}

function RoleSelect({ id, value, onChange, roles, disabled }: { id: string; value: string; onChange: (v: string) => void; roles: Role[]; disabled?: boolean }) {
  const t = useT();
  const { me } = useCan();
  const isOwner = me?.role_code === "owner";
  return (
    <Select id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      {roles
        .filter((r) => r.code !== "owner" || isOwner || value === "owner")
        .map((r) => (
          <option key={r.code} value={r.code}>
            {roleLabel(t, r.code, r.name)}
          </option>
        ))}
    </Select>
  );
}

function InviteForm({ roles, stores, onClose }: { roles: Role[]; stores: Store[]; onClose: () => void }) {
  const t = useT();
  const [f, setF] = useState({ email: "", full_name: "", role_code: "cashier", temporary_password: tempPassword() });
  const [access, setAccess] = useState<string[] | null>(null);
  const [created, setCreated] = useState<Member | null>(null);
  const save = useSave(
    () => post<Member>("/members", { ...f, email: f.email.trim(), full_name: f.full_name.trim(), store_ids: access }),
    [["members"], ["entitlements"]],
    (m) => setCreated(m as Member),
  );
  if (created) {
    return (
      <Dialog open onClose={onClose} title={t("settings.team.invited")} footer={<Button variant="primary" onClick={onClose}>{t("common.close")}</Button>}>
        <p className="mb-3">{t("settings.team.invitedBody", { name: created.full_name })}</p>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 rounded-[var(--radius-ctl)] border border-rule bg-canvas p-3">
          <dt className="text-muted">{t("common.email")}</dt>
          <dd className="font-medium break-all">{created.email}</dd>
          <dt className="text-muted">{t("settings.team.tempPassword")}</dt>
          <dd className="flex items-center gap-2 font-medium tnum">
            {f.temporary_password}
            <Button size="sm" variant="ghost" onClick={() => void navigator.clipboard?.writeText(f.temporary_password)} aria-label={t("settings.copy")}>
              <Copy className="size-4" />
            </Button>
          </dd>
        </dl>
        <p className="mt-3 text-sm text-muted">{t("settings.team.invitedNote")}</p>
      </Dialog>
    );
  }
  const valid = /\S+@\S+\.\S+/.test(f.email) && f.full_name.trim().length >= 2 && f.temporary_password.length >= 8 && (access === null || access.length > 0);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("settings.team.invite")}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>
            {t("settings.team.add")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <FormGrid>
          <Field label={t("common.name")} required>
            {(id) => <Input id={id} value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} />}
          </Field>
          <Field label={t("common.email")} required hint={t("settings.team.emailHint")}>
            {(id) => <Input id={id} type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />}
          </Field>
          <Field label={t("settings.team.role")}>{(id) => <RoleSelect id={id} value={f.role_code} roles={roles} onChange={(v) => setF({ ...f, role_code: v })} />}</Field>
          <Field label={t("settings.team.tempPassword")} hint={t("settings.team.tempPasswordHint")}>
            {(id) => (
              <div className="flex gap-2">
                <Input id={id} className="min-w-0 flex-1 tnum" value={f.temporary_password} onChange={(e) => setF({ ...f, temporary_password: e.target.value })} />
                <Button variant="ghost" onClick={() => setF({ ...f, temporary_password: tempPassword() })} aria-label={t("settings.team.newPassword")}>
                  <RefreshCw className="size-4" />
                </Button>
              </div>
            )}
          </Field>
        </FormGrid>
        <StoreAccess value={access} onChange={setAccess} stores={stores} />
      </div>
    </Dialog>
  );
}

function MemberForm({ member, self, roles, stores, onClose }: { member: Member; self: boolean; roles: Role[]; stores: Store[]; onClose: () => void }) {
  const t = useT();
  const [role, setRole] = useState(member.role_code);
  const [access, setAccess] = useState<string[] | null>(member.store_ids);
  const [active, setActive] = useState(member.status === "active");
  const save = useSave(
    () =>
      patch(`/members/${member.id}`, {
        ...(role !== member.role_code ? { role_code: role } : {}),
        ...(access === null ? { all_stores: true } : { store_ids: access }),
        ...(active !== (member.status === "active") ? { status: active ? "active" : "disabled" } : {}),
      }),
    [["members"], ["entitlements"]],
    onClose,
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={member.full_name}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={access !== null && access.length === 0} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <p className="text-sm text-muted">{member.email}</p>
        <Field label={t("settings.team.role")} hint={self ? t("settings.team.selfHint") : undefined}>
          {(id) => <RoleSelect id={id} value={role} roles={roles} disabled={self} onChange={setRole} />}
        </Field>
        <StoreAccess value={access} onChange={setAccess} stores={stores} />
        {!self ? (
          <div>
            <Check label={t("settings.team.canSignIn")} checked={active} onChange={setActive} />
            <p className="ml-6 text-sm text-muted">{t("settings.team.canSignInHint")}</p>
          </div>
        ) : null}
      </div>
    </Dialog>
  );
}

function Roles() {
  const t = useT();
  const { can } = useCan();
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => get<Role[]>("/roles") });
  const [open, setOpen] = useState<Role | "new" | null>(null);
  const edit = can("roles.manage");
  return (
    <Panel
      title={t("settings.roles.title")}
      actions={
        edit ? (
          <Button size="sm" onClick={() => setOpen("new")}>
            <Plus className="size-4" />
            {t("settings.roles.add")}
          </Button>
        ) : null
      }
    >
      <QueryState q={roles}>
        <DataTable
          rows={roles.data ?? []}
          rowKey={(r) => r.id}
          onRowClick={edit ? setOpen : undefined}
          columns={[
            {
              key: "n",
              header: t("settings.team.role"),
              cell: (r) => (
                <div>
                  <p className="font-medium">{roleLabel(t, r.code, r.name)}</p>
                  {r.description ? <p className="text-sm text-muted">{r.description}</p> : null}
                </div>
              ),
            },
            { key: "p", header: t("settings.roles.permissions"), align: "right", cell: (r) => <span className="tnum">{r.permissions.length}</span> },
            {
              key: "l",
              header: t("settings.roles.limits"),
              hideBelow: "md",
              cell: (r) =>
                LIMITS.filter((k) => r.limits[k])
                  .map((k) => t(`settings.roles.limitShort.${k}`, { v: r.limits[k] }))
                  .join(" · ") || "—",
            },
            { key: "k", header: t("common.type"), hideBelow: "sm", cell: (r) => (r.is_system ? <Badge>{t("settings.roles.builtIn")}</Badge> : <Badge tone="info">{t("settings.roles.custom")}</Badge>) },
          ]}
        />
      </QueryState>
      <p className="mt-3 text-sm text-muted">{t("settings.roles.note")}</p>
      {open ? <RoleForm role={open === "new" ? undefined : open} onClose={() => setOpen(null)} /> : null}
    </Panel>
  );
}

function RoleForm({ role, onClose }: { role?: Role; onClose: () => void }) {
  const t = useT();
  const catalogue = useQuery({ queryKey: ["permissions"], queryFn: () => get<Record<string, string>>("/permissions"), staleTime: Infinity });
  const [f, setF] = useState({ name: role ? roleLabel(t, role.code, role.name) : "", description: role?.description ?? "" });
  const builtIn = !!role?.is_system; // built-in roles keep their name (shown translated)
  const [perms, setPerms] = useState(() => new Set(role?.permissions ?? ["sales.create", "products.view"]));
  const [limits, setLimits] = useState<Record<string, string>>(() => ({ ...(role?.limits ?? {}) }));
  const locked = role?.code === "owner";
  const groups = useMemo(() => {
    const g = new Map<string, [string, string][]>();
    for (const [code, desc] of Object.entries(catalogue.data ?? {})) {
      const p = code.split(".")[0];
      g.set(p, [...(g.get(p) ?? []), [code, desc]]);
    }
    return [...g.entries()];
  }, [catalogue.data]);
  const save = useSave(
    () => {
      const cleanLimits = Object.fromEntries(Object.entries(limits).filter(([, v]) => v !== ""));
      const body = {
        ...(builtIn ? {} : { name: f.name.trim() }),
        description: f.description.trim() || null,
        permissions: [...perms].sort(),
        limits: cleanLimits,
      };
      if (role) return patch(`/roles/${role.id}`, body);
      const code = f.name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 50) || "role";
      return post("/roles", { ...body, code: `${code}_${Date.now().toString(36).slice(-4)}` });
    },
    [["roles"], ["members"], ["me"]],
    onClose,
  );
  const toggle = (code: string, v: boolean) => {
    const next = new Set(perms);
    if (v) next.add(code);
    else next.delete(code);
    setPerms(next);
  };
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={role ? roleLabel(t, role.code, role.name) : t("settings.roles.add")}
      footer={
        <>
          <Button onClick={onClose}>{locked ? t("common.close") : t("common.cancel")}</Button>
          {!locked ? (
            <Button variant="primary" busy={save.isPending} disabled={f.name.trim().length < 2 || perms.size === 0} onClick={() => save.mutate(undefined)}>
              {t("common.save")}
            </Button>
          ) : null}
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {locked ? <p className="rounded-[var(--radius-ctl)] bg-canvas px-3 py-2 text-sm">{t("settings.roles.ownerLocked")}</p> : null}
        {save.isError ? <ErrorNote error={save.error} /> : null}
        <fieldset disabled={locked} className="flex flex-col gap-4">
          <FormGrid>
            <Field label={t("common.name")} required hint={builtIn ? t("settings.roles.builtInName") : undefined}>
              {(id) => <Input id={id} value={f.name} disabled={builtIn} onChange={(e) => setF({ ...f, name: e.target.value })} />}
            </Field>
            {LIMITS.map((k) => (
              <Field key={k} label={t(`settings.roles.limit.${k}`)} hint={t(`settings.roles.limitHint.${k}`)}>
                {(id) => <Input id={id} inputMode="decimal" value={limits[k] ?? ""} onChange={(e) => setLimits({ ...limits, [k]: decimalInput(e.target.value) })} />}
              </Field>
            ))}
          </FormGrid>
          <Field label={t("settings.roles.description")}>
            {(id) => <Textarea id={id} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />}
          </Field>
          <QueryState q={catalogue}>
            <div className="grid gap-4 sm:grid-cols-2">
              {groups.map(([g, items]) => (
                <fieldset key={g} className="rounded-[var(--radius-ctl)] border border-rule p-3">
                  <legend className="px-1 text-sm font-semibold">{labelFor(t, "settings.roles.groups", g)}</legend>
                  <div className="flex flex-col gap-2">
                    {items.map(([code, desc]) => (
                      <Check key={code} label={<span className="text-sm">{desc}</span>} checked={locked || perms.has(code)} onChange={(v) => toggle(code, v)} />
                    ))}
                  </div>
                </fieldset>
              ))}
            </div>
          </QueryState>
        </fieldset>
      </div>
    </Dialog>
  );
}
