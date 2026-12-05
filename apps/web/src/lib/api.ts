/* API client: same-origin /api/v1, bearer tokens, one refresh on an expired session, the backend's error model. */

import { session } from "./session";

export const API_BASE = "/api/v1";

export type ErrorBody = { error: { code: string; message: string; details?: Record<string, unknown> } };

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
  /** True when the request never reached the server (offline, DNS, refused). */
  get isNetwork(): boolean {
    return this.status === 0;
  }
}

export type Page<T> = { items: T[]; total: number; limit?: number; offset?: number };

type Query = Record<string, string | number | boolean | null | undefined | string[]>;

export type RequestOptions = {
  method?: string;
  body?: unknown;
  query?: Query;
  /** Send without the store header (org-level endpoints that do not take one). */
  noStore?: boolean;
  signal?: AbortSignal;
  /** Do not try to refresh the session on 401 (used by the refresh and login calls themselves). */
  noRefresh?: boolean;
  /** Send for this business/store instead of the current ones (bills queued offline replay where they were taken). */
  orgId?: string;
  storeId?: string;
};

export function buildUrl(path: string, query?: Query): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => qs.append(k, x));
    else qs.set(k, String(v));
  }
  const s = qs.toString();
  return `${API_BASE}${path}${s ? `?${s}` : ""}`;
}

async function parseError(res: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* not JSON */
  }
  const e = (body as ErrorBody | null)?.error;
  if (e && typeof e.code === "string") return new ApiError(res.status, e.code, e.message, e.details ?? {});
  return new ApiError(res.status, "http_error", res.statusText || `HTTP ${res.status}`);
}

let refreshing: Promise<boolean> | null = null;

/** Exchange the refresh token for a new pair. Concurrent callers share one request. */
export function refreshSession(fetchImpl: typeof fetch = fetch): Promise<boolean> {
  if (refreshing) return refreshing;
  const rt = session.refreshToken();
  if (!rt) return Promise.resolve(false);
  refreshing = (async () => {
    try {
      const res = await fetchImpl(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: rt }),
      });
      if (!res.ok) {
        session.expired(); // refused: sign out and let the app clear cached data and say why
        return false;
      }
      session.setTokens(await res.json());
      return true;
    } catch {
      return false; // offline: keep the tokens, the next online request retries
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
}

export function authHeaders(opts: { noStore?: boolean; orgId?: string; storeId?: string } = {}): Record<string, string> {
  const h: Record<string, string> = {};
  const t = session.accessToken();
  if (t) h.Authorization = `Bearer ${t}`;
  const org = opts.orgId ?? session.orgId();
  if (org) h["X-Org-Id"] = org;
  const store = opts.storeId ?? session.storeId();
  if (store && !opts.noStore) h["X-Store-Id"] = store;
  return h;
}

export async function apiFetch(path: string, opts: RequestOptions = {}, fetchImpl: typeof fetch = fetch): Promise<Response> {
  const isForm = typeof FormData !== "undefined" && opts.body instanceof FormData;
  const send = () =>
    fetchImpl(buildUrl(path, opts.query), {
      method: opts.method ?? (opts.body === undefined ? "GET" : "POST"),
      headers: {
        Accept: "application/json",
        ...(opts.body !== undefined && !isForm ? { "Content-Type": "application/json" } : {}),
        ...authHeaders(opts),
      },
      body: opts.body === undefined ? undefined : isForm ? (opts.body as FormData) : JSON.stringify(opts.body),
      signal: opts.signal,
    });
  let res: Response;
  try {
    res = await send();
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    throw new ApiError(0, "network_error", "Cannot reach the server");
  }
  if (res.status === 401 && !opts.noRefresh && session.refreshToken()) {
    const err = await parseError(res.clone());
    if (err.code === "token_expired" && (await refreshSession(fetchImpl))) {
      try {
        res = await send();
      } catch {
        throw new ApiError(0, "network_error", "Cannot reach the server");
      }
    }
  }
  if (!res.ok) {
    const err = await parseError(res);
    if (res.status === 401 && !opts.noRefresh && session.isSignedIn()) session.expired();
    throw err;
  }
  return res;
}

export async function api<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await apiFetch(path, opts);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export const get = <T>(path: string, query?: Query, opts: RequestOptions = {}) => api<T>(path, { ...opts, query });
export const post = <T>(path: string, body: unknown = {}, opts: RequestOptions = {}) =>
  api<T>(path, { ...opts, method: "POST", body });
export const put = <T>(path: string, body: unknown, opts: RequestOptions = {}) => api<T>(path, { ...opts, method: "PUT", body });
export const patch = <T>(path: string, body: unknown, opts: RequestOptions = {}) =>
  api<T>(path, { ...opts, method: "PATCH", body });
export const del = <T>(path: string, opts: RequestOptions = {}) => api<T>(path, { ...opts, method: "DELETE" });

/** Download a binary response (report exports, receipts) and hand it to the browser. */
export async function download(path: string, query: Query, filename: string): Promise<void> {
  const res = await apiFetch(path, { query });
  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") ?? "";
  const m = /filename="?([^";]+)"?/.exec(cd);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = m?.[1] ?? filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
