# Configuration reference

Every DukaanIQ process (API, worker, sync agent, scripts) is configured through environment variables, read by
`services/api/app/core/config.py`. In a development checkout, values also come from the repository's `.env`, then
from `services/api/.env`; a variable set in the real environment wins. Names are case-insensitive. Start from
[`.env.example`](../.env.example). `tests/test_docs.py` fails if a setting is missing from this page.

Deployment folders have their own example files: [`infrastructure/cloud/.env.cloud.example`](../infrastructure/cloud/.env.cloud.example)
(compose interpolation), [`infrastructure/cloud/app.env.example`](../infrastructure/cloud/app.env.example)
(application settings) and [`infrastructure/edge/.env.edge.example`](../infrastructure/edge/.env.edge.example). See
[DEPLOYMENT.md](DEPLOYMENT.md).

## Application settings

### Runtime

| Variable | Default | Meaning |
|---|---|---|
| `ENVIRONMENT` | `development` | `development`, `test` or `production`. Production refuses to start with a `JWT_SECRET` shorter than 32 characters or starting with `change-me`, and the demo seed refuses to run. `test` never exports platform credentials, and when set in the real environment no `.env` file is read. |
| `DEPLOYMENT_MODE` | `cloud` | `cloud` (multi-tenant service and sync hub) or `edge` (a shop's local business server). Decides what the sync triggers capture and which writes are refused locally. |
| `API_PREFIX` | `/api/v1` | URL prefix of every API route. |
| `LOG_LEVEL` | `INFO` | Python log level. |
| `LOG_JSON` | `false` | One JSON object per log line (for log shippers). |

### Database and jobs

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://dukaaniq_app:…@localhost:5433/dukaaniq` | Connection used by the running application. Must be the **non-superuser app role** (row-level security applies to it). |
| `DATABASE_ADMIN_URL` | `postgresql+psycopg://dukaaniq_admin:…@localhost:5433/dukaaniq` | Owner role, used only by migrations, the demo seed/reset and maintenance scripts. Leave it empty in runtime containers. |
| `DB_POOL_SIZE` | `10` | SQLAlchemy pool size per process. |
| `REDIS_URL` | `redis://localhost:6380/0` | Celery broker and result backend, and rate-limit counters. |
| `CELERY_ALWAYS_EAGER` | `false` | Run Celery tasks inline in the calling process (tests, single-process installs). |
| `JOBS_INLINE` | `false` | The API runs forecast jobs synchronously instead of queueing them (local servers have no worker). |
| `CELERY_BEAT_SCHEDULE_FILE` | `celerybeat-schedule` | Where Celery beat keeps its schedule. Must be writable by the worker (the image uses `/data/celery/celerybeat-schedule`). |

### Authentication and limits

| Variable | Default | Meaning |
|---|---|---|
| `JWT_SECRET` | `change-me-in-every-environment` | HMAC key for access tokens. 32+ random characters; required in production. |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm. |
| `ACCESS_TOKEN_MINUTES` | `30` | Access token lifetime. |
| `REFRESH_TOKEN_DAYS` | `14` | Refresh token (session) lifetime; refresh tokens rotate on use. |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated browser origins allowed to call the API. |
| `LOGIN_RATE_LIMIT_PER_MINUTE` | `10` | Login and registration attempts per client IP per minute. |
| `MAX_REQUEST_MB` | `4` | Largest JSON request body. Larger requests get 413 before the body is read. |
| `MAX_UPLOAD_MB` | `15` | Largest uploaded document (the upload route accepts this + 1 MiB of form overhead). |
| `SYNC_MAX_PUSH_MB` | `64` | Largest single sync push from a local server; the agent halves its batch on 413. |

### File storage (uploaded documents)

| Variable | Default | Meaning |
|---|---|---|
| `STORAGE_BACKEND` | `local` | `local` (a directory) or `s3` (any S3-compatible service; needs the `s3` extra). |
| `STORAGE_LOCAL_PATH` | `./.data/objects` | Directory for the `local` backend. |
| `S3_ENDPOINT_URL` | *(empty)* | S3 endpoint; empty means AWS. |
| `S3_BUCKET` | *(empty)* | Bucket name. |
| `S3_ACCESS_KEY_ID` | *(empty)* | S3 access key. |
| `S3_SECRET_ACCESS_KEY` | *(empty)* | S3 secret key. |
| `S3_REGION` | `ap-south-1` | S3 region. |

### AI assistant and document AI (through LangChain)

Details in [AI_INTEGRATION.md](AI_INTEGRATION.md). Platform API keys go in `.env` under the platform's usual name
(`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, ...): the settings
loader exports credential-shaped variables from `.env` into the process environment, where each LangChain
integration looks for its own. They are not settings fields and are never exported when `ENVIRONMENT=test`.

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `none` | `none` = the rule-based assistant (no AI model, labelled "not AI"). Otherwise a LangChain provider id: `openai`, `anthropic`, `google_genai` (installed with the `ai` extra), or another provider after installing its `langchain-<provider>` package. |
| `LLM_MODEL` | *(empty)* | The provider's model id. Defaults to `claude-opus-5-5` for `anthropic`; required for every other provider. |
| `LLM_API_KEY` | *(empty)* | Optional override of the platform's own key variable. |
| `LLM_BASE_URL` | *(empty)* | Optional base URL (OpenAI-compatible gateway, Ollama host, proxy). |
| `LLM_MAX_TOKENS` | `16000` | Output token cap per model call. |
| `LLM_TIMEOUT_SECONDS` | `120` | Per-call timeout. |
| `LLM_MAX_RETRIES` | `2` | Retries on transient provider errors. |
| `LLM_OPTIONS` | `{}` | Extra chat-model arguments as JSON, e.g. `{"temperature": 0}`. |
| `ANTHROPIC_EFFORT` | `medium` | Claude only: `low`, `medium`, `high`, `xhigh` or `max`. |
| `ANTHROPIC_FALLBACKS` | `true` | Claude only: server-side refusal fallback. |
| `LLM_COST_INPUT_PER_MTOK_USD` | `4.0` | Price per million uncached input tokens, for the cost ledger. **The defaults are Claude Opus 5.5 list prices: set all four to your model's prices.** |
| `LLM_COST_OUTPUT_PER_MTOK_USD` | `20.0` | Price per million output tokens. |
| `LLM_COST_CACHE_READ_PER_MTOK_USD` | `0.20` | Price per million cache-read input tokens. |
| `LLM_COST_CACHE_WRITE_PER_MTOK_USD` | `5.0` | Price per million cache-write input tokens. |
| `AI_MONTHLY_TOKEN_BUDGET` | `2000000` | Tokens per business per calendar month (a plan can grant more). |
| `AI_CHAT_RATE_LIMIT_PER_MINUTE` | `20` | Assistant messages per user per minute. |

### Local business server (edge) sync

| Variable | Default | Meaning |
|---|---|---|
| `CLOUD_SYNC_URL` | *(empty)* | Base URL of the cloud service, e.g. `https://app.example.in`. |
| `EDGE_NODE_ID` | *(empty)* | Node id from registering the local server in the cloud (`POST /api/v1/sync/nodes`). |
| `EDGE_NODE_SECRET` | *(empty)* | Node secret, shown once at registration. |
| `SYNC_INTERVAL_SECONDS` | `15` | Pause between sync rounds after a successful round (failures back off exponentially instead). |

### Commercial model

Details in [COMMERCIAL_AND_COMPLIANCE.md](COMMERCIAL_AND_COMPLIANCE.md).

| Variable | Default | Meaning |
|---|---|---|
| `COMMERCIAL_MODEL` | `subscription` | `subscription` (SaaS plans) or `licence` (self-hosted installation with a signed licence token). |
| `UNSUBSCRIBED_ACCESS` | `full` | A business with no subscription row: `full` (development, plans not set up yet) or `restricted` (production SaaS). Billing, stock and exports are never restricted. |
| `SUBSCRIPTION_GRACE_DAYS` | `7` | Days after a paid period ends before premium features pause. |
| `LICENCE_PUBLIC_KEY` | *(empty)* | Base64 Ed25519 public key; installations verify licence tokens with it. |
| `LICENCE_PRIVATE_KEY` | *(empty)* | Base64 Ed25519 private key. **Only on the licensing server.** |
| `LICENCE_OFFLINE_GRACE_DAYS` | `30` | Default offline grace period of newly issued licences. |
| `LICENSING_SERVER_URL` | *(empty)* | Where installations activate and refresh licences. |
| `LICENSING_RATE_LIMIT_PER_HOUR` | `30` | Requests per client IP per hour on the public `/licensing` endpoints. |

### Observability and models

| Variable | Default | Meaning |
|---|---|---|
| `METRICS_TOKEN` | *(empty)* | If set, `GET /metrics` requires `Authorization: Bearer <token>`. Set it in production. |
| `WORKER_METRICS_PORT` | `0` | Port of the Celery worker's Prometheus endpoint (0 = off). Multiple worker processes need `PROMETHEUS_MULTIPROC_DIR`. |
| `SENTRY_DSN` | *(empty)* | Send errors to Sentry. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | *(empty)* | Export traces over OTLP. |
| `MLFLOW_TRACKING_URI` | *(empty)* | Also log forecast model runs to MLflow (the built-in model registry is always used). |
| `MODEL_ARTIFACT_PATH` | `./model_artifacts` | Directory for trained model files. |

## Process environment (not settings fields)

| Variable | Used by | Meaning |
|---|---|---|
| `PROMETHEUS_MULTIPROC_DIR` | API with several uvicorn workers, Celery worker | Directory where each process writes its metrics; `/metrics` aggregates them. Must be emptied at start (the compose files do it). |
| `FORWARDED_ALLOW_IPS` | uvicorn | Proxies whose `X-Forwarded-For` is trusted. Defaults to `127.0.0.1`. The cloud compose sets `*` because the API is reachable only through Caddy on a private network. Never set `*` where clients can reach the API directly. |
| `APP_DB_USER` | migrations | Name of the app role that migrations grant table access to (default `dukaaniq_app`). |
| `PERF_BILLS` | `pytest -m perf` | Number of bills in the sync throughput test. |

## Web app (`apps/web`)

The web app has no secrets and no runtime settings of its own: the browser calls the API on the same origin.

| Variable | Used by | Meaning |
|---|---|---|
| `API_INTERNAL_URL` | `next dev`, `next build` (Docker build argument) | Where Next forwards `/api` and `/health`. Default `http://localhost:8000`; the images are built with `http://api:8000`. A standalone build freezes it, so rebuild the image to change it. In the cloud Caddy routes `/api` itself and this is unused. |
| `PORT`, `HOSTNAME` | web container | Address the Next server listens on (`3000`, `0.0.0.0` in the image). |
| `WEB_PORT` | root `docker-compose.yml` (`app` profile) | Host port for the web app (default 3000). |
| `EDGE_WEB_PORT` | `infrastructure/edge` | Port the shop's devices open on the local server (default 80). |
| `DUKAANIQ_WEB_IMAGE` | cloud and edge compose | Web image name; the tag is `DUKAANIQ_VERSION`, the same as the API's. |
| `E2E_BASE_URL` | Playwright | Address of the web app under test (default `http://localhost:3000`). |
| `E2E_ADMIN_EMAIL`, `E2E_ADMIN_PASSWORD` | Playwright `admin.spec.ts` | A platform super admin account; the admin test is skipped without it. |
