import { expect, test } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: a table order goes to the kitchen, is cooked and served, and is billed at exactly the server's total. */

test("table order through the kitchen to the bill", async ({ page }) => {
  await newBusiness(page);
  await apiAs(page, "POST", "/products", { name: "Paneer Tikka", selling_price: "180", tax_rate_code: "GST_5" });

  // kitchen tickets are a module: switch it on
  await page.goto("/settings");
  await page.getByRole("checkbox", { name: "Kitchen tickets" }).check();
  await page.getByRole("button", { name: "Save menu" }).click();
  await page.getByRole("link", { name: "Tables & kitchen" }).click();
  await page.waitForURL("**/kitchen");

  await page.getByRole("button", { name: "Add table" }).click();
  let dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Name").fill("T1");
  await dlg.getByLabel("Area").fill("Hall");
  await dlg.getByRole("button", { name: "Save" }).click();

  await page.getByRole("button", { name: /^T1/ }).click();
  dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Guests").fill("3");
  await dlg.getByRole("button", { name: "Start order" }).click();

  dlg = page.locator("dialog[open]");
  await expect(dlg.getByText("Table T1 ·")).toBeVisible();
  await dlg.getByPlaceholder("Search the menu").fill("paneer");
  await dlg.getByRole("button", { name: /Paneer Tikka/ }).click();
  await dlg.getByRole("button", { name: "One more Paneer Tikka" }).click();
  await dlg.getByLabel("Note for the kitchen: Paneer Tikka").fill("less spicy");
  await dlg.getByRole("button", { name: "Add 2 to order" }).click();
  await expect(dlg.getByText("Not sent")).toBeVisible();
  await dlg.getByRole("button", { name: "Send to kitchen (1)" }).click();
  await expect(dlg.getByText("Sent", { exact: true })).toBeVisible();
  await dlg.getByRole("button", { name: "Close" }).first().click();

  // the kitchen cooks and serves
  await page.getByRole("tab", { name: "Kitchen screen" }).click();
  await expect(page.getByText("less spicy")).toBeVisible();
  await page.getByRole("button", { name: "Start cooking" }).click();
  await page.getByRole("button", { name: "Ready", exact: true }).click();
  await page.getByRole("button", { name: "Served" }).click();
  await expect(page.getByText("No tickets in the kitchen")).toBeVisible();

  // bill the table
  await page.getByRole("tab", { name: "Tables and orders" }).click();
  await page.getByRole("button", { name: /^T1/ }).click();
  dlg = page.locator("dialog[open]");
  await dlg.getByRole("button", { name: "Bill ₹360" }).click();
  dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Paid by").selectOption({ label: "UPI" });
  await dlg.getByRole("button", { name: "Collect ₹360" }).click();
  await expect(page.locator("dialog[open]").getByText(/^Bill .+ created$/)).toBeVisible();
  const sales = await apiAs(page, "GET", "/sales?limit=5");
  expect(sales.items[0].grand_total).toBe("360.00");
  expect(sales.items[0].channel).toBe("dine_in");
  await page.locator("dialog[open]").getByRole("button", { name: "Close" }).last().click();
  await expect(page.getByRole("button", { name: /^T1/ })).toContainText("Free");
});
