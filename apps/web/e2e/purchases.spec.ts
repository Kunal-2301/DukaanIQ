import { expect, test } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: the owner orders from a supplier, approves, receives the delivery (stock and average cost move), and
   records the supplier's bill against that delivery. */

test("order, approve, receive and bill a purchase", async ({ page }) => {
  await newBusiness(page);
  const supplier = await apiAs(page, "POST", "/suppliers", { name: "Azad Dairy Suppliers", lead_time_days: 1 });
  await apiAs(page, "POST", "/products", { name: "Paneer 1kg", selling_price: "420", tax_rate_code: "GST_5", track_inventory: true, standard_cost: "340" });

  await page.goto("/purchases");
  await expect(page.getByText("No purchase orders")).toBeVisible();
  await page.getByRole("button", { name: "New purchase order" }).click();
  const dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Supplier").selectOption({ label: supplier.name });
  await dlg.getByLabel("Item").selectOption({ label: "Paneer 1kg (pcs)" });
  await dlg.getByLabel("Quantity").fill("10");
  await dlg.getByLabel("Unit price").fill("335");
  await expect(dlg.getByText("Estimate ₹3,350.00")).toBeVisible();
  await dlg.getByRole("button", { name: "Create and send" }).click();

  await expect(page.getByRole("table").getByText("Waiting for approval")).toBeVisible();
  await page.getByRole("cell", { name: supplier.name }).click();
  await page.locator("dialog[open]").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("table").getByText("Approved")).toBeVisible();

  // 8 of 10 arrive, at a slightly higher rate than ordered
  await page.getByRole("cell", { name: supplier.name }).click();
  await page.locator("dialog[open]").getByRole("button", { name: "Receive delivery" }).click();
  const rcv = page.locator("dialog[open]");
  await rcv.getByLabel("Qty (pcs)").fill("8");
  await rcv.getByLabel("Unit cost").fill("340");
  await rcv.getByLabel("Supplier bill no.").fill("AZ-7781");
  await rcv.getByRole("button", { name: "Save delivery" }).click();
  await expect(page.getByRole("table").getByText("Part received")).toBeVisible();

  const stock = await apiAs(page, "GET", "/inventory/stock?q=Paneer");
  const row = stock.items.find((r: { name: string }) => r.name === "Paneer 1kg");
  expect(Number(row.qty_on_hand)).toBe(8);
  expect(Number(row.avg_cost)).toBe(340);

  await page.getByRole("tab", { name: "Deliveries" }).click();
  await expect(page.getByRole("cell", { name: "AZ-7781" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "₹2,720.00" })).toBeVisible();

  // the bill: lines come from the delivery; GST 5% on 2,720 = 136, total 2,856
  await page.getByRole("tab", { name: "Supplier bills" }).click();
  await page.getByRole("button", { name: "Record supplier bill" }).click();
  const bill = page.locator("dialog[open]");
  await bill.getByLabel("Supplier").selectOption({ label: supplier.name });
  await bill.getByLabel("For delivery").selectOption({ index: 1 });
  await expect(bill.getByLabel("Bill no.")).toHaveValue("AZ-7781");
  await bill.getByLabel("GST %").fill("5");
  await expect(bill.getByText("Lines add up to ₹2,856.00")).toBeVisible();
  await bill.getByLabel("Bill total").fill("2856");
  await bill.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: "AZ-7781" })).toBeVisible();
  await expect(page.getByRole("table").getByText("Unpaid")).toBeVisible();

  // the rest is not coming: close the order
  await page.getByRole("tab", { name: "Orders" }).click();
  await page.getByRole("cell", { name: supplier.name }).click();
  page.once("dialog", (d) => d.accept("Supplier out of stock"));
  await page.locator("dialog[open]").getByRole("button", { name: /Close order/ }).click();
  await expect(page.getByRole("table").getByText("Closed")).toBeVisible();
});
