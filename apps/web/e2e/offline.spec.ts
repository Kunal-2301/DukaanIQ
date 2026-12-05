import { expect, test } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: billing opens on a device that has no internet at all (a new tab, offline before it loads), from the
   copy kept by the service worker and the device's saved products, and the bill taken there reaches the server once.
   The service worker registers only in a production build (next build && next start); against `npm run dev` this
   test is skipped. */

test("billing starts without internet on a device that opened it before", async ({ page, context }) => {
  await newBusiness(page);
  await apiAs(page, "POST", "/products", { name: "Veg Momos", selling_price: "120", tax_rate_code: "GST_5", track_inventory: false });

  // first visit online: the worker installs (caching the billing page and its files) and the products are saved
  await page.goto("/pos");
  await expect(page.getByRole("button", { name: /Veg Momos/ })).toBeVisible();
  const worker = await page.evaluate(() =>
    Promise.race([
      navigator.serviceWorker.ready.then((r) => !!r.active),
      new Promise<boolean>((resolve) => setTimeout(() => resolve(false), 10_000)),
    ]),
  );
  test.skip(!worker, "no service worker: run against a production build");

  // a new tab with no connection at all
  await context.setOffline(true);
  const tab = await context.newPage();
  await tab.goto("/pos");
  await expect(tab.getByText("Using saved products and prices")).toBeVisible();
  await expect(tab.getByRole("button", { name: "Offline" })).toBeVisible();
  await tab.getByRole("button", { name: /Veg Momos/ }).click();
  await tab.getByRole("button", { name: "Charge ₹120" }).click();
  await tab.getByRole("button", { name: "Save bill" }).click();
  await expect(tab.getByRole("heading", { name: "Saved on this device" })).toBeVisible();
  const provisional = (await tab.locator("dialog[open] .font-figure").first().textContent())?.trim() ?? "";
  expect(provisional).toContain("/OFF/");
  await tab.getByRole("button", { name: "New bill" }).click();

  // back online: the bill is sent by itself, once, under the number printed on the device
  await context.setOffline(false);
  await expect(tab.getByRole("button", { name: "Online" })).toBeVisible({ timeout: 30_000 });
  const sales = await apiAs(tab, "GET", "/sales?limit=10");
  expect(sales.total).toBe(1);
  expect(sales.items[0].bill_number).toBe(provisional);
  expect(sales.items[0].grand_total).toBe("120.00");
});
