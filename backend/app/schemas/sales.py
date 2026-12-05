"""Request / response models for sales orders, allocation, picking, dispatch (Phase 5)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.schemas.common import OptText, Ref
from app.schemas.inventory import BalanceRow, Kg, LocationRef, MovementRow
from app.schemas.procurement import GradeRef, ProductRef, UserRef
from app.schemas.stock_ops import BatchBrief


def _strip(v: object) -> object:
    return v.strip() if isinstance(v, str) else v


Reason = Annotated[str, BeforeValidator(_strip), Field(min_length=3, max_length=2000)]
PosCrates = Annotated[int, Field(gt=0, le=1_000_000)]
PosKg = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
Crates = Annotated[int, Field(ge=0, le=1_000_000)]
Short = Annotated[
    str | None,
    BeforeValidator(lambda v: (v.strip() or None) if isinstance(v, str) else v),
    Field(max_length=120),
]

OrderStatus = Literal[
    "DRAFT", "SUBMITTED", "CONFIRMED", "PARTIALLY_RESERVED", "RESERVED", "PICKING",
    "PARTIALLY_DISPATCHED", "DISPATCHED", "CANCELLED",
]  # fmt: skip
ReservationStatus = Literal["ACTIVE", "PARTIALLY_CONSUMED", "CONSUMED", "RELEASED", "CANCELLED"]
AllocationBasis = Literal["BEST_BEFORE", "ESTIMATED_EXPIRY", "RECEIVED_DATE"]
TaskStatus = Literal[
    "PENDING", "ASSIGNED", "IN_PROGRESS", "PARTIALLY_PICKED", "PICKED", "EXCEPTION", "CANCELLED"
]
PickLineStatus = Literal["PENDING", "PARTIALLY_PICKED", "PICKED", "EXCEPTION", "SHORT", "CANCELLED"]
ExceptionType = Literal["SHORTAGE", "DAMAGED", "LOCATION_DISCREPANCY", "WRONG_BATCH"]
Resolution = Literal["RELEASE_SHORTFALL", "REPICK", "ACCEPT_AS_IS"]
DispatchStatus = Literal["DRAFT", "READY", "DISPATCHED", "CANCELLED"]


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason


# ======================================================================== orders


class OrderLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: uuid.UUID
    grade_id: uuid.UUID | None = None
    ordered_crates: PosCrates | None = None
    ordered_kg: PosKg | None = None
    unit_price: Annotated[Decimal | None, Field(ge=0, max_digits=12, decimal_places=2)] = None
    price_unit: Literal["KG", "CRATE"] = "KG"
    notes: OptText = None


class OrderWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: uuid.UUID
    warehouse_id: uuid.UUID
    order_date: date | None = None
    requested_delivery_date: date | None = None
    #: Defaults to the customer's address when omitted.
    delivery_address: OptText = None
    notes: OptText = None
    lines: Annotated[list[OrderLineIn], Field(min_length=1, max_length=100)]


class OrderCreate(OrderWrite):
    submit: bool = False


class OrderUpdate(OrderWrite):
    version: int | None = Field(default=None, ge=1)


class UnitQty(BaseModel):
    crates: int | None
    kg: Decimal | None


class OrderLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    product: ProductRef
    grade: GradeRef | None
    unit_price: Decimal | None
    price_unit: str
    notes: str | None
    #: Every figure is per unit, only for units the line ordered (None = not ordered).
    ordered: UnitQty
    reserved: UnitQty  # still reserved (not yet dispatched or released)
    picked: UnitQty  # picked, not yet dispatched
    dispatched: UnitQty
    shortage: UnitQty  # ordered - (reserved + dispatched-from-reservation), never < 0


class CustomerRef(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class OrderListItem(BaseModel):
    id: uuid.UUID
    order_number: str
    status: OrderStatus
    customer: CustomerRef
    warehouse: Ref
    order_date: date
    requested_delivery_date: date | None
    line_count: int
    ordered_crates: int
    ordered_kg: Decimal
    created_by: UserRef | None
    created_at: datetime


class ReservationOut(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    order_number: str
    order_line_id: uuid.UUID
    line_no: int
    batch: BatchBrief
    warehouse: Ref
    location: LocationRef
    reserved_crates: int
    reserved_kg: Decimal
    consumed_crates: int
    consumed_kg: Decimal
    released_crates: int
    released_kg: Decimal
    remaining_crates: int
    remaining_kg: Decimal
    status: ReservationStatus
    allocation_basis: AllocationBasis
    allocation_date: date
    allocation_rank: int
    #: True when ranked by an estimated expiry that has already passed.
    estimate_passed: bool
    created_by: UserRef | None
    created_at: datetime
    released_at: datetime | None
    released_by: UserRef | None
    release_reason: str | None
    actions: list[str] = []


class TaskBrief(BaseModel):
    id: uuid.UUID
    picking_number: str
    status: TaskStatus
    assigned_to: UserRef | None


class DispatchBrief(BaseModel):
    id: uuid.UUID
    dispatch_number: str
    status: DispatchStatus
    dispatched_at: datetime | None


class OrderOut(OrderListItem):
    delivery_address: str | None
    notes: str | None
    updated_at: datetime
    submitted_by: UserRef | None
    submitted_at: datetime | None
    confirmed_by: UserRef | None
    confirmed_at: datetime | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    short_closed_by: UserRef | None
    short_closed_at: datetime | None
    short_close_reason: str | None
    version: int
    lines: list[OrderLineOut]
    reservations: list[ReservationOut]
    picking_tasks: list[TaskBrief]
    dispatches: list[DispatchBrief]
    actions: list[str]


# ======================================================================== availability & allocation


class AvailabilityRow(BaseModel):
    balance_id: uuid.UUID
    batch: BatchBrief
    warehouse: Ref
    location: LocationRef
    on_hand_crates: int
    on_hand_kg: Decimal
    reserved_crates: int
    reserved_kg: Decimal
    available_crates: int
    available_kg: Decimal
    allocation_basis: AllocationBasis
    allocation_date: date
    #: FEFO/FIFO position among eligible rows (None = excluded).
    rank: int | None
    eligible: bool
    excluded_reason: str | None
    estimate_passed: bool
    received_date: date
    supplier_best_before: date | None
    estimated_expiry_date: date | None


class AvailabilityTotals(BaseModel):
    """Separate buckets; never added together."""

    physical_crates: int  # saleable bins, on hand (incl. reserved and expired)
    physical_kg: Decimal
    reserved_crates: int
    reserved_kg: Decimal
    available_crates: int  # eligible for allocation now
    available_kg: Decimal
    expired_crates: int  # actual best-before passed: never allocated
    expired_kg: Decimal
    quarantine_crates: int
    quarantine_kg: Decimal
    in_transit_crates: int
    in_transit_kg: Decimal
    pending_putaway_crates: int
    pending_putaway_kg: Decimal


class Availability(BaseModel):
    product: ProductRef
    grade: GradeRef | None
    warehouse: Ref
    business_date: date
    totals: AvailabilityTotals
    rows: list[AvailabilityRow]


class PlannedPiece(BaseModel):
    batch: BatchBrief
    location: LocationRef
    crates: int
    kg: Decimal
    allocation_basis: AllocationBasis
    allocation_date: date
    rank: int
    estimate_passed: bool
    reservation_id: uuid.UUID | None = None


class LineAllocation(BaseModel):
    order_line_id: uuid.UUID
    line_no: int
    product: ProductRef
    grade: GradeRef | None
    wanted: UnitQty
    allocated: UnitQty
    shortage: UnitQty
    pieces: list[PlannedPiece]
    message: str | None


class AllocationResult(BaseModel):
    order_id: uuid.UUID
    order_number: str
    #: preview = plan only (nothing reserved); allocate = reserved now.
    mode: Literal["preview", "allocate"]
    lines: list[LineAllocation]
    fully_allocated: bool
    order_status: OrderStatus


# ======================================================================== picking


class PickLineOut(BaseModel):
    id: uuid.UUID
    sequence: int
    order_line_id: uuid.UUID
    line_no: int
    reservation_id: uuid.UUID
    batch: BatchBrief
    location: LocationRef
    to_pick_crates: int | None
    to_pick_kg: Decimal | None
    picked_crates: int
    picked_kg: Decimal
    dispatched_crates: int
    dispatched_kg: Decimal
    status: PickLineStatus
    scanned: bool
    scanned_at: datetime | None
    scanned_by: UserRef | None
    picked_at: datetime | None
    picked_by: UserRef | None
    open_exceptions: int


class ExceptionOut(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    picking_number: str
    order_number: str
    task_line_id: uuid.UUID
    batch_code: str
    location: LocationRef
    exception_type: ExceptionType
    crates: int | None
    kg: Decimal | None
    scanned_code: str | None
    notes: str
    status: Literal["OPEN", "RESOLVED"]
    reported_by: UserRef | None
    reported_at: datetime
    resolution: Resolution | None
    resolution_notes: str | None
    resolved_by: UserRef | None
    resolved_at: datetime | None
    actions: list[str] = []


class TaskOut(BaseModel):
    id: uuid.UUID
    picking_number: str
    status: TaskStatus
    order_id: uuid.UUID
    order_number: str
    customer: CustomerRef
    warehouse: Ref
    assigned_to: UserRef | None
    assigned_by: UserRef | None
    assigned_at: datetime | None
    started_at: datetime | None
    completed_by: UserRef | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    line_count: int
    lines_done: int
    open_exceptions: int
    version: int
    lines: list[PickLineOut] = []
    exceptions: list[ExceptionOut] = []
    actions: list[str] = []


class AssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: uuid.UUID


class ScanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, Field(min_length=1, max_length=200)]


class ScanResult(BaseModel):
    matched: bool
    scanned_code: str
    expected_code: str
    message: str
    line: PickLineOut


class PickIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Total actually picked for the line (replaces earlier entries).
    picked_crates: Crates = 0
    picked_kg: Kg = Decimal("0")


class ExceptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exception_type: ExceptionType
    crates: Crates | None = None
    kg: Kg | None = None
    scanned_code: Annotated[str | None, Field(max_length=200)] = None
    notes: Reason


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resolution: Resolution
    notes: Reason


class PickerOption(BaseModel):
    id: uuid.UUID
    full_name: str
    email: str


# ======================================================================== dispatch


class DispatchLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picking_line_id: uuid.UUID
    crates: Crates = 0
    kg: Kg = Decimal("0")


class DispatchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: uuid.UUID
    #: Omit to dispatch everything picked and not yet dispatched.
    lines: Annotated[list[DispatchLineIn] | None, Field(max_length=200)] = None
    vehicle_no: Short = None
    driver_name: Short = None
    driver_phone: Short = None
    reference: Short = None
    notes: OptText = None


class DispatchLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    order_line_id: uuid.UUID
    order_line_no: int
    picking_line_id: uuid.UUID
    reservation_id: uuid.UUID
    batch: BatchBrief
    location: LocationRef
    picked_crates: int
    picked_kg: Decimal
    crates: int
    kg: Decimal
    movement_id: uuid.UUID | None


class DispatchOut(BaseModel):
    id: uuid.UUID
    dispatch_number: str
    status: DispatchStatus
    order_id: uuid.UUID
    order_number: str
    customer: CustomerRef
    warehouse: Ref
    vehicle_no: str | None
    driver_name: str | None
    driver_phone: str | None
    reference: str | None
    notes: str | None
    created_by: UserRef | None
    created_at: datetime
    ready_by: UserRef | None
    ready_at: datetime | None
    dispatched_by: UserRef | None
    dispatched_at: datetime | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    total_crates: int
    total_kg: Decimal
    version: int
    lines: list[DispatchLineOut] = []
    movements: list[MovementRow] = []
    actions: list[str] = []


class Dispatchable(BaseModel):
    """A picked line that still has quantity to dispatch."""

    picking_line_id: uuid.UUID
    picking_number: str
    order_line_id: uuid.UUID
    order_line_no: int
    batch: BatchBrief
    location: LocationRef
    picked_crates: int
    picked_kg: Decimal
    dispatched_crates: int
    dispatched_kg: Decimal
    in_open_dispatch_crates: int
    in_open_dispatch_kg: Decimal
    remaining_crates: int
    remaining_kg: Decimal


# ======================================================================== traceability


class TraceRow(BaseModel):
    """One dispatched batch quantity, linked back to its source and forward to the customer."""

    dispatch_line_id: uuid.UUID
    dispatch_id: uuid.UUID
    dispatch_number: str
    dispatched_at: datetime
    customer: CustomerRef
    order_id: uuid.UUID
    order_number: str
    batch: BatchBrief
    warehouse: Ref
    location: LocationRef
    crates: int
    kg: Decimal
    supplier: Ref
    po_number: str
    grn_id: uuid.UUID
    grn_number: str
    inspection_number: str
    received_date: date


class TraceSource(BaseModel):
    supplier: Ref
    po_id: uuid.UUID
    po_number: str
    grn_id: uuid.UUID
    grn_number: str
    received_at: datetime
    inspection_id: uuid.UUID
    inspection_number: str
    inspected_at: datetime
    received_warehouse: Ref
    initial_crates: int | None
    initial_kg: Decimal | None


class BatchTrace(BaseModel):
    batch: BatchBrief
    source: TraceSource
    #: Where the stock is now (non-zero balances).
    on_hand: list[BalanceRow]
    movements: list[MovementRow]
    dispatches: list[TraceRow]
    dispatched_crates: int
    dispatched_kg: Decimal
