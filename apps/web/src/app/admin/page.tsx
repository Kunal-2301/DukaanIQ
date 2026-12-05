"use client";

import { ActivitySection } from "@/components/admin/activity";
import { BusinessesSection } from "@/components/admin/businesses";
import { LicencesSection } from "@/components/admin/licences";
import { OverviewSection } from "@/components/admin/overview";
import { PlansSection } from "@/components/admin/plans";
import { RegulatorySection } from "@/components/admin/regulatory";
import { SupportQueue } from "@/components/admin/support";
import { PageHeader, Tabs, cx } from "@/components/ui";
import { useHash } from "@/lib/hooks";
import { useT } from "@/lib/i18n";

const SECTIONS = [
  { key: "overview", Body: OverviewSection },
  { key: "businesses", Body: BusinessesSection },
  { key: "support", Body: SupportQueue },
  { key: "plans", Body: PlansSection },
  { key: "licences", Body: LicencesSection },
  { key: "regulatory", Body: RegulatorySection },
  { key: "activity", Body: ActivitySection },
] as const;

export default function AdminPage() {
  const t = useT();
  const [key, choose] = useHash();
  const current = SECTIONS.find((s) => s.key === key) ?? SECTIONS[0];
  const Body = current.Body;
  return (
    <>
      <PageHeader title={t("admin.title")} sub={t("admin.sub")} />
      <div className="lg:grid lg:grid-cols-[13rem_1fr] lg:gap-6">
        <nav aria-label={t("admin.title")} className="max-lg:hidden">
          <ul className="sticky top-18 flex flex-col">
            {SECTIONS.map((s) => (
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
                  {t(`admin.sections.${s.key}`)}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <Tabs className="mb-4 lg:hidden" value={current.key} onChange={choose} items={SECTIONS.map((s) => ({ key: s.key, label: t(`admin.sections.${s.key}`) }))} />
        <div className="flex min-w-0 flex-col gap-4">
          <Body />
        </div>
      </div>
    </>
  );
}
