import { expect, test } from "@playwright/test";
import { DEMO_PASSWORD, signIn } from "./helpers";

/* Read-only checks against the demo data (skipped when the demo has not been seeded). */

test.beforeEach(async ({ page }) => {
  const res = await page.request.post("/api/v1/auth/login", { data: { email: "demo.momos@example.com", password: DEMO_PASSWORD } });
  test.skip(!res.ok(), "demo data not seeded (uv run python -m app.scripts.seed_demo)");
});

test("owner sees today's figures, the action centre and the trend from real records", async ({ page }) => {
  await signIn(page, "demo.momos@example.com", DEMO_PASSWORD);
  await expect(page).toHaveURL(/\/overview/);
  await expect(page.getByText("Net sales today")).toBeVisible();
  await expect(page.getByText(/^₹[\d,]+$/).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Action centre" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Last 30 days" })).toBeVisible();
  await expect(page.getByText("Demo business: synthetic data")).toBeVisible();
});

test("the interface switches to Hindi", async ({ page }) => {
  await signIn(page, "demo.momos@example.com", DEMO_PASSWORD);
  await page.getByRole("button", { name: "हिन्दी" }).first().click();
  await expect(page.getByRole("heading", { name: "सारांश" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "hi");
});

test("a cashier lands on billing and cannot open the owner's figures", async ({ page }) => {
  await signIn(page, "demo.momos.cashier@example.com", DEMO_PASSWORD);
  await expect(page).toHaveURL(/\/pos/);
  const res = await page.evaluate(async () => {
    const r = await fetch("/api/v1/analytics/overview", { headers: { Authorization: `Bearer ${localStorage.getItem("diq.access")}` } });
    return r.status;
  });
  expect(res).toBe(403);
});
