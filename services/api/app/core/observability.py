"""Structured logging, Prometheus metrics, request ids, and optional OpenTelemetry tracing + Sentry.

Logs never include request bodies, tokens or passwords. Metrics are labelled by route template (not raw path) to
keep cardinality bounded and avoid leaking ids.
"""

from __future__ import annotations

import logging
import time
import uuid

import structlog
from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.core.config import Settings

HTTP_LATENCY = Histogram(
    "dukaaniq_http_request_seconds",
    "HTTP request latency",
    ["method", "route", "status"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
HTTP_ERRORS = Counter("dukaaniq_http_errors_total", "HTTP 5xx responses", ["route"])
SYNC_EVENTS = Counter("dukaaniq_sync_events_total", "Sync events processed", ["direction", "outcome"])
SYNC_PENDING = Gauge("dukaaniq_sync_outbox_pending", "Pending outbox events on this node")
POS_FAILURES = Counter("dukaaniq_pos_failures_total", "Failed POS sale submissions", ["reason"])
JOB_RUNS = Counter("dukaaniq_job_runs_total", "Background job runs", ["job", "outcome"])
ML_TRAINING = Counter("dukaaniq_ml_training_total", "Model training runs", ["model", "outcome"])
LLM_REQUESTS = Counter("dukaaniq_llm_requests_total", "LLM provider calls", ["provider", "outcome"])
LLM_TOKENS = Counter("dukaaniq_llm_tokens_total", "LLM tokens", ["provider", "kind"])
LLM_LATENCY = Histogram("dukaaniq_llm_latency_seconds", "LLM call latency", ["provider"])


def configure_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(message)s")
    # HTTP client libraries log every request at INFO (the sync agent polls every few seconds): keep them quiet.
    for noisy in ("httpx", "httpcore", "httpx2"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))
    processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    renderer = structlog.processors.JSONRenderer() if settings.log_json else structlog.dev.ConsoleRenderer()
    structlog.configure(
        processors=[*processors, structlog.processors.format_exc_info, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=True,
    )


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=rid)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            route = request.scope.get("route")
            template = getattr(route, "path", "unmatched")
            elapsed = time.perf_counter() - start
            HTTP_LATENCY.labels(request.method, template, str(status)).observe(elapsed)
            if status >= 500:
                HTTP_ERRORS.labels(template).inc()
            if template not in ("/metrics", "/health/live", "/health/ready"):
                structlog.get_logger("http").info(
                    "request", method=request.method, route=template, status=status, ms=round(elapsed * 1000, 1)
                )
        response.headers["x-request-id"] = rid
        return response


def install_observability(app: FastAPI, settings: Settings) -> None:
    app.add_middleware(RequestContextMiddleware)

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.environment,
            traces_sample_rate=0.05,
            # sentry-sdk 3: no user info, request bodies, SQL parameters or local variables (may hold business data)
            data_collection={
                "user_info": False,
                "http_bodies": [],
                "database_query_data": False,
                "stack_frame_variables": False,
            },
        )

    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": f"dukaaniq-api-{settings.deployment_mode}"}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)))
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics,health")
        SQLAlchemyInstrumentor().instrument(engine=app.state.db.engine)
