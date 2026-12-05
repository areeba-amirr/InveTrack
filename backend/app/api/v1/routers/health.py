import logging
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import APP_VERSION, get_settings
from app.core.time import business_today, utcnow
from app.db.session import DatabaseNotConfiguredError, get_engine

log = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class HealthOut(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    environment: str
    server_time_utc: str
    business_date: str
    business_timezone: str


class ReadinessOut(BaseModel):
    status: Literal["ready", "degraded"]
    database: Literal["ok", "unavailable", "not_configured"]


def health_payload() -> HealthOut:
    s = get_settings()
    return HealthOut(
        status="ok",
        service=s.app_name,
        version=APP_VERSION,
        environment=s.app_env,
        server_time_utc=utcnow().isoformat(),
        business_date=business_today().isoformat(),
        business_timezone=s.business_timezone,
    )


@router.get("/health", response_model=HealthOut)
def health() -> HealthOut:
    """Liveness: process is up. Server time also lets clients detect clock skew (offline sync)."""
    return health_payload()


@router.get("/health/ready", response_model=ReadinessOut)
def ready() -> ReadinessOut:
    """Readiness: verifies the database is reachable. Never raises; reports status instead."""
    try:
        engine = get_engine()
    except DatabaseNotConfiguredError:
        return ReadinessOut(status="degraded", database="not_configured")
    except Exception as exc:  # e.g. malformed DATABASE_URL
        log.warning("Database engine could not be created: %s", type(exc).__name__)
        return ReadinessOut(status="degraded", database="unavailable")
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        log.warning("Database readiness check failed: %s", type(exc).__name__)
        return ReadinessOut(status="degraded", database="unavailable")
    return ReadinessOut(status="ready", database="ok")
