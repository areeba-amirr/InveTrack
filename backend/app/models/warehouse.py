"""Warehouses and the Zone → Rack → Bin location hierarchy."""

import uuid

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import DB_SCHEMA
from app.db.base import AuditedMixin, Base, UUIDPrimaryKeyMixin, fk
from app.models.master import CODE_CHECK

LOCATION_TYPES = ("ZONE", "RACK", "BIN", "QUARANTINE")
#: Allowed parent type for each location type (None = top level, directly under warehouse).
#: QUARANTINE areas (Phase 3) sit directly in the warehouse and hold rejected stock only.
PARENT_TYPE: dict[str, str | None] = {
    "ZONE": None,
    "RACK": "ZONE",
    "BIN": "RACK",
    "QUARANTINE": None,
}
#: Location types that can hold stock, and which of them is saleable.
STOCK_LOCATION_TYPES = ("BIN", "QUARANTINE")
SALEABLE_LOCATION_TYPE = "BIN"


class Warehouse(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    __tablename__ = "warehouses"
    __table_args__ = (CheckConstraint(CODE_CHECK, name="code_format"),)

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)


class WarehouseLocation(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """A zone, rack, bin or quarantine area. Hierarchy validity is enforced by the database:

    - (parent_id, warehouse_id, parent_type) references (id, warehouse_id, location_type) of
      the parent, so a parent must exist, be in the SAME warehouse and have the declared type.
    - `hierarchy_valid` CHECK pins which parent type each level may have.
    - `code` is one segment (no hyphens); `full_code` = parent full_code + '-' + code and is
      unique per warehouse, which makes sibling codes unique as well. Codes are immutable.
    """

    __tablename__ = "warehouse_locations"
    __table_args__ = (
        CheckConstraint("code ~ '^[A-Z0-9]{1,12}$'", name="code_format"),
        CheckConstraint(
            "location_type IN ('ZONE', 'RACK', 'BIN', 'QUARANTINE')", name="location_type_valid"
        ),
        CheckConstraint(
            "(location_type IN ('ZONE', 'QUARANTINE')"
            " AND parent_id IS NULL AND parent_type IS NULL)"
            " OR (location_type = 'RACK' AND parent_id IS NOT NULL AND parent_type = 'ZONE')"
            " OR (location_type = 'BIN' AND parent_id IS NOT NULL AND parent_type = 'RACK')",
            name="hierarchy_valid",
        ),
        UniqueConstraint("id", "warehouse_id", "location_type", name="uq_warehouse_locations_ref"),
        UniqueConstraint("warehouse_id", "full_code", name="uq_warehouse_locations_full_code"),
        ForeignKeyConstraint(
            ["parent_id", "warehouse_id", "parent_type"],
            [
                f"{DB_SCHEMA}.warehouse_locations.id",
                f"{DB_SCHEMA}.warehouse_locations.warehouse_id",
                f"{DB_SCHEMA}.warehouse_locations.location_type",
            ],
            name="fk_warehouse_locations_parent",
            ondelete="RESTRICT",
        ),
        Index("ix_warehouse_locations_parent_id", "parent_id"),
    )

    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    parent_type: Mapped[str | None] = mapped_column(String(10))
    location_type: Mapped[str] = mapped_column(String(10), nullable=False)
    code: Mapped[str] = mapped_column(String(12), nullable=False)
    full_code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)

    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
