"""Celery worker: forecasts, recommendation generation, nightly schedule. Each task opens a tenant-scoped session
(RLS enforced); only the tenant enumeration in `nightly` uses the audited system session."""

from __future__ import annotations

import logging
import uuid

from celery import Celery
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
    beat_schedule={"nightly-intelligence": {"task": "app.worker.nightly", "schedule": crontab(hour=2, minute=30)}},
)
_db: Database | None = None


def db() -> Database:
    global _db
    if _db is None:
        _db = Database(settings.database_url, pool_size=2, sync_role=settings.deployment_mode)
    return _db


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
        JOB_RUNS.labels(job="forecast", outcome=run.status).inc()
        return {"run_id": str(run.id), "status": run.status}


@celery_app.task(name="app.worker.recommendations")
def generate_recommendations(org_id: str, store_id: str) -> dict:
    from app.intelligence import engine

    with db().tenant_session(uuid.UUID(org_id)) as s:
        out = engine.generate_all(s, uuid.UUID(org_id), uuid.UUID(store_id))
    JOB_RUNS.labels(job="recommendations", outcome="error" if out["errors"] else "ok").inc()
    return out


@celery_app.task(name="app.worker.extract_document")
def extract_document(org_id: str, doc_id: str, user_id: str | None = None, tz: str = "Asia/Kolkata") -> dict:
    from app.documents import service

    with db().tenant_session(uuid.UUID(org_id)) as s:
        doc = service.process(
            s, uuid.UUID(org_id), uuid.UUID(doc_id), user_id=uuid.UUID(user_id) if user_id else None, tz=tz
        )
        status = doc.status
    JOB_RUNS.labels(job="document_extract", outcome=status).inc()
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
            forecast(org_id, store_id)
            generate_recommendations(org_id, store_id)
        except Exception:
            log.exception("nightly job failed for org %s", org_id)
            JOB_RUNS.labels(job="nightly", outcome="error").inc()
    return len(pairs)
