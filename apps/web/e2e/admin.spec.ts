import { expect, test } from "@playwright/test";
import { apiAs, newBusiness, signIn, uniq } from "./helpers";

/* Acceptance: platform staff answer a business's support request, create a plan, put the business on it and issue a
   licence. Needs a platform account (python -m app.platform.cli grant <email> super_admin). */

const ADMIN = process.env.E2E_ADMIN_EMAIL;
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? "Demo-Passw0rd!";

test("platform admin handles support, plans, subscriptions and licences", async ({ page }) => {
  test.skip(!ADMIN, "set E2E_ADMIN_EMAIL to a super admin account");
  const shop = await newBusiness(page);
  await apiAs(page, "POST", "/support/requests", { subject: "Printer not printing", body: "The bill printer stopped after an update.", category: "technical" });

  await page.evaluate(() => localStorage.clear());
  await signIn(page, ADMIN!, ADMIN_PASSWORD);
  await page.goto("/admin#support");

  // answer the request
  await page.getByRole("button", { name: /Printer not printing/ }).first().click();
  let dlg = page.locator("dialog[open]");
  await expect(dlg.getByText(shop.name)).toBeVisible();
  await dlg.getByLabel("Reply").fill("Please restart the printer and try a test print.");
  await dlg.getByRole("button", { name: "Send reply" }).click();
  await expect(dlg.getByText("Please restart the printer")).toBeVisible();
  await expect(dlg.getByLabel("Status")).toHaveValue("in_progress");
  await dlg.getByRole("button", { name: "Close" }).last().click();

  // a plan that is neither default nor listed, so it does not affect other businesses
  const code = `e2e_${uniq()}`;
  await page.getByRole("button", { name: "Plans" }).first().click();
  await page.getByRole("button", { name: "New plan" }).click();
  dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Name").fill(`E2E Growth ${code}`);
  await dlg.getByLabel("Code").fill(code);
  await dlg.getByLabel("Price per month (₹)").fill("499");
  await dlg.getByLabel("Branches").fill("2");
  await dlg.getByRole("checkbox", { name: "Forecasts" }).check();
  await dlg.getByRole("checkbox", { name: "Shown to businesses choosing a plan" }).uncheck();
  await dlg.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: new RegExp(code) })).toBeVisible();

  // put the business on it
  await page.getByRole("button", { name: "Businesses" }).first().click();
  await page.getByPlaceholder("Name, city or email").fill(shop.name);
  await page.getByRole("cell", { name: new RegExp(shop.name) }).click();
  dlg = page.locator("dialog[open]");
  await dlg.getByRole("button", { name: "Change subscription" }).click();
  await dlg.getByLabel("Plan").selectOption({ value: code });
  await dlg.getByLabel("Payment reference").fill("UTR-E2E-1");
  await dlg.getByRole("button", { name: "Save subscription" }).click();
  await expect(dlg.getByText("UTR-E2E-1")).toBeVisible();
  await expect(dlg.getByText("Subscription created")).toBeVisible();
  await dlg.getByRole("button", { name: "Close" }).last().click();
  await expect(page.getByRole("row", { name: new RegExp(shop.name) })).toContainText(code);

  // issue a licence: the key is shown once
  await page.getByRole("button", { name: "Licences" }).first().click();
  await page.getByRole("button", { name: "Issue a licence" }).click();
  dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Licensee").fill(`E2E Licensee ${code}`);
  await dlg.getByLabel("Edition").selectOption({ value: code });
  await dlg.getByRole("button", { name: "Issue a licence" }).click();
  dlg = page.locator("dialog[open]");
  const key = await dlg.getByLabel("Licence key").inputValue();
  expect(key.length).toBeGreaterThan(10);
  await dlg.getByRole("button", { name: "I have saved the key" }).click();
  await expect(page.getByRole("cell", { name: new RegExp(`E2E Licensee ${code}`) })).toContainText(key.replace(/[^A-Za-z0-9]/g, "").slice(-4));

  // retire what the test made so platform figures stay meaningful; the audit log shows the work
  const plans = await apiAs(page, "GET", "/admin/plans");
  await apiAs(page, "PATCH", `/admin/plans/${plans.find((p: { code: string }) => p.code === code).id}`, { is_active: false });
  const orgs = await apiAs(page, "GET", `/admin/orgs?q=${encodeURIComponent(shop.name)}`);
  await apiAs(page, "PUT", `/admin/orgs/${orgs.items[0].id}/subscription`, { status: "cancelled", notes: "E2E test" });
  const lic = (await apiAs(page, "GET", "/admin/licences")).find((l: { licensee_name: string }) => l.licensee_name === `E2E Licensee ${code}`);
  await apiAs(page, "PATCH", `/admin/licences/${lic.id}`, { status: "revoked" });
  await page.getByRole("button", { name: "Usage and activity" }).first().click();
  await expect(page.getByRole("cell", { name: "Licence issued" }).first()).toBeVisible();
  await expect(page.getByRole("cell", { name: "Plan created" }).first()).toBeVisible();
});

test("a business account opening platform admin is told why and can switch accounts", async ({ page }) => {
  const shop = await newBusiness(page);
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Platform admin is for the DukaanIQ team" })).toBeVisible();
  await expect(page.getByText(`You are signed in as ${shop.email}`)).toBeVisible();
  await page.getByRole("button", { name: "Sign in with another account" }).click();
  await page.waitForURL(/\/login\?next=%2Fadmin/);
  test.skip(!ADMIN, "set E2E_ADMIN_EMAIL to a super admin account to check the way back in");
  await page.getByLabel("Email").fill(ADMIN!);
  await page.getByLabel("Password").fill(ADMIN_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL(/\/admin/);
  await expect(page.getByRole("heading", { name: "Platform admin", exact: true })).toBeVisible();
});
