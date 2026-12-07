"""Quality inspection and batches (Phase 3)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import DB_SCHEMA
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, fk

if TYPE_CHECKING:
    from app.models.master import Product, ProductGrade, Supplier
    from app.models.procurement import GoodsReceipt, GoodsReceiptItem
    from app.models.warehouse import Warehouse

KG = Numeric(12, 3)
INSPECTION_STATUSES = ("DRAFT", "COMPLETED", "CANCELLED")
BATCH_STATUSES = ("PENDING_PUTAWAY", "PARTIALLY_PUT_AWAY", "PUT_AWAY")


class QualityInspection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Inspection of (part of) one verified GRN line.

    A GRN line may be inspected in several partial inspections. Quantities classified by
    COMPLETED inspections may never exceed what was received (crates and kg independently).
    The FINAL inspection closes the line: any remaining difference between received and
    classified quantities is recorded explicitly as `unaccounted_*` with a reason
    (e.g. sorting loss, scale variance) instead of being silently discarded.
    """

    __tablename__ = "quality_inspections"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'COMPLETED', 'CANCELLED')", name="status_valid"),
        CheckConstraint(
            "status <> 'COMPLETED' OR (completed_at IS NOT NULL AND completed_by IS NOT NULL)",
            name="completion_recorded",
        ),
        CheckConstraint(
            "status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)",
            name="cancellation_recorded",
        ),
        CheckConstraint(
            "(unaccounted_crates IS NULL OR unaccounted_crates >= 0)"
            " AND (unaccounted_kg IS NULL OR unaccounted_kg >= 0)",
            name="unaccounted_nonneg",
        ),
        CheckConstraint(
            "is_final OR (unaccounted_crates IS NULL AND unaccounted_kg IS NULL)",
            name="unaccounted_only_when_final",
        ),
        CheckConstraint(
            "COALESCE(unaccounted_crates, 0) = 0 AND COALESCE(unaccounted_kg, 0) = 0"
            " OR variance_reason IS NOT NULL",
            name="variance_reason_required",
        ),
        ForeignKeyConstraint(
            ["grn_item_id", "grn_id", "product_id"],
            [
                f"{DB_SCHEMA}.goods_receipt_items.id",
                f"{DB_SCHEMA}.goods_receipt_items.grn_id",
                f"{DB_SCHEMA}.goods_receipt_items.product_id",
            ],
            name="fk_quality_inspections_grn_item",
            ondelete="RESTRICT",
        ),
        # Only one COMPLETED final inspection may close a GRN line.
        Index(
            "uq_quality_inspections_final_per_line",
            "grn_item_id",
            unique=True,
            postgresql_where="is_final AND status = 'COMPLETED'",
        ),
        Index("ix_quality_inspections_grn_item_id", "grn_item_id"),
        Index("ix_quality_inspections_status", "status"),
        Index("ix_quality_inspections_warehouse_id", "warehouse_id"),
    )

    inspection_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    grn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    grn_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="DRAFT")
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    inspector_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    observations: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    #: Actual dates supplied by the supplier / on the packaging (not estimates).
    harvest_date: Mapped[date | None] = mapped_column(Date)
    supplier_best_before: Mapped[date | None] = mapped_column(Date)
    is_final: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    unaccounted_crates: Mapped[int | None] = mapped_column(Integer)
    unaccounted_kg: Mapped[Decimal | None] = mapped_column(KG)
    variance_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    grn_item: Mapped["GoodsReceiptItem"] = relationship(
        lazy="joined",
        foreign_keys=[grn_item_id],
        primaryjoin="QualityInspection.grn_item_id == GoodsReceiptItem.id",
    )
    receipt: Mapped["GoodsReceipt"] = relationship(
        lazy="joined",
        foreign_keys=[grn_id],
        primaryjoin="QualityInspection.grn_id == GoodsReceipt.id",
    )
    product: Mapped["Product"] = relationship(lazy="joined", foreign_keys=[product_id])
    supplier: Mapped["Supplier"] = relationship(lazy="joined", foreign_keys=[supplier_id])
    warehouse: Mapped["Warehouse"] = relationship(lazy="joined", foreign_keys=[warehouse_id])
    results: Mapped[list["InspectionResult"]] = relationship(
        back_populates="inspection",
        lazy="selectin",
        order_by="InspectionResult.line_no",
        cascade="all, delete-orphan",
    )


