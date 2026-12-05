"""User administration with privilege-escalation guards.

Rules (enforced here, not in the UI):
- Nobody can grant a role holding permissions they do not hold themselves.
- Only a Super Admin can create, edit or reset a Super Admin.
- Users cannot change their own role, warehouses or active status (no self-escalation,
  no accidental self-lockout).
- "All warehouses" can only be granted by someone who has it.
- Warehouse assignments are limited to warehouses the acting user can access; assignments
  outside the actor's scope are preserved, not silently removed.
- The last active Super Admin cannot be deactivated or demoted.
"""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import SUPER_ADMIN, P
from app.core.security import hash_password
from app.core.time import utcnow
from app.models.identity import Role, User, user_warehouses
from app.models.warehouse import Warehouse
from app.schemas.identity import UserCreate, UserOut, UserUpdate
from app.services import audit, crud
from app.services.audit import AuditAction
from app.services.auth import revoke_all_for_user, validate_password_policy
from app.services.context import Actor
from app.services.errors import Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext


def role_permission_codes(role: Role) -> set[str]:
    if role.code == SUPER_ADMIN:
        return {p.value for p in P}
    return {p.code for p in role.permissions}


def _assert_can_grant_role(actor: Actor, role: Role) -> None:
    if role.code == SUPER_ADMIN and not actor.is_super_admin:
        raise Forbidden("Only a Super Admin can assign the Super Admin role.", field="role_id")
    extra = role_permission_codes(role) - actor.permissions
    if extra:
        raise Forbidden(
            "You cannot assign a role with permissions you do not have yourself.", field="role_id"
        )


def _assert_can_manage_user(actor: Actor, target: User) -> None:
    if target.role.code == SUPER_ADMIN and not actor.is_super_admin:
        raise Forbidden("Only a Super Admin can modify a Super Admin account.")
    if not role_permission_codes(target.role) <= actor.permissions:
        raise Forbidden("You cannot modify a user who has permissions you do not have.")


def _load_warehouses(db: Session, actor: Actor, ids: list[uuid.UUID]) -> list[Warehouse]:
    unique = list(dict.fromkeys(ids))
    if not unique:
        return []
    found = {w.id: w for w in db.scalars(select(Warehouse).where(Warehouse.id.in_(unique)))}
    missing = [i for i in unique if i not in found]
    if missing:
        raise Unprocessable("One or more warehouses do not exist.", field="warehouse_ids")
    if any(not actor.can_access_warehouse(i) for i in unique):
        raise Forbidden("You can only assign warehouses you have access to.", field="warehouse_ids")
    return [found[i] for i in unique]


def _get_role(db: Session, role_id: uuid.UUID) -> Role:
    role = db.get(Role, role_id)
    if role is None:
        raise Unprocessable("Role does not exist.", field="role_id")
    return role


def _active_super_admins(db: Session) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(User)
            .join(Role, Role.id == User.role_id)
            .where(Role.code == SUPER_ADMIN, User.is_active.is_(True))
        )
        or 0
    )


def _wh_ids(user: User) -> list[str]:
    return sorted(str(w.id) for w in user.warehouses)


def to_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


def list_users(
    db: Session,
    *,
    q: str | None,
    is_active: bool | None,
    role_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[User], int]:
    stmt = select(User).order_by(User.full_name, User.email)
    stmt = crud.apply_common_filters(
        stmt, User, q=q, search_cols=[User.email, User.full_name], is_active=is_active
    )
    if role_id:
        stmt = stmt.where(User.role_id == role_id)
    if warehouse_id:
        stmt = stmt.where(
            User.id.in_(
                select(user_warehouses.c.user_id).where(
                    user_warehouses.c.warehouse_id == warehouse_id
                )
            )
        )
    return crud.paginate(db, stmt, page, page_size)


def create_user(w: WriteContext, body: UserCreate) -> UserOut:
    db, actor = w.db, w.actor
    role = _get_role(db, body.role_id)
    _assert_can_grant_role(actor, role)
    if body.all_warehouses and not actor.all_warehouses:
        raise Forbidden(
            "Only users with all-warehouse access can grant it.", field="all_warehouses"
        )
    validate_password_policy(body.password, body.email)
    warehouses = _load_warehouses(db, actor, body.warehouse_ids)

    user = User(
        email=body.email,
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        role_id=role.id,
        role=role,
        is_active=body.is_active,
        all_warehouses=body.all_warehouses,
        created_by=actor.id,
        warehouses=warehouses,
    )
    db.add(user)
    db.flush()
    audit.record(
        db, action=AuditAction.CREATE, entity_type="user", entity_id=user.id,
        actor_id=actor.id, meta=w.meta,
        after=audit.snapshot(user) | {"role": role.code, "warehouse_ids": _wh_ids(user)},
    )  # fmt: skip
    return to_out(user)


