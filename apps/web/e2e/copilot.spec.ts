import { expect, test } from "@playwright/test";
import { apiAs, newBusiness } from "./helpers";

/* Acceptance: the assistant's answer arrives over the streaming endpoint and is saved with the conversation.
   Runs only against the built-in (rule-based) assistant, so it never spends AI credits: start the API with
   LLM_PROVIDER=none. */

test("the assistant answers over a stream and keeps the conversation", async ({ page }) => {
  await newBusiness(page);
  const status = await apiAs(page, "GET", "/copilot/status");
  test.skip(status.is_ai, "an AI provider is configured: this test runs only against the built-in assistant (LLM_PROVIDER=none)");
  const momos = await apiAs(page, "POST", "/products", { name: "Veg Momos", selling_price: "120", tax_rate_code: "GST_5", track_inventory: false });
  await apiAs(page, "POST", "/sales", {
    client_txn_id: crypto.randomUUID(),
    lines: [{ product_id: momos.id, qty: "2" }],
    payments: [{ method: "cash", amount: "240" }],
  });

  await page.goto("/copilot");
  const streamed = page.waitForResponse((r) => r.url().includes("/copilot/chat/stream"));
  await page.getByRole("button", { name: "How are sales today compared with last week?" }).click();
  const res = await streamed;
  expect(res.headers()["content-type"]).toContain("application/x-ndjson");
  const answer = page.locator("li").filter({ hasText: "net sales:" }).last();
  await expect(answer).toBeVisible();
  await expect(page.getByText("Built-in assistant").first()).toBeVisible();

  // the conversation is saved: it is listed and opens again with both messages
  await page.reload();
  await page.getByRole("button", { name: /How are sales today/ }).first().click();
  await expect(page.locator("li").filter({ hasText: "net sales:" }).last()).toBeVisible();
});
