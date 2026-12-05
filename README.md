# DukaanIQ

**Run Smarter. Sell Better. Earn More.** A business operating system for small businesses in India (quick-service
outlets, kirana stores, restaurants, retail): billing, stock, purchasing and accounts, plus analytics, demand
forecasts, recommendations and an AI assistant that work from the business's own data. It runs as a multi-tenant
cloud service, optionally with a local server in each shop that keeps billing when the internet is down.

> **Status**: the backend (API, database, intelligence engine, AI assistant, sync, deployment) and the web app
> (owner dashboard and back office, installable POS with an offline queue, platform admin; English and Hindi) are
> implemented and tested. CI and deployment workflows have not run on GitHub yet. Details:
> [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md).

## Quick start (development)

Requirements: Docker, [uv](https://docs.astral.sh/uv/), Node 24 with npm.

```bash
cp .env.example .env
docker compose up -d postgres redis
cd services/api
uv sync
uv run alembic upgrade head
uv run python -m app.scripts.seed_demo --reset      # four synthetic demo businesses (about 15 minutes)
uv run uvicorn app.main:app --reload --port 8000     # API docs: http://localhost:8000/docs

cd apps/web                                          # in a second terminal
npm install
npm run dev                                          # http://localhost:3000 (forwards /api to localhost:8000)
```

The seed prints the demo logins (`demo.momos@example.com`, `demo.kirana@example.com`, `demo.swaad@example.com`,
`demo.trendz@example.com`, password `Demo-Passw0rd!`). Use `--days 60 --scale 0.2` for a quicker, smaller demo.
Demo businesses are named `[DEMO] …`, flagged as demo, and their forecasts are marked as computed on synthetic data.

AI assistant: set `LLM_PROVIDER`, `LLM_MODEL` and the provider's key in `.env`
([docs/AI_INTEGRATION.md](docs/AI_INTEGRATION.md)). Without them, a rule-based assistant (labelled "not AI") answers.

## Tests

```bash
cd services/api
uv run pytest -q                                     # needs the compose Postgres and Redis; uses database dukaaniq_test
uv run pytest -q -m perf                             # performance checks (excluded by default)
uv run ruff check . && uv run ruff format --check . && uv run mypy app
uv run python -m app.scripts.gen_docs --check        # generated docs match the code

cd apps/web
npm run lint && npm run typecheck && npm test        # unit tests: POS arithmetic, offline queue, API client, i18n
npx playwright install chromium                      # once
npx playwright test                                  # acceptance tests in a browser; needs the API and web running
```

The acceptance tests create their own businesses. `demo-owner` also needs the demo data, and `admin` needs a platform
account (`E2E_ADMIN_EMAIL`, `E2E_ADMIN_PASSWORD`); it is skipped without one. `offline` (billing that starts with no
internet) needs a production build (`npx next build && npx next start`), because the service worker is not
registered by `npm run dev`; it is skipped otherwise.

The suite covers business rules against hand-calculated figures, tenant isolation (row-level security and a
cross-tenant sweep of every route), security, sync between two real databases including a real disconnection, the
intelligence engine on labelled synthetic data, the AI integrations against recorded provider responses, the demo
seed and the docs. The web tests check the POS's offline bill arithmetic against cases computed by the server's own
tax code, the offline queue, and every interface key in both languages; the browser tests bill online and offline
(the offline bill arrives once), return and void, run a purchase from order to supplier bill, a table order through
the kitchen, staff setup, and the platform admin.

## Repository

| Path | Contents |
|---|---|
| `apps/web/` | Next.js web app: owner dashboard and back office, POS (installable, offline queue), platform admin |
| `services/api/` | FastAPI backend (`app/`, one folder per domain), Alembic migrations, tests, Celery worker, sync agent, scripts |
| `infrastructure/cloud/` | Cloud deployment: Caddy, API, workers, Redis, Postgres (optional), monitoring |
| `infrastructure/edge/` | Local business server package and upgrade script |
| `infrastructure/monitoring/` | Prometheus rules (unit-tested), Grafana dashboard |
| `infrastructure/scripts/` | Backup, restore and recovery drill |
| `docs/` | Documentation (below) |

## Documentation

| Document | About |
|---|---|
| [PRD](docs/PRD.md) | Who it is for, what it must do |
| [Architecture](docs/ARCHITECTURE.md) | Components, request flow, data principles |
| [Database](docs/DATABASE.md) · [schema](docs/DATABASE_SCHEMA.md) | Tenancy, ledgers, money types, sync capture; every table (generated) |
| [API](docs/API.md) · [reference](docs/API_REFERENCE.md) | Conventions, errors; every route with its permission (generated) |
| [Configuration](docs/CONFIGURATION.md) | Every environment variable |
| [Deployment](docs/DEPLOYMENT.md) | Development, cloud, local server, upgrades and rollback, backups, monitoring, sync troubleshooting |
| [Sync design](docs/SYNC_DESIGN.md) | Edge ↔ cloud replication, authority, conflicts, limits |
| [ML strategy](docs/ML_STRATEGY.md) | Forecasting, recommendations, how models are trained and evaluated |
| [AI integration](docs/AI_INTEGRATION.md) | Assistant, document intake, providers through LangChain |
| [Security](docs/SECURITY.md) | Authentication, isolation, input handling, secrets, checklist |
| [Compliance](docs/COMPLIANCE.md) · [commercial](docs/COMMERCIAL_AND_COMPLIANCE.md) | GST, FSSAI, records, personal data; plans, licences, Compliance Centre |
| [Performance](docs/PERFORMANCE.md) | Measured latencies and throughput |
| [User guide](docs/USER_GUIDE.md) | Using DukaanIQ: billing, the back office, figures and suggestions, settings, platform admin |
| [Implementation status](docs/IMPLEMENTATION_STATUS.md) | What is done, tested, partial or missing |
