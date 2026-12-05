"""Sales orders, stock reservations, picking and dispatch (Phase 5).

Workflow records only. Reservation amounts on `inventory_balances.reserved_*` and the
DISPATCH ledger rows are written exclusively by InventoryService.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin, fk
from app.models.master import Customer, Product, ProductGrade
from app.models.quality import Batch
from app.models.warehouse import WarehouseLocation

KG = Numeric(12, 3)
PRICE = Numeric(12, 2)

ORDER_STATUSES = (
    "DRAFT",
    "SUBMITTED",
    "CONFIRMED",
    "PARTIALLY_RESERVED",
    "RESERVED",
    "PICKING",
    "PARTIALLY_DISPATCHED",
    "DISPATCHED",
    "CANCELLED",
)


def _ts() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True))


def _user() -> Mapped[uuid.UUID | None]:
    return mapped_column(UUID(as_uuid=True), fk("users.id"))


def _sql_in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


class _Stamped:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)


class SalesOrder(UUIDPrimaryKeyMixin, _Stamped, Base):
    __tablename__ = "sales_orders"
    __table_args__ = (
        CheckConstraint(f"status IN {_sql_in(ORDER_STATUSES)}", name="status_valid"),
        CheckConstraint(
            "requested_delivery_date IS NULL OR requested_delivery_date >= order_date",
            name="delivery_after_order",
        ),
        CheckConstraint(
            "status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)",
            name="cancel_recorded",
        ),
        CheckConstraint(
            "status NOT IN ('CONFIRMED', 'PARTIALLY_RESERVED', 'RESERVED', 'PICKING',"
            " 'PARTIALLY_DISPATCHED', 'DISPATCHED') OR confirmed_by IS NOT NULL",
            name="confirmation_recorded",
        ),
        Index("ix_sales_orders_status", "status"),
        Index("ix_sales_orders_customer", "customer_id"),
        Index("ix_sales_orders_warehouse", "warehouse_id"),
    )

    order_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("customers.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    requested_delivery_date: Mapped[date | None] = mapped_column(Date)
    delivery_address: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="DRAFT")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    updated_by: Mapped[uuid.UUID | None] = _user()
    submitted_by: Mapped[uuid.UUID | None] = _user()
    submitted_at: Mapped[datetime | None] = _ts()
    confirmed_by: Mapped[uuid.UUID | None] = _user()
    confirmed_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    #: Partially dispatched orders closed without the remainder (reason required).
    short_closed_by: Mapped[uuid.UUID | None] = _user()
    short_closed_at: Mapped[datetime | None] = _ts()
    short_close_reason: Mapped[str | None] = mapped_column(Text)

    customer: Mapped[Customer] = relationship(lazy="joined")
    lines: Mapped[list["SalesOrderLine"]] = relationship(
        lazy="selectin", order_by="SalesOrderLine.line_no", cascade="all, delete-orphan"
    )


class SalesOrderLine(UUIDPrimaryKeyMixin, Base):
    """Customer-requested quantities. Never changed after submission."""

    __tablename__ = "sales_order_lines"
    __table_args__ = (
        CheckConstraint("line_no > 0", name="line_no_positive"),
        CheckConstraint(
            "(ordered_crates IS NULL OR ordered_crates > 0)"
            " AND (ordered_kg IS NULL OR ordered_kg > 0)",
            name="qty_positive",
        ),
        CheckConstraint("ordered_crates IS NOT NULL OR ordered_kg IS NOT NULL", name="qty_present"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="price_nonneg"),
        CheckConstraint("price_unit IN ('KG', 'CRATE')", name="price_unit_valid"),
        Index("uq_sales_order_lines_line", "order_id", "line_no", unique=True),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_orders.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    #: NULL = any saleable grade.
    grade_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("product_grades.id"))
    ordered_crates: Mapped[int | None] = mapped_column(Integer)
    ordered_kg: Mapped[Decimal | None] = mapped_column(KG)
    unit_price: Mapped[Decimal | None] = mapped_column(PRICE)
    price_unit: Mapped[str] = mapped_column(String(5), nullable=False, server_default="KG")
    notes: Mapped[str | None] = mapped_column(Text)

    product: Mapped[Product] = relationship(lazy="joined")
    grade: Mapped[ProductGrade | None] = relationship(lazy="joined")


RESERVATION_STATUSES = ("ACTIVE", "PARTIALLY_CONSUMED", "CONSUMED", "RELEASED", "CANCELLED")


class StockReservation(UUIDPrimaryKeyMixin, Base):
    """Stock set aside on one (batch, location) for one order line. Never moves stock."""

    __tablename__ = "stock_reservations"
    __table_args__ = (
        CheckConstraint(f"status IN {_sql_in(RESERVATION_STATUSES)}", name="status_valid"),
        CheckConstraint(
            "allocation_basis IN ('BEST_BEFORE', 'ESTIMATED_EXPIRY', 'RECEIVED_DATE')",
            name="basis_valid",
        ),
        CheckConstraint("reserved_crates >= 0 AND reserved_kg >= 0", name="reserved_nonneg"),
        CheckConstraint("reserved_crates > 0 OR reserved_kg > 0", name="reserves_something"),
        CheckConstraint(
            "consumed_crates >= 0 AND consumed_kg >= 0"
            " AND released_crates >= 0 AND released_kg >= 0",
            name="usage_nonneg",
        ),
        CheckConstraint(
            "consumed_crates + released_crates <= reserved_crates"
            " AND consumed_kg + released_kg <= reserved_kg",
            name="usage_within_reserved",
        ),
        Index("ix_stock_reservations_order", "order_id"),
        Index("ix_stock_reservations_line", "order_line_id"),
        Index("ix_stock_reservations_balance", "batch_id", "location_id"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_orders.id"), nullable=False
    )
    order_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_order_lines.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    reserved_crates: Mapped[int] = mapped_column(Integer, nullable=False)
    reserved_kg: Mapped[Decimal] = mapped_column(KG, nullable=False)
    consumed_crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    consumed_kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    released_crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    released_kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    #: Which date ranked this batch (FEFO) or FIFO fallback, and its value.
    allocation_basis: Mapped[str] = mapped_column(String(20), nullable=False)
    allocation_date: Mapped[date] = mapped_column(Date, nullable=False)
    allocation_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    released_at: Mapped[datetime | None] = _ts()
    released_by: Mapped[uuid.UUID | None] = _user()
    release_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    batch: Mapped[Batch] = relationship(lazy="joined")
    location: Mapped[WarehouseLocation] = relationship(lazy="joined")


PICK_TASK_STATUSES = (
    "PENDING",
    "ASSIGNED",
    "IN_PROGRESS",
    "PARTIALLY_PICKED",
    "PICKED",
    "EXCEPTION",
    "CANCELLED",
)


class PickingTask(UUIDPrimaryKeyMixin, _Stamped, Base):
    __tablename__ = "picking_tasks"
    __table_args__ = (
        CheckConstraint(f"status IN {_sql_in(PICK_TASK_STATUSES)}", name="status_valid"),
        CheckConstraint(
            "status NOT IN ('ASSIGNED', 'IN_PROGRESS') OR assigned_to IS NOT NULL",
            name="assignee_present",
        ),
        Index("ix_picking_tasks_order", "order_id"),
        Index("ix_picking_tasks_warehouse_status", "warehouse_id", "status"),
        Index("ix_picking_tasks_assignee", "assigned_to"),
    )

    picking_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_orders.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    assigned_to: Mapped[uuid.UUID | None] = _user()
    assigned_by: Mapped[uuid.UUID | None] = _user()
    assigned_at: Mapped[datetime | None] = _ts()
    started_at: Mapped[datetime | None] = _ts()
    completed_by: Mapped[uuid.UUID | None] = _user()
    completed_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )

    lines: Mapped[list["PickingTaskLine"]] = relationship(
        lazy="selectin", order_by="PickingTaskLine.sequence"
    )


PICK_LINE_STATUSES = ("PENDING", "PARTIALLY_PICKED", "PICKED", "EXCEPTION", "SHORT", "CANCELLED")


class PickingTaskLine(UUIDPrimaryKeyMixin, Base):
    """One reservation to pick. `to_pick_*` NULL = unit not reserved (measured only)."""

    __tablename__ = "picking_task_lines"
    __table_args__ = (
        CheckConstraint(f"status IN {_sql_in(PICK_LINE_STATUSES)}", name="status_valid"),
        CheckConstraint(
            "(to_pick_crates IS NULL OR to_pick_crates >= 0)"
            " AND (to_pick_kg IS NULL OR to_pick_kg >= 0)",
            name="to_pick_nonneg",
        ),
        CheckConstraint("picked_crates >= 0 AND picked_kg >= 0", name="picked_nonneg"),
        CheckConstraint(
            "(to_pick_crates IS NULL OR picked_crates <= to_pick_crates)"
            " AND (to_pick_kg IS NULL OR picked_kg <= to_pick_kg)",
            name="no_over_pick",
        ),
        CheckConstraint(
            "dispatched_crates >= 0 AND dispatched_kg >= 0"
            " AND dispatched_crates <= picked_crates AND dispatched_kg <= picked_kg",
            name="dispatch_within_picked",
        ),
        Index("ix_picking_task_lines_task", "task_id"),
        Index("ix_picking_task_lines_reservation", "reservation_id"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("picking_tasks.id"), nullable=False
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("stock_reservations.id"), nullable=False
    )
    order_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_order_lines.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    to_pick_crates: Mapped[int | None] = mapped_column(Integer)
    to_pick_kg: Mapped[Decimal | None] = mapped_column(KG)
    picked_crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    picked_kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    dispatched_crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    dispatched_kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    scanned_code: Mapped[str | None] = mapped_column(String(64))
    scanned_at: Mapped[datetime | None] = _ts()
    scanned_by: Mapped[uuid.UUID | None] = _user()
    picked_at: Mapped[datetime | None] = _ts()
    picked_by: Mapped[uuid.UUID | None] = _user()

    batch: Mapped[Batch] = relationship(lazy="joined")
    location: Mapped[WarehouseLocation] = relationship(lazy="joined")


class PickingException(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "picking_exceptions"
    __table_args__ = (
        CheckConstraint(
            "exception_type IN ('SHORTAGE', 'DAMAGED', 'LOCATION_DISCREPANCY', 'WRONG_BATCH')",
            name="type_valid",
        ),
        CheckConstraint("status IN ('OPEN', 'RESOLVED')", name="status_valid"),
        CheckConstraint(
            "resolution IS NULL OR resolution IN ('RELEASE_SHORTFALL', 'REPICK', 'ACCEPT_AS_IS')",
            name="resolution_valid",
        ),
        CheckConstraint(
            "status <> 'RESOLVED' OR (resolution IS NOT NULL AND resolved_by IS NOT NULL)",
            name="resolution_recorded",
        ),
        CheckConstraint(
            "(crates IS NULL OR crates >= 0) AND (kg IS NULL OR kg >= 0)", name="qty_nonneg"
        ),
        CheckConstraint("length(trim(notes)) >= 3", name="notes_required"),
        Index("ix_picking_exceptions_line", "task_line_id"),
        Index("ix_picking_exceptions_status", "status"),
    )

    task_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("picking_task_lines.id"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("picking_tasks.id"), nullable=False
    )
    exception_type: Mapped[str] = mapped_column(String(24), nullable=False)
    crates: Mapped[int | None] = mapped_column(Integer)
    kg: Mapped[Decimal | None] = mapped_column(KG)
    scanned_code: Mapped[str | None] = mapped_column(String(64))
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="OPEN")
    reported_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolution: Mapped[str | None] = mapped_column(String(20))
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[uuid.UUID | None] = _user()
    resolved_at: Mapped[datetime | None] = _ts()


class Dispatch(UUIDPrimaryKeyMixin, _Stamped, Base):
    __tablename__ = "dispatches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT', 'READY', 'DISPATCHED', 'CANCELLED')", name="status_valid"
        ),
        CheckConstraint(
            "status <> 'DISPATCHED' OR (dispatched_at IS NOT NULL AND dispatched_by IS NOT NULL)",
            name="dispatch_recorded",
        ),
        Index("ix_dispatches_order", "order_id"),
        Index("ix_dispatches_customer", "customer_id"),
        Index("ix_dispatches_warehouse_status", "warehouse_id", "status"),
    )

    dispatch_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_orders.id"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("customers.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="DRAFT")
    vehicle_no: Mapped[str | None] = mapped_column(String(40))
    driver_name: Mapped[str | None] = mapped_column(String(120))
    driver_phone: Mapped[str | None] = mapped_column(String(40))
    reference: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    ready_at: Mapped[datetime | None] = _ts()
    ready_by: Mapped[uuid.UUID | None] = _user()
    dispatched_at: Mapped[datetime | None] = _ts()
    dispatched_by: Mapped[uuid.UUID | None] = _user()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _user()
    cancel_reason: Mapped[str | None] = mapped_column(Text)

    customer: Mapped[Customer] = relationship(lazy="joined")
    lines: Mapped[list["DispatchLine"]] = relationship(
        lazy="selectin", order_by="DispatchLine.line_no", cascade="all, delete-orphan"
    )


class DispatchLine(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "dispatch_lines"
    __table_args__ = (
        CheckConstraint("crates >= 0 AND kg >= 0 AND (crates > 0 OR kg > 0)", name="qty_positive"),
        Index("uq_dispatch_lines_line", "dispatch_id", "line_no", unique=True),
        Index("ix_dispatch_lines_batch", "batch_id"),
        Index("ix_dispatch_lines_picking_line", "picking_line_id"),
    )

    dispatch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("dispatches.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    order_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("sales_order_lines.id"), nullable=False
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("stock_reservations.id"), nullable=False
    )
    picking_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("picking_task_lines.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    crates: Mapped[int] = mapped_column(Integer, nullable=False)
    kg: Mapped[Decimal] = mapped_column(KG, nullable=False)
    movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inventory_movements.id"), unique=True
    )

    batch: Mapped[Batch] = relationship(lazy="joined")
    location: Mapped[WarehouseLocation] = relationship(lazy="joined")
