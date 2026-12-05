/* Low-end Android check for billing. Emulates a low-cost phone (360 x 800 screen, touch, a CPU 4x and 6x slower than
   this machine, Chrome DevTools' "Slow 4G" network) against a running deployment, and prints how long billing takes
   to open and to respond. Measurement only: it never fails, and emulation is not a real device.

     node scripts/low-end-check.mjs http://localhost:8089 [--products 1500] [--cpu 4,6]

   Point it at a production build (next build + next start, ideally behind the same proxy as production): a dev server
   is several times slower. It creates its own business ("Low-end check ...") with N products, never the demo ones.

   Interaction latency is measured as Chrome reports it (Event Timing API, the basis of Interaction to Next Paint):
   from the tap or key press until the next frame is painted. Google's guidance: under 200 ms is good. Only the page's
   own requests are throttled: on a repeat visit the page HTML is fetched by the service worker, unthrottled (it is
   small; scripts come from the service worker's cache and API calls are always throttled). */

import { chromium } from "@playwright/test";

const args = process.argv.slice(2);
const opt = (name, dflt) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : dflt;
};
const BASE = (args.find((a) => a.startsWith("http")) ?? "http://localhost:3020").replace(/\/$/, "");
const N = Number(opt("--products", "1500"));
const CPUS = opt("--cpu", "4,6").split(",").map(Number);
// Chrome DevTools "Slow 4G": 150 ms round trip x 3.75, 1.6 Mbps down and 750 kbps up x 0.9
const NETWORK = { offline: false, latency: 562.5, downloadThroughput: (1.6e6 / 8) * 0.9, uploadThroughput: (750e3 / 8) * 0.9 };
const PHONE = {
  viewport: { width: 360, height: 800 },
  deviceScaleFactor: 2,
  isMobile: true,
  hasTouch: true,
  locale: "en-IN",
  userAgent:
    "Mozilla/5.0 (Linux; Android 14; SM-A055F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36",
};

async function api(method, path, { token, org, store, body } = {}) {
  const res = await fetch(`${BASE}/api/v1${path}`, {
    method,
    headers: {
      "content-type": "application/json",
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...(org ? { "x-org-id": org } : {}),
      ...(store ? { "x-store-id": store } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`${method} ${path}: ${res.status} ${await res.text()}`);
  return res.json();
}

/** A business with N products in 12 categories, names like a kirana's shelf. */
async function makeBusiness() {
  const tag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const email = `lowend.${tag}@example.com`;
  const password = "Low-end-2026";
  const reg = await api("POST", "/auth/register", { body: { full_name: "Low-end Check", email, password } });
  const made = await api("POST", "/orgs", {
    token: reg.access_token,
    body: { name: `Low-end check ${tag}`, business_type: "kirana", state: "Delhi", state_code: "07", city: "New Delhi", pincode: "110001", gst_status: "unregistered" },
  });
  const auth = { token: made.access_token, org: made.org.id, store: made.store.id };
  // a new kirana starts with some categories: use those and add the rest
  const existing = new Map((await api("GET", "/categories", auth)).map((c) => [c.name.toLowerCase(), c.id]));
  const cats = [];
  for (const name of ["Atta & flour", "Rice", "Dal", "Oil & ghee", "Spices", "Snacks", "Biscuits", "Beverages", "Dairy", "Personal care", "Cleaning", "Packaged food"]) {
    cats.push(existing.get(name.toLowerCase()) ?? (await api("POST", "/categories", { ...auth, body: { name } })).id);
  }
  const brands = ["Aashirvaad", "Fortune", "Tata", "Patanjali", "Haldiram", "Parle", "Britannia", "Amul", "Dabur", "Everest", "MDH", "Surf", "Vim", "Maggi", "Lijjat"];
  const items = ["Atta", "Basmati Rice", "Toor Dal", "Mustard Oil", "Turmeric", "Namkeen", "Biscuits", "Tea", "Ghee", "Soap", "Detergent", "Noodles", "Papad", "Salt", "Sugar", "Besan", "Rajma", "Chana", "Jeera", "Coffee"];
  const sizes = ["100 g", "200 g", "500 g", "1 kg", "2 kg", "5 kg"];
  const all = [];
  for (const b of brands) for (const it of items) for (const s of sizes) all.push(`${b} ${it} ${s}`);
  const names = all.slice(0, N);
  let next = 0;
  await Promise.all(
    Array.from({ length: 12 }, async () => {
      while (next < names.length) {
        const i = next++;
        await api("POST", "/products", {
          ...auth,
          body: { name: names[i], sku: `LE${String(i).padStart(5, "0")}`, selling_price: String(20 + ((i * 37) % 480)), tax_rate_code: "GST_5", track_inventory: false, category_id: cats[i % cats.length] },
        });
      }
    }),
  );
  return { email, password, names };
}

const OBSERVE = () => {
  window.__events = [];
  window.__longTasks = 0;
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) if (e.interactionId) window.__events.push({ id: e.interactionId, name: e.name, d: e.duration });
  }).observe({ type: "event", durationThreshold: 16, buffered: true });
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) window.__longTasks += Math.max(0, e.duration - 50);
  }).observe({ type: "longtask", buffered: true });
};

/** Latency per interaction (the longest event of each), in ms, since the last call. Below 16 ms Chrome reports nothing. */
async function interactions(page) {
  const events = await page.evaluate(() => window.__events.splice(0));
  const byId = new Map();
  for (const e of events) byId.set(e.id, Math.max(byId.get(e.id) ?? 0, e.d));
  return [...byId.values()];
}