class InspectionResult(UUIDPrimaryKeyMixin, Base):
    """One grade's share of an inspection. Crates and kg are measured independently."""

    __tablename__ = "inspection_results"
    __table_args__ = (
        CheckConstraint("line_no > 0", name="line_no_positive"),
        CheckConstraint("crates IS NULL OR crates >= 0", name="crates_nonneg"),
        CheckConstraint("kg IS NULL OR kg >= 0", name="kg_nonneg"),
        CheckConstraint(
            "COALESCE(crates, 0) > 0 OR COALESCE(kg, 0) > 0", name="classifies_something"
        ),
        CheckConstraint(
            "NOT is_rejection OR rejection_reason IS NOT NULL", name="rejection_reason_required"
        ),
        UniqueConstraint("inspection_id", "grade_id", name="uq_inspection_results_grade"),
        UniqueConstraint("inspection_id", "line_no", name="uq_inspection_results_line"),
    )

    inspection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("quality_inspections.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    grade_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("product_grades.id"), nullable=False
    )
    #: Snapshot of the grade's rejection flag when the result was recorded.
    is_rejection: Mapped[bool] = mapped_column(Boolean, nullable=False)
    crates: Mapped[int | None] = mapped_column(Integer)
    kg: Mapped[Decimal | None] = mapped_column(KG)
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    inspection: Mapped[QualityInspection] = relationship(back_populates="results")
    grade: Mapped["ProductGrade"] = relationship(lazy="joined")


class Batch(UUIDPrimaryKeyMixin, Base):
    """A traceable lot created from ONE inspection result (one grade of one inspection).

    Accepted grades create normal batches; rejection grades create QUARANTINE batches
    (`is_quarantine`), which can only ever be placed in quarantine locations (DB-enforced via
    inventory_balances). `unassigned_*` = accepted quantity not yet put away: it is NOT stock
    and is changed only by InventoryService after creation.

    Dates: `supplier_best_before` / `harvest_date` are ACTUAL supplied dates;
    `estimated_expiry_date` is CALCULATED from configured shelf-life rules (an estimate).
    """

    __tablename__ = "batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_PUTAWAY', 'PARTIALLY_PUT_AWAY', 'PUT_AWAY')", name="status_valid"
        ),
        CheckConstraint(
            "initial_crates IS NULL OR initial_crates >= 0", name="initial_crates_nonneg"
        ),
        CheckConstraint("initial_kg IS NULL OR initial_kg >= 0", name="initial_kg_nonneg"),
        CheckConstraint(
            "unassigned_crates >= 0 AND unassigned_crates <= COALESCE(initial_crates, 0)",
            name="unassigned_crates_range",
        ),
        CheckConstraint(
            "unassigned_kg >= 0 AND unassigned_kg <= COALESCE(initial_kg, 0)",
            name="unassigned_kg_range",
        ),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_nonneg"),
        CheckConstraint("batch_code ~ '^[A-Z0-9][A-Z0-9_-]{3,47}$'", name="batch_code_format"),
        # Referenced by inventory_balances so a balance always carries the batch's quarantine flag.
        UniqueConstraint("id", "is_quarantine", name="uq_batches_quarantine_ref"),
        Index("ix_batches_product_grade", "product_id", "grade_id"),
        Index("ix_batches_warehouse_status", "warehouse_id", "status"),
        Index("ix_batches_grn_id", "grn_id"),
        Index("ix_batches_supplier_id", "supplier_id"),
    )

    batch_code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    # grade / PO / GRN / inspection links are set for batches created through the receiving and
    # quality workflow, and NULL for batches created directly by Stock In (migration 0009).
    grade_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("product_grades.id"))
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    #: Receiving warehouse. Stock may later be transferred elsewhere (see inventory_balances).
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    po_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("purchase_orders.id"))
    po_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("purchase_order_items.id")
    )
    grn_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("goods_receipts.id"))
    grn_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("goods_receipt_items.id")
    )
    inspection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("quality_inspections.id")
    )
    #: UNIQUE: one batch per inspection result, so re-submitting cannot create duplicates.
    inspection_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inspection_results.id"), unique=True
    )
    #: Purchase price per unit (simplified stock system; NULL for workflow batches).
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    is_quarantine: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="PENDING_PUTAWAY"
    )
    initial_crates: Mapped[int | None] = mapped_column(Integer)
    initial_kg: Mapped[Decimal | None] = mapped_column(KG)
    unassigned_crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    unassigned_kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Business date (Asia/Karachi) of receipt; basis for the estimated expiry.
    received_date: Mapped[date] = mapped_column(Date, nullable=False)
    harvest_date: Mapped[date | None] = mapped_column(Date)
    supplier_best_before: Mapped[date | None] = mapped_column(Date)
    estimated_expiry_date: Mapped[date | None] = mapped_column(Date)
    shelf_life_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("shelf_life_rules.id")
    )
    shelf_life_value: Mapped[int | None] = mapped_column(Integer)
    shelf_life_unit: Mapped[str | None] = mapped_column(String(10))
    #: Device that created the batch offline (device-prefixed batch code, ADR-002).
    origin_device_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("devices.id"))
    created_offline: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    product: Mapped["Product"] = relationship(lazy="joined")
    grade: Mapped["ProductGrade"] = relationship(lazy="joined")
    supplier: Mapped["Supplier"] = relationship(lazy="joined")
    warehouse: Mapped["Warehouse"] = relationship(lazy="joined")
