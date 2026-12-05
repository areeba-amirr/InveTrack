"""Stock-control documents (Phase 4): transfers, adjustments, stock counts, wastage.

These are workflow records only. They never change stock themselves: when applied, they call
InventoryService, which writes the ledger and balances. Each stores the movement(s) it posted.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin, fk
from app.models.quality import Batch
from app.models.warehouse import WarehouseLocation

KG = Numeric(12, 3)


def _ts() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True))


def _user() -> Mapped[uuid.UUID | None]:
    return mapped_column(UUID(as_uuid=True), fk("users.id"))


class _Doc:
    """Common columns for request → approve → apply documents."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)


class StockTransfer(UUIDPrimaryKeyMixin, _Doc, Base):
    """Move part of a batch's balance from one location to another (same or other warehouse).

    DRAFT → PENDING_APPROVAL → APPROVED → COMPLETED                      (same warehouse)
    DRAFT → PENDING_APPROVAL → APPROVED → IN_TRANSIT → COMPLETED         (other warehouse)
    PENDING_APPROVAL → REJECTED;  DRAFT / PENDING_APPROVAL / APPROVED → CANCELLED
    While IN_TRANSIT the quantity is in neither location (not saleable anywhere).
    """

    __tablename__ = "stock_transfers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'IN_TRANSIT', 'COMPLETED',"
            " 'REJECTED', 'CANCELLED')",
            name="status_valid",
        ),
        CheckConstraint("crates >= 0 AND kg >= 0 AND (crates > 0 OR kg > 0)", name="qty_positive"),
        CheckConstraint("source_location_id <> dest_location_id", name="different_locations"),
        CheckConstraint(
            "status NOT IN ('APPROVED', 'IN_TRANSIT', 'COMPLETED') OR approved_by IS NOT NULL",
            name="approval_recorded",
        ),
        CheckConstraint(
            "status <> 'IN_TRANSIT' OR (out_movement_id IS NOT NULL AND in_movement_id IS NULL)",
            name="in_transit_state",
        ),
        CheckConstraint(
            "status <> 'COMPLETED' OR (out_movement_id IS NOT NULL AND in_movement_id IS NOT NULL)",
            name="completed_state",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR rejection_reason IS NOT NULL", name="rejection_reason_required"
        ),
        Index("ix_stock_transfers_status", "status"),
        Index("ix_stock_transfers_batch_id", "batch_id"),
        Index("ix_stock_transfers_source_wh", "source_warehouse_id"),
        Index("ix_stock_transfers_dest_wh", "dest_warehouse_id"),
    )

    transfer_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    source_warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    source_location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    dest_warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    dest_location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    crates: Mapped[int] = mapped_column(Integer, nullable=False)
    kg: Mapped[Decimal] = mapped_column(KG, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="DRAFT")
    requested_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    submitted_at: Mapped[datetime | None] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _user()
    approved_at: Mapped[datetime | None] = _ts()
    rejected_by: Mapped[uuid.UUID | None] = _user()
    rejected_at: Mapped[datetime | None] = _ts()
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    dispatched_by: Mapped[uuid.UUID | None] = _user()
    dispatched_at: Mapped[datetime | None] = _ts()
    completed_by: Mapped[uuid.UUID | None] = _user()
    completed_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    out_movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inventory_movements.id")
    )
    in_movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inventory_movements.id")
    )

    batch: Mapped[Batch] = relationship(lazy="joined")
    source_location: Mapped[WarehouseLocation] = relationship(
        lazy="joined", foreign_keys=[source_location_id]
    )
    dest_location: Mapped[WarehouseLocation] = relationship(
        lazy="joined", foreign_keys=[dest_location_id]
    )


ADJUSTMENT_TYPES = ("QUANTITY_CORRECTION", "PHYSICAL_COUNT", "DATA_ENTRY", "OTHER")
DOC_STATUSES = "('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'APPLIED', 'CANCELLED')"