const stats = (xs, count) => {
  // interactions under 16 ms are not reported: count them as 16 so the median is not overstated
  const all = [...xs, ...Array(Math.max(0, count - xs.length)).fill(16)].sort((a, b) => a - b);
  const at = (p) => all[Math.min(all.length - 1, Math.floor(p * all.length))];
  return `median ${Math.round(at(0.5))} ms, worst ${Math.round(all[all.length - 1])} ms`;
};

async function bytes(page) {
  return page.evaluate(() => {
    const out = { html: 0, js: 0, css: 0, fonts: 0, api: 0 };
    const nav = performance.getEntriesByType("navigation")[0];
    out.html = nav ? nav.transferSize : 0;
    for (const r of performance.getEntriesByType("resource")) {
      const u = new URL(r.name);
      const kind = u.pathname.startsWith("/api/") ? "api" : u.pathname.endsWith(".js") ? "js" : u.pathname.endsWith(".css") ? "css" : /\.(woff2?|ttf)$/.test(u.pathname) ? "fonts" : null;
      if (kind) out[kind] += r.transferSize;
    }
    return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, `${Math.round(v / 1024)} KB`]));
  });
}

const firstTile = (page) =>
  page.waitForFunction(() => document.querySelector("main section ul li button") && performance.now(), null, { polling: "raf", timeout: 120_000 }).then((h) => h.jsonValue());

async function run(cpu, session, names, browser) {
  const ctx = await browser.newContext(PHONE);
  await ctx.addInitScript((s) => {
    if (!localStorage.getItem("diq.access")) for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v);
  }, session);
  await ctx.addInitScript(OBSERVE);
  const page = await ctx.newPage();
  const cdp = await ctx.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", NETWORK);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: cpu });
  const out = { cpu: `${cpu}x slower` };

  // first visit: nothing cached, no service worker, no saved catalogue
  await page.goto(`${BASE}/pos`, { waitUntil: "commit" });
  out.firstVisitProductsShownMs = Math.round(await firstTile(page));
  out.firstVisitTransferred = await bytes(page);
  out.firstVisitBlockedMs = Math.round(await page.evaluate(() => window.__longTasks));
  out.tiles = await page.locator("main section ul li button").count();

  // repeat visit: service worker and saved catalogue in place
  await page.evaluate(() => navigator.serviceWorker?.ready);
  await page.waitForTimeout(3000);
  await page.reload({ waitUntil: "commit" });
  out.repeatVisitProductsShownMs = Math.round(await firstTile(page));
  out.repeatVisitBlockedMs = Math.round(await page.evaluate(() => window.__longTasks));
  await page.waitForLoadState("networkidle");
  await interactions(page);

  // ten taps on different products
  for (let i = 0; i < 10; i++) {
    await page.getByRole("button", { name: new RegExp(`^${names[i * 7]}`) }).tap();
    await page.getByRole("button", { name: `View bill (${i + 1})` }).waitFor();
  }
  out.tapProduct = stats(await interactions(page), 10);

  // search as a cashier types, then clear it
  const search = page.getByLabel("Search items");
  await search.tap();
  await interactions(page);
  await search.pressSequentially("toor", { delay: 150 });
  await page.waitForTimeout(500);
  out.searchKeystroke = stats(await interactions(page), 4);
  out.searchResults = await page.locator("main section ul li button").count();
  await search.fill("");
  await page.waitForTimeout(500);
  await interactions(page);

  // open the bill, charge, save
  await page.getByRole("button", { name: "View bill (10)" }).tap();
  await page.getByRole("dialog").waitFor();
  out.openBill = stats(await interactions(page), 1);
  await page.getByRole("button", { name: /^Charge/ }).tap();
  await page.getByRole("dialog", { name: /^Payment/ }).waitFor();
  out.openPayment = stats(await interactions(page), 1);
  const t0 = Date.now();
  await page.getByRole("button", { name: "Save bill" }).tap();
  await page.getByRole("heading", { name: "Bill saved" }).waitFor({ timeout: 60_000 });
  out.saveBillUntilConfirmedMs = Date.now() - t0;

  // the owner's first screen on the same phone
  await interactions(page);
  const t1 = Date.now();
  await page.goto(`${BASE}/overview`, { waitUntil: "commit" });
  await page.getByText("Net sales today").first().waitFor({ timeout: 120_000 });
  out.overviewShownMs = Date.now() - t1;

  await ctx.close();
  return out;
}

const started = Date.now();
console.log(`Creating a business with ${N} products on ${BASE} ...`);
const { email, password, names } = await makeBusiness();
console.log(`  done in ${Math.round((Date.now() - started) / 1000)} s (${email})`);

const browser = await chromium.launch();
// sign in once, without throttling, and reuse the session in fresh (cold) browser profiles
const signIn = await browser.newPage();
await signIn.goto(`${BASE}/login`);
await signIn.getByLabel("Email").fill(email);
await signIn.getByLabel("Password").fill(password);
await signIn.getByRole("button", { name: "Sign in" }).click();
await signIn.waitForURL((u) => !u.pathname.startsWith("/login"));
await signIn.waitForLoadState("networkidle");
const session = await signIn.evaluate(() => Object.fromEntries(Object.keys(localStorage).filter((k) => k.startsWith("diq.") && !k.startsWith("diq.cache")).map((k) => [k, localStorage.getItem(k)])));
await signIn.context().close();

for (const cpu of CPUS) console.log(JSON.stringify(await run(cpu, session, names, browser), null, 2));
await browser.close();
