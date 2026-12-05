# DukaanIQ — Implementation Status

Legend: ✅ implemented + tested · 🟡 partial (see notes) · ⬜ not started. "Tested" means an automated test exercises it.

## Phase 1 — Foundation ✅
- ✅ Monorepo layout, Docker Compose (Postgres 17, Redis 7), `.env.example`
- ✅ FastAPI app factory, config, structured logging, Prometheus `/metrics`, `/health/live|ready`
- ✅ Auth: register/login/refresh (rotating)/logout (session revocation), Argon2id, lockout, rate limiting
- ✅ Multi-tenancy: org/store context validated from membership; **Postgres RLS on every tenant table** (app role is
  non-superuser), RLS coverage test, cross-tenant tests
- ✅ RBAC: 9 roles from templates, custom roles, per-role limits (discount %, adjustment value), store restrictions
- ✅ Onboarding with vertical profiles (qsr/kirana/restaurant/retail) and module toggles
- ✅ Append-only audit log (DB trigger)

## Phase 2/3 — Operations + verticals ✅ (backend)
- ✅ Products, categories, units + conversions (kg↔g, packs), barcodes (internal EAN-13), price history
- ✅ Variants (size × colour) with SKUs/barcodes (retail)
- ✅ Inventory ledger (append-only), WAC valuation, row-locked stock levels, FEFO batches/expiry, adjustments,
  wastage, stock counts, transfers, dead stock, expiring, ledger↔cache reconciliation
- ✅ Recipes/BOM with versions, prep wastage %, unit conversion, costing & contribution, auto-consumption on sale
- ✅ Suppliers, catalogue, provenance-tracked price observations, comparison, price-increase detection, balances,
  payments, performance (lead time / fill rate)
- ✅ Procurement: requisitions, PO + approval, GRN (over-receipt + price-variance validation), invoices (duplicate +
  total validation, one-step receive), purchase returns
- ✅ POS/billing: idempotent sales, discounts with role limits, GST engine (CGST/SGST/IGST, inclusive/exclusive,
  composition bill of supply, unregistered cash memo), round-off, split payments, UPI "recorded" vs verified,
  card-number guard, credit (udhaar), loyalty, voids, returns/credit notes, registers (open/close/variance/pay-outs)
- ✅ Receipts: JSON (browser print), 58/80mm text, A4 PDF
- ✅ Restaurant: tables, orders, KOTs with status flow, item cancel, billing → sale + recipe consumption
- ✅ Customers: profiles, consent, export, anonymisation (erasure)
- ✅ Expenses with fixed/variable behaviour; voids instead of deletes
- ✅ Promotions: CRUD, owner activation, observed performance. Running offers apply at the POS by themselves (percent,
  flat per unit, combo price, buy-get; days, hours, dates, store), online and offline, with the same arithmetic on
  the device and the server (`promotions/engine.py` = `lib/pos/promotions.ts`, 300 + 120 generated cases in
  `promotions.fixture.json`). The server refuses an offer discount larger than the rules give, and (online) an
  offer that is not running (15-minute grace). Offer discounts do not count against the cashier's discount limit.
  Decisions: one offer per line, best total first; combos/buy-get use whole units and claim every line of their
  products; a clearance offer drafted for one batch applies to the product (the POS does not pick batches)
- ✅ Loyalty redemption: points spent at the POS (online only: the server locks and checks the balance) as a bill-level
  discount before tax, shared across lines with the bill discount, outside the cashier's limit; printed on receipts
  and shown on the bill. Voiding gives the points back. A bill made offline that spent points keeps them even if the
  balance goes below zero (warning). Partial returns do not adjust points. Treating points as a discount before GST
  follows discounts recorded on the invoice; the business should confirm this with its accountant
- ✅ GST rate slabs seeded as reference data with provenance; ⚠ `verified_on` NULL until checked against the official
  CBIC notification text (secondary sources reviewed 2026-12-03)

## Phase 4 — Financial analytics ✅ (backend)
- ✅ P&L over any date range / Indian FY in org timezone: gross sales, discounts, returns, net sales (excl. GST),
  GST collected, round-off (separate), COGS (WAC), gross profit, wastage, variable vs fixed expenses (periodic expenses
  spread by day; input GST excluded for regular taxpayers), contribution margin, net operating profit + disclosures
