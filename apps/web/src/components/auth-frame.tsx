"use client";

import type { ReactNode } from "react";
import { useI18n, LANGS } from "@/lib/i18n";
import { Brand } from "./shell";
import { cx } from "./ui";

/** Sign-in, registration and onboarding: a ruled page with the khata margin, the form written on it. */
export function AuthFrame({ title, sub, children, wide }: { title: ReactNode; sub?: ReactNode; children: ReactNode; wide?: boolean }) {
  const { lang, setLang, t } = useI18n();
  return (
    <div className="min-h-dvh bg-canvas">
      <div className="mx-auto flex max-w-5xl items-center justify-between px-5 py-4">
        <Brand />
        <div className="flex gap-1 text-sm">
          {LANGS.map((l) => (
            <button
              key={l.code}
              type="button"
              lang={l.code}
              onClick={() => setLang(l.code)}
              aria-pressed={lang === l.code}
              className={cx("rounded px-2 py-1", lang === l.code ? "bg-ink text-paper" : "text-ink hover:bg-sunk")}
            >
              {l.label}
            </button>
          ))}
        </div>
      </div>
      <main className={cx("mx-auto px-4 pb-16 pt-4 sm:pt-10", wide ? "max-w-3xl" : "max-w-md")}>
        <div className="khata-margin rounded-[var(--radius-panel)] border border-rule bg-paper py-7 pl-12 pr-6 sm:pl-14 sm:pr-8">
          <h1 className="font-heading text-[26px] leading-tight">{title}</h1>
          {sub ? <p className="mt-1.5 text-muted">{sub}</p> : null}
          <div className="mt-6">{children}</div>
        </div>
        <p className="mt-6 text-center text-sm text-muted">{t("auth.tagline")}</p>
      </main>
    </div>
  );
}
