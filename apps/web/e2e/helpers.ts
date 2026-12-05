import { expect, type Page } from "@playwright/test";

export const DEMO_PASSWORD = "Demo-Passw0rd!";

export function uniq(): string {
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

/** Call the API as the signed-in user (token and business from the page's session). */
export async function apiAs(page: Page, method: string, path: string, body?: unknown) {
  const auth = await page.evaluate(() => ({
    token: localStorage.getItem("diq.access"),
    org: localStorage.getItem("diq.org"),
    store: localStorage.getItem("diq.store"),
  }));
  const res = await page.request.fetch(`/api/v1${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${auth.token}`,
      ...(auth.org ? { "X-Org-Id": auth.org } : {}),
      ...(auth.store ? { "X-Store-Id": auth.store } : {}),
    },
    data: body,
  });
  expect(res.ok(), `${method} ${path}: ${res.status()} ${await res.text()}`).toBeTruthy();
  return res.json();
}

export async function signIn(page: Page, email: string, password: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
}

/** Register a new owner and create a GST-registered quick-service business through the interface. */
export async function newBusiness(page: Page): Promise<{ email: string; password: string; name: string }> {
  const email = `e2e.${uniq()}@example.com`;
  const password = "Counter-2026";
  const name = `E2E Momos ${uniq()}`;
  await page.goto("/register");
  await page.getByLabel("Your name").fill("E2E Owner");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL("**/onboarding");
  await page.getByText("Fast food / QSR").click();
  await page.getByLabel("Business name").fill(name);
  await page.getByLabel("City").fill("New Delhi");
  await page.getByLabel("State").selectOption({ label: "Delhi" });
  await page.getByText("Registered (regular)").click();
  await page.getByLabel("GSTIN").fill("07AAACE2026E1Z5");
  await page.getByRole("button", { name: "Create business" }).click();
  await page.waitForURL("**/overview");
  return { email, password, name };
}
