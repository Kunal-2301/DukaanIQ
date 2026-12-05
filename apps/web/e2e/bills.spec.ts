import { expect, test } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: the owner finds a bill, takes back part of it (refund computed exactly as the server does, stock goes
   back), and voids another bill with a reason. */

test("return part of a bill and void another", async ({ page }) => {
  await newBusiness(page);
  const roll = await apiAs(page, "POST", "/products", { name: "Paneer Roll", selling_price: "120", tax_rate_code: "GST_5", track_inventory: true });
  await apiAs(page, "POST", "/inventory/opening", { items: [{ product_id: roll.id, qty: "10", unit_cost: "50" }] });
  const sale = await apiAs(page, "POST", "/sales", {
    client_txn_id: crypto.randomUUID(),
    lines: [{ product_id: roll.id, qty: "3" }],
    payments: [{ method: "cash", amount: "360" }],
  });
  const other = await apiAs(page, "POST", "/sales", {
    client_txn_id: crypto.randomUUID(),
    lines: [{ product_id: roll.id, qty: "1" }],
    payments: [{ method: "upi", amount: "120", reference: "UPI-4471" }],
  });

  await page.goto("/sales");
  await expect(page.getByRole("cell", { name: sale.bill_number })).toBeVisible();
  await page.getByRole("cell", { name: sale.bill_number }).click();
  const dlg = page.locator("dialog[open]");
  await expect(dlg.getByText("₹360.00").last()).toBeVisible();
  await dlg.getByRole("button", { name: "Return items" }).click();

  const ret = page.locator("dialog[open]");
  await ret.getByLabel("Quantity of Paneer Roll to return").fill("1");
  await ret.getByLabel("Reason").fill("Customer changed mind");
  await ret.getByLabel("Refund by").selectOption({ label: "UPI" });
  await ret.getByLabel("Reference").fill("UPI-RF-1");
  await ret.getByRole("button", { name: "Refund ₹120.00" }).click();
  // back on the bill: the returned quantity shows against the item
  await expect(page.locator("dialog[open]").getByText("1 returned")).toBeVisible();
  await page.locator("dialog[open]").getByRole("button", { name: "Close" }).click();
  await expect(page.getByRole("table").getByText("Part returned")).toBeVisible();

  const stock = await apiAs(page, "GET", "/inventory/stock?q=Paneer");
  expect(Number(stock.items[0].qty_on_hand)).toBe(7); // 10 opening - 3 - 1 sold + 1 returned

  // void the second bill
  await page.getByRole("cell", { name: other.bill_number }).click();
  page.once("dialog", (d) => d.accept("Entered twice by mistake"));
  await page.locator("dialog[open]").getByRole("button", { name: "Void bill" }).click();
  await expect(page.locator("dialog[open]").getByText("Voided: Entered twice by mistake")).toBeVisible();
  const voided = await apiAs(page, "GET", `/sales/${other.id}`);
  expect(voided.status).toBe("voided");
  expect(Number((await apiAs(page, "GET", "/inventory/stock?q=Paneer")).items[0].qty_on_hand)).toBe(8); // the voided bill gives its 1 back
});
