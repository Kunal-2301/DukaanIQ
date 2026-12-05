import { beforeEach, describe, expect, it } from "vitest";
import { session } from "./session";

beforeEach(() => session.clear());

describe("remembered data for starting offline", () => {
  it("is returned only for the business it was saved for", () => {
    session.remember("org", "org-1", { name: "Momos" });
    expect(session.cached("org", "org-1")).toEqual({ name: "Momos" });
    expect(session.cached("org", "org-2")).toBeUndefined();
    expect(session.cached("org", null)).toBeUndefined();
  });

  it("is forgotten on sign-out and when the session expires", () => {
    session.setTokens({ access_token: "a", refresh_token: "r", active_org_id: "org-1" });
    session.remember("me", "org-1", { user: { email: "owner@example.com" } });
    session.clear();
    expect(session.cached("me", "org-1")).toBeUndefined();
    session.setTokens({ access_token: "a", refresh_token: "r", active_org_id: "org-1" });
    session.remember("stores", "org-1", []);
    session.expired();
    expect(session.cached("stores", "org-1")).toBeUndefined();
  });

  it("is not saved without a scope", () => {
    session.remember("me", null, { x: 1 });
    expect(session.cached("me", "none")).toBeUndefined();
  });
});
