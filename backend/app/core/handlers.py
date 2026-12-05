import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.core.security import AuthNotConfiguredError
from app.services.errors import (
    DomainError,
    Forbidden,
    TooManyRequests,
    Unauthorized,
    from_integrity_error,
)

log = logging.getLogger("invtrack.errors")


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        headers: dict[str, str] = {}
        where = f"{request.method} {request.url.path}"
        # Security-relevant refusals are logged for administrators (no tokens, bodies or
        # passwords: the request id links the line to the audit log entry, if any).
        if isinstance(exc, Unauthorized):
            headers["WWW-Authenticate"] = "Bearer"
            log.warning("auth_failed %s: %s", where, exc.message)
        elif isinstance(exc, Forbidden):
            log.warning("permission_denied %s: %s", where, exc.message)
        elif isinstance(exc, TooManyRequests):
            headers["Retry-After"] = str(exc.retry_after)
            client = request.client.host if request.client else "unknown"
            log.warning("rate_limited %s from %s", where, client)
        elif exc.status_code >= 409:
            log.info("refused %s %s: %s", where, exc.status_code, exc.code)
        return JSONResponse(exc.body(), status_code=exc.status_code, headers=headers or None)

    @app.exception_handler(AuthNotConfiguredError)
    async def auth_not_configured(_: Request, exc: AuthNotConfiguredError) -> JSONResponse:
        log.error("Authentication requested but JWT_SECRET is not configured")
        return JSONResponse(
            {"detail": "Authentication is not configured on the server.", "code": "unavailable"},
            status_code=503,
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        # Safety net: services normally translate these. Never leak SQL to clients.
        log.info("Integrity error mapped to client error: %s", type(exc.orig).__name__)
        err = from_integrity_error(exc)
        return JSONResponse(err.body(), status_code=err.status_code)
