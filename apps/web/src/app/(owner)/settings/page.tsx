"use client";

import { AccountSection } from "@/components/settings/account";
import { BusinessSection } from "@/components/settings/business";
import { PlanningSection } from "@/components/settings/planning";
import { PlanSection } from "@/components/settings/plan";
import { StoresSection } from "@/components/settings/stores";
import { SupportSection } from "@/components/settings/support";
import { SyncSection } from "@/components/settings/sync";
import { TaxSection } from "@/components/settings/tax";
import { TeamSection } from "@/components/settings/team";
import { PageHeader, Tabs, cx } from "@/components/ui";
import { useCan } from "@/lib/auth";
import { useHash } from "@/lib/hooks";
import { useT } from "@/lib/i18n";

type Can = ReturnType<typeof useCan>;
const SECTIONS = [
  { key: "business", show: () => true, Body: BusinessSection },
  { key: "account", show: () => true, Body: AccountSection },
  { key: "stores", show: () => true, Body: StoresSection },
  { key: "team", show: (c: Can) => c.can("users.manage") || c.can("roles.manage"), Body: TeamSection },
  { key: "tax", show: () => true, Body: TaxSection },
  { key: "planning", show: () => true, Body: PlanningSection },
  { key: "plan", show: () => true, Body: PlanSection },
  { key: "sync", show: (c: Can) => c.can("sync.manage"), Body: SyncSection },
  { key: "support", show: (c: Can) => c.can("support.use"), Body: SupportSection },
] as const;

export default function SettingsPage() {
  const t = useT();
  const c = useCan();
  const visible = SECTIONS.filter((s) => s.show(c));
  const [key, choose] = useHash();
  const current = visible.find((s) => s.key === key) ?? visible[0];
  const Body = current.Body;
  return (
    <>
      <PageHeader title={t("settings.title")} sub={t("settings.sub")} />
      <div className="lg:grid lg:grid-cols-[13rem_1fr] lg:gap-6">
        <nav aria-label={t("settings.title")} className="max-lg:hidden">
          <ul className="sticky top-4 flex flex-col">
            {visible.map((s) => (
              <li key={s.key}>
                <button
                  type="button"
                  aria-current={s.key === current.key ? "page" : undefined}
                  onClick={() => choose(s.key)}
                  className={cx(
                    "w-full border-l-2 px-3 py-2 text-left text-[15px]",
                    s.key === current.key ? "border-ink bg-paper font-semibold text-ink" : "border-rule text-ink-soft hover:bg-sunk hover:text-ink",
                  )}
                >
                  {t(`settings.sections.${s.key}`)}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <Tabs
          className="mb-4 lg:hidden"
          value={current.key}
          onChange={choose}
          items={visible.map((s) => ({ key: s.key, label: t(`settings.sections.${s.key}`) }))}
        />
        <div className="flex min-w-0 flex-col gap-4">
          <Body />
        </div>
      </div>
    </>
  );
}
