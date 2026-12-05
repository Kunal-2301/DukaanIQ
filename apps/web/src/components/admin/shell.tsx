"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { AccountMenu, Brand, LangSwitcher } from "@/components/shell";
import { Badge } from "@/components/ui";
import { useCan } from "@/lib/auth";
import { useT } from "@/lib/i18n";

/** Frame for the platform team's pages: no business menu, since staff may not belong to any business. */
export function AdminShell({ children }: { children: ReactNode }) {
  const t = useT();
  const { me } = useCan();
  return (
    <div className="min-h-dvh bg-canvas">
      <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-rule bg-paper/95 px-3 backdrop-blur sm:px-5">
        <Link href="/admin" className="flex items-center gap-2">
          <Brand />
        </Link>
        <Badge tone="accent" className="whitespace-nowrap max-sm:hidden">
          {t(`admin.roles.${me?.user.platform_role ?? "support"}`)}
        </Badge>
        <div className="ml-auto flex items-center gap-2">
          {me?.memberships.length ? (
            <Link href="/overview" className="text-sm underline underline-offset-2 max-sm:hidden">
              {t("admin.toBusiness")}
            </Link>
          ) : null}
          <LangSwitcher />
          <AccountMenu />
        </div>
      </header>
      <main className="mx-auto w-full max-w-7xl px-3 py-5 sm:px-5">{children}</main>
    </div>
  );
}
