import { expect, test } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: a new owner sets up a business, bills at the counter, keeps billing through an internet outage, and
   the offline bill reaches the server exactly once when the connection returns. */

test("new business bills online and offline, and offline bills sync once @phone", async ({ page, context }) => {
  await newBusiness(page);
  await expect(page.getByRole("heading", { name: "Finish setting up" })).toBeVisible();

  // products (set up through the API: this test is about billing)
  await apiAs(page, "POST", "/products", { name: "Veg Momos", selling_price: "99", tax_rate_code: "GST_5", track_inventory: false });
  await apiAs(page, "POST", "/products", { name: "Cold Drink", selling_price: "40", tax_rate_code: "GST_18", track_inventory: false });

  await page.goto("/pos");
  const momos = page.getByRole("button", { name: /Veg Momos/ });
  await momos.click();
  await momos.click();
  await page.getByRole("button", { name: /Cold Drink/ }).click();

  // 2 x 99 (5% incl.) + 40 (18% incl.) = 238.00, prices include GST so the total is the shelf price
  const isPhone = (page.viewportSize()?.width ?? 1200) < 1024;
  if (isPhone) await page.getByRole("button", { name: /View bill \(2\)/ }).click();
  await page.getByRole("button", { name: "Charge ₹238" }).click();
  await page.getByLabel("Cash received").fill("500");
  await expect(page.getByText("Change ₹262")).toBeVisible();
  await page.getByRole("button", { name: "Save bill" }).click();
  await expect(page.getByRole("heading", { name: "Bill saved" })).toBeVisible();
  const billNo = (await page.locator("dialog[open] .font-figure").first().textContent())?.trim() ?? "";
  expect(billNo).toMatch(/^[A-Z0-9]+\/\d{4}\/\d+$/);
  await expect(page.getByText("Give change ₹262")).toBeVisible();
  await page.getByRole("button", { name: "New bill" }).click();

  // the internet goes down: billing continues
  await context.setOffline(true);
  await expect(page.getByRole("button", { name: "Offline" })).toBeVisible();
  await momos.click();
  if (isPhone) await page.getByRole("button", { name: /View bill \(1\)/ }).click();
  await page.getByRole("button", { name: "Charge ₹99" }).click();
  await page.getByRole("radio", { name: "UPI" }).click();
  await page.getByRole("button", { name: "Save bill" }).click();
  await expect(page.getByRole("heading", { name: "Saved on this device" })).toBeVisible();
  const provisional = (await page.locator("dialog[open] .font-figure").first().textContent())?.trim() ?? "";
  expect(provisional).toContain("/OFF/");
  await page.getByRole("button", { name: "New bill" }).click();
  await expect(page.getByRole("button", { name: "1 waiting" })).toBeVisible();

  // back online: the bill is sent by itself, once
  await context.setOffline(false);
  await expect(page.getByRole("button", { name: "Online" })).toBeVisible({ timeout: 30_000 });
  const sales = await apiAs(page, "GET", "/sales?limit=10");
  const numbers = sales.items.map((s: { bill_number: string }) => s.bill_number);
  expect(numbers).toContain(billNo);
  expect(numbers.filter((n: string) => n === provisional)).toHaveLength(1);
  const offline = sales.items.find((s: { bill_number: string }) => s.bill_number === provisional);
  const detail = await apiAs(page, "GET", `/sales/${offline.id}`);
  expect(detail.origin).toBe("device_offline");
  expect(detail.grand_total).toBe("99.00");
  expect(sales.total).toBe(2);
});
