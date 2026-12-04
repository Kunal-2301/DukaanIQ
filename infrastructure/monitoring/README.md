# Monitoring

Prometheus (metrics + alert rules) and Grafana (dashboard), started with the `monitoring` compose profile:

```bash
docker compose --profile app --profile monitoring up -d
# Prometheus  http://localhost:9090        alerts: http://localhost:9090/alerts
# Grafana     http://localhost:3001        dashboard "DukaanIQ overview" (folder DukaanIQ)
```

Both ports are bound to `127.0.0.1` unless `MONITORING_BIND_ADDRESS` says otherwise. Grafana's first login is
`admin` / `GRAFANA_ADMIN_PASSWORD` (default `admin`, which Grafana asks you to change).

## What is scraped

| Target | Endpoint | Notes |
| --- | --- | --- |
| API | `api:8000/metrics` | If `METRICS_TOKEN` is set, the API requires `Authorization: Bearer <token>`. Prometheus reads the same variable. |
| Worker | `worker:9100/metrics` | `WORKER_METRICS_PORT`. Celery forks worker processes, so `PROMETHEUS_MULTIPROC_DIR` aggregates them (compose clears it at start). |

The metrics are request latency and errors by route template (never raw paths or ids), POS failures, sync events,
the edge sync backlog, background job outcomes, and AI calls, tokens and latency per provider. They live in
`services/api/app/core/observability.py`.

A local (edge) server reports `dukaaniq_sync_outbox_pending`: the changes still waiting to reach the cloud. Edge
servers are usually behind NAT, so either run Prometheus on the edge machine, or read
`/api/v1/sync/local-status` remotely. The cloud does not scrape shops.

## Alerts (`prometheus/alerts.yml`)

| Alert | Fires when |
| --- | --- |
| DukaanIQApiDown | the API scrape fails for 2 min |
| DukaanIQWorkerDown | the worker scrape fails for 5 min |
| DukaanIQHighErrorRate | more than 2% of requests return 5xx for 10 min |
| DukaanIQSlowBilling | p95 of `POST /api/v1/sales` is above 1 s for 10 min |
| DukaanIQPosFailures | more than 5 failed sale submissions in 15 min |
| DukaanIQSyncBacklog | a local server has more than 500 pending changes for 30 min |
| DukaanIQJobFailures | any background task recorded `error`/`failed` or raised in the last hour |
| DukaanIQLlmErrors | more than 20% of AI provider calls error for 15 min (the rule-based assistant is excluded) |

The rules have unit tests:

```bash
cd infrastructure/monitoring/prometheus
docker run --rm --entrypoint promtool -v "$PWD:/cfg:ro" -w /cfg prom/prometheus:v3.16.0 test rules alerts_test.yml
```

**Not included:** alert delivery. Alerts are visible in Prometheus and Grafana only. To get e-mail, SMS or Slack,
add an Alertmanager and an `alerting:` block in `prometheus.yml`.
