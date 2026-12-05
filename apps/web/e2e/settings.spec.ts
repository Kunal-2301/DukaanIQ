import { expect, test } from "@playwright/test";
import { apiAs, newBusiness, signIn, uniq } from "./helpers";

/* Acceptance: the owner trims the menu, sets a purchasing budget and adds a cashier; the cashier signs in with the
   temporary password and replaces it with their own. */

test("owner sets up the business and a new cashier changes their password", async ({ page }) => {
  await newBusiness(page);
  await page.goto("/settings");

  // a module switched off leaves the menu
  await expect(page.getByRole("link", { name: "Expenses" })).toBeVisible();
  await page.getByRole("checkbox", { name: "Expenses" }).uncheck();
  await page.getByRole("button", { name: "Save menu" }).click();
  await expect(page.getByRole("link", { name: "Expenses" })).toHaveCount(0);

  // purchasing budget
  await page.getByRole("button", { name: "Calendar and budgets" }).click();
  await page.getByRole("button", { name: "Set a budget" }).click();
  let dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Amount").fill("500");
  await dlg.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Buying, per week ₹500")).toBeVisible();
  const plan = await apiAs(page, "GET", "/intelligence/replenishment");
  expect(plan.budget).toBe("500.00");
  expect(plan.budget_source).toBe("purchasing_weekly");

  // add a cashier
  await page.getByRole("button", { name: "Team and roles" }).click();
  await page.getByRole("button", { name: "Add a person" }).click();
  dlg = page.locator("dialog[open]");
  const email = `e2e.cashier.${uniq()}@example.com`;
  await dlg.getByLabel("Name").fill("Asha Counter");
  await dlg.getByLabel("Email").fill(email);
  await dlg.getByLabel("Role").selectOption({ label: "Cashier" });
  const temp = await dlg.getByLabel("Temporary password").inputValue();
  expect(temp.length).toBeGreaterThanOrEqual(8);
  await dlg.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.locator("dialog[open]").getByText("Person added")).toBeVisible();
  await expect(page.locator("dialog[open]").getByText(temp)).toBeVisible();
  await page.locator("dialog[open]").getByRole("button", { name: "Close" }).last().click();
  await expect(page.getByRole("cell", { name: /Asha Counter/ })).toBeVisible();

  // the cashier replaces the temporary password
  await page.evaluate(() => localStorage.clear());
  await signIn(page, email, temp);
  await page.goto("/settings");
  await page.getByRole("button", { name: "Your account" }).click();
  await page.getByLabel("Current password").fill(temp);
  await page.getByLabel("New password").fill("Asha-Counter-7");
  await page.getByLabel("Type it again").fill("Asha-Counter-7");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText("Password changed.")).toBeVisible();
  const old = await page.request.post("/api/v1/auth/login", { data: { email, password: temp } });
  expect(old.status()).toBe(401);
  const now = await page.request.post("/api/v1/auth/login", { data: { email, password: "Asha-Counter-7" } });
  expect(now.ok()).toBeTruthy();
});
