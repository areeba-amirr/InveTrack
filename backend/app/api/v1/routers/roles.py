import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.models.identity import Permission
from app.schemas.identity import PermissionOut, RoleCreate, RoleOut, RoleUpdate
from app.services import roles as svc
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter(tags=["roles"])

Reader = Annotated[Actor, Depends(require(P.ROLES_READ))]
Manager = Annotated[WriteContext, Depends(writer(P.ROLES_MANAGE))]


@router.get("/permissions", response_model=list[PermissionOut])
def list_permissions(db: DbSession, _: Reader) -> list[PermissionOut]:
    rows = db.scalars(select(Permission).order_by(Permission.category, Permission.code))
    return [PermissionOut.model_validate(p) for p in rows]


@router.get("/roles", response_model=list[RoleOut])
def list_roles(db: DbSession, _: Reader) -> list[RoleOut]:
    return svc.list_roles(db)


@router.get("/roles/{role_id}", response_model=RoleOut)
def get_role(role_id: uuid.UUID, db: DbSession, _: Reader) -> RoleOut:
    return svc.get_role(db, role_id)


@router.post("/roles", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
def create_role(body: RoleCreate, w: Manager) -> Response:
    return w.run(201, lambda: svc.create_role(w, body))


@router.patch("/roles/{role_id}", response_model=RoleOut)
def update_role(role_id: uuid.UUID, body: RoleUpdate, w: Manager) -> Response:
    return w.run(200, lambda: svc.update_role(w, role_id, body))


@router.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(role_id: uuid.UUID, w: Manager) -> Response:
    """Delete a custom role that has no users. Built-in roles cannot be deleted."""
    return w.run(204, lambda: svc.delete_role(w, role_id))
