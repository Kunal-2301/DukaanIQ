# CLAUDE.md — DukaanIQ working memory

Read this first in every session. The full product spec is `PROMPT.md` (~2900 lines). **Do not re-read all of it**;
grep the section you need (`grep -n "^# " PROMPT.md` lists sections). The live progress checklist is
`docs/IMPLEMENTATION_STATUS.md`: update it at the end of every phase, and check it before starting work.

## What this is
DukaanIQ: multi-tenant, hybrid (edge + cloud) business OS for Indian small businesses (QSR, kirana, restaurant,
retail). Modular monolith. Honest engineering: no fake AI, no fake integrations, no hardcoded dashboard data.

## Environment (dev machine)
- macOS arm64, 8 GB RAM. Python 3.13 (via `uv`), Node 24, npm. Docker Desktop (`open -a Docker` if daemon is down).
- No local Postgres/Redis binaries: use `docker compose up -d postgres redis`.
- pnpm/corepack is broken on this machine: **use npm**.

## Layout
- `services/api/` — FastAPI backend (Python package `app`), Alembic migrations, pytest tests, Celery worker, sync agent.
  - `app/core/` config, db (engine, session, RLS context), security (JWT/argon2), deps (auth/permissions), errors, ids (uuid7), money.
  - One folder per domain: `models.py`, `schemas.py`, `service.py`, `router.py`. Routers registered in `app/api_router.py`.
  - `app/models_registry.py` imports every domain's models (Alembic + metadata).
  - `app/intelligence/` — `forecasting.py` (pure engine), `pipeline.py` (DB load/persist), `data_quality.py`, `basket.py`,
    `replenishment.py`, `pricing.py`, `offers.py`, `risk.py`, `recommendations.py` (lifecycle/apply), `engine.py`
    (orchestrator), `router.py` (/intelligence/*). Worker: `app/worker.py` (Celery). Analytics: `app/analytics`,
    exports: `app/reports`.
- `app/copilot/` — `providers/` (base interface, `langchain_provider.py` = any LangChain chat model, `rule_based.py`,
    factory with cache + `UnavailableProvider` + test override),
    `tools.py` (typed tool registry + `run_tool`), `service.py` (chat loop), `usage.py` (ledger/budget), `router.py`.
    `app/documents/` — `extraction.py` (csv/xlsx/pdf/AI), `service.py` (upload/normalise/validate/correct/approve).
    `app/core/storage.py` — local/S3 object storage.
- `app/commercial/` — `entitlements.py` (resolve/check_limit/require_feature: growth + premium only, never billing),
    `service.py` (plans, subscriptions, trial hook), `licensing.py` (Ed25519 tokens, activation, offline verify).
    `app/compliance/` — checklist, FSSAI per store (printed on receipts), alerts. `app/platform/` — `/admin/*` (platform
    roles, RLS bypass, audited) + `/support/*`; `python -m app.platform.cli grant <email> super_admin`.
- `app/sync/` — edge<->cloud sync (design: `docs/SYNC_DESIGN.md`): `policy.py` (authority per table: central/cfg/tx/
    state), `apply.py` (generic row apply), `service.py` (nodes, push/pull/snapshot), `agent.py` (edge loop),
    `guard.py` (cloud refuses branch transactions for edge-run stores). Capture = Postgres trigger `sync_capture()`.
- `apps/web/` — Next.js 16 (App Router, React 19, TS, Tailwind v4, TanStack Query, recharts). Route groups: `(owner)`
  dashboard/back-office, `pos/` full-screen POS, `admin/` platform admin (sections in `components/admin/*`, settings
  sections in `components/settings/*`, hash-selected). `src/lib/`: `api.ts` (fetch + token refresh), `session.ts`
  (tokens, org/store, remembered `diq.cache.*`), `auth.tsx` (useMe/useOrg/useStores, AuthGate), `hooks.ts`
  (`useResetOn`, `useHash`), `pos/` (totals = server maths, IndexedDB catalogue + outbox `engine.ts`/`queue.ts`).
  UI kit: `components/ui.tsx`, `kit.tsx`, `data.tsx` (QueryState, DataTable), `charts.tsx`. `public/sw.js` = POS
  offline shell. `Dockerfile` (standalone, uid 10001). E2E in `e2e/*.spec.ts` (`helpers.ts`: newBusiness, apiAs).
- `infrastructure/` — docker (edge + cloud compose), monitoring, scripts (backup/restore).
- `datasets/synthetic/` — generator output (clearly labelled synthetic). `docs/` — architecture & guides.

## Commands
```bash
docker compose up -d postgres redis                      # infra
cd services/api && uv sync                               # deps
uv run alembic upgrade head                              # migrate (uses DATABASE_ADMIN_URL)
uv run uvicorn app.main:app --reload --port 8000         # API (docs at /docs)
uv run pytest -q                                         # tests (needs postgres; uses db dukaaniq_test)
uv run ruff check . && uv run ruff format --check .      # lint
uv run python -m app.scripts.seed_demo --reset           # demo data
uv run python -m app.scripts.gen_docs                    # regenerate API/schema reference docs
cd apps/web && npm run dev                               # web on :3000 (API_INTERNAL_URL=http://localhost:8000)
npm run lint && npx tsc --noEmit -p . && npx vitest run  # web checks
npx next build && npx next start -p 3020                 # production build (needed for the service worker)
E2E_BASE_URL=http://localhost:3020 E2E_ADMIN_EMAIL=<super admin> npx playwright test   # acceptance tests
```

## Non-negotiable conventions
- **Tenancy**: every business-owned table has `org_id UUID NOT NULL` (+ `store_id` if branch-scoped). Postgres RLS
  policy `tenant_isolation` on all of them, keyed on `app.current_org_id` (set per transaction via
  `set_config(..., true)` in a Session `after_begin` hook). App connects as non-superuser `dukaaniq_app` (RLS applies);
  migrations run as admin. New tenant tables MUST call `enable_tenant_rls()` in their migration
  (`migrations/rls.py`). Test `test_rls_coverage` fails if a tenant table lacks RLS. A migration that adds a foreign
  key between tenant tables must end with `install_same_org_checks()` (DB refuses cross-business references;
  `test_every_tenant_foreign_key_has_a_same_business_check`).
- Never trust org/store ids from the client: `X-Org-Id`/`X-Store-Id` are validated against membership in `core/deps.py`.
- **Money/quantities**: `Decimal` only. DB `Numeric(14,2)` money, `Numeric(16,4)` qty, `Numeric(16,6)` unit cost.
  Use `app.core.money` helpers (`q2`, `q4`) — ROUND_HALF_UP.
- **Inventory**: append-only `stock_movements` ledger (DB trigger blocks UPDATE/DELETE). `stock_levels` is a cache
  updated in the same transaction under `SELECT ... FOR UPDATE`. Valuation = moving weighted-average cost (WAC).
- **Financial records** immutable: corrections via returns/reversals/adjustments, never UPDATE of amounts.
- **Idempotency**: sales/payments/movements carry client-generated UUID (`client_txn_id`), unique per org.
- IDs are uuid7 (`app.core.ids.new_id`) so edge servers can create globally-unique ids offline.
- Timestamps `timestamptz` UTC; business-day/reporting in org timezone (default Asia/Kolkata).
- Business logic lives in `service.py`, never in routers or JSX. Permissions enforced in backend via
  `require_perm("code")`. Sensitive actions -> `audit.service.record(...)`.
- Recommendations / prices / promotions / POs from AI are **suggestions**; applying needs explicit user approval.
- LLM never sees the DB; it calls typed tools that run tenant-scoped backend services.
- UI text via i18n dictionaries (`apps/web/src/i18n/{en,hi}.json`), never hardcoded in components.
- LLM access goes **only** through LangChain (`LLM_PROVIDER` = LangChain provider id, `LLM_MODEL`); never import a
  provider SDK in business code. Provider-specific tuning lives in `langchain_provider.build_chat_model`. Platform
  keys live in `.env` under their usual names (`OPENAI_API_KEY`, ...); `get_settings()` exports credential-shaped
  vars via `export_credentials()` (skipped when `ENVIRONMENT=test`); `KEY_ENV` maps provider -> key variable.
- Regulatory figures (GST rates/thresholds, FSSAI) are config rows with source URL + verification date, never constants.

## Gotchas learned
- sklearn HistGradientBoosting must run under `threadpool_limits(2)` (OpenMP oversubscription = 6x slower).
- `ruff format` is applied; line length 125. Run `uv run ruff check . --fix && uv run ruff format .` before commit.
- Bill totals are rounded to the rupee (round_off) — compute expected payments accordingly in tests.
- Sales older than 30 days need `origin` != "online" (e.g. `device_offline`) in tests/imports.
- rapidfuzz 3 does not lowercase by default: pass `processor=utils.default_process`.
- With `ENVIRONMENT=test` in the real environment (conftest sets it) `get_settings()` reads **no** `.env` file, so the
  developer's keys/prices/limits never reach tests. Tests replace the LLM with `set_provider_override(...)`. Wire-level provider
  tests (`test_copilot.py::Wire`) patch `httpx.Client.send` AND `httpx2.Client.send` (the Anthropic/OpenAI SDKs use
  httpx2); unknown hosts fail the test, `testserver` passes through.
- Offers: `app/promotions/engine.py` and `apps/web/src/lib/pos/promotions.ts` must agree to the paisa. After changing
  either, run `uv run python -m app.scripts.pos_promotions_fixture` (regenerates the fixture; `test_pos_fixture.py`
  fails otherwise) and `npx vitest run` in apps/web. Same pattern as `pos_totals_fixture` for bill totals.
- Reports: kinds in `app/reports/router.py` (`KINDS` -> permission); forecast/impact rows in
  `app/intelligence/reporting.py`. PDF uses built-in Helvetica: no ₹ (rendered as "Rs") and no Devanagari.
- Strict tool schemas: no min/max/length/pattern/default keys (see `tools._strict`).
- **New tenant table?** Add it to `app/sync/policy.py` (`POLICIES` or `CLOUD_ONLY`); if replicated, also create its
  trigger in the migration (`CREATE TRIGGER <t>_sync AFTER INSERT OR UPDATE OR DELETE ... EXECUTE FUNCTION
  sync_capture('<mode>', <key cols>)`, see the phase7 migration). `test_sync.py::test_00` enforces this.
- Sync role comes from `Database(..., sync_role=settings.deployment_mode)` (app + worker; tests run as `cloud`).
  Scripts using a bare `Database(url)` capture nothing. Cloud writes of sales/returns/stock/POs for a store with an
  active edge node raise `store_managed_by_edge` (`sync/guard.py`).
- Growth/premium code paths must call `entitlements.check_limit` / `require_feature`; never gate billing, stock,
  returns or exports. Tests: `platform_user(client, admin_engine, role)` in conftest makes a staff account; settings can
  be monkeypatched (`monkeypatch.setattr(settings, "commercial_model", "licence")`). Plans created in tests must be
  deactivated afterwards (a default plan would start trials for every later test org).
- FastAPI 0.165 keeps included routers nested: `scope["route"].path` lacks the include prefix (`/api/v1`). Use
  `observability._route_template(request)` for labels. Prometheus reserves the label `job` (ours is `task`).
- Metrics in multi-process servers: `PROMETHEUS_MULTIPROC_DIR` (compose clears it at start). Container paths must be
  writable by uid 10001 (`/data/*`, `/tmp`); Celery beat uses `CELERY_BEAT_SCHEDULE_FILE`.
- Deploy configs: `infrastructure/cloud` (Caddy + `app.env`), `infrastructure/edge`, `infrastructure/monitoring`.
  Never leave real `.env`/`app.env` files there after a test run (gitignored, but delete them).
- `dukaaniq_app` may only SELECT `alembic_version` (sync schema-rev check); grants are re-applied in `migrations/env.py`.
- **Docs are tested** (`tests/test_docs.py`): after changing routes, permissions or tables run
  `uv run python -m app.scripts.gen_docs` (rewrites `docs/API_REFERENCE.md`, `docs/DATABASE_SCHEMA.md`; reads the dev DB,
  so migrate it first). A new setting must be added to `docs/CONFIGURATION.md`. Relative doc links must resolve.
- Demo data: `uv run python -m app.scripts.seed_demo --reset [--days N --scale X --only kirana]` (in-process API,
  ~15 min default). Reset touches only `is_demo` orgs named `[DEMO] …` + `demo.*@example.com` users.
- Web: page files (`app/**/page.tsx`) must not export anything but the page. React Compiler lint: no setState in
  effects; use `useResetOn(key, reset)`, `useSyncExternalStore` (`useHash`), or setState inside `.then`.
  `DataTable` bleeds with `-mx-4`: put it in a padded Panel. Enum values shown via `labelFor(t, prefix, value)`.
  Use `http://localhost`, not 127.0.0.1 (dev origin check). Service worker registers only in production builds;
  `API_INTERNAL_URL` is frozen at build time. Queries with remembered data: check `!q.data`, not `q.isError` (a failed refresh keeps the data;
  `QueryState` shows both). Remembered data must be scoped by org and cleared in `session.clear()/expired()`.
- Accessibility: `e2e/a11y.spec.ts` (axe, WCAG A/AA, every page + tabs, desktop and phone) runs in CI: new screens or
  colours must pass it. Text colours must keep 4.5:1 on paper/canvas/sunk/washes (leaf/amber were darkened for this).
  On the dark POS bar focus rings are paper (`.on-ink`). Dialogs are named by their title (`aria-labelledby`).
- Low-end phones: `node scripts/low-end-check.mjs <base>` (production build; emulated 4x/6x CPU + Slow 4G, 1,500
  products; results in `docs/PERFORMANCE.md`). The POS grid renders at most 120 tiles (`TILES`) and memoised
  `ProductTile`s: keep it that way. Devanagari font is not preloaded and has no width axis (726 KB otherwise).
- Acceptance tests create `E2E …` businesses in the target DB (never the demo ones). Local dev super admin:
  `admin.dev@example.com` / `Demo-Passw0rd!` (created by me in the dev DB only).

## Workflow rules
- Update `docs/IMPLEMENTATION_STATUS.md` + commit after each phase. Push to `origin main` (GitHub, public repo,
  runs CI) only when the user asks; check `gh run list` afterwards.
- Commit messages end with: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
- Don't claim a feature works unless a test or manual run proved it. Record limitations honestly.
