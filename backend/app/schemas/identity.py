import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field

from app.schemas.common import Email, Name, OptText, ORMModel, StrictCreate, VersionedUpdate

Password = Annotated[str, Field(min_length=1, max_length=128)]
RoleCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    Field(pattern=r"^[A-Z][A-Z0-9_]{1,39}$"),
]

# ------------------------------------------------------------------ auth


class LoginIn(BaseModel):
    email: Annotated[str, Field(min_length=3, max_length=254)]
    password: Password


class ChangePasswordIn(BaseModel):
    current_password: Password
    new_password: Password


class RoleBrief(ORMModel):
    id: uuid.UUID
    code: str
    name: str


class WarehouseBrief(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: RoleBrief
    permissions: list[str]
    all_warehouses: bool
    warehouses: list[WarehouseBrief]
    last_login_at: datetime | None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: MeOut


# ------------------------------------------------------------------ users


class UserCreate(StrictCreate):
    email: Email
    full_name: Name
    password: Password
    role_id: uuid.UUID
    all_warehouses: bool = False
    warehouse_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    is_active: bool = True


class UserUpdate(VersionedUpdate):
    full_name: Name | None = None
    role_id: uuid.UUID | None = None
    all_warehouses: bool | None = None
    warehouse_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class PasswordResetIn(BaseModel):
    new_password: Password


class UserOut(ORMModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: RoleBrief
    is_active: bool
    all_warehouses: bool
    warehouses: list[WarehouseBrief]
    last_login_at: datetime | None
    locked_until: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------ roles


class PermissionOut(ORMModel):
    code: str
    category: str
    description: str


class RoleCreate(StrictCreate):
    code: RoleCode
    name: Annotated[str, BeforeValidator(str.strip), Field(min_length=1, max_length=100)]
    description: OptText = None
    permissions: list[str] = Field(default_factory=list, max_length=200)


class RoleUpdate(BaseModel):
    name: Annotated[str, BeforeValidator(str.strip), Field(min_length=1, max_length=100)] | None = (
        None
    )
    description: OptText = None
    permissions: list[str] | None = Field(default=None, max_length=200)


class RoleOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    is_system: bool
    #: Super Admin implicitly holds every permission and cannot be edited.
    is_locked: bool
    permissions: list[str]
    user_count: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------ audit


class AuditActor(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str


class AuditLogOut(BaseModel):
    id: int
    occurred_at: datetime
    actor: AuditActor | None
    action: str
    entity_type: str
    entity_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    request_id: str | None
    ip: str | None
