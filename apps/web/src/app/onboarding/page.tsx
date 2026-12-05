"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AuthFrame } from "@/components/auth-frame";
import { ErrorNote, Loading } from "@/components/data";
import { Button, Field, Input, Select, cx } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { session } from "@/lib/session";
import { STATES } from "@/lib/states";

type Vertical = { code: string; label: string; modules: string[]; is_food: boolean; default_categories: string[] };

const GST = ["regular", "composition", "unregistered", "unknown"] as const;

export default function OnboardingPage() {
  const t = useT();
  const router = useRouter();
  const qc = useQueryClient();
  const me = useMe();
  const verticals = useQuery({ queryKey: ["verticals"], queryFn: () => get<Vertical[]>("/verticals", undefined, { noStore: true }) });
  const [f, setF] = useState({
    name: "",
    business_type: "",
    city: "",
    state_code: "",
    phone: "",
    gst_status: "unknown" as (typeof GST)[number],
    gstin: "",
    store_name: "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (!session.isSignedIn()) router.replace("/login?next=/onboarding");
  }, [router]);

  const needsGstin = f.gst_status === "regular" || f.gst_status === "composition";

  return (
    <AuthFrame title={t("onboarding.title")} sub={t("onboarding.sub")} wide>
      {me.data?.memberships.length ? (
        <p className="mb-5 rounded-[var(--radius-ctl)] bg-canvas px-3 py-2 text-sm">
          {t("onboarding.alreadyMember")}{" "}
          <button type="button" className="font-medium underline" onClick={() => router.replace("/")}>
            {t("onboarding.goToBusiness")}
          </button>
        </p>
      ) : null}
      <form
        className="flex flex-col gap-6"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          const st = STATES.find((s) => s.code === f.state_code);
          try {
            const res = await post<{ org: { id: string }; access_token: string }>(
              "/orgs",
              {
                name: f.name.trim(),
                business_type: f.business_type,
                city: f.city.trim() || null,
                state: st?.name ?? null,
                state_code: st?.code ?? null,
                phone: f.phone.trim() || null,
                gst_status: f.gst_status,
                gstin: needsGstin ? f.gstin.trim().toUpperCase() || null : null,
                store_name: f.store_name.trim() || null,
                timezone: "Asia/Kolkata",
              },
              { noStore: true },
            );
            session.setAccessToken(res.access_token);
            session.setOrg(res.org.id);
            qc.clear();
            router.replace("/overview");
          } catch (err) {
            setError(err);
            setBusy(false);
          }
        }}
      >
        <fieldset>
          <legend className="mb-2 font-medium">{t("onboarding.type")}</legend>
          {verticals.isPending ? (
            <Loading rows={2} />
          ) : verticals.isError ? (
            <ErrorNote error={verticals.error} onRetry={() => verticals.refetch()} />
          ) : (
            <div className="grid gap-2 sm:grid-cols-2">
              {verticals.data.map((v) => (
                <label
                  key={v.code}
                  className={cx(
                    "flex cursor-pointer flex-col gap-1 rounded-[var(--radius-ctl)] border p-3",
                    f.business_type === v.code ? "border-ink bg-canvas" : "border-rule hover:border-ink/40",
                  )}
                >
                  <span className="flex items-center gap-2">
                    <input
                      type="radio"
                      name="business_type"
                      required
                      className="accent-ink"
                      value={v.code}
                      checked={f.business_type === v.code}
                      onChange={() => setF({ ...f, business_type: v.code })}
                    />
                    <span className="font-medium">{t(`verticals.${v.code}`)}</span>
                  </span>
                  <span className="pl-6 text-sm text-muted">{t(`verticals.${v.code}Hint`)}</span>
                </label>
              ))}
            </div>
          )}
        </fieldset>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("onboarding.name")} required className="sm:col-span-2">
            {(id) => <Input id={id} required minLength={2} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />}
          </Field>
          <Field label={t("onboarding.city")}>
            {(id) => <Input id={id} value={f.city} onChange={(e) => setF({ ...f, city: e.target.value })} />}
          </Field>
          <Field label={t("onboarding.state")} hint={t("onboarding.stateHint")}>
            {(id) => (
              <Select id={id} value={f.state_code} onChange={(e) => setF({ ...f, state_code: e.target.value })}>
                <option value="">{t("common.choose")}</option>
                {STATES.map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("onboarding.phone")}>
            {(id) => <Input id={id} type="tel" inputMode="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} />}
          </Field>
          <Field label={t("onboarding.storeName")} hint={t("onboarding.storeNameHint")}>
            {(id) => <Input id={id} value={f.store_name} onChange={(e) => setF({ ...f, store_name: e.target.value })} />}
          </Field>
        </div>

        <fieldset className="flex flex-col gap-3">
          <legend className="mb-1 font-medium">{t("onboarding.gst")}</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {GST.map((g) => (
              <label key={g} className="flex cursor-pointer items-start gap-2 rounded-[var(--radius-ctl)] border border-rule p-2.5">
                <input
                  type="radio"
                  name="gst"
                  className="mt-1 accent-ink"
                  checked={f.gst_status === g}
                  onChange={() => setF({ ...f, gst_status: g })}
                />
                <span>
                  <span className="font-medium">{t(`gst.${g}`)}</span>
                  <span className="block text-sm text-muted">{t(`gst.${g}Hint`)}</span>
                </span>
              </label>
            ))}
          </div>
          {needsGstin ? (
            <Field label={t("onboarding.gstin")} hint={t("onboarding.gstinHint")} required>
              {(id) => (
                <Input
                  id={id}
                  required
                  maxLength={15}
                  pattern="[0-9]{2}[A-Za-z0-9]{13}"
                  className="uppercase tnum"
                  value={f.gstin}
                  onChange={(e) => setF({ ...f, gstin: e.target.value })}
                />
              )}
            </Field>
          ) : null}
        </fieldset>

        {error ? <ErrorNote error={error} /> : null}
        <Button type="submit" variant="primary" size="lg" busy={busy} disabled={!f.business_type}>
          {t("onboarding.create")}
        </Button>
      </form>
    </AuthFrame>
  );
}
