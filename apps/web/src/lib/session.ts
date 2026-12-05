/* Session state kept in localStorage: tokens, the active business and the chosen store. Works without a window
   (tests, server rendering) by falling back to an in-memory map. */

type Tokens = { access_token: string; refresh_token: string; active_org_id?: string | null };

const K = {
  access: "diq.access",
  refresh: "diq.refresh",
  org: "diq.org",
  store: "diq.store",
} as const;

const CACHE = "diq.cache.";
const CACHED = ["me", "org", "stores"] as const;

const memory = new Map<string, string>();

function store(): Pick<Storage, "getItem" | "setItem" | "removeItem"> {
  if (typeof window !== "undefined" && window.localStorage) return window.localStorage;
  return {
    getItem: (k) => memory.get(k) ?? null,
    setItem: (k, v) => void memory.set(k, v),
    removeItem: (k) => void memory.delete(k),
  };
}

const listeners = new Set<(reason: "expired" | "changed") => void>();

export const session = {
  accessToken: () => store().getItem(K.access),
  refreshToken: () => store().getItem(K.refresh),
  orgId: () => store().getItem(K.org),
  storeId: () => store().getItem(K.store),
  isSignedIn: () => !!store().getItem(K.refresh),

  setTokens(t: Tokens) {
    const s = store();
    s.setItem(K.access, t.access_token);
    s.setItem(K.refresh, t.refresh_token);
    if (t.active_org_id) {
      if (s.getItem(K.org) !== t.active_org_id) s.removeItem(K.store);
      s.setItem(K.org, t.active_org_id);
    }
    listeners.forEach((l) => l("changed"));
  },
  setAccessToken(token: string) {
    store().setItem(K.access, token);
  },
  setOrg(id: string | null) {
    const s = store();
    if (id) s.setItem(K.org, id);
    else s.removeItem(K.org);
    s.removeItem(K.store);
    listeners.forEach((l) => l("changed"));
  },
  setStore(id: string | null) {
    if (id) store().setItem(K.store, id);
    else store().removeItem(K.store);
    listeners.forEach((l) => l("changed"));
  },
  clear() {
    const s = store();
    Object.values(K).forEach((k) => s.removeItem(k));
    this.clearCache();
    listeners.forEach((l) => l("changed"));
  },
  /** Last good copies of the member, business and stores, so the POS can start without a connection. */
  cached<T>(name: string, scope: string | null): T | undefined {
    if (!scope) return undefined;
    try {
      const raw = store().getItem(CACHE + name);
      const c = raw ? (JSON.parse(raw) as { scope: string; data: T }) : null;
      return c && c.scope === scope ? c.data : undefined;
    } catch {
      return undefined;
    }
  },
  remember(name: string, scope: string | null, data: unknown) {
    if (!scope) return;
    try {
      store().setItem(CACHE + name, JSON.stringify({ scope, data }));
    } catch {
      /* storage full or disabled: the app works online without it */
    }
  },
  clearCache() {
    const s = store();
    for (const name of CACHED) s.removeItem(CACHE + name);
  },
  /** The server refused the session: clear it and tell the app (which sends the user to sign in). */
  expired() {
    this.clear();
    listeners.forEach((l) => l("expired"));
  },
  subscribe(fn: (reason: "expired" | "changed") => void) {
    listeners.add(fn);
    return () => void listeners.delete(fn);
  },
};
