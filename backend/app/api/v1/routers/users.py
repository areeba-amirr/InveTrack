import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.api.v1.routers._common import Listing
from app.core.permissions import P
from app.models.identity import User
from app.schemas.common import Page
from app.schemas.identity import PasswordResetIn, UserCreate, UserOut, UserUpdate
from app.services import users as svc
from app.services.context import Actor
from app.services.errors import NotFound
from app.services.idempotency import WriteContext

router = APIRouter(prefix="/users", tags=["users"])

Reader = Annotated[Actor, Depends(require(P.USERS_READ))]
Manager = Annotated[WriteContext, Depends(writer(P.USERS_MANAGE))]


@router.get("", response_model=Page[UserOut])
def list_users(
    db: DbSession,
    _: Reader,
    params: Listing,
    role_id: Annotated[uuid.UUID | None, Query()] = None,
    warehouse_id: Annotated[uuid.UUID | None, Query()] = None,
) -> Page[UserOut]:
    rows, total = svc.list_users(
        db, q=params.q, is_active=params.is_active, role_id=role_id, warehouse_id=warehouse_id,
        page=params.page, page_size=params.page_size,
    )  # fmt: skip
    return Page[UserOut](
        items=[svc.to_out(u) for u in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
    )


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: uuid.UUID, db: DbSession, _: Reader) -> UserOut:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("User not found.")
    return svc.to_out(user)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, w: Manager) -> Response:
    """Register a user (administrators only). The password is hashed with Argon2id."""
    return w.run(201, lambda: svc.create_user(w, body))


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, w: Manager) -> Response:
    return w.run(200, lambda: svc.update_user(w, user_id, body))


@router.put("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(user_id: uuid.UUID, body: PasswordResetIn, w: Manager) -> Response:
    """Set a new password for a user. All of that user's sessions are signed out."""
    return w.run(204, lambda: svc.reset_password(w, user_id, body.new_password))
