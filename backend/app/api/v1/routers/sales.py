"""Sales orders, availability, allocation, reservations, picking, dispatch and forward
traceability (Phase 5). Every write takes an `Idempotency-Key`; stock changes go through
InventoryService only."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.sales import (
    AllocationResult,
    AssignIn,
    Availability,
    BatchTrace,
    Dispatchable,
    DispatchCreate,
    DispatchOut,
    DispatchStatus,
    ExceptionIn,
    ExceptionOut,
    OrderCreate,
    OrderListItem,
    OrderOut,
    OrderStatus,
    OrderUpdate,
    PickerOption,
    PickIn,
    ReasonIn,
    ReservationOut,
    ReservationStatus,
    ResolveIn,
    ScanIn,
    ScanResult,
    TaskOut,
    TaskStatus,
    TraceRow,
)
from app.services import allocation, dispatch, picking, sales_orders, traceability
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter()

PageN = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Q = Annotated[str | None, Query(max_length=100)]


SOReader = Annotated[Actor, Depends(require(P.SO_READ))]
AvailReader = Annotated[Actor, Depends(require(P.AVAILABILITY))]
PickReader = Annotated[Actor, Depends(require(P.PICK_READ))]
TraceReader = Annotated[Actor, Depends(require(P.TRACE_READ))]
DispatchPrep = Annotated[Actor, Depends(require(P.DISPATCH_CREATE))]
AssignReader = Annotated[Actor, Depends(require(P.PICK_ASSIGN))]
Any_ = Annotated[WriteContext, Depends(writer())]
SOCreate = Annotated[WriteContext, Depends(writer(P.SO_CREATE))]
SOEdit = Annotated[WriteContext, Depends(writer(P.SO_EDIT))]
SOSubmit = Annotated[WriteContext, Depends(writer(P.SO_SUBMIT))]
SOConfirm = Annotated[WriteContext, Depends(writer(P.SO_CONFIRM))]
Allocator = Annotated[WriteContext, Depends(writer(P.ALLOCATE))]
Releaser = Annotated[WriteContext, Depends(writer(P.RES_RELEASE))]
Assigner = Annotated[WriteContext, Depends(writer(P.PICK_ASSIGN))]
Picker = Annotated[WriteContext, Depends(writer(P.PICK_COMPLETE))]
Supervisor = Annotated[WriteContext, Depends(writer(P.PICK_EXCEPTIONS))]
DispCreate = Annotated[WriteContext, Depends(writer(P.DISPATCH_CREATE))]
DispConfirm = Annotated[WriteContext, Depends(writer(P.DISPATCH_CONFIRM))]

SO, ST, RS, PK, DS, TR = (
    "sales-orders",
    "availability",
    "reservations",
    "picking",
    "dispatch",
    "traceability",
)

# ============================================================================ sales orders


@router.get("/sales-orders", response_model=Page[OrderListItem], tags=[SO])
def list_orders(
    db: DbSession,
    actor: SOReader,
    q: Q = None,
    status_: Annotated[list[OrderStatus] | None, Query(alias="status")] = None,
    customer_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: Annotated[str, Query(max_length=40)] = "-created_at",
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[OrderListItem]:
    rows, total = sales_orders.list_orders(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        customer_id=customer_id,
        warehouse_id=warehouse_id,
        date_from=date_from,
        date_to=date_to,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return Page[OrderListItem](items=rows, total=total, page=page, page_size=page_size)


@router.get("/sales-orders/summary", response_model=dict[str, int], tags=[SO])
def order_summary(
    db: DbSession, actor: SOReader, warehouse_id: uuid.UUID | None = None
) -> dict[str, int]:
    """Order counts by status (for the sales dashboard)."""
    return sales_orders.summary(db, actor, warehouse_id)


@router.get("/sales-orders/{order_id}", response_model=OrderOut, tags=[SO])
def get_order(order_id: uuid.UUID, db: DbSession, actor: SOReader) -> OrderOut:
    return sales_orders.order_out(db, actor, sales_orders.get_order(db, actor, order_id))


@router.post("/sales-orders", response_model=OrderOut, status_code=201, tags=[SO])
def create_order(body: OrderCreate, w: SOCreate) -> Response:
    """Creating an order never changes stock."""
    return w.run(status.HTTP_201_CREATED, lambda: sales_orders.create(w, body))


@router.put("/sales-orders/{order_id}", response_model=OrderOut, tags=[SO])
def update_order(order_id: uuid.UUID, body: OrderUpdate, w: SOEdit) -> Response:
    return w.run(200, lambda: sales_orders.update(w, order_id, body))


@router.post("/sales-orders/{order_id}/submit", response_model=OrderOut, tags=[SO])
def submit_order(order_id: uuid.UUID, w: SOSubmit) -> Response:
    return w.run(200, lambda: sales_orders.submit(w, order_id))


@router.post("/sales-orders/{order_id}/reopen", response_model=OrderOut, tags=[SO])
def reopen_order(order_id: uuid.UUID, body: ReasonIn, w: Any_) -> Response:
    """Submitted → draft (sales_orders.edit or sales_orders.confirm)."""
    return w.run(200, lambda: sales_orders.reopen(w, order_id, body.reason))


@router.post("/sales-orders/{order_id}/confirm", response_model=OrderOut, tags=[SO])
def confirm_order(order_id: uuid.UUID, w: SOConfirm) -> Response:
    """Not by the order's creator. Does not reserve stock (see /allocate)."""
    return w.run(200, lambda: sales_orders.confirm(w, order_id))