class StockAdjustment(UUIDPrimaryKeyMixin, _Doc, Base):
    """Signed correction of one (batch, location) balance.

    DRAFT → PENDING_APPROVAL → APPROVED → APPLIED;  PENDING_APPROVAL → REJECTED;
    DRAFT / PENDING_APPROVAL / APPROVED → CANCELLED.
    Adjustments generated by a stock count are created APPROVED (the count review is the
    approval), carry `expected_crates/kg` (the counted system quantity) and are unique per
    count line, so a reconciliation can never be applied twice.
    """

    __tablename__ = "stock_adjustments"
    __table_args__ = (
        CheckConstraint(f"status IN {DOC_STATUSES}", name="status_valid"),
        CheckConstraint(
            "adjustment_type IN ('QUANTITY_CORRECTION', 'PHYSICAL_COUNT', 'DATA_ENTRY', 'OTHER')",
            name="type_valid",
        ),
        CheckConstraint("crates_delta <> 0 OR kg_delta <> 0", name="changes_something"),
        CheckConstraint("length(trim(reason)) >= 3", name="reason_required"),
        CheckConstraint(
            "status NOT IN ('APPROVED', 'APPLIED') OR approved_by IS NOT NULL",
            name="approval_recorded",
        ),
        CheckConstraint(
            "status <> 'APPLIED' OR (movement_id IS NOT NULL AND applied_at IS NOT NULL)",
            name="applied_state",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR rejection_reason IS NOT NULL", name="rejection_reason_required"
        ),
        Index("ix_stock_adjustments_status", "status"),
        Index("ix_stock_adjustments_batch_id", "batch_id"),
        Index("ix_stock_adjustments_warehouse_id", "warehouse_id"),
    )

    adjustment_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    adjustment_type: Mapped[str] = mapped_column(String(30), nullable=False)
    crates_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    kg_delta: Mapped[Decimal] = mapped_column(KG, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="DRAFT")
    #: For count reconciliations: the system quantity the variance was measured against.
    expected_crates: Mapped[int | None] = mapped_column(Integer)
    expected_kg: Mapped[Decimal | None] = mapped_column(KG)
    stock_count_line_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("stock_count_lines.id"), unique=True
    )
    requested_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    submitted_at: Mapped[datetime | None] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _user()
    approved_at: Mapped[datetime | None] = _ts()
    rejected_by: Mapped[uuid.UUID | None] = _user()
    rejected_at: Mapped[datetime | None] = _ts()
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    applied_by: Mapped[uuid.UUID | None] = _user()
    applied_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    #: Balance immediately before / after application (also in the ledger and audit log).
    balance_before_crates: Mapped[int | None] = mapped_column(Integer)
    balance_before_kg: Mapped[Decimal | None] = mapped_column(KG)
    balance_after_crates: Mapped[int | None] = mapped_column(Integer)
    balance_after_kg: Mapped[Decimal | None] = mapped_column(KG)
    movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inventory_movements.id"), unique=True
    )

    batch: Mapped[Batch] = relationship(lazy="joined")
    location: Mapped[WarehouseLocation] = relationship(lazy="joined")


WASTAGE_REASONS = ("SPOILAGE", "PHYSICAL_DAMAGE", "HANDLING_LOSS", "QUALITY_DETERIORATION", "OTHER")


