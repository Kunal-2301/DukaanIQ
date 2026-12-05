import { beforeEach, describe, expect, it } from "vitest";
import { ApiError, apiFetch, buildUrl, refreshSession } from "./api";
import { session } from "./session";

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const expired = () => json(401, { error: { code: "token_expired", message: "Session expired" } });

type Call = { url: string; init?: RequestInit };
function fakeFetch(responses: (Response | Error)[]) {
  const calls: Call[] = [];
  const fn = (async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const r = responses.shift();
    if (!r) throw new Error(`unexpected request ${url}`);
    if (r instanceof Error) throw r;
    return r;
  }) as unknown as typeof fetch;
  return { fn, calls };
}
const header = (c: Call, name: string) => (c.init?.headers as Record<string, string>)[name];

beforeEach(() => {
  session.clear();
  session.setTokens({ access_token: "old-access", refresh_token: "refresh-1", active_org_id: "org-1" });
  session.setStore("store-1");
});

describe("buildUrl", () => {
  it("drops empty values and repeats arrays", () => {
    expect(buildUrl("/sales", { q: "", status: undefined, limit: 20, ids: ["a", "b"], flag: false })).toBe("/api/v1/sales?limit=20&ids=a&ids=b&flag=false");
    expect(buildUrl("/me")).toBe("/api/v1/me");
  });
});

describe("apiFetch", () => {
  it("sends the token, business and store; noStore leaves the store out", async () => {
    const f = fakeFetch([json(200, {}), json(200, {})]);
    await apiFetch("/products", {}, f.fn);
    expect(header(f.calls[0], "Authorization")).toBe("Bearer old-access");
    expect(header(f.calls[0], "X-Org-Id")).toBe("org-1");
    expect(header(f.calls[0], "X-Store-Id")).toBe("store-1");
    await apiFetch("/orgs/current", { noStore: true }, f.fn);
    expect(header(f.calls[1], "X-Store-Id")).toBeUndefined();
  });

  it("turns the backend error model into ApiError", async () => {
    const f = fakeFetch([json(409, { error: { code: "insufficient_stock", message: "Only 2 left", details: { available: "2" } } })]);
    const err = await apiFetch("/sales", { body: {} }, f.fn).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: "insufficient_stock", message: "Only 2 left", details: { available: "2" } });
  });

  it("reports a non-JSON failure by its HTTP status", async () => {
    const f = fakeFetch([new Response("<html>bad gateway</html>", { status: 502, statusText: "Bad Gateway" })]);
    await expect(apiFetch("/x", {}, f.fn)).rejects.toMatchObject({ status: 502, code: "http_error", message: "Bad Gateway" });
  });

  it("marks an unreachable server as a network error", async () => {
    const f = fakeFetch([new TypeError("Failed to fetch")]);
    const err = (await apiFetch("/x", {}, f.fn).catch((e: unknown) => e)) as ApiError;
    expect(err.isNetwork).toBe(true);
    expect(err.code).toBe("network_error");
  });

  it("refreshes an expired session once and retries with the new token", async () => {
    const f = fakeFetch([expired(), json(200, { access_token: "new-access", refresh_token: "refresh-2" }), json(200, { ok: true })]);
    const res = await apiFetch("/products", {}, f.fn);
    expect(await res.json()).toEqual({ ok: true });
    expect(f.calls.map((c) => c.url)).toEqual(["/api/v1/products", "/api/v1/auth/refresh", "/api/v1/products"]);
    expect(JSON.parse(String(f.calls[1].init?.body))).toEqual({ refresh_token: "refresh-1" });
    expect(header(f.calls[2], "Authorization")).toBe("Bearer new-access");
    expect(session.refreshToken()).toBe("refresh-2");
  });

  it("signs out when the refresh is refused", async () => {
    let reason = "";
    const off = session.subscribe((r) => (reason = r === "expired" ? r : reason));
    const f = fakeFetch([expired(), json(401, { error: { code: "invalid_token", message: "Refresh token revoked" } })]);
    await expect(apiFetch("/products", {}, f.fn)).rejects.toMatchObject({ status: 401, code: "token_expired" });
    expect(session.isSignedIn()).toBe(false);
    expect(reason).toBe("expired");
    off();
  });

  it("does not refresh for other 401s, such as a wrong password", async () => {
    const f = fakeFetch([json(401, { error: { code: "invalid_credentials", message: "Wrong email or password" } })]);
    await expect(apiFetch("/auth/login", { body: {}, noRefresh: true }, f.fn)).rejects.toMatchObject({ code: "invalid_credentials" });
    expect(f.calls).toHaveLength(1);
    expect(session.isSignedIn()).toBe(true);
  });
});

describe("refreshSession", () => {
  it("shares one request between concurrent callers", async () => {
    const f = fakeFetch([json(200, { access_token: "a2", refresh_token: "r2" })]);
    const [a, b] = await Promise.all([refreshSession(f.fn), refreshSession(f.fn)]);
    expect([a, b]).toEqual([true, true]);
    expect(f.calls).toHaveLength(1);
  });

  it("keeps the tokens when offline so a later request can retry", async () => {
    const f = fakeFetch([new TypeError("Failed to fetch")]);
    expect(await refreshSession(f.fn)).toBe(false);
    expect(session.refreshToken()).toBe("refresh-1");
  });
});
