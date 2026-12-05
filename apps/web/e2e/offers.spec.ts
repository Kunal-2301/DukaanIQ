import { expect, test, type Page } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: an offer the owner turned on applies at the counter by itself, and a regular customer spends loyalty
   points on a later bill. Prices include GST, so totals are shelf prices less the discounts. */

const PHONE = "9811122233";

async function openBill(page: Page, count: number) {
  if ((page.viewportSize()?.width ?? 1200) < 1024) await page.getByRole("button", { name: `View bill (${count})` }).click();
}

async function addCustomer(page: Page, count: number) {
  await openBill(page, count);
  await page.getByRole("button", { name: "Add customer" }).click();
  await page.getByLabel("Mobile number").fill(PHONE);
  await page.getByRole("button", { name: "Save", exact: true }).click();
}

async function payByUpi(page: Page, amount: string) {
  await page.getByRole("button", { name: `Charge ${amount}` }).click();
  await page.getByRole("radio", { name: "UPI" }).click();
  await page.getByRole("button", { name: "Save bill" }).click();
  await expect(page.getByRole("heading", { name: "Bill saved" })).toBeVisible();
  await page.getByRole("button", { name: "New bill" }).click();
}

test("offers apply by themselves and customers spend their points @phone", async ({ page }) => {
  await newBusiness(page);
  const momos = await apiAs(page, "POST", "/products", { name: "Veg Momos", selling_price: "100", tax_rate_code: "GST_5", track_inventory: false });
  await apiAs(page, "POST", "/products", { name: "Cold Drink", selling_price: "50", tax_rate_code: "GST_18", track_inventory: false });
  const offer = await apiAs(page, "POST", "/promotions", { name: "Momos 20% off", kind: "percent_off", rules: { percent: "20", product_ids: [momos.id] } });
  await apiAs(page, "POST", `/promotions/${offer.id}/status`, { status: "active" });
  await apiAs(page, "PUT", "/customers/loyalty-settings", { enabled: true, points_per_100: 10, rupee_value_per_point: "0.50" });

  // 2 momos (200, 20% off = 40) + a drink (50) = 210, for a customer: 210 earns 20 points
  await page.goto("/pos");
  await page.getByRole("button", { name: /Veg Momos/ }).click();
  await page.getByRole("button", { name: /Veg Momos/ }).click();
  await page.getByRole("button", { name: /Cold Drink/ }).click();
  await addCustomer(page, 2);
  await openBill(page, 2);
  await expect(page.getByText("Momos 20% off").filter({ visible: true }).first()).toBeVisible();
  await expect(page.getByText("−₹40").filter({ visible: true }).first()).toBeVisible();
  await payByUpi(page, "₹210");

  // next visit: a drink, and the customer spends the 20 points (20 x 0.50 = 10 off)
  await page.getByRole("button", { name: /Cold Drink/ }).click();
  await addCustomer(page, 1);
  await openBill(page, 1);
  await expect(page.getByText("20 pts").filter({ visible: true })).toBeVisible();
  await page.getByRole("button", { name: "Use points" }).click();
  await expect(page.getByLabel("Points to spend")).toHaveValue("20");
  await expect(page.getByText("Takes ₹10 off the bill.")).toBeVisible();
  await page.getByRole("button", { name: "Apply" }).click();
  await openBill(page, 1);
  await expect(page.getByText("20 loyalty points").filter({ visible: true })).toBeVisible();
  await payByUpi(page, "₹40");

  const sales = await apiAs(page, "GET", "/sales?limit=10");
  expect(sales.total).toBe(2);
  const [last, first] = await Promise.all(sales.items.map((s: { id: string }) => apiAs(page, "GET", `/sales/${s.id}`)));
  expect(first.grand_total).toBe("210.00");
  expect(first.items.find((i: { name: string }) => i.name === "Veg Momos").promotion_discount).toBe("40.00");
  expect(last.grand_total).toBe("40.00");
  expect(last.loyalty_points_redeemed).toBe(20);
  const customer = await apiAs(page, "GET", `/pos/customer?phone=${PHONE}`);
  expect(customer.loyalty_points).toBe(0); // 20 earned, 20 spent, nothing earned on 40
});
