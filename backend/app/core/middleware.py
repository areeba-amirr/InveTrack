import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.logging import request_id_var

log = logging.getLogger("invtrack.request")

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
#: Interactive API docs load their own scripts and styles; everything else is plain JSON/files.
_DOCS_PATHS = ("/api/docs", "/api/openapi.json", "/docs/oauth2-redirect")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def apply_security_headers(path: str, response: Response) -> None:
    """Defence-in-depth headers on every API response. The API serves JSON, PDFs, SVGs and
    CSVs only, so a deny-all CSP is safe (it also stops a served SVG from running script)."""
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if not path.startswith(_DOCS_PATHS):
        response.headers.setdefault(
            "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
        )
    # API data is per-user and changes constantly: never stored by browsers or proxies unless
    # an endpoint chose a policy itself (e.g. barcode images).
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if get_settings().is_deployed:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )


def install_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        rid = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        start = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("Unhandled error on %s %s", request.method, request.url.path)
                response = JSONResponse(
                    status_code=500,
                    content={"detail": "Internal server error", "request_id": rid},
                )
            response.headers[REQUEST_ID_HEADER] = rid
            apply_security_headers(request.url.path, response)
            log.info(
                "%s %s -> %s (%.1f ms)",
                request.method,
                request.url.path,
                response.status_code,
                (time.perf_counter() - start) * 1000,
            )
            return response
        finally:
            request_id_var.reset(token)