@router.post("/sales-orders/{order_id}/cancel", response_model=OrderOut, tags=[SO])
def cancel_order(order_id: uuid.UUID, body: ReasonIn, w: Any_) -> Response:
    """Releases every reservation; refused once anything has been dispatched."""
    return w.run(200, lambda: sales_orders.cancel(w, order_id, body.reason))


@router.post("/sales-orders/{order_id}/short-close", response_model=OrderOut, tags=[SO])
def short_close_order(order_id: uuid.UUID, body: ReasonIn, w: SOConfirm) -> Response:
    """Close a partially dispatched order; the undispatched remainder is released."""
    return w.run(200, lambda: sales_orders.short_close(w, order_id, body.reason))


@router.get(
    "/sales-orders/{order_id}/allocation-preview", response_model=AllocationResult, tags=[ST]
)
def allocation_preview(order_id: uuid.UUID, db: DbSession, actor: AvailReader) -> AllocationResult:
    """FEFO/FIFO plan for the still-unreserved quantities. Reserves nothing."""
    return allocation.preview(db, actor, order_id)


@router.post("/sales-orders/{order_id}/allocate", response_model=AllocationResult, tags=[ST])
def allocate_order(order_id: uuid.UUID, w: Allocator) -> Response:
    """Reserve eligible stock FEFO/FIFO; shortages are reported, quantities never altered."""
    return w.run(200, lambda: allocation.allocate(w, order_id))


@router.post(
    "/sales-orders/{order_id}/picking-tasks", response_model=TaskOut, status_code=201, tags=[PK]
)
def generate_picking(order_id: uuid.UUID, w: Assigner) -> Response:
    """One task with a line per reservation not yet being picked, in location order."""
    return w.run(201, lambda: picking.generate(w, order_id))


@router.get("/sales-orders/{order_id}/dispatchable", response_model=list[Dispatchable], tags=[DS])
def dispatchable(order_id: uuid.UUID, db: DbSession, actor: DispatchPrep) -> list[Dispatchable]:
    return dispatch.dispatchable(db, actor, order_id)


# ================================================================ availability & reservations


@router.get("/stock/availability", response_model=Availability, tags=[ST])
def stock_availability(
    db: DbSession,
    actor: AvailReader,
    product_id: uuid.UUID,
    warehouse_id: uuid.UUID,
    grade_id: uuid.UUID | None = None,
) -> Availability:
    """Physical, reserved, available, expired, quarantine, in-transit and pending-putaway
    stock (separate buckets), plus every saleable balance in FEFO/FIFO order."""
    return allocation.availability(
        db, actor, product_id=product_id, grade_id=grade_id, warehouse_id=warehouse_id
    )


