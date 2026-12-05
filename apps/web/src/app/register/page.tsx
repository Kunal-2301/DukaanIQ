"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AuthFrame } from "@/components/auth-frame";
import { ErrorNote } from "@/components/data";
import { Button, Field, Input } from "@/components/ui";
import { post } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { session } from "@/lib/session";

export default function RegisterPage() {
  const { t, lang } = useI18n();
  const router = useRouter();
  const qc = useQueryClient();
  const [f, setF] = useState({ full_name: "", email: "", phone: "", password: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <AuthFrame title={t("auth.registerTitle")} sub={t("auth.registerSub")}>
      <form
        className="flex flex-col gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          try {
            const tokens = await post<{ access_token: string; refresh_token: string; active_org_id: string | null }>(
              "/auth/register",
              { ...f, email: f.email.trim(), phone: f.phone.trim() || null, preferred_language: lang },
              { noRefresh: true, noStore: true },
            );
            session.setTokens(tokens);
            qc.clear();
            router.replace("/onboarding");
          } catch (err) {
            setError(err);
            setBusy(false);
          }
        }}
      >
        <Field label={t("auth.fullName")} required>
          {(id) => <Input id={id} autoComplete="name" required value={f.full_name} onChange={set("full_name")} />}
        </Field>
        <Field label={t("auth.email")} required>
          {(id) => <Input id={id} type="email" autoComplete="email" required value={f.email} onChange={set("email")} />}
        </Field>
        <Field label={t("auth.phone")}>
          {(id) => <Input id={id} type="tel" inputMode="tel" autoComplete="tel" value={f.phone} onChange={set("phone")} />}
        </Field>
        <Field label={t("auth.password")} hint={t("auth.passwordHint")} required>
          {(id) => (
            <Input id={id} type="password" autoComplete="new-password" minLength={8} required value={f.password} onChange={set("password")} />
          )}
        </Field>
        {error ? <ErrorNote error={error} /> : null}
        <Button type="submit" variant="primary" size="lg" busy={busy}>
          {t("auth.createAccount")}
        </Button>
        <p className="text-sm text-muted">
          {t("auth.haveAccount")}{" "}
          <Link className="font-medium text-ink underline underline-offset-2" href="/login">
            {t("auth.signIn")}
          </Link>
        </p>
      </form>
    </AuthFrame>
  );
}
