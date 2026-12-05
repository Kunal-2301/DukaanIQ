/* DukaanIQ service worker: lets the POS open without internet. It never caches API responses (the POS keeps its own
   catalogue and outbox in IndexedDB). Pages: network first, cached copy when offline. Build assets: cache first
   (their names change with every build). */

const CACHE = "diq-shell-v1";
const SHELL = ["/pos", "/manifest.webmanifest", "/icon.svg", "/icons/icon-192.png"];

async function cacheWithAssets(cache, url) {
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok) return;
  await cache.put(url, res.clone());
  const ct = res.headers.get("content-type") || "";
  if (!ct.includes("text/html")) return;
  // The page's scripts, styles and fonts, so it can start offline on the very next visit.
  const html = await res.text();
  const assets = new Set(html.match(/\/_next\/static\/[^"'\s)]+/g) || []);
  for (const css of [...assets].filter((a) => a.endsWith(".css"))) {
    try {
      const r = await fetch(css);
      const text = await r.clone().text();
      await cache.put(css, r);
      (text.match(/\/_next\/static\/media\/[^"'\s)]+/g) || []).forEach((a) => assets.add(a));
    } catch {
      /* best effort */
    }
  }
  await Promise.all(
    [...assets].map((a) =>
      cache.match(a).then((hit) => hit || fetch(a).then((r) => (r.ok ? cache.put(a, r) : undefined)).catch(() => undefined)),
    ),
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      for (const url of SHELL) {
        try {
          await cacheWithAssets(cache, url);
        } catch {
          /* offline during install: cached on a later visit */
        }
      }
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
      await self.clients.claim();
    })(),
  );
});

const OFFLINE_PAGE = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Offline · DukaanIQ</title><style>body{font:16px/1.5 system-ui,sans-serif;color:#1e2a44;background:#f1f3f6;margin:0;padding:12vh 24px}
main{max-width:30rem;margin:auto}a{display:inline-block;margin-top:12px;background:#1e2a44;color:#fff;padding:10px 16px;border-radius:6px;text-decoration:none}</style></head>
<body><main><h1>No internet connection</h1><p>This page needs the server. Billing keeps working offline: bills are saved on this device and sent when the connection returns.</p>
<p lang="hi">इंटरनेट नहीं है। बिलिंग ऑफ़लाइन चलती रहती है: बिल इसी डिवाइस पर सेव होते हैं और कनेक्शन लौटने पर भेजे जाते हैं।</p>
<a href="/pos">Open billing / बिलिंग खोलें</a></main></body></html>`;

function timeout(ms) {
  return new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), ms));
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/health/")) return; // always live

  if (url.pathname.startsWith("/_next/static/")) {
    event.respondWith(
      caches.match(req).then(
        (hit) =>
          hit ||
          fetch(req).then((res) => {
            if (res.ok) caches.open(CACHE).then((c) => c.put(req, res.clone()));
            return res;
          }),
      ),
    );
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          const res = await Promise.race([fetch(req), timeout(4000)]);
          if (res.ok && url.pathname === "/pos") {
            const cache = await caches.open(CACHE);
            cache.put("/pos", res.clone());
            // refresh the POS's assets in the background after a new deployment
            cacheWithAssets(cache, "/pos").catch(() => undefined);
          }
          return res;
        } catch {
          const cache = await caches.open(CACHE);
          const hit = await cache.match(url.pathname);
          if (hit) return hit;
          // Only the POS works offline; other pages need the server. Say so plainly and link to billing.
          return new Response(OFFLINE_PAGE, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
        }
      })(),
    );
    return;
  }

  // icons, manifest and other static files: cached copy first, refreshed in the background
  event.respondWith(
    caches.open(CACHE).then(async (cache) => {
      const hit = await cache.match(req);
      const fresh = fetch(req)
        .then((res) => {
          if (res.ok) cache.put(req, res.clone());
          return res;
        })
        .catch(() => hit);
      return hit || fresh;
    }),
  );
});
