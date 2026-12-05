import { defineConfig, devices } from "@playwright/test";

/* End-to-end acceptance tests. They need the API (with its database) and this web app running, for example:
     services/api:  uv run uvicorn app.main:app --port 8000
     apps/web:      npm run dev            (or E2E_BASE_URL=https://… to test a deployment)
   The demo-owner checks also need the demo data (uv run python -m app.scripts.seed_demo). Tests that write create
   their own new business, so they never change the demo data. */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    // a low-cost Android phone: the bill opens over the product grid
    { name: "phone", use: { ...devices["Galaxy A55"] }, grep: /@phone/ },
  ],
});
