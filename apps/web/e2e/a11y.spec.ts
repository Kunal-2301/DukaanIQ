import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { apiAs, DEMO_PASSWORD, newBusiness, signIn, uniq } from "./helpers";

/* Accessibility: every screen is checked with axe-core against WCAG 2.0, 2.1 and 2.2 level A and AA rules, in the
   state a person first sees it (with some data), plus the open dialogs people use most. Automated rules find only
   part of the real problems (contrast, names, labels, roles, structure); keyboard flow and screen reader wording
   still need a person. Runs on the desktop and phone projects (@phone). */

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function settle(page: Page) {
  await page.waitForLoadState("networkidle");
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
}

/** axe violations on the page as readable lines (rule, impact, up to 4 elements each). */
async function audit(page: Page, label: string): Promise<string[]> {
  await settle(page);
  if (process.env.A11Y_VERBOSE) console.log(`scanned ${label}`);
  const result = await new AxeBuilder({ page }).withTags(TAGS).exclude("nextjs-portal").analyze();
  return result.violations.map(
    (v) =>
      `${label}: ${v.id} [${v.impact}] ${v.help}\n` +
      v.nodes
        .slice(0, 4)
        .map((n) => `      ${n.target.join(" ")}  ${(n.failureSummary ?? "").split("\n").slice(1).join(" ").trim()}`)
        .join("\n"),
  );
}

/** The page, then each of its other tabs. */
async function auditTabs(page: Page, label: string): Promise<string[]> {
  const found = await audit(page, label);
  const tabs = page.getByRole("tab").filter({ visible: true });
  for (let i = 0; i < (await tabs.count()); i++) {
    const tab = tabs.nth(i);
    if ((await tab.getAttribute("aria-selected")) === "true") continue;
    const name = (await tab.innerText()).trim().split("\n")[0];
    await tab.click();
    found.push(...(await audit(page, `${label} › ${name}`)));
  }
  return found;
}

function report(found: string[]) {
  expect(found, `accessibility problems:\n${found.join("\n")}`).toEqual([]);
}

test("owner screens, settings and billing meet WCAG A/AA rules @phone", async ({ page }) => {
  test.setTimeout(240_000);
  const found: string[] = [];

  await page.goto("/login");
  found.push(...(await audit(page, "/login")));
  await page.goto("/register");
  found.push(...(await audit(page, "/register")));

  await newBusiness(page);
  const momos = await apiAs(page, "POST", "/products", { name: "Veg Momos", selling_price: "120", tax_rate_code: "GST_5", track_inventory: false });
  await apiAs(page, "POST", "/sales", {
    client_txn_id: crypto.randomUUID(),
    lines: [{ product_id: momos.id, qty: "2" }],
    payments: [{ method: "cash", amount: "240" }],
  });

  const pages = [
    "/overview",
    "/analytics",
    "/forecasting",
    "/recommendations",
    "/copilot",
    "/reports",
    "/products",
    "/inventory",
    "/purchases",
    "/suppliers",
    "/sales",
    "/customers",
    "/expenses",
    "/compliance",
    "/kitchen",
  ];
  for (const path of pages) {
    await page.goto(path);
    found.push(...(await auditTabs(page, path)));
  }
  for (const section of ["business", "account", "stores", "team", "tax", "planning", "plan", "sync", "support"]) {
    await page.goto(`/settings#${section}`);
    found.push(...(await audit(page, `/settings#${section}`)));
  }

  // billing: an empty bill, a bill with an item, and the payment dialog
  await page.goto("/pos");
  await expect(page.getByRole("button", { name: /Veg Momos/ }).first()).toBeVisible();
  found.push(...(await audit(page, "/pos")));
  await page.getByRole("button", { name: /Veg Momos/ }).first().click();
  found.push(...(await audit(page, "/pos with an item")));
  if ((page.viewportSize()?.width ?? 1200) < 1024) {
    // phones: the bill opens over the products
    await page.getByRole("button", { name: "View bill (1)" }).click();
    found.push(...(await audit(page, "/pos bill")));
  }
  await page.getByRole("button", { name: /^Charge/ }).filter({ visible: true }).first().click();
  await expect(page.getByRole("dialog", { name: /^Payment/ })).toBeVisible();
  found.push(...(await audit(page, "/pos payment dialog")));
  await page.keyboard.press("Escape");

  // the same screens in Hindi: the page language follows the choice
  await page.goto("/overview");
  const narrow = (page.viewportSize()?.width ?? 1200) < 640; // phones: the language switch is in the menu
  if (narrow) await page.getByRole("button", { name: "Menu", exact: true }).click();
  await page.getByRole("button", { name: "हिन्दी" }).filter({ visible: true }).first().click();
  if (narrow) await page.keyboard.press("Escape");
  await expect(page.locator("html")).toHaveAttribute("lang", "hi");
  found.push(...(await audit(page, "/overview (hi)")));
  await page.goto("/pos");
  found.push(...(await audit(page, "/pos (hi)")));

  report(found);
});

