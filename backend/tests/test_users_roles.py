"""User registration, RBAC enforcement, privilege-escalation guards, role management."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.permissions import PERMISSION_CATALOG
from tests.conftest import PASSWORD, login, role, write_headers

USERS = "/api/v1/users"
ROLES = "/api/v1/roles"


def _new_user(db: Session, role_code: str, **kw: Any) -> dict[str, Any]:
    return {
        "email": kw.pop("email", "New.User@Test.Local"),
        "full_name": "New User",
        "password": PASSWORD,
        "role_id": str(role(db, role_code).id),
        **kw,
    }


# ------------------------------------------------------------------ registration


def test_registration_requires_authentication(client: TestClient, db: Session) -> None:
    r = client.post(USERS, json=_new_user(db, "WAREHOUSE_STAFF"), headers=write_headers({}))
    assert r.status_code == 401


def test_non_admin_roles_cannot_register_users(
    client: TestClient, db: Session, as_role: Any
) -> None:
    for code in ("WAREHOUSE_MANAGER", "WAREHOUSE_STAFF", "QUALITY_INSPECTOR", "SALES_STAFF"):
        headers = as_role(code)
        r = client.post(
            USERS, json=_new_user(db, "WAREHOUSE_STAFF"), headers=write_headers(headers)
        )
        assert r.status_code == 403, code
        assert client.get(USERS, headers=headers).status_code == 403, code


def test_admin_registers_user_who_can_then_log_in(
    client: TestClient, db: Session, as_role: Any
) -> None:
    headers = as_role("ADMIN")
    r = client.post(USERS, json=_new_user(db, "WAREHOUSE_STAFF"), headers=write_headers(headers))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email"] == "new.user@test.local"  # normalized
    assert body["role"]["code"] == "WAREHOUSE_STAFF"
    assert "password" not in body and "password_hash" not in body
    ok = client.post(
        "/api/v1/auth/login", json={"email": "new.user@test.local", "password": PASSWORD}
    )
    assert ok.status_code == 200


def test_duplicate_email_rejected(client: TestClient, db: Session, as_role: Any) -> None:
    headers = as_role("ADMIN")
    assert (
        client.post(
            USERS, json=_new_user(db, "WAREHOUSE_STAFF"), headers=write_headers(headers)
        ).status_code
        == 201
    )
    dup = client.post(
        USERS,
        json=_new_user(db, "SALES_STAFF", email="NEW.user@test.local"),
        headers=write_headers(headers),
    )
    assert dup.status_code == 409 and dup.json()["field"] == "email"


def test_weak_password_and_bad_email_rejected(
    client: TestClient, db: Session, as_role: Any
) -> None:
    headers = as_role("ADMIN")
    weak = client.post(
        USERS,
        json=_new_user(db, "WAREHOUSE_STAFF", password="password"),
        headers=write_headers(headers),
    )
    assert weak.status_code == 422
    bad = client.post(
        USERS,
        json=_new_user(db, "WAREHOUSE_STAFF", email="not-an-email"),
        headers=write_headers(headers),
    )
    assert bad.status_code == 422


# ------------------------------------------------------------------ escalation guards


def test_admin_cannot_create_or_modify_super_admins(
    client: TestClient, db: Session, as_role: Any, make_user: Any
) -> None:
    headers = as_role("ADMIN", all_warehouses=True)
    r = client.post(USERS, json=_new_user(db, "SUPER_ADMIN"), headers=write_headers(headers))
    assert r.status_code == 403
    sa = make_user("SUPER_ADMIN", all_warehouses=True)
    r = client.patch(f"{USERS}/{sa.id}", json={"is_active": False}, headers=write_headers(headers))
    assert r.status_code == 403
    r = client.put(
        f"{USERS}/{sa.id}/password",
        json={"new_password": "Another-Passw0rd"},
        headers=write_headers(headers),
    )
    assert r.status_code == 403


def test_admin_cannot_grant_roles_beyond_own_permissions(
    client: TestClient, db: Session, as_role: Any
) -> None:
    super_headers = as_role("SUPER_ADMIN")
    # A custom role holding roles.manage, which Admin does not have.
    custom = client.post(
        ROLES, json={"code": "ROLE_EDITOR", "name": "Role editor", "permissions": ["roles.manage", "roles.read"]},
        headers=write_headers(super_headers),
    )  # fmt: skip
    assert custom.status_code == 201
    admin = as_role("ADMIN")
    r = client.post(
        USERS,
        json={**_new_user(db, "WAREHOUSE_STAFF"), "role_id": custom.json()["id"]},
        headers=write_headers(admin),
    )
    assert r.status_code == 403


def test_users_cannot_change_own_role_or_deactivate_self(
    client: TestClient, db: Session, make_user: Any
) -> None:
    admin = make_user("ADMIN")
    headers = login(client, admin)
    r = client.patch(
        f"{USERS}/{admin.id}",
        json={"role_id": str(role(db, "WAREHOUSE_STAFF").id)},
        headers=write_headers(headers),
    )
    assert r.status_code == 403
    r = client.patch(
        f"{USERS}/{admin.id}", json={"is_active": False}, headers=write_headers(headers)
    )
    assert r.status_code == 403
    r = client.patch(
        f"{USERS}/{admin.id}", json={"full_name": "Renamed Admin"}, headers=write_headers(headers)
    )
    assert r.status_code == 200 and r.json()["full_name"] == "Renamed Admin"


def test_all_warehouses_only_grantable_by_holder(
    client: TestClient, db: Session, as_role: Any
) -> None:
    scoped_admin = as_role("ADMIN", all_warehouses=False)
    r = client.post(
        USERS,
        json=_new_user(db, "WAREHOUSE_STAFF", all_warehouses=True),
        headers=write_headers(scoped_admin),
    )
    assert r.status_code == 403 and r.json()["field"] == "all_warehouses"


def test_cannot_assign_warehouse_outside_own_scope(
    client: TestClient, db: Session, make_user: Any, make_warehouse: Any
) -> None:
    mine, other = make_warehouse("WH-MINE"), make_warehouse("WH-OTHER")
    admin = make_user("ADMIN", warehouses=[mine])
    headers = login(client, admin)
    ok = client.post(
        USERS,
        json=_new_user(db, "WAREHOUSE_STAFF", warehouse_ids=[str(mine.id)]),
        headers=write_headers(headers),
    )
    assert ok.status_code == 201
    bad = client.post(
        USERS, json=_new_user(db, "WAREHOUSE_STAFF", email="x2@test.local", warehouse_ids=[str(other.id)]),
        headers=write_headers(headers),
    )  # fmt: skip
    assert bad.status_code == 403


def test_deactivating_user_signs_them_out(client: TestClient, as_role: Any, make_user: Any) -> None:
    admin = as_role("ADMIN")
    staff = make_user("WAREHOUSE_STAFF")
    staff_headers = login(client, staff)
    assert client.get("/api/v1/auth/me", headers=staff_headers).status_code == 200
    r = client.patch(f"{USERS}/{staff.id}", json={"is_active": False}, headers=write_headers(admin))
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert client.get("/api/v1/auth/me", headers=staff_headers).status_code == 401


def test_admin_password_reset_signs_user_out(
    client: TestClient, as_role: Any, make_user: Any
) -> None:
    admin = as_role("ADMIN")
    staff = make_user("WAREHOUSE_STAFF")
    staff_headers = login(client, staff)
    r = client.put(
        f"{USERS}/{staff.id}/password",
        json={"new_password": "Reset-Passw0rd-1"},
        headers=write_headers(admin),
    )
    assert r.status_code == 204
    assert client.get("/api/v1/auth/me", headers=staff_headers).status_code == 401
    assert login(client, staff, "Reset-Passw0rd-1")


def test_role_change_takes_effect_on_next_request(
    client: TestClient, db: Session, as_role: Any, make_user: Any
) -> None:
    admin = as_role("ADMIN")
    staff = make_user("WAREHOUSE_STAFF")
    staff_headers = login(client, staff)
    assert client.get("/api/v1/customers", headers=staff_headers).status_code == 403
    r = client.patch(
        f"{USERS}/{staff.id}",
        json={"role_id": str(role(db, "SALES_STAFF").id)},
        headers=write_headers(admin),
    )
    assert r.status_code == 200
    assert client.get("/api/v1/customers", headers=staff_headers).status_code == 200


def test_stale_version_rejected(client: TestClient, as_role: Any, make_user: Any) -> None:
    admin = as_role("ADMIN")
    staff = make_user("WAREHOUSE_STAFF")
    v = client.get(f"{USERS}/{staff.id}", headers=admin).json()["version"]
    assert (
        client.patch(
            f"{USERS}/{staff.id}",
            json={"full_name": "A", "version": v},
            headers=write_headers(admin),
        ).status_code
        == 200
    )
    stale = client.patch(
        f"{USERS}/{staff.id}", json={"full_name": "B", "version": v}, headers=write_headers(admin)
    )
    assert stale.status_code == 409


# ------------------------------------------------------------------ roles


def test_roles_readable_by_admin_but_only_super_admin_manages(
    client: TestClient, as_role: Any
) -> None:
    admin = as_role("ADMIN")
    roles = client.get(ROLES, headers=admin)
    # Count built-in roles only: other tests may commit custom roles to the test database.
    assert roles.status_code == 200 and sum(r["is_system"] for r in roles.json()) == 6
    assert len(client.get("/api/v1/permissions", headers=admin).json()) == len(PERMISSION_CATALOG)
    r = client.post(ROLES, json={"code": "X_ROLE", "name": "X"}, headers=write_headers(admin))
    assert r.status_code == 403
    assert client.get(ROLES, headers=as_role("WAREHOUSE_STAFF")).status_code == 403


def test_super_admin_role_is_locked(client: TestClient, db: Session, as_role: Any) -> None:
    sa = as_role("SUPER_ADMIN")
    sa_role = role(db, "SUPER_ADMIN")
    r = client.patch(f"{ROLES}/{sa_role.id}", json={"permissions": []}, headers=write_headers(sa))
    assert r.status_code == 403
    r = client.delete(f"{ROLES}/{sa_role.id}", headers=write_headers(sa))
    assert r.status_code == 403


def test_custom_role_lifecycle(
    client: TestClient, db: Session, as_role: Any, make_user: Any
) -> None:
    sa = as_role("SUPER_ADMIN")
    bad = client.post(
        ROLES,
        json={"code": "AUDITOR", "name": "Auditor", "permissions": ["nope.read"]},
        headers=write_headers(sa),
    )
    assert bad.status_code == 422
    created = client.post(
        ROLES,
        json={"code": "auditor", "name": "Auditor", "permissions": ["audit.read"]},
        headers=write_headers(sa),
    )
    assert created.status_code == 201 and created.json()["code"] == "AUDITOR"
    rid = created.json()["id"]
    upd = client.patch(
        f"{ROLES}/{rid}",
        json={"permissions": ["audit.read", "users.read"]},
        headers=write_headers(sa),
    )
    assert upd.json()["permissions"] == ["audit.read", "users.read"]
    # In use -> cannot delete
    user = make_user("WAREHOUSE_STAFF")
    user.role_id = rid
    db.commit()
    db.expire_all()
    assert client.delete(f"{ROLES}/{rid}", headers=write_headers(sa)).status_code == 409
    # Built-in role -> cannot delete
    assert (
        client.delete(
            f"{ROLES}/{role(db, 'SALES_STAFF').id}", headers=write_headers(sa)
        ).status_code
        == 403
    )
    user.role_id = role(db, "WAREHOUSE_STAFF").id
    db.commit()
    assert client.delete(f"{ROLES}/{rid}", headers=write_headers(sa)).status_code == 204
