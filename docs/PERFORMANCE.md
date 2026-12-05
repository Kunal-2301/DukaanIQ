# Performance

Measured on 2026-12-04 on the development machine. These are **not** production benchmarks: one laptop, Docker
Desktop, small data. They show the system is far from its limits for a shop's workload and give a baseline to
compare future runs against.

## Environment

- MacBook (Apple silicon, 8 cores, 8 GB RAM); Docker Desktop VM with 8 vCPU / 3.8 GB
- API: the production image (`services/api/Dockerfile`, target `runtime`) in a container; Postgres 17 in a container
  on the same VM; the load generator on the host, over HTTP through Docker's port forwarding
- Database: the test database, holding a few hundred small test businesses; the measured shop has 20 products and
  ~1,000 bills by the end of a run

## How to run

```bash
# against any running API (creates its own "[PERF] ..." business: never point it at production)
cd services/api && uv run python -m app.scripts.perf --base-url http://localhost:8000 --sales 300 --counters 4

# sync throughput (local server -> cloud), part of the sync test module
cd services/api && PERF_BILLS=300 uv run pytest -m "perf or not perf" -s -q tests/test_sync.py
```

Each bill is a 5-line cash sale, checked for `201` and the right total. The "counters at once" series runs several
clients that bill **the same store** at the same time, so every bill contends for the same stock rows
(`SELECT ... FOR UPDATE` on `stock_levels`), which is the worst case.

## Results

