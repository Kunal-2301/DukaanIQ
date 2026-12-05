"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  BarChart3,
  Bot,
  Boxes,
  ChefHat,
  FileSpreadsheet,
  Gauge,
  Lightbulb,
  LogOut,
  Menu,
  Package,
  ReceiptIndianRupee,
  Settings,
  ShieldCheck,
  ShoppingCart,
  Store as StoreIcon,
  TrendingUp,
  Truck,
  Users,
  Wallet,
  Wrench,
} from "lucide-react";
import { signOut, switchOrg, useCan, useOrg, useStores, useSessionVersion } from "@/lib/auth";
import { LANGS, useI18n } from "@/lib/i18n";
import { session } from "@/lib/session";
import { Badge, Button, Dialog, Select, cx } from "./ui";

type Item = { href: string; key: string; icon: typeof Gauge; show: (c: ReturnType<typeof useCan>) => boolean };

const GROUPS: { key: string; items: Item[] }[] = [
  {
    key: "nav.group.run",
    items: [
      { href: "/overview", key: "nav.overview", icon: Gauge, show: (c) => c.can("analytics.view") },
      { href: "/pos", key: "nav.pos", icon: ReceiptIndianRupee, show: (c) => c.can("sales.create") },
      { href: "/kitchen", key: "nav.kitchen", icon: ChefHat, show: (c) => c.module("kot") && c.can("restaurant.orders") },
      { href: "/products", key: "nav.products", icon: Package, show: (c) => c.can("products.view") },
      { href: "/inventory", key: "nav.inventory", icon: Boxes, show: (c) => c.can("inventory.view") },
      { href: "/purchases", key: "nav.purchases", icon: ShoppingCart, show: (c) => c.module("procurement") && c.can("procurement.view") },
      { href: "/suppliers", key: "nav.suppliers", icon: Truck, show: (c) => c.module("suppliers") && c.can("suppliers.view") },
      { href: "/sales", key: "nav.sales", icon: FileSpreadsheet, show: (c) => c.can("sales.view") },
      { href: "/customers", key: "nav.customers", icon: Users, show: (c) => c.module("customers") && c.can("customers.view") },
      { href: "/expenses", key: "nav.expenses", icon: Wallet, show: (c) => c.module("expenses") && c.can("expenses.view") },
    ],
  },
  {
    key: "nav.group.understand",
    items: [
      { href: "/analytics", key: "nav.analytics", icon: BarChart3, show: (c) => c.module("analytics") && c.can("analytics.view") },
      { href: "/forecasting", key: "nav.forecasting", icon: TrendingUp, show: (c) => c.module("forecasting") && c.can("forecasting.view") },
      { href: "/recommendations", key: "nav.recommendations", icon: Lightbulb, show: (c) => c.module("recommendations") && c.can("recommendations.view") },
      { href: "/copilot", key: "nav.copilot", icon: Bot, show: (c) => c.module("copilot") && c.can("ai.copilot.use") },
      { href: "/reports", key: "nav.reports", icon: FileSpreadsheet, show: (c) => c.module("reports") && (c.can("reports.sales") || c.can("reports.financial")) },
    ],
  },
  {
    key: "nav.group.business",
    items: [
      { href: "/compliance", key: "nav.compliance", icon: ShieldCheck, show: (c) => c.module("compliance") && c.can("compliance.view") },
      { href: "/settings", key: "nav.settings", icon: Settings, show: () => true },
      { href: "/admin", key: "nav.admin", icon: Wrench, show: (c) => !!c.me?.user.platform_role },
    ],
  },
];

