"""Consistent API error model. Services raise DomainError subclasses; the handler maps them to JSON responses:
{"error": {"code": "...", "message": "...", "details": {...}}}"""

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger(__name__)


class DomainError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class Conflict(DomainError):
    status_code = 409
    code = "conflict"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class Unauthorized(DomainError):
    status_code = 401
    code = "unauthorized"


class ValidationFailed(DomainError):
    status_code = 422
    code = "validation_failed"


class RateLimited(DomainError):
    status_code = 429
    code = "rate_limited"


class ServiceUnavailable(DomainError):
    status_code = 503
    code = "service_unavailable"


def _body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
        return JSONResponse(status_code=422, content=_body("validation_failed", "Invalid request", {"errors": errors}))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_body("http_error", str(exc.detail)))

    @app.exception_handler(DBAPIError)
    async def _dbapi(_: Request, exc: DBAPIError) -> JSONResponse:
        if isinstance(exc, IntegrityError):
            return await _integrity(_, exc)
        if "managed centrally" in str(exc.orig):
            # edge server: organisation/roles/memberships/tax settings are changed only in the cloud (app/sync)
            return JSONResponse(
                status_code=403, content=_body("managed_centrally", "This setting is managed in the cloud dashboard")
            )
        if isinstance(exc, DataError):
            # The database refused a value (NUL character, number out of range...): the input's fault, not ours.
            log.warning("database_rejected_value", error_class=type(exc.orig).__name__)
            return JSONResponse(status_code=422, content=_body("invalid_value", "A value in the request is not valid"))
        log.error("database_error", error_class=type(exc.orig).__name__)
        return JSONResponse(status_code=500, content=_body("internal_error", "Something went wrong"))

    @app.exception_handler(IntegrityError)
    async def _integrity(_: Request, exc: IntegrityError) -> JSONResponse:
        # Constraint violations that escaped service-level checks. Logged (without params) and surfaced as 409.
        diag = getattr(exc.orig, "diag", None)
        primary = getattr(diag, "message_primary", None) or ""
        if "cross-business reference" in primary:
            # enforce_same_org(): an id in the request belongs to another business. Same answer as an unknown id.
            log.warning("cross_business_reference_refused", detail=primary)
            return JSONResponse(
                status_code=422, content=_body("invalid_reference", "A referenced record was not found in this business")
            )
        log.warning("integrity_error", constraint=getattr(diag, "constraint_name", None))
        return JSONResponse(status_code=409, content=_body("integrity_conflict", "The change conflicts with existing data"))
