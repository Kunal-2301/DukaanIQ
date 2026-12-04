"""Celery worker: forecasts, recommendation generation, nightly schedule. Each task opens a tenant-scoped session
(RLS enforced); only the tenant enumeration in `nightly` uses the audited system session."""

from __future__ import annotations

import logging
import os
import uuid

from celery import Celery, signals
from celery.schedules import crontab
from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import Database
from app.core.observability import JOB_RUNS

log = logging.getLogger(__name__)
settings = get_settings()
celery_app = Celery("dukaaniq", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_always_eager=settings.celery_always_eager,
    task_serializer="json",
    accept_content=["json"],
    timezone="Asia/Kolkata",
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule_filename=settings.celery_beat_schedule_file,
    beat_schedule={
        "nightly-intelligence": {"task": "app.worker.nightly", "schedule": crontab(hour=2, minute=30)},
        "daily-compliance-reminders": {"task": "app.worker.compliance_daily", "schedule": crontab(hour=6, minute=0)},
        "licence-check-in": {"task": "app.worker.licence_refresh", "schedule": crontab(hour=3, minute=15)},
    },
)
_db: Database | None = None
FAILURE_OUTCOMES = ("error", "failed", "exception")  # the outcomes the job-failure alert counts


def db() -> Database:
    global _db
    if _db is None:
        _db = Database(settings.database_url, pool_size=2, sync_role=settings.deployment_mode)
    return _db


@signals.worker_ready.connect
def _start_metrics_server(**_: object) -> None:
    """Prometheus endpoint for job outcomes. Celery forks worker processes, so with PROMETHEUS_MULTIPROC_DIR set the
    metrics of all children are aggregated (prometheus_client multiprocess mode)."""
    port = get_settings().worker_metrics_port
    if not port:
        return
    from prometheus_client import CollectorRegistry, start_http_server

    # Zero-valued failure series for every task: Prometheus' increase() ignores a counter's first sample, so without
    # them the first failure after a restart would never reach the job-failure alert.
    for name in celery_app.tasks:
        if name.startswith("app.worker."):
            for outcome in FAILURE_OUTCOMES:
                JOB_RUNS.labels(task=name.removeprefix("app.worker."), outcome=outcome)
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        start_http_server(port, registry=registry)
    else:
        start_http_server(port)
    log.info("worker metrics on :%s", port)


@signals.worker_process_shutdown.connect
def _mark_process_dead(pid: int | None = None, **_: object) -> None:
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess

        multiprocess.mark_process_dead(pid or os.getpid())


@signals.task_failure.connect
def _count_task_exception(sender: object = None, **_: object) -> None:
    """A task that raised (rather than recording its own outcome) still shows up in the job-failure alert."""
    name = str(getattr(sender, "name", "unknown")).removeprefix("app.worker.")
    JOB_RUNS.labels(task=name, outcome="exception").inc()


@celery_app.task(name="app.worker.forecast")
def forecast(org_id: str, store_id: str, run_id: str | None = None, horizon: int = 30) -> dict:
    from app.intelligence import pipeline

    with db().tenant_session(uuid.UUID(org_id)) as s:
        run = pipeline.run_forecast(
            s,
            uuid.UUID(org_id),
            uuid.UUID(store_id),
            horizon=horizon,
            run_id=uuid.UUID(run_id) if run_id else None,
            triggered_by="schedule" if run_id is None else "user",
        )
        JOB_RUNS.labels(task="forecast", outcome=run.status).inc()
        return {"run_id": str(run.id), "status": run.status}


@celery_app.task(name="app.worker.recommendations")
def generate_recommendations(org_id: str, store_id: str) -> dict:
    from app.intelligence import engine

    with db().tenant_session(uuid.UUID(org_id)) as s:
        out = engine.generate_all(s, uuid.UUID(org_id), uuid.UUID(store_id))
    JOB_RUNS.labels(task="recommendations", outcome="error" if out["errors"] else "ok").inc()
    return out


@celery_app.task(name="app.worker.extract_document")
def extract_document(org_id: str, doc_id: str, user_id: str | None = None, tz: str = "Asia/Kolkata") -> dict:
    from app.documents import service

    with db().tenant_session(uuid.UUID(org_id)) as s:
        doc = service.process(
            s, uuid.UUID(org_id), uuid.UUID(doc_id), user_id=uuid.UUID(user_id) if user_id else None, tz=tz
        )
        status = doc.status
    JOB_RUNS.labels(task="extract_document", outcome=status).inc()
    return {"document_id": doc_id, "status": status}


@celery_app.task(name="app.worker.nightly")
def nightly() -> int:
    from app.organisations.models import Organisation, Store

    with db().system_session() as s:  # enumeration only; work runs in tenant sessions below
        pairs = [
            (str(o), str(st))
            for o, st in s.execute(
                select(Store.org_id, Store.id)
                .join(Organisation, Organisation.id == Store.org_id)
                .where(Store.is_active.is_(True), Organisation.status == "active")
            )
        ]
    for org_id, store_id in pairs:
        try:
            if _entitled(org_id, "forecasting"):
                forecast(org_id, store_id)
            if _entitled(org_id, "advanced_analytics"):
                generate_recommendations(org_id, store_id)
        except Exception:
            log.exception("nightly job failed for org %s", org_id)
            JOB_RUNS.labels(task="nightly", outcome="error").inc()
    return len(pairs)


def _entitled(org_id: str, feature: str) -> bool:
    from app.commercial import entitlements

    with db().tenant_session(uuid.UUID(org_id)) as s:
        return entitlements.resolve(s, uuid.UUID(org_id)).feature(feature)


@celery_app.task(name="app.worker.compliance_daily")
def compliance_daily() -> int:
    """Refresh FSSAI/licence expiry reminders for every active business."""
    from app.compliance.service import refresh_alerts
    from app.organisations.models import Organisation

    with db().system_session() as s:  # enumeration only
        org_ids = list(s.scalars(select(Organisation.id).where(Organisation.status == "active")))
    for org_id in org_ids:
        try:
            with db().tenant_session(org_id) as s:
                org = s.get(Organisation, org_id)
                if org is not None:
                    refresh_alerts(s, org)
        except Exception:
            log.exception("compliance refresh failed for org %s", org_id)
            JOB_RUNS.labels(task="compliance", outcome="error").inc()
    JOB_RUNS.labels(task="compliance", outcome="ok").inc()
    return len(org_ids)


@celery_app.task(name="app.worker.licence_refresh")
def licence_refresh() -> str:
    """Self-hosted installations: renew the licence token before it is due (failures only warn; see licensing)."""
    if settings.commercial_model != "licence":
        return "skipped"
    import httpx

    from app.commercial import licensing

    with db().session() as s, httpx.Client() as client:
        st = licensing.refresh_if_due(s, client)
        s.commit()
    JOB_RUNS.labels(task="licence_refresh", outcome=st["state"]).inc()
    return st["state"]