@router.get("/reservations", response_model=Page[ReservationOut], tags=[RS])
def list_reservations(
    db: DbSession,
    actor: SOReader,
    q: Q = None,
    status_: Annotated[list[ReservationStatus] | None, Query(alias="status")] = None,
    warehouse_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> Page[ReservationOut]:
    rows, total = allocation.list_reservations(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        warehouse_id=warehouse_id,
        order_id=order_id,
        batch_id=batch_id,
        page=page,
        page_size=page_size,
    )
    return Page[ReservationOut](items=rows, total=total, page=page, page_size=page_size)


@router.post("/reservations/{reservation_id}/release", response_model=ReservationOut, tags=[RS])
def release_reservation(reservation_id: uuid.UUID, body: ReasonIn, w: Releaser) -> Response:
    return w.run(200, lambda: allocation.release(w, reservation_id, body.reason))


# ============================================================================ picking


@router.get("/picking-tasks", response_model=Page[TaskOut], tags=[PK])
def list_tasks(
    db: DbSession,
    actor: PickReader,
    q: Q = None,
    status_: Annotated[list[TaskStatus] | None, Query(alias="status")] = None,
    warehouse_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
    mine: bool = False,
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[TaskOut]:
    rows, total = picking.list_tasks(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        warehouse_id=warehouse_id,
        order_id=order_id,
        mine=mine,
        page=page,
        page_size=page_size,
    )
    return Page[TaskOut](items=rows, total=total, page=page, page_size=page_size)


@router.get("/picking-tasks/{task_id}", response_model=TaskOut, tags=[PK])
def get_task(task_id: uuid.UUID, db: DbSession, actor: PickReader) -> TaskOut:
    return picking.task_out(db, actor, picking.get_task(db, actor, task_id), detail=True)


@router.get("/picking-tasks/{task_id}/pickers", response_model=list[PickerOption], tags=[PK])
def task_pickers(task_id: uuid.UUID, db: DbSession, actor: AssignReader) -> list[PickerOption]:
    return picking.pickers(db, actor, task_id)


@router.post("/picking-tasks/{task_id}/assign", response_model=TaskOut, tags=[PK])
def assign_task(task_id: uuid.UUID, body: AssignIn, w: Assigner) -> Response:
    return w.run(200, lambda: picking.assign(w, task_id, body.user_id))


@router.post("/picking-tasks/{task_id}/start", response_model=TaskOut, tags=[PK])
def start_task(task_id: uuid.UUID, w: Picker) -> Response:
    return w.run(200, lambda: picking.start(w, task_id))


@router.post("/picking-tasks/{task_id}/lines/{line_id}/scan", response_model=ScanResult, tags=[PK])
def scan_line(task_id: uuid.UUID, line_id: uuid.UUID, body: ScanIn, w: Picker) -> Response:
    """Verify a scanned batch label against the line. A scan identifies the batch only."""
    return w.run(200, lambda: picking.scan(w, task_id, line_id, body.code))


@router.post("/picking-tasks/{task_id}/lines/{line_id}/pick", response_model=TaskOut, tags=[PK])
def pick_line(task_id: uuid.UUID, line_id: uuid.UUID, body: PickIn, w: Picker) -> Response:
    """Record the actually picked crates / kg (requires a matching scan; never over reserved)."""
    return w.run(200, lambda: picking.pick(w, task_id, line_id, body))


@router.post(
    "/picking-tasks/{task_id}/lines/{line_id}/exceptions", response_model=TaskOut, tags=[PK]
)
def report_exception(
    task_id: uuid.UUID, line_id: uuid.UUID, body: ExceptionIn, w: Picker
) -> Response:
    return w.run(200, lambda: picking.report_exception(w, task_id, line_id, body))


@router.post("/picking-tasks/{task_id}/complete", response_model=TaskOut, tags=[PK])
def complete_task(task_id: uuid.UUID, w: Picker) -> Response:
    return w.run(200, lambda: picking.complete(w, task_id))


@router.post("/picking-tasks/{task_id}/cancel", response_model=TaskOut, tags=[PK])
def cancel_task(task_id: uuid.UUID, body: ReasonIn, w: Assigner) -> Response:
    return w.run(200, lambda: picking.cancel(w, task_id, body.reason))


@router.get("/picking-exceptions", response_model=Page[ExceptionOut], tags=[PK])
def list_exceptions(
    db: DbSession,
    actor: PickReader,
    status_: Annotated[str | None, Query(alias="status", pattern="^(OPEN|RESOLVED)$")] = None,
    warehouse_id: uuid.UUID | None = None,
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[ExceptionOut]:
    rows, total = picking.list_exceptions(
        db, actor, status=status_, warehouse_id=warehouse_id, page=page, page_size=page_size
    )
    return Page[ExceptionOut](items=rows, total=total, page=page, page_size=page_size)


@router.post("/picking-exceptions/{exception_id}/resolve", response_model=ExceptionOut, tags=[PK])
def resolve_exception(exception_id: uuid.UUID, body: ResolveIn, w: Supervisor) -> Response:
    """RELEASE_SHORTFALL gives back the unpicked part of the reservation; REPICK clears the
    scan; ACCEPT_AS_IS keeps the line as picked. No stock moves."""
    return w.run(200, lambda: picking.resolve(w, exception_id, body))


# ============================================================================ dispatch


@router.get("/dispatches", response_model=Page[DispatchOut], tags=[DS])
def list_dispatches(
    db: DbSession,
    actor: SOReader,
    q: Q = None,
    status_: Annotated[list[DispatchStatus] | None, Query(alias="status")] = None,
    warehouse_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[DispatchOut]:
    rows, total = dispatch.list_dispatches(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        warehouse_id=warehouse_id,
        customer_id=customer_id,
        order_id=order_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return Page[DispatchOut](items=rows, total=total, page=page, page_size=page_size)


@router.get("/dispatches/{dispatch_id}", response_model=DispatchOut, tags=[DS])
def get_dispatch(dispatch_id: uuid.UUID, db: DbSession, actor: SOReader) -> DispatchOut:
    return dispatch.dispatch_out(
        db, actor, dispatch.get_dispatch(db, actor, dispatch_id), detail=True
    )


@router.post("/dispatches", response_model=DispatchOut, status_code=201, tags=[DS])
def create_dispatch(body: DispatchCreate, w: DispCreate) -> Response:
    """Draft from picked, not-yet-dispatched quantities. Does not change stock."""
    return w.run(201, lambda: dispatch.create(w, body))


@router.post("/dispatches/{dispatch_id}/ready", response_model=DispatchOut, tags=[DS])
def ready_dispatch(dispatch_id: uuid.UUID, w: DispCreate) -> Response:
    return w.run(200, lambda: dispatch.ready(w, dispatch_id))


@router.post("/dispatches/{dispatch_id}/confirm", response_model=DispatchOut, tags=[DS])
def confirm_dispatch(dispatch_id: uuid.UUID, w: DispConfirm) -> Response:
    """Goods leave: DISPATCH ledger rows deduct crates and kg; reservations are consumed."""
    return w.run(200, lambda: dispatch.confirm(w, dispatch_id))


@router.post("/dispatches/{dispatch_id}/cancel", response_model=DispatchOut, tags=[DS])
def cancel_dispatch(dispatch_id: uuid.UUID, body: ReasonIn, w: Any_) -> Response:
    return w.run(200, lambda: dispatch.cancel(w, dispatch_id, body.reason))


# ============================================================================ traceability


@router.get("/traceability", response_model=Page[TraceRow], tags=[TR])
def forward_trace(
    db: DbSession,
    actor: TraceReader,
    q: Q = None,
    customer_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
    dispatch_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> Page[TraceRow]:
    """Dispatched batch quantities with their full source chain."""
    rows, total = traceability.search(
        db,
        actor,
        q=q,
        customer_id=customer_id,
        order_id=order_id,
        dispatch_id=dispatch_id,
        batch_id=batch_id,
        product_id=product_id,
        page=page,
        page_size=page_size,
    )
    return Page[TraceRow](items=rows, total=total, page=page, page_size=page_size)


@router.get("/traceability/batches/{batch_id}", response_model=BatchTrace, tags=[TR])
def batch_trace(batch_id: uuid.UUID, db: DbSession, actor: TraceReader) -> BatchTrace:
    return traceability.batch_trace(db, actor, batch_id)
