"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AuthFrame } from "@/components/auth-frame";
import { ErrorNote } from "@/components/data";
import { Button, Field, Input } from "@/components/ui";
import { signIn } from "@/lib/auth";
import { useT } from "@/lib/i18n";

function LoginForm() {
  const t = useT();
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const next = params.get("next");

  return (
    <AuthFrame title={t("auth.signInTitle")} sub={params.get("expired") ? t("auth.expired") : t("auth.signInSub")}>
      <form
        className="flex flex-col gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          try {
            await signIn(email.trim(), password);
            qc.clear();
            router.replace(next && next.startsWith("/") && !next.startsWith("//") ? next : "/");
          } catch (err) {
            setError(err);
            setBusy(false);
          }
        }}
      >
        <Field label={t("auth.email")}>
          {(id) => <Input id={id} type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
        <Field label={t("auth.password")}>
          {(id) => (
            <Input id={id} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          )}
        </Field>
        {error ? <ErrorNote error={error} /> : null}
        <Button type="submit" variant="primary" size="lg" busy={busy}>
          {t("auth.signIn")}
        </Button>
        <p className="text-sm text-muted">
          {t("auth.noAccount")}{" "}
          <Link className="font-medium text-ink underline underline-offset-2" href="/register">
            {t("auth.createAccount")}
          </Link>
        </p>
      </form>
    </AuthFrame>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
