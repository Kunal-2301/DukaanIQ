"use client";

import { useState } from "react";
import { ErrorNote } from "@/components/data";
import { FormGrid, useSave } from "@/components/kit";
import { Button, Field, Input, Panel } from "@/components/ui";
import { patch, post } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { useT } from "@/lib/i18n";

export function AccountSection() {
  const me = useMe().data;
  if (!me) return null;
  return (
    <>
      <Profile key={me.user.id} name={me.user.full_name} phone={me.user.phone ?? ""} email={me.user.email} />
      <Password />
    </>
  );
}

function Profile({ name, phone, email }: { name: string; phone: string; email: string }) {
  const t = useT();
  const [f, setF] = useState({ full_name: name, phone });
  const dirty = f.full_name !== name || f.phone !== phone;
  const save = useSave(() => patch("/auth/me", { full_name: f.full_name.trim(), phone: f.phone || null }), [["me"]]);
  return (
    <Panel title={t("settings.account.title")}>
      <FormGrid>
        <Field label={t("common.name")} required>
          {(id) => <Input id={id} value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} />}
        </Field>
        <Field label={t("common.email")} hint={t("settings.account.emailFixed")}>
          {(id) => <Input id={id} value={email} disabled />}
        </Field>
        <Field label={t("common.phone")}>
          {(id) => <Input id={id} inputMode="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value.replace(/[^\d+]/g, "") })} />}
        </Field>
      </FormGrid>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      <div className="mt-4 flex items-center gap-3">
        <Button variant="primary" busy={save.isPending} disabled={!dirty || f.full_name.trim().length < 2} onClick={() => save.mutate(undefined)}>
          {t("common.save")}
        </Button>
        {save.isSuccess && !dirty ? <span className="text-sm text-leaf">{t("common.saved")}</span> : null}
      </div>
    </Panel>
  );
}

function Password() {
  const t = useT();
  const empty = { current_password: "", new_password: "", repeat: "" };
  const [f, setF] = useState(empty);
  const [done, setDone] = useState(false);
  const mismatch = !!f.repeat && f.new_password !== f.repeat;
  const save = useSave(
    () => post("/auth/change-password", { current_password: f.current_password, new_password: f.new_password }),
    [],
    () => {
      setF(empty);
      setDone(true);
    },
  );
  return (
    <Panel title={t("settings.account.password")}>
      <p className="mb-4 max-w-prose text-sm text-muted">{t("settings.account.passwordSub")}</p>
      <FormGrid cols={3}>
        <Field label={t("settings.account.current")}>
          {(id) => <Input id={id} type="password" autoComplete="current-password" value={f.current_password} onChange={(e) => setF({ ...f, current_password: e.target.value })} />}
        </Field>
        <Field label={t("settings.account.new")} hint={t("settings.account.newHint")}>
          {(id) => <Input id={id} type="password" autoComplete="new-password" value={f.new_password} onChange={(e) => setF({ ...f, new_password: e.target.value })} />}
        </Field>
        <Field label={t("settings.account.repeat")} error={mismatch ? t("settings.account.mismatch") : undefined}>
          {(id) => <Input id={id} type="password" autoComplete="new-password" value={f.repeat} onChange={(e) => setF({ ...f, repeat: e.target.value })} />}
        </Field>
      </FormGrid>
      {save.isError ? (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      <div className="mt-4 flex items-center gap-3">
        <Button
          variant="primary"
          busy={save.isPending}
          disabled={!f.current_password || f.new_password.length < 8 || f.new_password !== f.repeat}
          onClick={() => {
            setDone(false);
            save.mutate(undefined);
          }}
        >
          {t("settings.account.change")}
        </Button>
        {done ? <span className="text-sm text-leaf">{t("settings.account.changed")}</span> : null}
      </div>
    </Panel>
  );
}