One uvicorn process (as on a shop's local server):

| Operation | n | errors | p50 ms | p95 ms | p99 ms | max ms | per second |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bill save, one counter | 300 | 0 | 20.5 | 26.4 | 34.9 | 68.7 | 46 |
| Bill save, 4 counters at once (same store) | 300 | 0 | 67.8 | 86.2 | 101.2 | 115.0 | 56 |
| Barcode/SKU lookup | 200 | 0 | 7.1 | 12.5 | 18.1 | 20.2 | 129 |
| Product search | 200 | 0 | 7.7 | 10.9 | 14.3 | 17.3 | 123 |
| Owner dashboard (analytics overview) | 30 | 0 | 21.2 | 24.1 | 37.2 | 42.5 | 45 |

Two uvicorn processes (as in `infrastructure/cloud`):

| Operation | n | errors | p50 ms | p95 ms | p99 ms | max ms | per second |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bill save, one counter | 300 | 0 | 20.5 | 26.0 | 37.1 | 47.7 | 47 |
| Bill save, 4 counters at once (same store) | 300 | 0 | 56.9 | 85.5 | 172.8 | 277.2 | 63 |
| Barcode/SKU lookup | 200 | 0 | 6.4 | 7.3 | 10.7 | 14.0 | 153 |
| Product search | 200 | 0 | 7.4 | 8.8 | 11.7 | 13.1 | 132 |
| Owner dashboard (analytics overview) | 30 | 0 | 20.9 | 27.4 | 31.9 | 32.9 | 46 |

Sync (local server to cloud, after an outage): 300 bills made offline (3,601 outbox events) were pushed and applied
in 6.0 s: **about 600 events/s, 50 bills/s**. A busy shop's full day offline catches up in under a minute.

After adding the same-business reference triggers (one indexed lookup per foreign key written; see
`docs/SECURITY.md`), one uvicorn process: bill save p50 21.9 ms / p95 27.1 ms (was 20.5 / 26.4); 4 counters at once
p50 74.9 ms / p95 101.3 ms, 49 bills/s (was 67.8 / 86.2, 56/s). About 7% per bill, accepted for the guarantee.

## Reading the numbers

- A bill saves in ~20 ms; the POS's own rendering and the network dominate what staff feel. The alert threshold
  (`DukaanIQSlowBilling`) is p95 > 1 s, about 40 times the measured value.
- Billing from several counters in one store is limited by the stock-row locks, by design: two bills can never
  oversell or corrupt the moving-average cost. Even so, 4 counters sustain over 50 bills per second together;
  a very busy counter does one bill every 20-30 seconds.
- Adding API processes does not speed up a single store (the lock is the limit), but does serve more stores.

## Billing on an emulated low-end phone (2026-12-05)

Emulation, not a real device: Chromium on the development machine with a phone screen (360 x 800, touch), the CPU
slowed **4x and 6x** (Chrome's CPU throttling; 4x on a laptop is roughly a mid-range phone, 6x a low-cost one), and
Chrome DevTools' "Slow 4G" network (562.5 ms latency, 1.44 Mbps down, 675 kbps up). A production build behind Caddy
with the cloud's routing and compression, a shop with **1,500 products** in 12 categories.

```bash
cd apps/web && node scripts/low-end-check.mjs http://localhost:8089 --products 1500 --cpu 4,6
```

The script creates its own "Low-end check ..." business, signs in once, then measures in fresh browser profiles.
Interaction times are what Chrome's Event Timing API reports (tap or key press until the next frame is painted, the
basis of Interaction to Next Paint; under 200 ms is "good"); taps under 16 ms are not reported and count as 16.

| 6x slower CPU, Slow 4G | Before | After |
| --- | ---: | ---: |
| First visit on the device: products on screen | 6.5 s | 4.7-4.8 s |
| Main thread blocked (long tasks) during the first visit | 582 ms | 164-194 ms |
| Repeat visit (service worker + saved catalogue): products on screen | 0.36 s | 0.27-0.40 s |
| Tap a product: median / worst of 10 | 96 / 176 ms | 32 / 112-128 ms |
| Search keystroke: worst | 120 ms | 32-40 ms |
| Open the bill / open the payment | 264 / 272 ms | 16-120 / 80 ms |
| Save a bill until the confirmation shows (network) | 1.9 s | 0.9 s |
| Owner overview, repeat visit | 1.7 s | 1.1 s |

"After" is three runs; at 4x every figure was the same or lower. What changed:

- **Fonts**: the Devanagari font was a 726 KB variable font (weight and width axes) preloaded on every page, which
  competed with the scripts on a slow connection. It is now 251 KB (no width axis: Hindi headings are set at normal
  width; figures use the Latin face and stay condensed) and is downloaded only when Hindi text is on screen (the
  language switch's own "हिन्दी" uses the phone's font). An English first visit now transfers about 470 KB:
  228 KB scripts, 182 KB Latin fonts, 8 KB styles, ~48 KB catalogue.
- **Product grid**: every product was a tile, and every tap, keystroke or dialog re-rendered all of them (opening a
  modal dialog also restyles the whole page). The grid now shows the first 120 matches with **Show more**
  (search, scan and categories find the rest, and still search the whole catalogue), it is memoised, and a tile
  re-renders only when its own quantity changes. Tried and dropped: `content-visibility: auto` on the tiles made
  the payment dialog faster but every tap slower (median 112 ms against 64 ms, same build).
- **Start-up**: billing used to ask the server who is signed in and only then fetch products and prices; it now
  starts both at once (one round trip less, about 0.6 s on Slow 4G).

Left as is: the first visit is now mostly network time (about 470 KB and a few round trips at 180 KB/s). Every later
visit starts from the device. Not measured: a real low-cost Android phone, Android WebView/Chrome versions older than
current Chromium, and memory use on 2-3 GB devices.

## Not measured yet

- Large histories: analytics and forecasting on years of data for one business (the demo seed will provide data
  for this), and many businesses at once on one cloud server
- Real networks (mobile data at the shop, cloud latency from India), a real low-cost Android phone (billing was
  measured in emulation, above), and a Raspberry-Pi-class local server
- Sync over real HTTP with TLS (the measurement above runs the cloud in-process; the sync tests also cover a real
  uvicorn process, functionally)
