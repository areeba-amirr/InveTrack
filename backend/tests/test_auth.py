"""Login, lockout, refresh rotation, reuse detection, logout, password change."""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.services import auth as auth_service
from tests.conftest import PASSWORD, login

LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"


def test_login_success_returns_token_cookie_and_profile(client: TestClient, make_user: Any) -> None:
    user = make_user("WAREHOUSE_STAFF")
    r = client.post(LOGIN, json={"email": user.email.upper(), "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["access_token"]
    assert body["user"]["email"] == user.email
    assert body["user"]["role"]["code"] == "WAREHOUSE_STAFF"
    assert "products.read" in body["user"]["permissions"]
    assert "users.manage" not in body["user"]["permissions"]
    assert "password" not in r.text.lower().replace("change-password", "")
    cookie = r.headers["set-cookie"]
    assert "invtrack_refresh=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert "Path=/api/v1/auth" in cookie
    me = client.get(ME, headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["id"] == str(user.id)


@pytest.mark.parametrize("email_kind", ["known", "unknown"])
def test_bad_credentials_give_identical_generic_error(
    client: TestClient, make_user: Any, email_kind: str
) -> None:
    user = make_user("WAREHOUSE_STAFF")
    email = user.email if email_kind == "known" else "nobody@test.local"
    r = client.post(LOGIN, json={"email": email, "password": "Wrong-Passw0rd"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid email or password."


def test_account_locks_after_repeated_failures(client: TestClient, make_user: Any) -> None:
    user = make_user("WAREHOUSE_STAFF")
    for _ in range(5):
        assert (
            client.post(LOGIN, json={"email": user.email, "password": "nope-1234567"}).status_code
            == 401
        )
    r = client.post(LOGIN, json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 401
    assert "locked" in r.json()["detail"].lower()


def test_inactive_user_cannot_log_in(client: TestClient, make_user: Any) -> None:
    user = make_user("WAREHOUSE_STAFF", is_active=False)
    r = client.post(LOGIN, json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 401 and "deactivated" in r.json()["detail"]


def test_protected_endpoint_requires_valid_token(client: TestClient) -> None:
    assert client.get(ME).status_code == 401
    assert client.get(ME, headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
    assert client.get(ME).headers["www-authenticate"] == "Bearer"


def test_refresh_rotates_token_and_keeps_session(client: TestClient, make_user: Any) -> None:
    user = make_user("WAREHOUSE_STAFF")
    login(client, user)
    old_cookie = client.cookies.get("invtrack_refresh")
    r = client.post(REFRESH)
    assert r.status_code == 200
    new_cookie = client.cookies.get("invtrack_refresh")
    assert new_cookie and new_cookie != old_cookie
    me = client.get(ME, headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.status_code == 200


def test_refresh_without_cookie_is_401(client: TestClient) -> None:
    assert client.post(REFRESH).status_code == 401


def test_reused_refresh_token_revokes_whole_session(
    client: TestClient, make_user: Any, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth_service, "ROTATION_GRACE", timedelta(0))
    user = make_user("WAREHOUSE_STAFF")
    login(client, user)
    stolen = client.cookies.get("invtrack_refresh")
    rotated = client.post(REFRESH)
    assert rotated.status_code == 200
    access = rotated.json()["access_token"]

    client.cookies.set(
        "invtrack_refresh", stolen, path="/api/v1/auth"
    )  # attacker replays old token
    assert client.post(REFRESH).status_code == 401
    # The legitimate session is now revoked too.
    assert client.get(ME, headers={"Authorization": f"Bearer {access}"}).status_code == 401
    assert db.scalar(select(AuditLog).where(AuditLog.action == "TOKEN_REUSE_DETECTED"))


def test_logout_invalidates_access_and_refresh_immediately(
    client: TestClient, make_user: Any
) -> None:
    user = make_user("WAREHOUSE_STAFF")
    headers = login(client, user)
    refresh_cookie = client.cookies.get("invtrack_refresh")
    assert client.post(LOGOUT, headers=headers).status_code == 204
    assert client.get(ME, headers=headers).status_code == 401
    client.cookies.set("invtrack_refresh", refresh_cookie, path="/api/v1/auth")
    assert client.post(REFRESH).status_code == 401


def test_change_password_signs_out_other_sessions(client: TestClient, make_user: Any) -> None:
    user = make_user("WAREHOUSE_STAFF")
    other = login(client, user)
    current = login(client, user)
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "Brand-New-Passw0rd"},
        headers=current,
    )
    assert r.status_code == 204
    assert client.get(ME, headers=current).status_code == 200
    assert client.get(ME, headers=other).status_code == 401
    assert client.post(LOGIN, json={"email": user.email, "password": PASSWORD}).status_code == 401
    assert (
        client.post(LOGIN, json={"email": user.email, "password": "Brand-New-Passw0rd"}).status_code
        == 200
    )


def test_change_password_rejects_wrong_current_and_weak_new(
    client: TestClient, make_user: Any
) -> None:
    headers = login(client, make_user("WAREHOUSE_STAFF"))
    url = "/api/v1/auth/change-password"
    wrong = client.post(
        url, json={"current_password": "x", "new_password": "Brand-New-Passw0rd"}, headers=headers
    )
    assert wrong.status_code == 422 and wrong.json()["field"] == "current_password"
    weak = client.post(
        url, json={"current_password": PASSWORD, "new_password": "short1"}, headers=headers
    )
    assert weak.status_code == 422


def test_login_events_are_audited_without_secrets(
    client: TestClient, make_user: Any, db: Session
) -> None:
    user = make_user("WAREHOUSE_STAFF")
    client.post(LOGIN, json={"email": user.email, "password": "Wrong-Passw0rd"})
    login(client, user)
    logs = db.scalars(select(AuditLog).where(AuditLog.entity_id == str(user.id))).all()
    actions = [log_.action for log_ in logs]
    assert "LOGIN_FAILED" in actions and "LOGIN" in actions
    dumped = str([(log_.before, log_.after) for log_ in logs])
    assert PASSWORD not in dumped and "Wrong-Passw0rd" not in dumped and "argon2" not in dumped
