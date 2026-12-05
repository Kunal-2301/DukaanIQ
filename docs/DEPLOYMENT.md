# Deployment and operations

Three ways to run DukaanIQ:

| Setup | For | Folder |
|---|---|---|
| Development | working on the code | repository root (`docker-compose.yml`) |
| Cloud | the multi-tenant service (SaaS), and the sync hub for shops' local servers | `infrastructure/cloud/` |
| Local business server | one per shop that must keep billing without internet | `infrastructure/edge/` |

Every setting is described in [CONFIGURATION.md](CONFIGURATION.md). What was and was not verified is listed at the
end of this page.

## Development

Requirements: Docker, [uv](https://docs.astral.sh/uv/) (Python 3.13), Node 24 with npm.

```bash
cp .env.example .env                                     # development defaults work as they are
docker compose up -d postgres redis                      # Postgres on localhost:5433, Redis on 6380
cd services/api
uv sync                                                  # add --extra ml for CatBoost/LightGBM, --extra s3 for S3
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000         # http://localhost:8000/docs
uv run celery -A app.worker worker -B                    # optional: background jobs (or JOBS_INLINE=true)
uv run python -m app.scripts.seed_demo --reset           # optional: four demo businesses
cd ../../apps/web && npm install && npm run dev          # web app on http://localhost:3000
```

The web app forwards `/api` to `API_INTERNAL_URL` (default `http://localhost:8000`). Use `localhost`, not
`127.0.0.1`, in the browser during development: Next's development server only serves its assets to the host name it
was started for.

The whole stack in containers: `docker compose --profile app up -d --build` (API, worker and the web app on
`WEB_PORT`, default 3000). Monitoring: `--profile monitoring`.

## Cloud

One VM with Docker Compose: Caddy (TLS), the API (several uvicorn workers), a Celery worker with the ML extras, a
single Celery beat, Redis with a password, and either a managed PostgreSQL (recommended) or a bundled one.

**Before you start**: a DNS record for your domain pointing at the VM, ports 80 and 443 open, and an email for
Let's Encrypt notices.

```bash
cd infrastructure/cloud
cp .env.cloud.example .env          # infrastructure: DOMAIN, ACME_EMAIL, Redis/Postgres passwords, image tag
cp app.env.example app.env          # application: JWT_SECRET, CORS_ORIGINS, AI keys, S3, Sentry...
docker compose build                # or set DUKAANIQ_IMAGE, DUKAANIQ_WEB_IMAGE, DUKAANIQ_VERSION to registry images
docker compose run --rm migrate     # explicit step: migrations never run on start
docker compose up -d                # add --profile bundled-db for Postgres on the VM
docker compose ps                   # everything healthy
curl https://$DOMAIN/health/ready
```

* **Managed PostgreSQL**: create the app role first (see [DATABASE.md](DATABASE.md#roles)), put the owner URL in
  `DATABASE_ADMIN_URL` and the app role's URL in `DATABASE_URL` (both in `.env`; use `sslmode=require`). Only the
  `migrate` and `ops` containers receive the admin URL.
* **First platform administrator**: register an account on the web app (or through the API), then
  `docker compose exec api python -m app.platform.cli grant you@company.in super_admin`.
* **Uploaded documents**: set `STORAGE_BACKEND=s3` and the `S3_*` settings in `app.env` for durable storage; the
  default stores them in a Docker volume on the VM (then include it in your backups).
* Caddy serves `/api/*` and `/health/*` from the API and everything else from the web app (`web`, a Next.js
  standalone server, non-root). It refuses `/metrics` publicly; Prometheus scrapes it on the private network with
  `METRICS_TOKEN`.
* Sizing: `API_WORKERS` about one per vCPU, `WORKER_CONCURRENCY` for forecasting (CPU-bound). Measurements so far
  are from a laptop ([PERFORMANCE.md](PERFORMANCE.md)); size real VMs from your own load.

## Local business server

A shop's own server on its LAN. POS devices talk only to it, so billing continues when the internet is down; the
sync agent sends bills to the cloud when the connection is back. Design: [SYNC_DESIGN.md](SYNC_DESIGN.md).

**Hardware**: any always-on x86-64 or ARM64 machine that runs Docker, with an SSD and a UPS. A reasonable starting
point is 4 GB RAM and 2 cores, but performance on small hardware has **not been measured yet**. Put backups on a
second disk (USB drive or NAS).

1. **In the cloud**, as the business owner: register the node for the store
   (`POST /api/v1/sync/nodes {"store_id", "name"}`, permission `sync.manage`). Note the node id and the secret: the
   secret is shown once.
2. **On the shop's machine**:

   ```bash
   cd infrastructure/edge
   cp .env.edge.example .env        # passwords, JWT_SECRET, CLOUD_SYNC_URL, EDGE_NODE_ID, EDGE_NODE_SECRET
   docker compose up -d --build     # Postgres, one-shot migrate, API, web app, sync agent, backup loop
   docker compose ps                # all healthy
   ```

3. The agent downloads the business configuration, the members (so staff log in with their usual accounts, even
   offline) and this store's stock. POS devices open `http://<server LAN IP>/` (the web app on `EDGE_WEB_PORT`,
   default 80, which forwards `/api` to the local API); install it from the browser for full-screen billing. Give
   the server a fixed LAN address (a DHCP reservation on the router).
4. From then on, transactions for that store are recorded on the local server; the cloud refuses them for this store
   (`store_managed_by_edge`) so there is a single writer.

The local server has no Redis or worker: jobs run inline. Requests reach the API through the web app, so the API
sees one client address for the whole shop: the login rate limit (`LOGIN_RATE_LIMIT_PER_MINUTE`) is shared by all of
the shop's devices rather than counted per device. Organisation settings, roles, members and tax
configuration are changed in the cloud only (403 `managed_centrally` locally).

`infrastructure/edge/smoke_test.py` checks a packaged local server end to end against a cloud API: bill, take the
cloud down, bill again with a POS retry, bring it back, and check every bill arrived once.

## Upgrades

Upgrade the cloud first, then the local servers. While their schema revisions differ, sync pauses
(`schema_mismatch`): shops keep billing locally and their queued bills upload after the upgrade.

**Cloud**:

```bash
cd infrastructure/cloud
docker compose --profile ops run --rm ops backup.sh               # 1. backup
DUKAANIQ_VERSION=<new> docker compose pull                        # 2. new images (or build)
DUKAANIQ_VERSION=<new> docker compose run --rm migrate            # 3. migrate
DUKAANIQ_VERSION=<new> docker compose up -d                       # 4. restart
curl -fsS https://$DOMAIN/health/ready                            # 5. check
```

`.github/workflows/deploy.yml` automates these steps over SSH after a manual approval (it has not been run against a
real server yet).

**Local server**: `./upgrade.sh <new version>` backs up, stops the services, migrates, starts and checks health.

### Rollback

Migrations are not written to be reversed in production; roll back by restoring the backup taken before the upgrade
and running the previous version.

* **Local server**: `./upgrade.sh rollback <backup dir> <old version>`.
* **Cloud**:

  ```bash
  docker compose stop api worker beat
  docker compose --profile ops run --rm ops restore.sh /backups/<timestamp> dukaaniq --replace
  DUKAANIQ_VERSION=<old> docker compose up -d
  ```

  Anything written between the backup and the rollback is lost from the cloud. That includes bills that local
  servers uploaded in that window: they are still in the local databases, but already marked as sent, and there is
  no tool yet to send them again. Avoid rolling back the cloud once local servers have synced after the backup;
  prefer fixing forward.

## Backups and recovery

Scripts in `infrastructure/scripts/` run in the Postgres image (so `pg_dump` matches the server):

| Command | Does |
|---|---|
| `backup.sh` | Custom-format dump, the local object store (uploaded documents), schema revision, row counts, SHA-256 checksums. A backup directory appears only when complete. Keeps `RETENTION_DAYS` (14). |
| `restore.sh <backup dir> <database> [--replace] [--objects-dir DIR]` | Verifies checksums, restores into a new database (or replaces one with `--replace`; stop the API, worker and sync agent first). |
| `verify-restore.sh <database> [--allow-drift] [--keep]` | Recovery drill: backs up, restores into a scratch database and checks schema revision, RLS, policies, triggers, functions, row counts, the stock cache against the ledger, and that every sale has items. Exit 0 = recoverable. |

```bash
docker compose --profile ops run --rm ops backup.sh                        # development / cloud
docker compose --profile ops run --rm ops verify-restore.sh dukaaniq --allow-drift
```

* **Cloud**: schedule `backup.sh` (cron on the VM) and copy `BACKUP_HOST_DIR` off the machine; with a managed
  database, also keep its automated backups and point-in-time recovery. Run the drill after every schema change and at
  least monthly.
* **Local server**: the `backup` service dumps every `BACKUP_INTERVAL_SECONDS` (daily) into `EDGE_BACKUP_DIR`. Use a
  separate disk. The cloud also holds every synced transaction, but not bills still waiting in the outbox.
* Backups are not encrypted by the scripts ([SECURITY.md](SECURITY.md#known-gaps)).

## Monitoring

Prometheus and Grafana come with the `monitoring` compose profile (cloud and development), bound to localhost:
reach them through an SSH tunnel. Setup, metrics and dashboard: [infrastructure/monitoring/README.md](../infrastructure/monitoring/README.md).

Alert rules (`infrastructure/monitoring/prometheus/alerts.yml`) and what to do:

| Alert | Look at |
|---|---|
| `DukaanIQApiDown` / `DukaanIQWorkerDown` | `docker compose ps`, container logs, `/health/ready` (database or Redis down?) |
| `DukaanIQHighErrorRate` (>2% 5xx for 10 min) | API logs by `request_id`; Sentry if configured; recent deploys (rollback) |
| `DukaanIQSlowBilling` (p95 bill save > 1 s) | Database load and locks, VM CPU, a large import running |
| `DukaanIQPosFailures` | `dukaaniq_pos_failures_total` reasons: database errors, conflicts |
| `DukaanIQSyncBacklog` (> 500 events for 30 min) | On that local server: `GET /api/v1/sync/local-status` (see below) |
| `DukaanIQJobFailures` | Worker logs for the named `task` (nightly intelligence, compliance, licence check-in, document extraction) |
| `DukaanIQLlmErrors` (> 20% of AI calls fail) | `GET /api/v1/copilot/status`, provider key, quota and model id; billing and reports are unaffected |

No Alertmanager is included: add one (or Grafana alerting) to send notifications.

## Sync troubleshooting

Start with the two status views:

* **Local server**: `GET /api/v1/sync/local-status` (permission `sync.manage`): pending, sent and dead counts, the
  oldest pending event, the last error, cursors.
* **Cloud**: `GET /api/v1/sync/nodes`: each node's health (`ok`, `backlog`, `offline`, `never_connected`,
  `revoked`), last push, pull and heartbeat, reported backlog, versions and last error.

| Symptom | Cause and fix |
|---|---|
| Node `offline`, pending count growing | No internet, or the agent is stopped. Billing continues locally. Check `docker compose ps` and `docker compose logs sync-agent` on the shop machine, and that `CLOUD_SYNC_URL` is reachable over HTTPS. The agent retries with exponential backoff. |
| Last error `node_auth_failed` / 401 | Wrong `EDGE_NODE_ID` / `EDGE_NODE_SECRET`, or the node was revoked. Register a new node and update `.env`. |
| Last error `schema_mismatch` | The cloud and local server run different schema revisions. Finish the upgrade on both sides. |
| 413 in the agent's log | A push was larger than `SYNC_MAX_PUSH_MB`. The agent halves its batch automatically; a single transaction above the limit is retried later and then parked as dead. Raise the limit on the cloud if this happens. |
| Dead events in `local-status` | Events that failed 20 times, or that the cloud rejected (see their `last_error`). They no longer block the queue. Fix the cause first. There is no command to retry them yet; an operator can requeue them on the local database (not covered by tests): `UPDATE sync_outbox SET status = 'pending', attempts = 0, next_attempt_at = NULL WHERE status = 'dead';` |
| `GET /sync/conflicts` lists conflicts | The same configuration row changed in both places (cloud kept its version), or a pushed transaction differed from the cloud's copy (the cloud copy is unchanged). Review and resolve with `POST /sync/conflicts/{id}/resolve`. |
| Cloud answers `store_managed_by_edge` | That store's sales, returns, stock and POs are recorded on its local server. Do it there, or revoke the node if the store no longer uses one. |
| Local server answers `managed_centrally` | Organisation settings, roles, members and tax settings are changed in the cloud; they arrive at the next pull. |
| Local server restored from an old backup | Not supported automatically: register a new node and start it from an empty local database ([SYNC_DESIGN.md](SYNC_DESIGN.md#limitations-known-not-hidden)). |

## What has been verified

* Development stack, test suite, backups and the recovery drill on the development and test databases.
* The cloud compose on one machine with `DOMAIN=localhost` (Caddy's internal CA): TLS, security headers, HTTP→HTTPS,
  `/metrics` hidden, explicit migration, token-protected scrape, rate limits not bypassable with a spoofed
  `X-Forwarded-For`, backup and drill.
* The local server package against a cloud container: offline billing, POS retry, exactly-once upload.
* Prometheus rules (promtool unit tests), the Grafana dashboard, a failing job firing its alert.

**Not verified yet**: a real domain with Let's Encrypt, a managed PostgreSQL, S3 in production, the GitHub Actions
workflows on GitHub, the deploy workflow against a server, and local servers on small hardware or real shop
networks.
