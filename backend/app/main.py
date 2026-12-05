import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.api.v1.routers.health import HealthOut, health_payload
from app.core.config import APP_VERSION, get_settings
from app.core.handlers import install_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, install_middleware

log = logging.getLogger("invtrack")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    problems = settings.configuration_problems()
    if problems and settings.is_deployed:
        # Fail fast: never serve a staging/production deployment with unsafe settings.
        raise RuntimeError(f"Refusing to start ({settings.app_env}): " + " ".join(problems))
    if problems and settings.app_env == "development":
        for p in problems:
            log.warning("Configuration (would block production): %s", p)

    app = FastAPI(
        title=settings.app_name,
        version=APP_VERSION,
        docs_url="/api/docs" if settings.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.app_env != "production" else None,
    )

    install_middleware(app)
    install_exception_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )

    # Unversioned liveness probe for load balancers / uptime monitors.
    @app.get("/health", response_model=HealthOut, tags=["health"], include_in_schema=False)
    def root_health() -> HealthOut:
        return health_payload()

    app.include_router(api_router)

    log.info(
        "%s %s starting (env=%s, database=%s, auth=%s)",
        settings.app_name,
        APP_VERSION,
        settings.app_env,
        "configured" if settings.database_configured else "NOT configured",
        "configured" if settings.auth_configured else "NOT configured (set JWT_SECRET)",
    )
    return app


app = create_app()
