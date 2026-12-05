"use client";

/* Helpers shared by the back-office pages: debounced search, paged lists, figures, and form plumbing. */

import { useEffect, useState, type ReactNode } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { get, type Page } from "@/lib/api";
import { money, toNumber } from "@/lib/format";
import { useResetOn } from "@/lib/hooks";
import { useT } from "@/lib/i18n";
import { Input, cx } from "./ui";

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

export function SearchBox({ value, onChange, placeholder, className }: { value: string; onChange: (v: string) => void; placeholder?: string; className?: string }) {
  const t = useT();
  return (
    <div className={cx("relative min-w-48 flex-1 sm:max-w-80", className)}>
      <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted" />
      <Input
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder ?? t("common.search")}
        aria-label={placeholder ?? t("common.search")}
        className="pl-8"
      />
    </div>
  );
}

export function Toolbar({ children }: { children: ReactNode }) {
  return <div className="mb-3 flex flex-wrap items-center gap-2">{children}</div>;
}

/** A paged list endpoint ({items,total}) with offset state; keeps the previous page while the next loads. */
export function usePaged<T>(key: unknown[], path: string, params: Record<string, string | string[] | number | boolean | undefined>, limit = 50) {
  const [offset, setOffset] = useState(0);
  useResetOn(JSON.stringify(params), () => setOffset(0)); // new filters start at the first page
  const q = useQuery({
    queryKey: [...key, params, offset],
    queryFn: () => get<Page<T>>(path, { ...params, limit, offset }),
    placeholderData: keepPreviousData,
  });
  return { q, offset, setOffset, limit };
}

/** A mutation that refreshes the given query keys when it succeeds. */
export function useSave<V, R = unknown>(fn: (v: V) => Promise<R>, invalidate: unknown[][], onDone?: (r: R) => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (r) => {
      invalidate.forEach((k) => qc.invalidateQueries({ queryKey: k }));
      onDone?.(r);
    },
  });
}

export function Money({ v, paise, signed }: { v: string | number | null | undefined; paise?: boolean; signed?: boolean }) {
  const n = toNumber(v);
  return <span className={cx("tnum", signed && n < 0 && "text-khata", signed && n > 0 && "text-leaf")}>{money(v, paise)}</span>;
}

/** Numbers typed into forms: keep digits and one dot. */
export function decimalInput(v: string): string {
  const s = v.replace(/[^\d.]/g, "");
  const i = s.indexOf(".");
  return i < 0 ? s : s.slice(0, i + 1) + s.slice(i + 1).replace(/\./g, "");
}

/** Empty strings become null so optional numbers are left unset rather than sent as "". */
export function nn<T extends Record<string, unknown>>(o: T): T {
  return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v === "" ? null : v])) as T;
}

export function FormGrid({ children, cols = 2 }: { children: ReactNode; cols?: 1 | 2 | 3 }) {
  return <div className={cx("grid gap-4", cols === 2 && "sm:grid-cols-2", cols === 3 && "sm:grid-cols-3")}>{children}</div>;
}
