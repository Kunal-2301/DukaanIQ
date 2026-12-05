# Architecture

DukaanIQ is a modular monolith: one Python backend (`services/api`, package `app`) that runs in two roles: the
multi-tenant **cloud** service, or a shop's **local business server** (edge), and one web app (`apps/web`) for owners,
staff and the platform team.

```
            Cloud (one VM or more)                                   A shop (optional local server)
 ┌──────────────────────────────────────────────┐          ┌──────────────────────────────────────────┐
 │ Caddy (TLS) ─► API (uvicorn workers)         │  HTTPS   │ API (DEPLOYMENT_MODE=edge, inline jobs)  │
 │               ├► PostgreSQL (RLS, all shops) │◄─────────│ sync agent (push outbox / pull changes)  │
 │               └► Redis ◄─ Celery worker+beat │  push/   │ PostgreSQL (this shop's data)            │
 │ Prometheus + Grafana (optional)              │  pull    │ backup loop (USB disk / NAS)             │
 └──────────────────────────────────────────────┘          └───────────────▲──────────────────────────┘
              ▲  browsers / POS devices of shops without a local server     │ POS devices on the shop LAN
```

## Backend layout

One folder per domain under `services/api/app/`, each with the same four layers:

| File | Holds |
|---|---|
| `models.py` | SQLAlchemy models (registered for Alembic in `app/models_registry.py`) |
| `schemas.py` | Pydantic request/response models (some small domains keep them in `router.py`) |
| `service.py` | All business logic and validation. Called by routers, AI tools, jobs and sync. |
| `router.py` | HTTP only: parse, check permission (`require_perm`), call the service, commit. Registered in `app/api_router.py`. |

Domains: `identity` (users, sessions, roles), `organisations` (businesses, stores, members, events), `tax` (GST),
`products`, `inventory`, `recipes`, `suppliers`, `procurement`, `sales` (POS, returns, registers), `restaurant`
(tables, KOTs), `customers`, `expenses`, `promotions`, `analytics`, `reports`, `intelligence`, `copilot` (AI
assistant), `documents` (invoice/document intake), `audit`, `sync`, `compliance`, `commercial` (plans, licences,
entitlements), `platform` (platform admin and support).

Cross-cutting code is in `app/core/`: settings (`config.py`), database engine and tenant context (`db.py`),
authentication and permission dependencies (`deps.py`), password hashing and tokens (`security.py`), the error
model (`errors.py`), ids (`ids.py`, UUIDv7), money rounding (`money.py`), object storage (`storage.py`), rate limits
(`ratelimit.py`) and observability (`observability.py`).

## A request, end to end

1. **Middleware**: CORS, request id, request metrics (labelled by route template), security headers, and a body size
   limit that answers 413 before reading an oversized body.
2. **Authentication** (`deps.get_auth`): the bearer access token is verified (signature, expiry, type) and its
   session must still be active. `X-Org-Id` / `X-Store-Id` choose the business and store; both are checked against
   the user's membership, never trusted.
3. **Tenant context**: the database session's `after_begin` hook runs `set_config('app.current_org_id', …, true)`
   for every transaction, so PostgreSQL row-level security only shows that business's rows.
4. **Permission**: route dependencies (`require_perm("sales.create")`) check the role's permissions; some handlers
   check more for part of their work.
5. **Service**: business rules, money in `Decimal`, stock through the ledger, audit records for sensitive actions.
6. **Commit**: one transaction. Sync capture triggers record the change in the same transaction.
7. **Errors** are always `{"error": {"code", "message", "details"}}` ([API.md](API.md)).

## Data principles

* **Tenancy in the database**: every business table has `org_id` and a `tenant_isolation` RLS policy; the app
  connects as a role without `BYPASSRLS`. Foreign keys between business tables are also checked to stay inside one
  business. See [DATABASE.md](DATABASE.md).
* **Ledgers, not overwrites**: stock movements, audit logs, AI tool calls, subscription events and other histories
  are append-only (a trigger refuses UPDATE/DELETE). Sales, payments and invoices are corrected by voids, returns and
  reversals, never by editing amounts.
* **Offline-safe ids**: UUIDv7 everywhere, so a local server or a POS device creates ids without asking the cloud.
  Sales, payments and movements carry a client transaction id, unique per business: a replayed request returns the
  original record.
* **Suggestions, not actions**: forecasts, reorder lists, price and promotion ideas, and anything the AI assistant
  proposes are stored as recommendations; nothing changes until a user with the right permission approves it.

## Background work

Celery (`app/worker.py`), broker Redis, timezone Asia/Kolkata. Beat schedule: nightly intelligence (02:30: for every
active store of an entitled business, a forecast run, then data-quality checks and recommendations), daily compliance reminders (06:00), licence check-in (03:15).
Document extraction also runs as a task. On a local server there is no Redis or worker: `JOBS_INLINE=true` runs
jobs inside the API request. Task outcomes are counted in Prometheus (`dukaaniq_job_runs_total`).

## Intelligence and AI

* `app/intelligence/`: deterministic analytics and forecasting (baselines plus gradient boosting, chosen by
  backtest), replenishment, pricing what-ifs, offers, risk detection, and the recommendation lifecycle.
  [ML_STRATEGY.md](ML_STRATEGY.md).
* `app/copilot/`: the AI assistant. The model never sees the database; it calls typed tools that run the same
  tenant-scoped services with the user's permissions. Providers are reached only through LangChain.
  `app/documents/`: invoice and document intake. [AI_INTEGRATION.md](AI_INTEGRATION.md).

## Cloud and local server

The same code runs both roles (`DEPLOYMENT_MODE`). A local server keeps billing when the internet is down; a
PostgreSQL trigger captures every change into an outbox, and the sync agent pushes whole transactions to the cloud
and pulls configuration changes back. Which side wins is set per table. The full design, including conflicts and
known limits, is in [SYNC_DESIGN.md](SYNC_DESIGN.md).

## Web app

`apps/web`: Next.js (App Router) with TypeScript, Tailwind v4 and TanStack Query, built as a standalone Node server.
One app, three interfaces:

* `(owner)` route group: dashboard and back office. The menu follows the business's modules and the user's
  permissions; the backend enforces both again on every request.
* `/pos`: full-screen billing for touch screens and scanners. It keeps the catalogue, tax rates and store in
  IndexedDB and computes bill totals on the device with the same rules as the server (`src/lib/pos/totals.ts`,
  checked against cases generated by the server's tax code), so it bills without a connection. Bills that cannot be
  sent wait in an IndexedDB outbox with their `client_txn_id` and are replayed oldest first; the server's idempotency
  makes a replay safe. A service worker caches the POS page and its assets (never API responses) so the POS can start
  offline once it has been opened online.
* `/admin`: platform administration for staff with a platform role.

The browser only ever calls its own origin (`/api/v1`): in the cloud Caddy routes `/api` to the API, and on a local
server (and in development) Next forwards it. There are no API secrets in the browser; access and refresh tokens are
kept in `localStorage` and refreshed once on expiry. Business logic stays in the backend: the web app formats and
collects, and the POS arithmetic is a mirror of the server's, which remains the authority (the server refuses a
payment that does not match its own total). All text comes from `src/i18n/{en,hi}.json`.
