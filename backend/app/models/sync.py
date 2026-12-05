"""Registered devices and synchronized offline operations (Phase 7).

The server stays authoritative: a `SyncOperation` is a record of what a device asked for and
what the server decided. Accepted operations were executed by the existing services (the same
code paths as online requests); nothing here holds or calculates stock.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin, fk

OP_TYPES = (
    "grn.record",
    "inspection.record",
    "putaway.record",
    "picking.scan",
    "picking.pick",
    "picking.exception",
    "dispatch.record",
)
SYNC_STATUSES = ("ACCEPTED", "REJECTED", "CONFLICT", "BLOCKED")
CONFLICT_TYPES = (
    "INSUFFICIENT_STOCK",
    "RESERVATION_CHANGED",
    "BATCH_UNAVAILABLE",
    "BATCH_CODE_COLLISION",
    "LOCATION_INVALID",
    "STALE_REFERENCE",
    "INVALID_STATE",
    "DISPATCH_REJECTED",
)
REVIEW_STATUSES = ("OPEN", "RESOLVED", "DISMISSED")


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


class Device(UUIDPrimaryKeyMixin, Base):
    """A browser/tablet registered for offline work. `code` (D001…) prefixes offline batch
    codes, so it is issued by the server and never reused."""

    __tablename__ = "devices"
    __table_args__ = (CheckConstraint("code ~ '^D[0-9]{3,5}$'", name="code_format"),)

    code: Mapped[str] = mapped_column(String(8), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    registered_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    user_agent: Mapped[str | None] = mapped_column(String(400))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Highest offline batch sequence the server has accepted from this device.
    last_batch_seq: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    deactivated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)


class SyncOperation(Base):
    """One offline transaction. The primary key IS the client-generated transaction UUID
    (also used as the Idempotency-Key), so a transaction can be recorded only once."""

    __tablename__ = "sync_operations"
    __table_args__ = (
        CheckConstraint(f"op_type IN {_in(OP_TYPES)}", name="op_type_valid"),
        CheckConstraint(f"status IN {_in(SYNC_STATUSES)}", name="status_valid"),
        CheckConstraint(
            f"conflict_type IS NULL OR conflict_type IN {_in(CONFLICT_TYPES)}",
            name="conflict_type_valid",
        ),
        CheckConstraint(
            f"review_status IS NULL OR review_status IN {_in(REVIEW_STATUSES)}",
            name="review_status_valid",
        ),
        CheckConstraint(
            "(status = 'CONFLICT') = (review_status IS NOT NULL)", name="review_only_conflicts"
        ),
        Index("ix_sync_operations_device", "device_id", "received_at"),
        Index("ix_sync_operations_user", "user_id", "received_at"),
        Index("ix_sync_operations_status", "status", "received_at"),
        Index(
            "ix_sync_operations_open_review",
            "received_at",
            postgresql_where="review_status = 'OPEN'",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    device_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("devices.id"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), fk("users.id"), nullable=False)
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("warehouses.id"))
    op_type: Mapped[str] = mapped_column(String(32), nullable=False)
    #: The operation exactly as the device sent it (never modified).
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    depends_on: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    client_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    http_status: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(Text)
    conflict_type: Mapped[str | None] = mapped_column(String(32))
    #: Server response for accepted operations (what the online endpoint would have returned).
    result: Mapped[Any] = mapped_column(JSONB, nullable=True)
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    review_status: Mapped[str | None] = mapped_column(String(10))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_notes: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