def update_user(w: WriteContext, user_id: uuid.UUID, body: UserUpdate) -> UserOut:
    db, actor = w.db, w.actor
    user = db.get(User, user_id, with_for_update={"of": User})
    if user is None:
        raise NotFound("User not found.")
    _assert_can_manage_user(actor, user)
    crud.check_version(user, body.version)
    data: dict[str, Any] = body.model_dump(exclude_unset=True, exclude={"version"})
    for required in ("full_name", "role_id", "all_warehouses", "is_active"):
        if required in data and data[required] is None:
            raise Unprocessable("This field cannot be empty.", field=required)

    is_self = user.id == actor.id
    if is_self:
        role_changed = data.get("role_id", user.role_id) != user.role_id
        all_wh_changed = data.get("all_warehouses", user.all_warehouses) != user.all_warehouses
        wh_changed = "warehouse_ids" in data and set(data["warehouse_ids"] or []) != {
            w_.id for w_ in user.warehouses
        }
        if role_changed or all_wh_changed or wh_changed:
            raise Forbidden("You cannot change your own role or warehouse access.")
    if is_self and data.get("is_active") is False:
        raise Forbidden("You cannot deactivate your own account.")

    before = audit.snapshot(user) | {"role": user.role.code, "warehouse_ids": _wh_ids(user)}
    was_super = user.role.code == SUPER_ADMIN

    if "role_id" in data and data["role_id"] != user.role_id:
        role = _get_role(db, data["role_id"])
        _assert_can_grant_role(actor, role)
        user.role_id = role.id
        user.role = role
    if "all_warehouses" in data and data["all_warehouses"] != user.all_warehouses:
        if not actor.all_warehouses:
            raise Forbidden(
                "Only users with all-warehouse access can change it.", field="all_warehouses"
            )
        user.all_warehouses = data["all_warehouses"]
    if "warehouse_ids" in data:
        requested = _load_warehouses(db, actor, data["warehouse_ids"] or [])
        # Keep assignments the actor cannot see; replace only those within their scope.
        kept = [w_ for w_ in user.warehouses if not actor.can_access_warehouse(w_.id)]
        user.warehouses = kept + [w_ for w_ in requested if w_ not in kept]
    if "full_name" in data:
        user.full_name = data["full_name"]
    if "is_active" in data:
        user.is_active = data["is_active"]

    if was_super and (user.role.code != SUPER_ADMIN or not user.is_active):
        db.flush()
        if _active_super_admins(db) < 1:
            raise Unprocessable("At least one active Super Admin must remain.")

    after = audit.snapshot(user) | {"role": user.role.code, "warehouse_ids": _wh_ids(user)}
    b, a = audit.diff(before, after)
    if a:
        user.version += 1
        if user.is_active is False and before.get("is_active") is True:
            revoke_all_for_user(db, user.id, "deactivated")
        db.flush()
        if set(a) == {"is_active"}:
            action = AuditAction.ACTIVATE if a["is_active"] else AuditAction.DEACTIVATE
        else:
            action = AuditAction.UPDATE
        audit.record(
            db, action=action, entity_type="user", entity_id=user.id, actor_id=actor.id,
            meta=w.meta, before=b, after=a,
        )  # fmt: skip
        db.refresh(user)
    return to_out(user)


def reset_password(w: WriteContext, user_id: uuid.UUID, new_password: str) -> None:
    db, actor = w.db, w.actor
    user = db.get(User, user_id, with_for_update={"of": User})
    if user is None:
        raise NotFound("User not found.")
    _assert_can_manage_user(actor, user)
    validate_password_policy(new_password, user.email)
    user.password_hash = hash_password(new_password)
    user.password_changed_at = utcnow()
    user.failed_login_count = 0
    user.locked_until = None
    user.version += 1
    revoked = revoke_all_for_user(db, user.id, "password_reset")
    audit.record(
        db, action=AuditAction.PASSWORD_RESET, entity_type="user", entity_id=user.id,
        actor_id=actor.id, meta=w.meta, after={"sessions_revoked": revoked},
    )  # fmt: skip
    db.flush()
