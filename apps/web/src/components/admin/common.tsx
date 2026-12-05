"use client";

import { Copy } from "lucide-react";
import { Button, Textarea } from "@/components/ui";
import { useCan } from "@/lib/auth";
import { useT } from "@/lib/i18n";

export const LIMIT_KEYS = ["branches", "employees", "pos_devices", "products", "monthly_transactions", "storage_mb", "ai_tokens_monthly"] as const;
export const FEATURE_KEYS = ["forecasting", "advanced_analytics", "ai_assistant", "document_ai", "edge_server"] as const;
export const SUPPORT_LEVELS = ["", "email", "phone", "priority"] as const;

/** Platform staff role: support staff read and answer; only super admins change plans, licences and businesses. */
export function useStaff() {
  const role = useCan().me?.user.platform_role ?? null;
  return { role, isSuper: role === "super_admin" };
}

export function Json({ value }: { value: unknown }) {
  return <pre className="max-h-64 overflow-auto rounded-[var(--radius-ctl)] bg-canvas p-2 text-xs">{JSON.stringify(value, null, 2)}</pre>;
}

/** Count chips for a {key: count} breakdown. */
export function Counts({ data, label, empty }: { data: Record<string, number>; label: (k: string) => string; empty?: string }) {
  const entries = Object.entries(data);
  if (!entries.length) return <p className="text-sm text-muted">{empty ?? "—"}</p>;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
      {entries.map(([k, n]) => (
        <li key={k}>
          {label(k)} <span className="font-semibold tnum">{n}</span>
        </li>
      ))}
    </ul>
  );
}

/** A key or token the server shows only once: read-only, copyable, with the warning beside it. */
export function Secret({ value, label, note }: { value: string; label: string; note: string }) {
  const t = useT();
  return (
    <div>
      <Textarea readOnly value={value} aria-label={label} className="tnum min-h-20 text-sm break-all" onFocus={(e) => e.currentTarget.select()} />
      <Button className="mt-2" size="sm" onClick={() => void navigator.clipboard?.writeText(value)}>
        <Copy className="size-4" />
        {t("settings.copy")}
      </Button>
      <p className="mt-3 rounded-[var(--radius-ctl)] bg-amber-wash px-3 py-2 text-sm">{note}</p>
    </div>
  );
}

/** Estimated US dollar costs are tiny per call: two decimals, or "under $0.01". */
export function usd(v: string | number): string {
  const n = Number(v);
  if (!n) return "0";
  return n < 0.01 ? "<0.01" : n.toFixed(2);
}
