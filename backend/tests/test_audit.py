"""Audit log: creation on changes, diffs, no secrets, read-only, immutable in the database."""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from tests.conftest import PASSWORD, login, role, write_headers

API = "/api/v1"


def _logs(db: Session, entity_id: str) -> list[AuditLog]:
    return list(
        db.scalars(select(AuditLog).where(AuditLog.entity_id == entity_id).order_by(AuditLog.id))
    )


def test_create_update_deactivate_are_audited(
    client: TestClient, db: Session, make_user: Any
) -> None:
    admin = make_user("ADMIN")
    h = login(client, admin)
    item = client.post(
        f"{API}/suppliers", json={"code": "AUD1", "name": "Before"}, headers=write_headers(h)
    ).json()
    client.patch(f"{API}/suppliers/{item['id']}", json={"name": "After"}, headers=write_headers(h))
    client.patch(
        f"{API}/suppliers/{item['id']}", json={"is_active": False}, headers=write_headers(h)
    )
    # A no-op update writes no audit row.
    client.patch(f"{API}/suppliers/{item['id']}", json={"name": "After"}, headers=write_headers(h))

    logs = _logs(db, item["id"])
    assert [log.action for log in logs] == ["CREATE", "UPDATE", "DEACTIVATE"]
    assert all(log.actor_user_id == admin.id and log.entity_type == "supplier" for log in logs)
    assert logs[0].after is not None and logs[0].after["code"] == "AUD1"
    assert logs[0].before is None
    assert logs[1].before == {"name": "Before"} and logs[1].after == {"name": "After"}
    assert logs[2].after == {"is_active": False}
    assert all(log.request_id for log in logs)
    assert all(log.occurred_at.utcoffset() == timedelta(0) for log in logs)  # stored as UTC


def test_user_audit_never_contains_password_or_hash(
    client: TestClient, db: Session, as_role: Any
) -> None:
    h = as_role("ADMIN")
    body = {
        "email": "audited@test.local",
        "full_name": "A",
        "password": PASSWORD,
        "role_id": str(role(db, "SALES_STAFF").id),
    }
    uid = client.post(f"{API}/users", json=body, headers=write_headers(h)).json()["id"]
    client.put(
        f"{API}/users/{uid}/password",
        json={"new_password": "Second-Passw0rd"},
        headers=write_headers(h),
    )
    logs = _logs(db, uid)
    assert {"CREATE", "PASSWORD_RESET"} <= {log.action for log in logs}
    dumped = str([(log.before, log.after) for log in logs]).lower()
    assert PASSWORD.lower() not in dumped and "second-passw0rd" not in dumped
    assert "password_hash" not in dumped and "$argon2" not in dumped


def test_audit_endpoint_requires_permission_and_has_no_write_routes(
    client: TestClient, as_role: Any
) -> None:
    assert client.get(f"{API}/audit-logs", headers=as_role("WAREHOUSE_MANAGER")).status_code == 403
    admin = as_role("ADMIN")
    r = client.get(f"{API}/audit-logs", params={"action": "LOGIN"}, headers=admin)
    assert r.status_code == 200 and r.json()["total"] >= 1
    for method in ("post", "put", "patch", "delete"):
        assert (
            getattr(client, method)(f"{API}/audit-logs", headers=write_headers(admin)).status_code
            == 405
        )


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE invtrack.audit_logs SET action = 'TAMPERED'",
        "DELETE FROM invtrack.audit_logs",
        "TRUNCATE invtrack.audit_logs",
    ],
)
def test_database_rejects_audit_tampering(
    client: TestClient, db: Session, as_role: Any, sql: str
) -> None:
    as_role("ADMIN")  # produces a LOGIN audit row
    nested = db.begin_nested()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text(sql))
    nested.rollback()
