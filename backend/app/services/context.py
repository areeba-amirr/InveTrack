"""Who is acting, from where. Passed from the API layer into services."""

import uuid
from dataclasses import dataclass, field

from app.core.permissions import SUPER_ADMIN
from app.models.identity import User


@dataclass(frozen=True)
class RequestMeta:
    request_id: str | None = None
    ip: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True)
class Actor:
    user: User
    family_id: uuid.UUID
    permissions: frozenset[str]
    all_warehouses: bool
    warehouse_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)

    @property
    def id(self) -> uuid.UUID:
        return self.user.id

    @property
    def is_super_admin(self) -> bool:
        return self.user.role.code == SUPER_ADMIN

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    def can_access_warehouse(self, warehouse_id: uuid.UUID) -> bool:
        return self.all_warehouses or warehouse_id in self.warehouse_ids
