"use client";

/* Who is signed in, in which business and store, and what they may do. Permissions here only shape the interface;
   the API enforces them on every request. */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { get, post } from "./api";
import { DEFAULT_TZ } from "./format";
import { session } from "./session";
import { Loading, ErrorNote } from "@/components/data";
import { Button, Panel } from "@/components/ui";
import { useT } from "./i18n";

export type Membership = {
  org_id: string;
  org_name: string;
  business_type: string;
  role_code: string;
  role_name: string;
  is_demo: boolean;
  onboarding_status: string;
};
export type Me = {
  user: { id: string; email: string; full_name: string; phone: string | null; platform_role: string | null; preferred_language: string };
  memberships: Membership[];
  active_org_id: string | null;
  permissions: string[];
  role_code: string | null;
  enabled_modules: string[];
};
export type Org = {
  id: string;
  name: string;
  legal_name: string | null;
  business_type: "qsr" | "kirana" | "restaurant" | "retail";
  enabled_modules: string[];
  timezone: string;
  state_code: string | null;
  is_demo: boolean;
  onboarding_status: string;
  onboarding_completed_steps: string[];
  city: string | null;
  state: string | null;
  phone: string | null;
  email: string | null;
  address_line: string | null;
  pincode: string | null;
  financial_year_start_month: number;
  business_category: string | null;
  locale: string;
  currency: string;
  data_consent: Record<string, unknown>;
};
export type Store = {
  id: string;
  name: string;
  code: string;
  kind: string;
  city: string | null;
  state: string | null;
  state_code: string | null;
  bill_prefix: string;
  is_active: boolean;
  phone: string | null;
  address_line: string | null;
  pincode: string | null;
};

/** Re-render on sign-in, sign-out and store changes. */
export function useSessionVersion(): string {
  return useSyncExternalStore(
    (cb) => session.subscribe(cb),
    () => `${session.isSignedIn()}|${session.orgId()}|${session.storeId()}`,
    () => "ssr",
  );
}

/** Fetch, remember the answer on this device, and start from the remembered copy (always refetched at once), so a
 *  page that works offline (the POS) can open without a connection. The server still checks every request. */
function remembered<T>(name: string, scope: string | null, path: string) {
  return {
    queryFn: async () => {
      const data = await get<T>(path, undefined, { noStore: true });
      session.remember(name, scope, data);
      return data;
    },
    initialData: () => session.cached<T>(name, scope),
    initialDataUpdatedAt: 0,
    staleTime: 5 * 60_000,
  };
}

export function useMe() {
  const v = useSessionVersion();
  const scope = v === "ssr" ? null : (session.orgId() ?? "none"); // nothing remembered is read while hydrating
  return useQuery({
    queryKey: ["me", scope],
    ...remembered<Me>("me", scope, "/auth/me"),
    enabled: v !== "ssr" && session.isSignedIn(),
  });
}

export function useOrg() {
  const me = useMe();
  const org = me.data?.active_org_id ?? null;
  return useQuery({ queryKey: ["org", org], ...remembered<Org>("org", org, "/orgs/current"), enabled: !!org });
}

export function useStores() {
  const me = useMe();
  const org = me.data?.active_org_id ?? null;
  return useQuery({ queryKey: ["stores", org], ...remembered<Store[]>("stores", org, "/stores"), enabled: !!org });
}

/** Permission and module checks for the signed-in member. */
export function useCan() {
  const me = useMe().data;
  const perms = new Set(me?.permissions ?? []);
  const modules = new Set(me?.enabled_modules ?? []);
  return {
    can: (p: string) => perms.has(p),
    module: (m: string) => modules.has(m),
    me,
  };
}

/** store_id for analytics when the business has several stores (one store: the whole business). */
export function useAnalyticsStore(): string | undefined {
  const stores = useStores().data ?? [];
  useSessionVersion();
  return stores.length > 1 ? (session.storeId() ?? undefined) : undefined;
}

export function useTimezone(): string {
  return useOrg().data?.timezone ?? DEFAULT_TZ;
}

