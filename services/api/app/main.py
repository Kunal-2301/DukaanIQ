"""Application factory. The same codebase runs as the cloud platform or as an edge (local business) server,
selected with DEPLOYMENT_MODE."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import redis
import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import models_registry  # noqa: F401  (registers all ORM models)
from app.api_router import api_router
from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.errors import install_error_handlers
from app.core.observability import configure_logging, install_observability

log = structlog.get_logger(__name__)
VERSION = "0.1.0"


def create_app(settings: Settings | None = None, *, database: Database | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from app.organisations.service import sync_permission_catalogue

        try:
            with app.state.db.session() as s:
                sync_permission_catalogue(s, grant_owner=settings.deployment_mode != "edge")
                s.commit()
        except Exception as e:
            log.error("permission_catalogue_sync_failed", error=str(e))
        yield
        app.state.db.dispose()

    app = FastAPI(
        title="DukaanIQ API",
        version=VERSION,
        description="Run Smarter. Sell Better. Earn More. — business operations, analytics and intelligence API.",
        lifespan=lifespan,
        openapi_url=f"{settings.api_prefix}/openapi.json",
        docs_url="/docs",
        max_body_size=settings.max_request_mb * 1024 * 1024,  # 413 before the body is buffered (edge has no proxy)
    )
    app.state.settings = settings
    app.state.db = database or Database(
        settings.database_url, pool_size=settings.db_pool_size, sync_role=settings.deployment_mode
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,  # bearer tokens, no cookies -> no CSRF surface
        allow_methods=["*"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Org-Id",
            "X-Store-Id",
            "X-Request-Id",
            "Idempotency-Key",
            "X-Device-Id",
        ],
        expose_headers=["x-request-id", "content-disposition"],
    )
    install_error_handlers(app)
    install_observability(app, settings)
    app.include_router(api_router, prefix=settings.api_prefix)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    def ready() -> Any:
        checks: dict[str, str] = {}
        ok = True
        try:
            with app.state.db.engine.connect() as c:
                c.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as e:
            checks["database"] = f"error: {type(e).__name__}"
            ok = False
        try:
            redis.Redis.from_url(settings.redis_url, socket_timeout=0.5, socket_connect_timeout=0.5).ping()
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "unavailable"
        body = {"status": "ok" if ok else "error", "mode": settings.deployment_mode, "version": VERSION, "checks": checks}
        return JSONResponse(body, status_code=200 if ok else 503)

    return app


app = create_app()
