import uuid
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import IdempotencyKey


def _app() -> FastAPI:
    app = FastAPI()

    @app.post("/echo")
    def echo(key: IdempotencyKey) -> dict[str, Any]:
        return {"key": str(key)}

    return app


def test_missing_idempotency_key_is_rejected() -> None:
    r = TestClient(_app()).post("/echo")
    assert r.status_code == 400


def test_non_uuid_idempotency_key_is_rejected() -> None:
    r = TestClient(_app()).post("/echo", headers={"Idempotency-Key": "abc"})
    assert r.status_code == 400


def test_valid_idempotency_key_is_accepted() -> None:
    key = str(uuid.uuid4())
    r = TestClient(_app()).post("/echo", headers={"Idempotency-Key": key})
    assert r.status_code == 200
    assert r.json() == {"key": key}
