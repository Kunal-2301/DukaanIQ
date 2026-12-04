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

## Not measured yet

- Large histories: analytics and forecasting on years of data for one business (the demo seed will provide data
  for this), and many businesses at once on one cloud server
- Real networks (mobile data at the shop, cloud latency from India), and a Raspberry-Pi-class local server
- Sync over real HTTP with TLS (the measurement above runs the cloud in-process; the sync tests also cover a real
  uvicorn process, functionally)