const PHONE_TABS = ["/overview", "/pos", "/products", "/recommendations"];

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const c = useCan();
  const path = usePathname();
  const { t } = useI18n();
  return (
    <nav aria-label={t("nav.label")} className="flex flex-col gap-5">
      {GROUPS.map((g) => {
        const items = g.items.filter((i) => i.show(c));
        if (!items.length) return null;
        return (
          <div key={g.key}>
            <p className="mb-1 px-3 text-sm text-muted">{t(g.key)}</p>
            <ul className="flex flex-col">
              {items.map((i) => {
                const active = path === i.href || path.startsWith(`${i.href}/`);
                const Icon = i.icon;
                return (
                  <li key={i.href}>
                    <Link
                      href={i.href}
                      onClick={onNavigate}
                      aria-current={active ? "page" : undefined}
                      className={cx(
                        "flex items-center gap-2.5 border-l-4 py-1.5 pl-2.5 pr-3 text-[15px]",
                        active
                          ? "border-double border-khata bg-paper font-semibold text-ink"
                          : "border-transparent text-ink-soft hover:bg-sunk hover:text-ink",
                      )}
                    >
                      <Icon className="size-[18px] shrink-0" strokeWidth={1.8} />
                      {t(i.key)}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </nav>
  );
}

export function Brand({ className }: { className?: string }) {
  return (
    <span className={cx("inline-flex items-center gap-2", className)}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/icon.svg" alt="" className="size-7" />
      <span className="font-heading text-[19px] tracking-tight">DukaanIQ</span>
    </span>
  );
}

function StoreSwitcher() {
  const stores = useStores().data?.filter((s) => s.is_active) ?? [];
  const qc = useQueryClient();
  const { t } = useI18n();
  useSessionVersion();
  if (stores.length < 2) return null;
  return (
    <label className="flex items-center gap-2 text-sm">
      <StoreIcon className="size-4 text-muted" aria-hidden />
      <span className="sr-only">{t("shell.store")}</span>
      <Select
        className="h-9 w-auto min-w-36"
        value={session.storeId() ?? ""}
        onChange={(e) => {
          session.setStore(e.target.value);
          qc.invalidateQueries();
        }}
      >
        {stores.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </Select>
    </label>
  );
}

export function LangSwitcher() {
  const { lang, setLang, t } = useI18n();
  return (
    <div role="group" aria-label={t("shell.language")} className="flex overflow-hidden rounded-[var(--radius-ctl)] border border-rule">
      {LANGS.map((l) => (
        <button
          key={l.code}
          type="button"
          lang={l.code}
          aria-pressed={lang === l.code}
          onClick={() => setLang(l.code)}
          className={cx("px-2.5 py-1 text-sm", lang === l.code ? "bg-ink text-paper" : "bg-paper text-ink hover:bg-canvas")}
        >
          {l.label}
        </button>
      ))}
    </div>
  );
}

export function AccountMenu() {
  const { me } = useCan();
  const { t } = useI18n();
  const router = useRouter();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!me) return null;
  const others = me.memberships.filter((m) => m.org_id !== me.active_org_id);
  return (
    <>
      <Button variant="ghost" size="sm" onClick={() => setOpen(true)} className="max-w-48">
        <span className="grid size-7 place-items-center rounded-full bg-sunk text-sm font-semibold">
          {me.user.full_name.slice(0, 1).toUpperCase()}
        </span>
        <span className="truncate max-md:hidden">{me.user.full_name}</span>
      </Button>
      <Dialog open={open} onClose={() => setOpen(false)} title={me.user.full_name}>
        <p className="text-muted">{me.user.email}</p>
        <p className="mt-1 text-sm text-muted">{me.memberships.find((m) => m.org_id === me.active_org_id)?.role_name}</p>
        {others.length ? (
          <div className="mt-5">
            <p className="mb-2 text-sm font-medium">{t("shell.switchBusiness")}</p>
            <ul className="flex flex-col gap-1">
              {others.map((m) => (
                <li key={m.org_id}>
                  <Button
                    variant="secondary"
                    className="w-full justify-between"
                    busy={busy}
                    onClick={async () => {
                      setBusy(true);
                      try {
                        await switchOrg(m.org_id);
                        qc.clear();
                        setOpen(false);
                        router.replace("/");
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    <span className="truncate">{m.org_name}</span>
                    <span className="text-sm text-muted">{m.role_name}</span>
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <div className="mt-6 border-t border-rule pt-4">
          <Button
            variant="danger"
            busy={busy}
            onClick={async () => {
              setBusy(true);
              await signOut();
              qc.clear();
              router.replace("/login");
            }}
          >
            <LogOut className="size-4" />
            {t("shell.signOut")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const org = useOrg().data;
  const { t } = useI18n();
  const c = useCan();
  const path = usePathname();
  const [drawer, setDrawer] = useState(false);
  const tabs = GROUPS.flatMap((g) => g.items).filter((i) => PHONE_TABS.includes(i.href) && i.show(c));

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[232px_1fr]">
      <aside className="sticky top-0 hidden h-dvh flex-col gap-6 overflow-y-auto border-r border-rule bg-canvas px-2 py-4 lg:flex">
        <Link href="/" className="px-3">
          <Brand />
        </Link>
        <NavList />
      </aside>

      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-rule bg-paper/95 px-3 backdrop-blur sm:px-5">
          <Button variant="ghost" size="sm" className="lg:hidden" onClick={() => setDrawer(true)} aria-label={t("shell.menu")}>
            <Menu className="size-5" />
          </Button>
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <span className="truncate font-heading text-[17px]">{org?.name}</span>
            {org?.is_demo ? <Badge tone="accent">{t("shell.demoData")}</Badge> : null}
          </div>
          <div className="flex items-center gap-2">
            <StoreSwitcher />
            <div className="max-sm:hidden">
              <LangSwitcher />
            </div>
            <AccountMenu />
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1280px] flex-1 px-3 pb-24 pt-5 sm:px-6 lg:pb-10">{children}</main>

        {tabs.length ? (
          <nav
            aria-label={t("nav.quick")}
            className="fixed inset-x-0 bottom-0 z-20 grid border-t border-rule bg-paper pb-[env(safe-area-inset-bottom)] lg:hidden"
            style={{ gridTemplateColumns: `repeat(${tabs.length + 1}, minmax(0, 1fr))` }}
          >
            {tabs.map((i) => {
              const Icon = i.icon;
              const active = path.startsWith(i.href);
              return (
                <Link
                  key={i.href}
                  href={i.href}
                  className={cx("flex flex-col items-center gap-0.5 py-2 text-[12px]", active ? "text-ink font-semibold" : "text-muted")}
                >
                  <Icon className="size-5" strokeWidth={active ? 2.2 : 1.8} />
                  {t(i.key)}
                </Link>
              );
            })}
            <button type="button" onClick={() => setDrawer(true)} className="flex flex-col items-center gap-0.5 py-2 text-[12px] text-muted">
              <Menu className="size-5" strokeWidth={1.8} />
              {t("shell.more")}
            </button>
          </nav>
        ) : null}
      </div>

      <Dialog open={drawer} onClose={() => setDrawer(false)} title={<Brand />}>
        <div className="mb-5 sm:hidden">
          <LangSwitcher />
        </div>
        <NavList onNavigate={() => setDrawer(false)} />
      </Dialog>
    </div>
  );
}
