"""Offline devices, synchronization and the offline data bundle (Phase 7)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.inventory import PutawayLineIn
from app.schemas.procurement import GRNCreate, POOut, UserRef
from app.schemas.quality import InspectionCreate, PendingLine
from app.schemas.sales import Dispatchable, DispatchCreate, ExceptionIn, TaskOut

OpType = Literal[
    "grn.record",
    "inspection.record",
    "putaway.record",
    "picking.scan",
    "picking.pick",
    "picking.exception",
    "dispatch.record",
]
SyncStatus = Literal["ACCEPTED", "REJECTED", "CONFLICT", "BLOCKED"]
ReviewStatus = Literal["OPEN", "RESOLVED", "DISMISSED"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ======================================================================== devices


class DeviceRegister(_In):
    name: Annotated[str, Field(min_length=2, max_length=120)]


class DeviceUpdate(_In):
    name: Annotated[str, Field(min_length=2, max_length=120)] | None = None
    is_active: bool | None = None
    version: Annotated[int, Field(ge=1)]


class DeviceOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool
    registered_by: UserRef | None
    registered_at: datetime
    last_seen_at: datetime | None
    last_sync_at: datetime | None
    last_batch_seq: int
    deactivated_at: datetime | None
    version: int


# ======================================================================== operation payloads


class GrnRecordIn(_In):
    """Receiving captured offline: becomes a DRAFT (optionally SUBMITTED) GRN, never VERIFIED."""

    grn: GRNCreate
    submit: bool = False


class InspectionRecordIn(_In):
    """QC captured offline on a VERIFIED GRN line; completion creates device-coded batches."""

    inspection: InspectionCreate
    #: One device-issued batch code per result line, in the same order.
    batch_codes: Annotated[list[str], Field(min_length=1, max_length=20)]


class PutawayRecordIn(_In):
    batch_id: uuid.UUID | None = None
    #: Lets a putaway reference a batch created by an earlier offline inspection.
    batch_code: Annotated[str, Field(max_length=48)] | None = None
    lines: Annotated[list[PutawayLineIn], Field(min_length=1, max_length=50)]
    notes: Annotated[str, Field(max_length=2000)] | None = None


class PickingScanIn(_In):
    task_id: uuid.UUID
    line_id: uuid.UUID
    code: Annotated[str, Field(min_length=1, max_length=200)]


class PickingPickIn(_In):
    task_id: uuid.UUID
    line_id: uuid.UUID
    picked_crates: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    picked_kg: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=3)] = Decimal("0")


class PickingExceptionIn(_In):
    task_id: uuid.UUID
    line_id: uuid.UUID
    exception: ExceptionIn


class DispatchRecordIn(_In):
    dispatch: DispatchCreate


# ======================================================================== push


class OperationIn(_In):
    #: Client-generated transaction UUID; also the Idempotency-Key of the replayed write.
    id: uuid.UUID
    op_type: OpType
    payload: dict[str, Any]
    depends_on: Annotated[list[uuid.UUID], Field(max_length=20)] = []
    client_created_at: datetime


class PushIn(_In):
    device_id: uuid.UUID
    operations: Annotated[list[OperationIn], Field(min_length=1, max_length=50)]


class OperationResult(BaseModel):
    id: uuid.UUID
    op_type: str
    status: SyncStatus
    #: True when this transaction had already been processed (nothing was executed again).
    replayed: bool
    http_status: int
    error_code: str | None
    message: str | None
    conflict_type: str | None
    entity_type: str | None
    entity_id: uuid.UUID | None
    result: Any
    processed_at: datetime


class PushOut(BaseModel):
    device: DeviceOut
    results: list[OperationResult]
    server_time: datetime


# ======================================================================== history & review


class DeviceRef(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class OperationOut(BaseModel):
    id: uuid.UUID
    op_type: str
    status: SyncStatus
    device: DeviceRef
    user: UserRef | None
    warehouse_id: uuid.UUID | None
    payload: dict[str, Any]
    depends_on: list[uuid.UUID]
    client_created_at: datetime
    received_at: datetime
    processed_at: datetime
    attempts: int
    http_status: int
    error_code: str | None
    message: str | None
    conflict_type: str | None
    entity_type: str | None
    entity_id: uuid.UUID | None
    result: Any
    review_status: ReviewStatus | None
    reviewed_by: UserRef | None
    reviewed_at: datetime | None
    review_notes: str | None
    version: int
    actions: list[str]


class ReviewIn(_In):
    decision: Literal["RESOLVED", "DISMISSED"]
    notes: Annotated[str, Field(min_length=3, max_length=2000)]
    version: Annotated[int, Field(ge=1)]


class SyncStatusOut(BaseModel):
    server_time: datetime
    device: DeviceOut | None
    counts: dict[str, int]
    open_conflicts: int
    last_accepted_at: datetime | None


# ======================================================================== pull bundle


class OffProduct(BaseModel):
    id: uuid.UUID
    sku: str
    name: str
    track_crates: bool
    track_weight: bool
    is_active: bool


class OffGrade(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_rejection: bool
    is_active: bool


class OffWarehouse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class OffLocation(BaseModel):
    id: uuid.UUID
    warehouse_id: uuid.UUID
    parent_id: uuid.UUID | None
    location_type: str
    code: str
    full_code: str
    is_active: bool


class OffBatch(BaseModel):
    id: uuid.UUID
    batch_code: str
    product_id: uuid.UUID
    grade_id: uuid.UUID
    warehouse_id: uuid.UUID
    status: str
    is_quarantine: bool
    unassigned_crates: int
    unassigned_kg: Decimal
    received_date: date
    supplier_best_before: date | None
    estimated_expiry_date: date | None
    created_offline: bool


class OffBalance(BaseModel):
    batch_id: uuid.UUID
    location_id: uuid.UUID
    warehouse_id: uuid.UUID
    crates: int
    kg: Decimal
    reserved_crates: int
    reserved_kg: Decimal


class OffDispatchable(BaseModel):
    order_id: uuid.UUID
    order_number: str
    customer: str
    warehouse_id: uuid.UUID
    lines: list[Dispatchable]


class PullOut(BaseModel):
    """Read-only snapshot of what this user may work on offline. Stock figures are the server's
    balances at `server_time` and are stale as soon as they are downloaded."""

    server_time: datetime
    user_id: uuid.UUID
    warehouse_id: uuid.UUID | None
    products: list[OffProduct]
    grades: list[OffGrade]
    warehouses: list[OffWarehouse]
    locations: list[OffLocation]
    batches: list[OffBatch]
    balances: list[OffBalance]
    purchase_orders: list[POOut]
    inspection_lines: list[PendingLine]
    picking_tasks: list[TaskOut]
    dispatchable: list[OffDispatchable]
    truncated: list[str]
