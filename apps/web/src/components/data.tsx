"use client";

/* Tables and the three non-happy states (loading, empty, error). Error text is the server's own message; the code
   is shown small so support can trace it. */

import type { ReactNode } from "react";
import { AlertTriangle, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { Button, cx } from "./ui";

export type Column<T> = {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  align?: "left" | "right" | "center";
  className?: string;
  /** hide below this breakpoint */
  hideBelow?: "sm" | "md" | "lg";
};

const HIDE = { sm: "max-sm:hidden", md: "max-md:hidden", lg: "max-lg:hidden" };

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  onRowClick,
  empty,
  dense,
  footer,
}: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (r: T) => string;
  onRowClick?: (r: T) => void;
  empty?: ReactNode;
  dense?: boolean;
  footer?: ReactNode;
}) {
  if (!rows.length && empty) return <>{empty}</>;
  return (
    <div className="-mx-4 overflow-x-auto">
      <table className="w-full border-collapse text-[15px]">
        <thead>
          <tr className="border-b border-rule text-left text-sm text-muted">
            {columns.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={cx(
                  "px-4 py-2 font-medium first:pl-4",
                  c.align === "right" && "text-right",
                  c.align === "center" && "text-center",
                  c.hideBelow && HIDE[c.hideBelow],
                  c.className,
                )}
              >
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={rowKey(r)}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
              onKeyDown={
                onRowClick
                  ? (e) => {
                      if (e.key === "Enter") onRowClick(r);
                    }
                  : undefined
              }
              tabIndex={onRowClick ? 0 : undefined}
              className={cx("border-b border-rule/70 last:border-0", onRowClick && "cursor-pointer hover:bg-canvas")}
            >
              {columns.map((c) => (
                <td
                  key={c.key}
                  className={cx(
                    "px-4 align-top",
                    dense ? "py-1.5" : "py-2.5",
                    c.align === "right" && "text-right tnum",
                    c.align === "center" && "text-center",
                    c.hideBelow && HIDE[c.hideBelow],
                    c.className,
                  )}
                >
                  {c.cell(r)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {footer ? <tfoot>{footer}</tfoot> : null}
      </table>
    </div>
  );
}

export function Pager({
  total,
  limit,
  offset,
  onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  const t = useT();
  if (total <= limit) return null;
  const from = offset + 1;
  const to = Math.min(offset + limit, total);
  return (
    <div className="mt-3 flex items-center justify-end gap-2 text-sm text-muted">
      <span className="tnum">{t("common.range", { from, to, total })}</span>
      <Button size="sm" variant="ghost" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        <ChevronLeft className="size-4" />
        <span className="sr-only">{t("common.previous")}</span>
      </Button>
      <Button size="sm" variant="ghost" disabled={to >= total} onClick={() => onChange(offset + limit)}>
        <ChevronRight className="size-4" />
        <span className="sr-only">{t("common.next")}</span>
      </Button>
    </div>
  );
}

export function Loading({ rows = 4, className }: { rows?: number; className?: string }) {
  const t = useT();
  return (
    <div className={cx("space-y-2", className)} role="status" aria-label={t("common.loading")}>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-9 animate-pulse rounded bg-sunk" style={{ opacity: 1 - i * 0.15 }} />
      ))}
    </div>
  );
}

export function Empty({ title, children, action }: { title: ReactNode; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-2 py-6">
      <p className="font-heading text-[17px]">{title}</p>
      {children ? <div className="max-w-[60ch] text-muted">{children}</div> : null}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}

export function ErrorNote({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const t = useT();
  const e = error instanceof ApiError ? error : null;
  const message = e
    ? e.isNetwork
      ? t("errors.network")
      : e.status === 403
        ? t("errors.forbidden")
        : e.message
    : t("errors.unexpected");
  // request validation (422): list each field's problem in the server's words
  const fieldErrors =
    e?.code === "validation_failed" && Array.isArray(e.details.errors)
      ? (e.details.errors as { loc: (string | number)[]; msg: string }[]).map(
          (x) => `${String(x.loc[x.loc.length - 1] ?? "").replace(/_/g, " ")}: ${x.msg.replace(/^Value error, /, "")}`,
        )
      : [];
  return (
    <div role="alert" className="flex flex-wrap items-start gap-3 rounded-[var(--radius-ctl)] border border-khata/30 bg-khata-wash px-3 py-2.5">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-khata" />
      <div className="min-w-0 flex-1">
        <p className="text-ink">{fieldErrors.length ? t("errors.checkFields") : message}</p>
        {fieldErrors.length ? (
          <ul className="mt-1 list-disc pl-5 text-sm text-ink">
            {fieldErrors.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        ) : null}
        {e && !e.isNetwork ? <p className="text-xs text-muted">{e.code}</p> : null}
      </div>
      {onRetry ? (
        <Button size="sm" variant="ghost" onClick={onRetry}>
          <RefreshCw className="size-3.5" />
          {t("common.retry")}
        </Button>
      ) : null}
    </div>
  );
}

/**
 * Renders loading / error / children for a TanStack query result. When a refresh fails but earlier data is still
 * held, the data stays on screen under the error so the page does not go blank.
 */
export function QueryState({
  q,
  children,
  rows,
}: {
  q: { isPending: boolean; isError: boolean; error: unknown; data?: unknown; refetch: () => unknown };
  children: ReactNode;
  rows?: number;
}) {
  if (q.isPending) return <Loading rows={rows} />;
  if (q.isError && q.data === undefined) return <ErrorNote error={q.error} onRetry={() => q.refetch()} />;
  return (
    <>
      {q.isError ? <ErrorNote error={q.error} onRetry={() => q.refetch()} /> : null}
      {children}
    </>
  );
}