class WastageRecord(UUIDPrimaryKeyMixin, _Doc, Base):
    """Loss of stock from one (batch, location). Same lifecycle as adjustments."""

    __tablename__ = "wastage_records"
    __table_args__ = (
        CheckConstraint(f"status IN {DOC_STATUSES}", name="status_valid"),
        CheckConstraint(
            "reason IN ('SPOILAGE', 'PHYSICAL_DAMAGE', 'HANDLING_LOSS',"
            " 'QUALITY_DETERIORATION', 'OTHER')",
            name="reason_valid",
        ),
        CheckConstraint("crates >= 0 AND kg >= 0 AND (crates > 0 OR kg > 0)", name="qty_positive"),
        CheckConstraint("length(trim(description)) >= 3", name="description_required"),
        CheckConstraint(
            "status NOT IN ('APPROVED', 'APPLIED') OR approved_by IS NOT NULL",
            name="approval_recorded",
        ),
        CheckConstraint(
            "status <> 'APPLIED' OR (movement_id IS NOT NULL AND applied_at IS NOT NULL)",
            name="applied_state",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR rejection_reason IS NOT NULL", name="rejection_reason_required"
        ),
        Index("ix_wastage_records_status", "status"),
        Index("ix_wastage_records_batch_id", "batch_id"),
        Index("ix_wastage_records_warehouse_id", "warehouse_id"),
    )

    wastage_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    crates: Mapped[int] = mapped_column(Integer, nullable=False)
    kg: Mapped[Decimal] = mapped_column(KG, nullable=False)
    reason: Mapped[str] = mapped_column(String(30), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="DRAFT")
    reported_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    submitted_at: Mapped[datetime | None] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _user()
    approved_at: Mapped[datetime | None] = _ts()
    rejected_by: Mapped[uuid.UUID | None] = _user()
    rejected_at: Mapped[datetime | None] = _ts()
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    applied_by: Mapped[uuid.UUID | None] = _user()
    applied_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    balance_before_crates: Mapped[int | None] = mapped_column(Integer)
    balance_before_kg: Mapped[Decimal | None] = mapped_column(KG)
    balance_after_crates: Mapped[int | None] = mapped_column(Integer)
    balance_after_kg: Mapped[Decimal | None] = mapped_column(KG)
    movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inventory_movements.id"), unique=True
    )

    batch: Mapped[Batch] = relationship(lazy="joined")
    location: Mapped[WarehouseLocation] = relationship(lazy="joined")


class StockCount(UUIDPrimaryKeyMixin, _Doc, Base):
    """Physical count session. Never changes stock: approval generates adjustments.

    OPEN → SUBMITTED → APPROVED (adjustments generated);  SUBMITTED → OPEN (returned);
    OPEN / SUBMITTED → CANCELLED.
    """

    __tablename__ = "stock_counts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN', 'SUBMITTED', 'APPROVED', 'CANCELLED')", name="status_valid"
        ),
        CheckConstraint(
            "status <> 'APPROVED' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="review_recorded",
        ),
        Index("ix_stock_counts_warehouse_status", "warehouse_id", "status"),
    )

    count_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    #: Scope: NULL = whole warehouse, else a zone / rack / bin / quarantine area (incl. children).
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id")
    )
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="OPEN")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    submitted_by: Mapped[uuid.UUID | None] = _user()
    submitted_at: Mapped[datetime | None] = _ts()
    reviewed_by: Mapped[uuid.UUID | None] = _user()
    reviewed_at: Mapped[datetime | None] = _ts()
    review_notes: Mapped[str | None] = mapped_column(Text)
    returned_at: Mapped[datetime | None] = _ts()
    return_reason: Mapped[str | None] = mapped_column(Text)
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(Text)

    location: Mapped[WarehouseLocation | None] = relationship(lazy="joined")
    lines: Mapped[list["StockCountLine"]] = relationship(
        lazy="selectin", order_by="StockCountLine.line_no", cascade="all, delete-orphan"
    )


class StockCountLine(UUIDPrimaryKeyMixin, Base):
    """Expected (system) quantity snapshot at session creation vs physically counted values."""

    __tablename__ = "stock_count_lines"
    __table_args__ = (
        CheckConstraint("system_crates >= 0 AND system_kg >= 0", name="system_nonneg"),
        CheckConstraint(
            "(physical_crates IS NULL OR physical_crates >= 0)"
            " AND (physical_kg IS NULL OR physical_kg >= 0)",
            name="physical_nonneg",
        ),
        Index("uq_stock_count_lines_balance", "count_id", "batch_id", "location_id", unique=True),
        Index("uq_stock_count_lines_line", "count_id", "line_no", unique=True),
    )

    count_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("stock_counts.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    system_crates: Mapped[int] = mapped_column(Integer, nullable=False)
    system_kg: Mapped[Decimal] = mapped_column(KG, nullable=False)
    physical_crates: Mapped[int | None] = mapped_column(Integer)
    physical_kg: Mapped[Decimal | None] = mapped_column(KG)
    counted_by: Mapped[uuid.UUID | None] = _user()
    counted_at: Mapped[datetime | None] = _ts()
    notes: Mapped[str | None] = mapped_column(Text)

    batch: Mapped[Batch] = relationship(lazy="joined")
    location: Mapped[WarehouseLocation] = relationship(lazy="joined")
