"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { ErrorNote } from "@/components/data";
import { FullPageLoading, useMe, useSessionVersion } from "@/lib/auth";
import { session } from "@/lib/session";

/** Sends each person to where they work: owners and managers to the overview, cashiers to billing. */
export default function Home() {
  const router = useRouter();
  const v = useSessionVersion();
  const me = useMe();
  useEffect(() => {
    if (v === "ssr") return;
    if (!session.isSignedIn()) return router.replace("/login");
    const m = me.data;
    if (!m) return;
    if (!m.active_org_id) return router.replace(m.user.platform_role ? "/admin" : "/onboarding");
    const perms = new Set(m.permissions);
    if (perms.has("analytics.view")) router.replace("/overview");
    else if (perms.has("sales.create")) router.replace("/pos");
    else router.replace("/settings");
  }, [v, me.data, router]);
  if (me.isError && !me.data)
    return (
      <div className="mx-auto max-w-lg p-8">
        <ErrorNote error={me.error} onRetry={() => me.refetch()} />
      </div>
    );
  return <FullPageLoading />;
}