export async function signIn(email: string, password: string): Promise<void> {
  const t = await post<{ access_token: string; refresh_token: string; active_org_id: string | null }>(
    "/auth/login",
    { email, password, device_label: typeof navigator !== "undefined" ? navigator.userAgent.slice(0, 60) : undefined },
    { noRefresh: true, noStore: true },
  );
  session.clearCache(); // a new sign-in never starts from someone else's remembered data
  session.setTokens(t);
}

export async function signOut(): Promise<void> {
  try {
    await post("/auth/logout", {}, { noRefresh: true, noStore: true });
  } catch {
    /* offline or already expired: forget the session locally anyway */
  }
  session.clear();
}

export async function switchOrg(orgId: string): Promise<void> {
  const t = await post<{ access_token: string; refresh_token: string; active_org_id: string | null }>(
    "/auth/switch-org",
    { org_id: orgId },
    { noStore: true },
  );
  session.setTokens(t);
}

/** Pick the store for store-scoped requests: the saved one if still valid, else the first active store. */
export function useStoreSelection() {
  const stores = useStores();
  const v = useSessionVersion();
  useEffect(() => {
    const list = stores.data?.filter((s) => s.is_active) ?? [];
    if (!list.length) return;
    const cur = session.storeId();
    if (!cur || !list.some((s) => s.id === cur)) session.setStore(list[0].id);
  }, [stores.data, v]);
  return { stores: stores.data ?? [], storeId: session.storeId(), ready: !!session.storeId() || stores.isError };
}

/**
 * Guards a signed-in area: sends visitors to sign in, members without a business to onboarding, and checks the
 * platform role for the admin area. Renders children once the member and store are known.
 */
export function AuthGate({ children, platform }: { children: ReactNode; platform?: boolean }) {
  const router = useRouter();
  const path = usePathname();
  const qc = useQueryClient();
  const v = useSessionVersion();
  const me = useMe();
  const sel = useStoreSelection();
  const signedIn = v !== "ssr" && session.isSignedIn();

  useEffect(() => {
    return session.subscribe((reason) => {
      if (reason === "expired") {
        qc.clear();
        router.replace(`/login?next=${encodeURIComponent(path)}&expired=1`);
      }
    });
  }, [qc, router, path]);

  useEffect(() => {
    if (v === "ssr") return;
    if (!signedIn) router.replace(`/login?next=${encodeURIComponent(path)}`);
    else if (!platform && me.data && !me.data.active_org_id) {
      router.replace(me.data.user.platform_role ? "/admin" : "/onboarding");
    }
  }, [v, signedIn, me.data, platform, router, path]);

  if (v === "ssr" || !signedIn || me.isPending) return <FullPageLoading />;
  // a failed refresh keeps the remembered member (offline start of the POS); only stop when there is nothing
  const member = me.data;
  if (!member) {
    return (
      <div className="mx-auto max-w-lg p-8">
        <ErrorNote error={me.error} onRetry={() => me.refetch()} />
      </div>
    );
  }
  if (platform) return member.user.platform_role ? <>{children}</> : <NoPlatformAccess email={member.user.email} />;
  if (!member.active_org_id || !sel.ready) return <FullPageLoading />;
  return <>{children}</>;
}

export function FullPageLoading() {
  return (
    <div className="mx-auto max-w-md p-10">
      <Loading rows={3} />
    </div>
  );
}

/** The platform area opened by an account without a platform role: say so and offer the two ways out, instead of
 *  sending the person somewhere else without a word. */
function NoPlatformAccess({ email }: { email: string }) {
  const t = useT();
  const router = useRouter();
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  return (
    <main className="mx-auto max-w-lg p-8">
      <Panel title={t("admin.noAccess.title")}>
        <p className="text-ink">{t("admin.noAccess.body", { email })}</p>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button
            variant="primary"
            busy={busy}
            onClick={async () => {
              setBusy(true);
              await signOut();
              qc.clear();
              router.replace("/login?next=%2Fadmin");
            }}
          >
            {t("admin.noAccess.signInOther")}
          </Button>
          <Link href="/" className="inline-flex items-center px-2 text-sm underline underline-offset-2">
            {t("admin.toBusiness")}
          </Link>
        </div>
      </Panel>
    </main>
  );
}
