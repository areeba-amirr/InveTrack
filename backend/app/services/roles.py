"""Roles and their permissions. Super Admin is locked; system roles cannot be deleted."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import SUPER_ADMIN, P
from app.models.identity import Permission, Role, User
from app.schemas.identity import RoleCreate, RoleOut, RoleUpdate
from app.services import audit
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.users import role_permission_codes


def _user_counts(db: Session) -> dict[uuid.UUID, int]:
    rows = db.execute(select(User.role_id, func.count()).group_by(User.role_id)).all()
    return {r[0]: int(r[1]) for r in rows}


def to_out(role: Role, user_count: int) -> RoleOut:
    return RoleOut(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        is_system=role.is_system,
        is_locked=role.code == SUPER_ADMIN,
        permissions=sorted(role_permission_codes(role)),
        user_count=user_count,
        created_at=role.created_at,
        updated_at=role.updated_at,
    )


def list_roles(db: Session) -> list[RoleOut]:
    counts = _user_counts(db)
    roles = db.scalars(select(Role).order_by(Role.is_system.desc(), Role.name)).all()
    return [to_out(r, counts.get(r.id, 0)) for r in roles]


def get_role(db: Session, role_id: uuid.UUID) -> RoleOut:
    role = db.get(Role, role_id)
    if role is None:
        raise NotFound("Role not found.")
    return to_out(role, _user_counts(db).get(role.id, 0))


def _resolve_permissions(db: Session, actor: Actor, codes: list[str]) -> list[Permission]:
    wanted = set(codes)
    known = {p.value for p in P}
    unknown = wanted - known
    if unknown:
        raise Unprocessable(f"Unknown permission(s): {', '.join(sorted(unknown))}.")
    if not wanted <= actor.permissions:
        raise Forbidden("You cannot grant permissions you do not have yourself.")
    return list(db.scalars(select(Permission).where(Permission.code.in_(wanted))))


def create_role(w: WriteContext, body: RoleCreate) -> RoleOut:
    if body.code == SUPER_ADMIN:
        raise Conflict("This role code is reserved.", field="code")
    perms = _resolve_permissions(w.db, w.actor, body.permissions)
    role = Role(code=body.code, name=body.name, description=body.description, is_system=False)
    role.permissions = perms
    w.db.add(role)
    w.db.flush()
    audit.record(
        w.db, action=AuditAction.CREATE, entity_type="role", entity_id=role.id,
        actor_id=w.actor.id, meta=w.meta,
        after=audit.snapshot(role) | {"permissions": sorted(p.code for p in perms)},
    )  # fmt: skip
    return to_out(role, 0)


def update_role(w: WriteContext, role_id: uuid.UUID, body: RoleUpdate) -> RoleOut:
    db = w.db
    role = db.get(Role, role_id, with_for_update={"of": Role})
    if role is None:
        raise NotFound("Role not found.")
    if role.code == SUPER_ADMIN:
        raise Forbidden("The Super Admin role cannot be modified.")
    if not role_permission_codes(role) <= w.actor.permissions:
        raise Forbidden("You cannot modify a role that has permissions you do not have.")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is None:
        raise Unprocessable("Name cannot be empty.", field="name")

    before = audit.snapshot(role) | {"permissions": sorted(p.code for p in role.permissions)}
    if "name" in data:
        role.name = data["name"]
    if "description" in data:
        role.description = data["description"]
    if data.get("permissions") is not None:
        role.permissions = _resolve_permissions(db, w.actor, data["permissions"])
    after = audit.snapshot(role) | {"permissions": sorted(p.code for p in role.permissions)}
    b, a = audit.diff(before, after)
    if a:
        db.flush()
        audit.record(
            db, action=AuditAction.UPDATE, entity_type="role", entity_id=role.id,
            actor_id=w.actor.id, meta=w.meta, before=b, after=a,
        )  # fmt: skip
        db.refresh(role)
    return to_out(role, _user_counts(db).get(role.id, 0))


def delete_role(w: WriteContext, role_id: uuid.UUID) -> None:
    db = w.db
    role = db.get(Role, role_id, with_for_update={"of": Role})
    if role is None:
        raise NotFound("Role not found.")
    if role.is_system:
        raise Forbidden("Built-in roles cannot be deleted.")
    in_use = _user_counts(db).get(role.id, 0)
    if in_use:
        raise Conflict(f"This role is assigned to {in_use} user(s). Reassign them first.")
    snap = audit.snapshot(role) | {"permissions": sorted(p.code for p in role.permissions)}
    db.delete(role)
    db.flush()
    audit.record(
        db, action=AuditAction.DELETE, entity_type="role", entity_id=role_id,
        actor_id=w.actor.id, meta=w.meta, before=snap,
    )  # fmt: skip