- ✅ Previous-period comparison, overview (today / same day last week / WoW / MoM; profit fields hidden without
  `reports.financial`)
- ✅ Sales series (hour/day/week/month), weekday × hour pattern, payment mix (UPI "recorded" flagged), discount
  analysis (by cashier/product), returns & voids
- ✅ Product/category margins, profit share, loss-making / low-margin flags, missing-cost flag
- ✅ Inventory analytics (valuation, low/out/negative, expiring value, wastage, count discrepancy, turnover)
- ✅ Customer analytics (capture rate, repeat rate, top customers, monthly new vs returning)
- ✅ Reports export CSV (formula-injection safe, UTF-8 BOM) / Excel / PDF: sales daily/weekly/monthly, products,
  categories, profitability, inventory, wastage, purchases, supplier comparison, expenses; exports audited
- ✅ Tests validate every figure against a hand-calculated scenario (`tests/test_analytics.py`)
- ✅ Forecast reports (`forecast`: each day's sales forecast with its range next to recorded net sales and bills;
  `forecast-products`: forecast vs sold per item, worst first) and the `recommendation-impact` report (estimate when
  suggested, decision and reason, what was done, what the records show since: PO status and goods received, price
  change before/after, offer results); each day is compared with the latest forecast made before it; WAPE, average
  error, bias and range hits in the notes; estimate and recorded columns labelled apart; acceptance never counted as
  impact (`app/intelligence/reporting.py`, `tests/test_intelligence_reports.py`)
## Phase 5 — Intelligence engine ✅ (backend)
- ✅ Data quality layer: duplicate bills, missing costs, missing opening stock, negative stock, ledger reconciliation,
  invalid units, timestamp anomalies, unexplained no-sales days, invoice/GRN mismatch, unusual values; score + events
- ✅ Forecasting (`app/intelligence/forecasting.py`, pure pandas): 6 baselines (historical mean, seasonal naive,
  MA7/MA28, weekday mean, Holt-Winters weekly) + global ML (CatBoost / LightGBM / sklearn HistGB) with a gap-based
  direct strategy (h7, h30) that makes leakage structurally impossible; rolling-origin backtests; WAPE/MAE/RMSE/bias;
  selection by backtest; empirical 80% intervals; stockout days treated as censored demand; confidence + sufficiency
- ✅ Event calendar features (wedding season, festivals...) tested by ablation per shop (kept only if they improve
  backtest WAPE) + descriptive association with CI, labelled "association, not causation"
- ✅ Cold start: owner estimates blended with early actuals (weight grows to 100% at 14 days)
- ✅ Product, revenue, bills, category, hourly (profile) and ingredient (recipe-exploded) forecasts
- ✅ Model registry (versioned, active/retired, artifacts via joblib, optional MLflow logging), evaluations stored
- ✅ Basket analysis (Apriori up to 3 items: support/confidence/lift/frequency/basket value/combined margin)
- ✅ Replenishment: lead time + review period demand, safety stock (service level), on hand, open POs, MOQ/pack
  rounding, shelf-life and max-stock caps, budget allocation by urgency, per-item written explanation
- ✅ Pricing what-if: GST-aware net price, recipe/WAC cost, elasticity estimated only with real price variation
  (log-log + weekday controls, |t|≥2), otherwise labelled assumption scenarios + break-even volume change
- ✅ Offers: combos from basket rules with cannibalisation + break-even uplift (only suggested when plausible),
  expiry clearance (forecast vs remaining batch), dead stock, happy hours (food businesses, 8+ weeks)
- ✅ Risk detection: declining revenue, margin reduction, unexpected sales vs forecast interval, cost increases,
  unusual expenses, repeated count discrepancies, excessive wastage, slow-moving stock, frequent stockouts, supplier
  delays
- ✅ Recommendations: lifecycle (new/viewed/accepted/rejected/snoozed/applied/expired/resolved), feedback, dedupe by
  fingerprint, 30-day reject cooldown, max 7 new alerts per run, explicit approval → *draft* PO / price change (with
  `prices.manage`) / *draft* promotion; before/after outcome measurement for price changes (14 whole local days
  each side, the day of the change left out); Action Centre API
- ✅ Celery worker (`app.worker`) with nightly beat schedule; API can run jobs inline (`wait` / `JOBS_INLINE`)
- ✅ Tests: engine mechanics on labelled synthetic data (leakage, metrics, selection, ablation keep/drop, Apriori,
  elasticity) + API end-to-end
