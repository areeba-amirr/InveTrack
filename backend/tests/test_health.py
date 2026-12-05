from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.time import business_day_bounds_utc
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_versioned_health(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["business_timezone"] == "Asia/Karachi"
    assert body["environment"] == "test"


def test_root_health_alias(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_readiness_reports_unconfigured_database_without_error(client: TestClient) -> None:
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "degraded", "database": "not_configured"}


def test_readiness_reports_unreachable_database(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Port 1 on localhost: nothing listens, connection is refused immediately.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/db")
    monkeypatch.setenv("DB_CONNECT_TIMEOUT_SECONDS", "2")
    get_settings.cache_clear()
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "degraded", "database": "unavailable"}


def test_request_id_is_generated_and_echoed(client: TestClient) -> None:
    generated = client.get("/api/v1/health").headers["X-Request-ID"]
    assert len(generated) == 32
    echoed = client.get("/api/v1/health", headers={"X-Request-ID": "scan-42"})
    assert echoed.headers["X-Request-ID"] == "scan-42"


def test_cors_allows_configured_origin(client: TestClient) -> None:
    r = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Idempotency-Key",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_origins_parse_from_comma_separated_env() -> None:
    s = Settings(cors_origins="http://a.test, http://b.test")
    assert s.cors_origins == ["http://a.test", "http://b.test"]


def test_business_day_bounds_are_karachi_midnight_in_utc() -> None:
    start, end = business_day_bounds_utc(date(2026, 11, 18))
    # PKT is UTC+05:00 with no DST: local midnight = 19:00 UTC previous day.
    assert start.isoformat() == "2026-11-17T19:00:00+00:00"
    assert end.isoformat() == "2026-11-18T19:00:00+00:00"