test("tabs, dialogs and the billing bar work from the keyboard", async ({ page }) => {
  await newBusiness(page);
  await apiAs(page, "POST", "/products", { name: "Veg Momos", selling_price: "120", tax_rate_code: "GST_5", track_inventory: false });

  // tabs: arrow keys move and select; only the selected tab is a Tab stop
  await page.goto("/analytics");
  const tabs = page.getByRole("tab");
  await tabs.first().focus();
  await page.keyboard.press("ArrowRight");
  await expect(tabs.nth(1)).toHaveAttribute("aria-selected", "true");
  await expect(tabs.nth(1)).toBeFocused();
  await expect(tabs.first()).toHaveAttribute("tabindex", "-1");
  await page.keyboard.press("End");
  await expect(tabs.last()).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(tabs.first()).toHaveAttribute("aria-selected", "true");

  // billing: the first Tab stop is on the dark bar and its focus ring is drawn in white
  await page.goto("/pos");
  await expect(page.getByRole("button", { name: /Veg Momos/ }).first()).toBeVisible();
  await page.locator("body").focus();
  await page.keyboard.press("Tab");
  const ring = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement;
    return { inBar: !!el.closest("header"), color: getComputedStyle(el).outlineColor, style: getComputedStyle(el).outlineStyle };
  });
  expect(ring).toEqual({ inBar: true, color: "rgb(255, 255, 255)", style: "solid" });

  // the payment dialog is named by its title, Escape closes it and focus goes back to the Charge button
  await page.getByRole("button", { name: /Veg Momos/ }).first().click();
  const charge = page.getByRole("button", { name: /^Charge/ }).filter({ visible: true }).first();
  await charge.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAccessibleName(/.+/);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(charge).toBeFocused();
});

test("a new account's business setup meets WCAG A/AA rules", async ({ page }) => {
  await page.goto("/register");
  await page.getByLabel("Your name").fill("E2E Owner");
  await page.getByLabel("Email").fill(`e2e.${uniq()}@example.com`);
  await page.getByLabel("Password").fill("Counter-2026");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL("**/onboarding");
  report(await audit(page, "/onboarding"));
});

test("platform admin meets WCAG A/AA rules", async ({ page }) => {
  const admin = process.env.E2E_ADMIN_EMAIL;
  test.skip(!admin, "set E2E_ADMIN_EMAIL to a platform account (password E2E_ADMIN_PASSWORD or the demo password)");
  await signIn(page, admin!, process.env.E2E_ADMIN_PASSWORD ?? DEMO_PASSWORD);
  const found: string[] = [];
  for (const section of ["overview", "businesses", "support", "plans", "licences", "regulatory", "activity"]) {
    await page.goto(`/admin#${section}`);
    found.push(...(await audit(page, `/admin#${section}`)));
  }
  report(found);
});