- 🟡 Promotion performance is observational only (no uplift modelling / controlled experiments yet)
- 🟡 Weather/temperature features not implemented (no verified provider configured)
## Phase 6 — GenAI ✅ (backend; live-checked with OpenAI only — see notes)
- ✅ Provider abstraction (`app/copilot/providers`) **through LangChain** (`langchain_provider.py`, `init_chat_model`):
  switching Claude / OpenAI / Gemini (or any LangChain provider) is configuration only (`LLM_PROVIDER`, `LLM_MODEL`).
  API keys of any platform go in `.env` under the platform's usual name (`OPENAI_API_KEY`, `GROQ_API_KEY`, ...):
  `config.export_credentials()` moves credential-shaped variables (never anything else, never over the real
  environment, never in tests) into the process environment, where each integration reads its own; a missing key
  for the selected platform is a clear configuration message; `LLM_API_KEY` overrides. Converts the tool loop to LangChain messages, normalises stop reasons (`normalized_finish_reason`), token usage
  (uncached / cache-read / cache-write) and errors (by HTTP status / class, for any integration); structured JSON
  extraction via `with_structured_output(method="json_schema")`; documents sent as LangChain standard file/image
  blocks. Claude keeps strict tool schemas, prompt caching, `effort` and the server-side refusal fallback. A
  misconfigured provider becomes a safe error message (`/copilot/status` shows it), not a 500. `none` → deterministic
  **rule-based assistant** (English/Hindi/Hinglish keyword router calling the same tools; labelled "not AI")
- ✅ Copilot tools (`app/copilot/tools.py`): 13 typed, tenant-scoped, permission-checked tools over the deterministic
  services (sales summary, profitability, inventory, purchases, supplier comparison, forecast, expenses, promotions,
  purchase recommendation, monthly report, price what-if, find product) + `propose_action`, which only creates a
  *suggestion* (Recommendation, source `copilot`) awaiting approval. Tools offered = tools the role may call; every
  call re-checked in the backend
- ✅ Chat loop (max 6 model turns), history, citations (`source` of each tool result), append-only `ai_tool_calls`
  audit (input, status ok/denied/invalid/error, output), non-read-only calls also in `audit_logs`
- ✅ Safety: per-user rate limit, per-org monthly token budget, input sanitisation/length limit, system prompt treats
  tool results and documents as untrusted data, provider errors returned as safe messages
- ✅ Usage + cost ledger (`ai_usage_records`, append-only; cost from configured per-MTok prices incl. cache
  read/write), Prometheus LLM metrics, `GET /copilot/usage`
- ✅ Document intelligence (`app/documents`): upload (magic-byte type check, size limit, safe filename, SHA-256),
  original preserved in object storage (local or S3; server-generated keys, write-once), download as attachment
- ✅ Extraction: CSV/XLSX deterministic header mapping (no AI); PDF/images via AI structured output when configured;
  without AI: PDF text-layer regex for header fields (low confidence), images → manual entry. Per-field confidence and
  an append-only field history (`extracted_document_fields`: parser/ai/heuristic/user values)
- ✅ Normalisation: supplier (GSTIN, then fuzzy name), products (previously approved mapping → supplier catalogue →
  catalogue, with candidates), units (synonyms → unit codes, convertibility checked)
- ✅ Validation: line maths, subtotal/GST/total reconciliation, missing fields, future/old dates, duplicate file,
  duplicate invoice number (recorded or uploaded), GSTIN mismatch
- ✅ Manual correction (audited, original extraction preserved), approval (`documents.approve` + `procurement.invoice`
  / `suppliers.manage`) → purchase invoice through the normal procurement service (optional stock receipt), or
  quotation + unverified supplier prices; every price keeps source + date; reject
- ✅ Tests: scripted provider through the same interface (tool loop, audit, cost, history, permission denial even when
  the model asks, propose-only, tenant scoping, budget/rate limit, provider errors); the real LangChain integrations
  for Claude, OpenAI and Gemini against canned HTTP responses in each provider's wire format (tool round trip incl.
  Claude thinking blocks / Gemini thought signatures, PDF blocks, refusal, truncation, malformed output, 401/429/5xx/
  network mapping, provider selection and misconfiguration); strict-schema conformance; document flows
- ✅ **Live check with OpenAI** (2026-12-04, `gpt-6-luna` through LangChain, dev database): tool-calling answers
  about sales, stock and pricing in English, Hinglish and Hindi with sources and no changes made; invoice extraction
  via structured output on a test invoice; usage and cost recorded (incl. cache read/write tokens)
- 🟡 Claude and Gemini are checked only against canned wire-format responses (no live run). Through LangChain, Claude
  needs an API key (`ANTHROPIC_API_KEY` or `LLM_API_KEY`): `ant auth login` profiles are not picked up by
  langchain-anthropic. Cost estimates use the `LLM_COST_*` prices in `.env` (set by the owner for the OpenAI model in
  use); they must be updated whenever the model or its price changes
- 🟡 Only anthropic, openai and google_genai integrations are installed; other providers need their
  `langchain-<provider>` package and are untested. OpenAI/Gemini get non-strict function calling (our optional tool
  fields don't meet OpenAI strict mode)
- ✅ **Streamed answers** (`POST /copilot/chat/stream`, newline-delimited JSON: start, delta, tool, reset, done,
  error): the text appears as the model writes it, "Checking your records…" while a tool runs. Same checks as
  `/copilot/chat` (permission, rate limit, budget refuse before the stream starts); the conversation, usage and
  cost are saved the same way, and a closed tab still keeps the question and the usage. Wire-tested for OpenAI and
  Claude streams (incl. usage); Gemini uses the same LangChain `.stream()` but has no streaming wire test. Measured
  arriving word by word through the Next.js proxy and through Caddy 2.11.9 with the production `encode` setting
  (newline-delimited JSON is not compressed, so it is not held back) with a slowed fake provider; browser test
  `e2e/copilot.spec.ts`
  (built-in assistant, no AI credits). Not live-checked with a real provider's stream
- 🟡 No Hindi-specific evaluation set yet
- 🟡 No OCR without an AI provider (scanned PDFs/photos need manual entry); multi-page invoices > 20 pages are cut
## Phase 7 — Hybrid edge/cloud sync ✅ (design: `docs/SYNC_DESIGN.md`)
- ✅ Same codebase runs as cloud or local business server (`DEPLOYMENT_MODE=edge`); POS talks only to the local server
- ✅ Change capture by Postgres row trigger (`sync_capture()`) on 64 tables → edge `sync_outbox` / cloud `change_log`
  (per-org advisory lock keeps positions in commit order); rows travel as Postgres JSON text, applied via
  `jsonb_populate_record` (no float conversion)
- ✅ Authority per table (`app/sync/policy.py`): central (cloud only; edge DB refuses writes → 403
  `managed_centrally`), cfg (cloud wins, conflict recorded), tx (edge authoritative, never overwritten, conflicts held
  for review), state (edge wins: stock levels, bill counters, batches)
- ✅ Single-writer guard: cloud refuses sales/voids/returns/stock movements/POs for stores run by an edge node
  (`409 store_managed_by_edge`)
- ✅ Node registration/revocation (hashed secret shown once, audited), schema-revision check, org/store scoping of
  every pushed row
- ✅ Push: whole source transactions, dependency-ordered groups in savepoints, inbox idempotency (`replayed` outcome),
  whole-group rejection, retry/defer on DB errors; customer aggregates recomputed from ledgers on the cloud
- ✅ Pull: bootstrap snapshot (org config + members incl. password hashes for offline login + this store's stock
  state), incremental change stream (no echo to the origin node)
- ✅ Agent (`python -m app.sync.agent`): exponential backoff with jitter at the queue head, dead-lettering after 20
  attempts, heartbeat; `/sync/local-status`, `/sync/nodes` health, `/sync/conflicts` + resolve; Prometheus metrics
- ✅ Tests with two real Postgres databases, incl. a **real disconnect/reconnect** (cloud as a uvicorn process stopped
  and restarted mid-business): offline bills arrive exactly once, stock and credit balances match
- ✅ Offline POS *device* queue (when neither the local server nor the cloud is reachable): IndexedDB catalogue +
  outbox in the web app, provisional `…/OFF/<device>/<n>` numbers kept by the server; see Frontend
- 🟡 Known limits (see SYNC_DESIGN.md): inter-branch transfers between two edge stores, cloud-only expenses/invoices
  not visible in local reports, cross-branch customer aggregates eventually consistent, edge restore from an old
  backup needs re-bootstrap, edge compose/packaging in Phase 9
## Phase 8 — Commercial & compliance ✅ (design: `docs/COMMERCIAL_AND_COMPLIANCE.md`)
- ✅ GST configuration (Phase 2) + Compliance Centre: configurable checklist (platform catalogue + business items,
  jurisdiction/business-type/food-only applicability, official links with verification dates), per-premises records,
  "not applicable" only with the business's own note, self-declared vs platform-verified
- ✅ FSSAI per store: optional (billing never depends on it), statuses incl. pending/deemed category, 14-digit
  validation + licence/registration prefix warnings, number printed on text/JSON/PDF receipts, expiry reminders
- ✅ Reminders (`compliance_alerts`): expiring/expired/missing/pending/needs-verification, daily job + on change,
  acknowledge, auto-resolve
- ✅ Regulatory reference data researched on official sources (fssai.gov.in, foscos.fssai.gov.in,
  consumeraffairs.nic.in, epfindia.gov.in, esic.gov.in) on 2026-12-04, stored as versioned rows with source URL,
  verification date and rule version (incl. FSSAI's 1 April 2026 turnover tiers); unverified links keep no date
- ✅ Subscription plans (admin-managed data, versioned, grandfathered snapshots), subscriptions with add-ons/overrides,
  trial on the default plan, date-derived states (trialing/active/past_due/lapsed), append-only history
- ✅ Entitlements: growth limits (branches, users, POS registers, products, storage) and premium features
  (forecasting, recommendations, AI assistant, AI document extraction, local-server sync, AI token budget) enforced in
  services; **billing/stock/data never blocked**; soft bill-count limit; replicated to local servers (tested)
- ✅ One-time licences: Ed25519-signed tokens bound to an installation, key shown once (hash stored), installation
  limit, online activation (tested against a separate server process) and offline token install, offline
  verification with refresh window + configurable grace, suspension/revocation via refresh, update entitlement by
  maintenance date, daily check-in job
- ✅ Platform admin (`/admin/*`, roles super_admin/support): overview (MRR estimate from list prices, AI usage, node
  health, versions), system health, businesses (search/detail/suspend), usage, local servers, plans, subscriptions,
  licences/activations, releases, regulatory data, catalogue, verification, support queue, platform audit; aggregate
  views only; all writes audited. CLI to grant roles
- ✅ Support requests: business ↔ platform conversation (append-only messages), statuses, tenant-isolated
- 🟡 No payment gateway (admin records payments); reminders are in-app only (no SMS/WhatsApp/email); FSSAI numbers are
  format-checked, not looked up on FoSCoS (no official API integrated); admin UI: see Frontend
## Phase 9 — Hardening ✅ (CI/deploy workflows not yet run on GitHub)
- ✅ API image (`services/api/Dockerfile`): multi-stage, non-root (uid 10001), `runtime` and `ml` targets, health
  check; mypy clean (138 files) incl. `possibly-undefined`; fixed: sentry-sdk 3 startup crash with SENTRY_DSN,
  None divide in extraction, product cost regression (see below)
- ✅ Backups (`infrastructure/scripts/backup.sh`, `restore.sh`, `verify-restore.sh`): checksummed, atomic, retention;
  the recovery drill restores into a scratch DB and checks schema rev, RLS, triggers, grants, row counts and
  ledger consistency. Run on the dev DB, the test DB and the cloud stack: RECOVERABLE
- ✅ Local (edge) server package (`infrastructure/edge/`): compose with Postgres, one-shot migrate, API (no Redis,
  inline jobs), sync agent, backup loop; `upgrade.sh` (backup, migrate, health check, rollback); smoke test proved
  offline billing with POS retry dedup and exactly-once arrival on the cloud
- ✅ Monitoring (`infrastructure/monitoring/`): Prometheus + 8 alert rules (unit-tested with promtool) + Grafana
  dashboard, compose profile `monitoring`. `/metrics` bearer token (`METRICS_TOKEN`), labels are full route
  templates, multiprocess aggregation for uvicorn workers and Celery children, worker metrics endpoint, task
  exceptions counted, edge outbox gauge. Verified live: scrape with token, a failing task fired the job alert
- ✅ Tracing: OpenTelemetry over OTLP/HTTP (`OTEL_EXPORTER_OTLP_ENDPOINT`): a span per request (route template)
  with its SQL; health and metrics not traced. Tested against a local collector (`test_traces_are_exported_...`).
  Found by that test: SQL spans had never worked (the instrumentation refused SQLAlchemy 2.1); fixed by upgrading
  OpenTelemetry (instrumentation 0.67b1) and adding SQLAlchemy's `asyncio` extra (greenlet), which it imports
- ✅ Cloud deployment (`infrastructure/cloud/`): Caddy (automatic TLS, security headers, `/metrics` not public,
  client `X-Forwarded-For` not trusted), API (N uvicorn workers), ML worker, single beat, Redis with password,
  optional bundled Postgres, explicit `migrate` step, ops (backup/drill), monitoring. Verified on this machine with
  DOMAIN=localhost: TLS, headers, migrations, spoofed-IP login rate limit still 429, scrape, backup + drill.
  Not verified: a real domain/Let's Encrypt, managed Postgres (role setup documented), S3 in production
- Fixed while hardening: Celery beat could not write its schedule file in the container (nightly jobs never ran
  there); the image trusted `X-Forwarded-For` from any client (LAN devices could dodge login rate limits on edge);
  the job metric label `job` clashed with Prometheus' own; product reads showed the last stock row's average cost
  for every product (regression from the typing pass), now covered by a test
- ✅ Security tests (`tests/test_security.py`): forged/unsigned/expired/wrong-type tokens, unknown sessions, logout
  revocation, login enumeration (same answer, same Argon2 cost), spoofed tenant headers, a generated cross-tenant
  sweep of every id-taking route (~3,000 requests with A's ids in paths and bodies: no leak, no accepted write, no
  500, A's rows and data unchanged, no foreign key across businesses; the detector was checked by running it with
  A's own credentials), search/sort injection, upload validation (magic bytes, traversal, SVG/HTML), request size
  limits (413 before buffering), response headers, weak production JWT secrets
- Fixed by the security pass: unknown-email logins were faster (timing enumeration); untyped requisition items
  gave 500s; NUL characters in input gave 500s (now 422); no request body limit on local servers (now 4 MiB JSON,
  upload + 1 MiB, 64 MiB sync push; the agent halves its batch on 413 instead of stalling); short JWT secrets were
  accepted in production
- ✅ Same-business references enforced by the database (migration `5a1e0c7b9d2f`): every foreign key between tenant
  tables (134) also requires both rows to belong to the same business; shared platform rows (org_id NULL) stay
  referenceable. Found by probing past the sweep: promotions/categories/events stored a client-sent
  store_id/parent_id of another business. Coverage test like RLS's; ~1.4 ms per bill
- ✅ Performance (`docs/PERFORMANCE.md`, `python -m app.scripts.perf`, `pytest -m perf`): bill save p50 20 ms /
  p95 26 ms; 4 counters on one store p95 86 ms at 56 bills/s; lookups ~7 ms; sync drain ~600 events/s (50 bills/s).
  Laptop + Docker only; large histories, real networks and small edge hardware not measured yet
- ✅ CI (`.github/workflows/ci.yml`): lint + mypy, tests on compose Postgres/Redis, backup + recovery drill,
  pip-audit, both images (non-root + import check), promtool rule tests, Caddyfile, compose files from the example
  env files, shellcheck. **Runs on GitHub** (Kunal-2301/DukaanIQ): all 7 jobs green on 2026-12-05 after one fix (the
  root compose file required a `.env`). GitHub warns that actions/checkout@v4, setup-node@v4 and setup-uv@v6 run on
  the deprecated Node 20; upgrade them when newer majors are confirmed. `deploy.yml`: manual, approval-gated (GitHub environment), GHCR images, SSH: backup ->
  migrate -> restart -> health check. Not exercised against a server. Web jobs: see Frontend
- ✅ Demo environment (`python -m app.scripts.seed_demo --reset`, PROMPT §31): four `[DEMO]` businesses (momo & burger
  QSR, kirana, family restaurant, clothing & general retail) built through the real API in-process: catalogue,
  recipes, size variants, suppliers with delivery days and late deliveries, GRNs, expenses (monthly/weekly, delivery
  commission and card fees from last month's sales), customers and khata, events, promotions, price changes,
  weekday/hour/season/festival/weather demand, simulated stock with stockouts (lost sales), offline-origin history,
  then data quality, a forecast and recommendations each. Demo logins printed; reset deletes only flagged `[DEMO]`
  businesses and `demo.*@example.com` accounts (a look-alike real business is untouched; ledger triggers are back on
  after the reset; tested in `tests/test_demo_seed.py`). Limitations: credit repayments, returns and price-history
  rows are dated the day of the seed
- ✅ Documentation set (`README.md`, `docs/`): PRD, ARCHITECTURE, DATABASE, API, CONFIGURATION (every setting), DEPLOYMENT
  (dev, cloud, local server, upgrades/rollback, backups, monitoring runbook, sync troubleshooting), ML_STRATEGY,
  AI_INTEGRATION, SECURITY, COMPLIANCE. `API_REFERENCE.md` (249 operations with the permission each declares) and
  `DATABASE_SCHEMA.md` (106 tables: tenancy, RLS, append-only, same-business checks, sync mode, references) are
  generated from the code and the migrated database (`python -m app.scripts.gen_docs`); `tests/test_docs.py` fails
  if they are stale, if a setting is undocumented or if a relative link is broken. User guide: `docs/USER_GUIDE.md`
- Fixed by the documentation pass: `SYNC_INTERVAL_SECONDS` was ignored (the agent always waited 5 s); removed
  settings that did nothing (`WEATHER_PROVIDER`, `DEFAULT_CURRENCY`, `DEFAULT_TIMEZONE`, `APP_NAME`, `EXTRA`)
## Frontend ✅ (`apps/web`)
- ✅ One Next.js 16 app (App Router, React 19, TanStack Query, Tailwind v4), 22 routes in three interfaces: owner
  dashboard + back-office (`(owner)`: overview, analytics, forecasts, suggestions, assistant, products, stock,
  purchases, suppliers, bills, customers, expenses, reports, compliance, kitchen, settings), full-screen POS (`/pos`)
  and platform admin (`/admin`); sign-in, registration, onboarding. Every figure comes from the API (no sample data)
- ✅ English + Hindi for every string (`src/i18n/{en,hi}.json`; a test checks parity, placeholders and that every key
  used in code exists); language switch on every screen; Devanagari fonts
- ✅ POS: touch + scanner, loose items by weight, channels per business type, bill discount within the role's limit,
  cash/UPI/card/wallet/credit/split, totals computed on the device exactly as the server does (fixture generated
  from the backend and shared by both test suites), receipt printing with FSSAI, register open/close with variance
- ✅ Offline: IndexedDB catalogue + outbox, exactly-once replay with the bill's client id, provisional numbers kept;
  service worker (production builds only) caches the POS page and its files so billing **starts** with no internet
  on a device that opened it before; the member, business and stores are remembered per business in localStorage
  and cleared on sign-out/expiry. Tested end to end (connection lost mid-session, and a new tab opened offline)
- ✅ Owner: action centre with explained, approval-gated suggestions (draft PO / price change / draft offer need a
  confirmation), charts (recharts) with tables, forecast band vs actuals, reorder plan limited by the saved budget;
  settings sections incl. roles with permissions and limits, team invites with temporary passwords, change password
- ✅ Platform admin UI: overview/health, businesses (suspend, change subscription), support queue, plans (versioned,
  apply to subscribers), licences (issue with key shown once, suspend/revoke, activations, offline token),
  regulatory versions, usage, shop servers, releases, audit log; support staff read-only, super admin writes
- ✅ Tests: vitest 330 (API client incl. token refresh/expiry, POS totals and queue, formatting, i18n, remembered
  data); Playwright 11 acceptance tests (billing online/offline + phone viewport, offline cold start, returns/voids,
  purchases, settings + cashier password change, kitchen, demo owner + Hindi + cashier permissions, platform admin).
  ESLint (incl. React Compiler rules) and `tsc` clean
- ✅ Docker image (`apps/web/Dockerfile`: standalone, non-root uid 10001) wired into the dev, cloud (behind Caddy) and
  edge (port 80, forwards `/api`) compose files, `upgrade.sh` and `deploy.yml`; CI jobs for lint/typecheck/test/
  build/audit and the acceptance tests on a production build (green on GitHub)
- Backend added for the frontend: change password + profile, budgets list/delete (the saved budget limits the reorder
  plan), open restaurant orders, per-line tax/cess on POS catalogue rows; fixed: today vs earlier periods compared
  only up to the same hour, support detail lacked the business name, reopened requests kept `resolved_at`, revenue
  estimate counted cancelled subscriptions, platform audit lacked actor names
- ✅ **Accessibility** (2026-12-05): `e2e/a11y.spec.ts` runs axe-core (WCAG 2.0/2.1/2.2 A and AA rules) on 49
  screens on desktop and on a phone: sign-in, registration, onboarding, every owner page and each of its tabs, every
  settings section, billing (empty, with an item, the bill, the payment dialog), Hindi, and platform admin. It
  passes with no violations, in CI. Fixed on the way: leaf green and amber text were below 4.5:1 on grey and tinted
  backgrounds (now #15754f and #a94e08, at least 4.6:1 everywhere); dialogs had no accessible name; the focus ring
  was invisible on the dark billing bar; billing had no main landmark or heading; tabs had no arrow-key support (now
  the WAI-ARIA pattern: arrows, Home/End, one Tab stop); empty table headers; a skipped heading level; the setup
  checklist's done/not-done state was visual only. Keyboard checks for tabs, the payment dialog (named, Escape
  closes, focus returns to Charge) and the focus ring are in the same spec. 🟡 axe finds part of the problems only:
  no screen reader (TalkBack) session by a person yet
- ✅ **Low-end phone** (emulated, 2026-12-05; `scripts/low-end-check.mjs`, results in `docs/PERFORMANCE.md`): with
  1,500 products, a 6x slower CPU and Slow 4G, every billing interaction responds in under 130 ms (was up to 272 ms),
  a first visit shows products in 4.7 s (was 6.5 s) and a repeat visit in under 0.4 s. Changes: the billing grid shows
  120 matches at a time with **Show more**, memoised tiles; Devanagari font 726 KB → 251 KB and loaded only for
  Hindi; products load in parallel with the sign-in check. 🟡 Not checked on a real Android phone
- Fixed by the frontend pass: a refused token refresh did not sign out (remembered data stayed); a failed background
  refresh replaced pages with an error, which also stopped the POS from starting offline (data now stays on screen
  under the error)
- 🟡 Not done / not verified: the assistant and AI document reading UI were not exercised against a real model;
  compliance catalogue editing and verification
  are API-only; PDF reports cannot show
  Devanagari; acceptance tests leave their `E2E …` businesses in the target database; on a local server every device
  comes through the same proxy, so the login rate limit is shared by the shop
## Known limitations / decisions
- Stock is per store (no bin/location table). COGS uses moving WAC even for batch-tracked items.
- Expenses not assigned to a store: business totals include them in full; a store's profit takes the business's chosen
  share (`PUT /analytics/settings`: `equal` default, `by_sales`, `none`, `full`; tested by hand in
  `test_shared_expenses.py`). It is one setting for all periods, so changing it also changes past store figures.
  Shares use today's list of active outlets. `by_sales` on a local server sees only that server's sales. The web has no
  all-stores view when there are several stores; the store's profit and loss states the shared total.
- Purchase cost is the unit price typed on the goods receipt; GST is not added even for businesses that cannot claim
  it (unregistered, composition), so they must enter prices including GST.
- A product without a given SKU gets the first 8 letters of its name, numbered (`AASHIRVA`, `AASHIRVA-1`, ...). Two
  people adding similarly named products at the same instant can get "conflicts with existing data"; trying again
  works.
- Negative stock is allowed (billing must never block) and surfaced as a warning + data-quality signal.
- Stock count variance is measured at posting time.
- Restaurant inventory is consumed at billing, not at KOT time; cancelled-after-prep items should be logged as wastage.
- Product-level analytics attribute returns to the original sale; the P&L attributes returns to the return date.
- Inventory turnover uses current stock value as a proxy for average inventory.
- PDF reports use built-in Helvetica: Devanagari product names do not render in PDF yet (CSV/Excel are fine).
- LightGBM needs `brew install libomp` on macOS (works in the Linux Docker image).
- AI cost figures are estimates from configured prices (`LLM_COST_*`); update them when provider pricing changes.
- Copilot conversations can be archived, not deleted (tool-call audit is append-only).
