"""Sales orders: entry, lifecycle and the per-line quantity picture.

Lifecycle (explicit): DRAFT → SUBMITTED → CONFIRMED; SUBMITTED → DRAFT (reopen);
any status before the first dispatch → CANCELLED; PARTIALLY_DISPATCHED → DISPATCHED
(short-close with reason).
Derived after confirmation (`recompute_status`): CONFIRMED / PARTIALLY_RESERVED / RESERVED
/ PICKING / PARTIALLY_DISPATCHED / DISPATCHED from reservations, picking and dispatches.

Creating or confirming an order never touches stock. Ordered quantities are never changed
to match availability; shortages are reported instead.
"""

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import business_today, utcnow
from app.models.master import Customer, Product, ProductGrade
from app.models.sales import (
    Dispatch,
    DispatchLine,
    PickingTask,
    PickingTaskLine,
    SalesOrder,
    SalesOrderLine,
    StockReservation,
)
from app.models.warehouse import Warehouse
from app.schemas.common import Ref
from app.schemas.procurement import GradeRef, ProductRef, UserRef
from app.schemas.sales import (
    CustomerRef,
    DispatchBrief,
    OrderCreate,
    OrderLineIn,
    OrderLineOut,
    OrderListItem,
    OrderOut,
    OrderUpdate,
    OrderWrite,
    TaskBrief,
    UnitQty,
)
from app.services import audit, crud
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import user_refs

ENTITY = "sales_order"
LABEL = "sales order"
ZERO = Decimal("0")
#: Statuses after confirmation and before completion/cancellation.
ACTIVE = ("CONFIRMED", "PARTIALLY_RESERVED", "RESERVED", "PICKING", "PARTIALLY_DISPATCHED")


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(SalesOrder.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))


def get_order(db: Session, actor: Actor, order_id: uuid.UUID, *, lock: bool = False) -> SalesOrder:
    stmt = _scope(select(SalesOrder).where(SalesOrder.id == order_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=SalesOrder).execution_options(populate_existing=True)
    o = db.scalar(stmt)
    if o is None:
        raise NotFound("Sales order not found.")
    return o


def customer_ref(c: Customer) -> CustomerRef:
    return CustomerRef(id=c.id, code=c.code, name=c.name)


# ----------------------------------------------------------------------------- quantities


@dataclass
class LineTotals:
    covered_c: int = 0  # reserved minus released (active + consumed)
    covered_k: Decimal = ZERO
    reserved_c: int = 0  # still reserved (not consumed, not released)
    reserved_k: Decimal = ZERO
    picked_c: int = 0  # picked, not yet dispatched
    picked_k: Decimal = ZERO
    dispatched_c: int = 0
    dispatched_k: Decimal = ZERO
    reservations: list[StockReservation] = field(default_factory=list)


def line_totals(db: Session, order: SalesOrder) -> dict[uuid.UUID, LineTotals]:
    out = {ln.id: LineTotals() for ln in order.lines}
    for r in db.scalars(select(StockReservation).where(StockReservation.order_id == order.id)):
        t = out[r.order_line_id]
        t.reservations.append(r)
        t.covered_c += r.reserved_crates - r.released_crates
        t.covered_k += r.reserved_kg - r.released_kg
        t.reserved_c += r.reserved_crates - r.consumed_crates - r.released_crates
        t.reserved_k += r.reserved_kg - r.consumed_kg - r.released_kg
    for pl in db.scalars(
        select(PickingTaskLine)
        .join(PickingTask, PickingTask.id == PickingTaskLine.task_id)
        .where(PickingTask.order_id == order.id, PickingTaskLine.status != "CANCELLED")
    ):
        t = out[pl.order_line_id]
        t.picked_c += pl.picked_crates - pl.dispatched_crates
        t.picked_k += pl.picked_kg - pl.dispatched_kg
    for dl in db.scalars(
        select(DispatchLine)
        .join(Dispatch, Dispatch.id == DispatchLine.dispatch_id)
        .where(Dispatch.order_id == order.id, Dispatch.status == "DISPATCHED")
    ):
        t = out[dl.order_line_id]
        t.dispatched_c += dl.crates
        t.dispatched_k += dl.kg
    return out


def wanted(line: SalesOrderLine, t: LineTotals) -> tuple[int, Decimal]:
    """Still to reserve per ordered unit (0 for units the line did not order)."""
    c = max((line.ordered_crates or 0) - t.covered_c, 0) if line.ordered_crates else 0
    k = max((line.ordered_kg or ZERO) - t.covered_k, ZERO) if line.ordered_kg else ZERO
    return c, k


def _covered(line: SalesOrderLine, t: LineTotals) -> bool:
    c, k = wanted(line, t)
    return c == 0 and k == ZERO


def _line_dispatched(line: SalesOrderLine, t: LineTotals) -> bool:
    return (line.ordered_crates is None or t.dispatched_c >= line.ordered_crates) and (
        line.ordered_kg is None or t.dispatched_k >= line.ordered_kg
    )


def recompute_status(db: Session, order: SalesOrder) -> str:
    """Derive the fulfilment status of a confirmed order from its documents."""
    if order.status not in ACTIVE:
        return order.status
    totals = line_totals(db, order)
    if all(_line_dispatched(ln, totals[ln.id]) for ln in order.lines):
        status = "DISPATCHED"
    elif any(t.dispatched_c or t.dispatched_k for t in totals.values()):
        status = "PARTIALLY_DISPATCHED"
    elif db.scalar(
        select(func.count())
        .select_from(PickingTask)
        .where(PickingTask.order_id == order.id, PickingTask.status != "CANCELLED")
    ):
        status = "PICKING"
    elif all(_covered(ln, totals[ln.id]) for ln in order.lines):
        status = "RESERVED"
    elif any(t.covered_c or t.covered_k for t in totals.values()):
        status = "PARTIALLY_RESERVED"
    else:
        status = "CONFIRMED"
    order.status = status
    return status


def _qty(line: SalesOrderLine, c: int, k: Decimal) -> UnitQty:
    """Show a unit if it was ordered, or if anything happened in it (measured units)."""
    return UnitQty(
        crates=c if line.ordered_crates is not None or c else None,
        kg=k if line.ordered_kg is not None or k else None,
    )


# ----------------------------------------------------------------------------- read models


def allowed_actions(db: Session, actor: Actor, o: SalesOrder) -> list[str]:
    own = o.created_by == actor.id
    out: list[str] = []
    if o.status == "DRAFT":
        if actor.has(P.SO_EDIT):
            out.append("edit")
        if actor.has(P.SO_SUBMIT):
            out.append("submit")
    if o.status == "SUBMITTED":
        if actor.has(P.SO_CONFIRM) and (not own or actor.is_super_admin):
            out.append("confirm")
        if actor.has(P.SO_EDIT) or actor.has(P.SO_CONFIRM):
            out.append("reopen")
    if o.status in ACTIVE:
        totals = line_totals(db, o)
        if not all(_covered(ln, totals[ln.id]) for ln in o.lines):
            if actor.has(P.ALLOCATE):
                out.append("allocate")
            if actor.has(P.AVAILABILITY):
                out.append("preview")
        if actor.has(P.PICK_ASSIGN) and _unpicked_reservations(db, o):
            out.append("generate_picking")
        if actor.has(P.DISPATCH_CREATE) and any(t.picked_c or t.picked_k for t in totals.values()):
            out.append("dispatch")
    dispatched = o.status in ("PARTIALLY_DISPATCHED", "DISPATCHED")
    may_cancel = actor.has(P.SO_CONFIRM) or (
        own and actor.has(P.SO_EDIT) and o.status in ("DRAFT", "SUBMITTED")
    )
    if o.status in ("DRAFT", "SUBMITTED", *ACTIVE) and not dispatched and may_cancel:
        out.append("cancel")
    if o.status == "PARTIALLY_DISPATCHED" and actor.has(P.SO_CONFIRM):
        out.append("short_close")
    return out


def _unpicked_reservations(db: Session, o: SalesOrder) -> list[StockReservation]:
    """Reservations with remaining stock that are not on a (non-cancelled) picking line."""
    on_task = (
        select(PickingTaskLine.reservation_id)
        .join(PickingTask, PickingTask.id == PickingTaskLine.task_id)
        .where(PickingTask.status != "CANCELLED", PickingTaskLine.status != "CANCELLED")
    )
    return [
        r
        for r in db.scalars(
            select(StockReservation)
            .where(
                StockReservation.order_id == o.id,
                StockReservation.status.in_(("ACTIVE", "PARTIALLY_CONSUMED")),
                StockReservation.id.not_in(on_task),
            )
            .order_by(StockReservation.allocation_rank)
        )
    ]


def list_item(o: SalesOrder, users: dict[uuid.UUID, UserRef], wh: Warehouse) -> OrderListItem:
    return OrderListItem(
        id=o.id,
        order_number=o.order_number,
        status=o.status,
        customer=customer_ref(o.customer),
        warehouse=Ref.model_validate(wh),
        order_date=o.order_date,
        requested_delivery_date=o.requested_delivery_date,
        line_count=len(o.lines),
        ordered_crates=sum(ln.ordered_crates or 0 for ln in o.lines),
        ordered_kg=sum((ln.ordered_kg or ZERO for ln in o.lines), ZERO),
        created_by=users.get(o.created_by),
        created_at=o.created_at,
    )


def order_out(db: Session, actor: Actor, o: SalesOrder) -> OrderOut:
    from app.services.allocation import reservation_out  # noqa: PLC0415 - avoid cycle

    totals = line_totals(db, o)
    tasks = list(
        db.scalars(
            select(PickingTask).where(PickingTask.order_id == o.id).order_by(PickingTask.created_at)
        )
    )
    disps = list(
        db.scalars(select(Dispatch).where(Dispatch.order_id == o.id).order_by(Dispatch.created_at))
    )
    users = user_refs(
        db,
        {o.created_by, o.submitted_by, o.confirmed_by, o.cancelled_by, o.short_closed_by}
        | {t.assigned_to for t in tasks},
    )
    wh = db.get(Warehouse, o.warehouse_id)
    assert wh is not None
    lines = []
    for ln in o.lines:
        t = totals[ln.id]
        wc, wk = wanted(ln, t)
        lines.append(
            OrderLineOut(
                id=ln.id,
                line_no=ln.line_no,
                product=ProductRef.model_validate(ln.product),
                grade=GradeRef.model_validate(ln.grade) if ln.grade else None,
                unit_price=ln.unit_price,
                price_unit=ln.price_unit,
                notes=ln.notes,
                ordered=UnitQty(crates=ln.ordered_crates, kg=ln.ordered_kg),
                reserved=_qty(ln, t.reserved_c, t.reserved_k),
                picked=_qty(ln, t.picked_c, t.picked_k),
                dispatched=_qty(ln, t.dispatched_c, t.dispatched_k),
                shortage=UnitQty(
                    crates=wc if ln.ordered_crates is not None else None,
                    kg=wk if ln.ordered_kg is not None else None,
                ),
            )
        )
    reservations = [r for ln in o.lines for r in totals[ln.id].reservations]
    return OrderOut(
        **list_item(o, users, wh).model_dump(),
        delivery_address=o.delivery_address,
        notes=o.notes,
        updated_at=o.updated_at,
        submitted_by=users.get(o.submitted_by) if o.submitted_by else None,
        submitted_at=o.submitted_at,
        confirmed_by=users.get(o.confirmed_by) if o.confirmed_by else None,
        confirmed_at=o.confirmed_at,
        cancelled_by=users.get(o.cancelled_by) if o.cancelled_by else None,
        cancelled_at=o.cancelled_at,
        cancel_reason=o.cancel_reason,
        short_closed_by=users.get(o.short_closed_by) if o.short_closed_by else None,
        short_closed_at=o.short_closed_at,
        short_close_reason=o.short_close_reason,
        version=o.version,
        lines=lines,
        reservations=[
            reservation_out(db, actor, r)
            for r in sorted(reservations, key=lambda r: r.allocation_rank)
        ],
        picking_tasks=[
            TaskBrief(
                id=t.id,
                picking_number=t.picking_number,
                status=t.status,
                assigned_to=users.get(t.assigned_to) if t.assigned_to else None,
            )
            for t in tasks
        ],  # fmt: skip
        dispatches=[
            DispatchBrief(
                id=d.id,
                dispatch_number=d.dispatch_number,
                status=d.status,
                dispatched_at=d.dispatched_at,
            )
            for d in disps
        ],  # fmt: skip
        actions=allowed_actions(db, actor, o),
    )


SORTS = {
    "order_number": SalesOrder.order_number,
    "order_date": SalesOrder.order_date,
    "requested_delivery_date": SalesOrder.requested_delivery_date,
    "status": SalesOrder.status,
    "created_at": SalesOrder.created_at,
    "customer": Customer.name,
}


def list_orders(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    customer_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    date_from: Any,
    date_to: Any,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[OrderListItem], int]:
    col = SORTS.get(sort.lstrip("-"), SalesOrder.created_at)
    stmt = _scope(select(SalesOrder).join(Customer, Customer.id == SalesOrder.customer_id), actor)
    stmt = stmt.order_by(
        col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last(),
        SalesOrder.order_number.desc(),
    )
    cond = crud.search_filter(q, SalesOrder.order_number, Customer.name, Customer.code)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(SalesOrder.status.in_(status))
    if customer_id:
        stmt = stmt.where(SalesOrder.customer_id == customer_id)
    if warehouse_id:
        stmt = stmt.where(SalesOrder.warehouse_id == warehouse_id)
    if date_from:
        stmt = stmt.where(SalesOrder.order_date >= date_from)
    if date_to:
        stmt = stmt.where(SalesOrder.order_date <= date_to)
    rows, total = crud.paginate(db, stmt, page, page_size)
    users = user_refs(db, {o.created_by for o in rows})
    whs = (
        {
            w.id: w
            for w in db.scalars(
                select(Warehouse).where(Warehouse.id.in_({o.warehouse_id for o in rows}))
            )
        }
        if rows
        else {}
    )
    return [list_item(o, users, whs[o.warehouse_id]) for o in rows], total


def summary(db: Session, actor: Actor, warehouse_id: uuid.UUID | None) -> dict[str, int]:
    stmt = _scope(select(SalesOrder.status, func.count()).group_by(SalesOrder.status), actor)
    if warehouse_id:
        stmt = stmt.where(SalesOrder.warehouse_id == warehouse_id)
    return {s: int(n) for s, n in db.execute(stmt)}


def snapshot(o: SalesOrder) -> dict[str, Any]:
    return {
        "order_number": o.order_number,
        "status": o.status,
        "customer_id": o.customer_id,
        "warehouse_id": o.warehouse_id,
        "order_date": o.order_date,
        "requested_delivery_date": o.requested_delivery_date,
        "delivery_address": o.delivery_address,
        "notes": o.notes,
        "lines": [
            {
                "line_no": ln.line_no,
                "product_id": ln.product_id,
                "grade_id": ln.grade_id,
                "ordered_crates": ln.ordered_crates,
                "ordered_kg": ln.ordered_kg,
                "unit_price": ln.unit_price,
                "price_unit": ln.price_unit,
            }
            for ln in o.lines
        ],
    }


def record(w: WriteContext, o: SalesOrder, action: AuditAction, before: Any, after: Any) -> None:
    docs.record(w, ENTITY, o.id, action, before, after)


# ----------------------------------------------------------------------------- validation


def _check_header(db: Session, actor: Actor, body: OrderWrite) -> Customer:
    cust = db.get(Customer, body.customer_id)
    if cust is None or not cust.is_active:
        raise Unprocessable("Customer not found or inactive.", field="customer_id")
    if not actor.can_access_warehouse(body.warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    wh = db.get(Warehouse, body.warehouse_id)
    if wh is None or not wh.is_active:
        raise Unprocessable("Warehouse not found or inactive.", field="warehouse_id")
    return cust


def _build_lines(db: Session, lines: list[OrderLineIn]) -> list[SalesOrderLine]:
    out = []
    for n, ln in enumerate(lines, start=1):
        f = f"lines.{n - 1}"
        prod = db.get(Product, ln.product_id)
        if prod is None or not prod.is_active:
            raise Unprocessable(
                f"Line {n}: product not found or inactive.", field=f"{f}.product_id"
            )
        if ln.grade_id is not None:
            grade = db.get(ProductGrade, ln.grade_id)
            if grade is None or not grade.is_active:
                raise Unprocessable(
                    f"Line {n}: grade not found or inactive.", field=f"{f}.grade_id"
                )
            if grade.is_rejection:
                raise Unprocessable(
                    f"Line {n}: rejected grades cannot be sold.", field=f"{f}.grade_id"
                )
        if ln.ordered_crates is None and ln.ordered_kg is None:
            raise Unprocessable(f"Line {n}: enter crates and/or kg.", field=f"{f}.ordered_crates")
        if ln.ordered_crates is not None and not prod.track_crates:
            raise Unprocessable(
                f"Line {n}: {prod.name} is not tracked in crates.", field=f"{f}.ordered_crates"
            )
        if ln.ordered_kg is not None and not prod.track_weight:
            raise Unprocessable(
                f"Line {n}: {prod.name} is not tracked by weight.", field=f"{f}.ordered_kg"
            )
        out.append(
            SalesOrderLine(
                line_no=n,
                product_id=ln.product_id,
                grade_id=ln.grade_id,
                ordered_crates=ln.ordered_crates,
                ordered_kg=ln.ordered_kg,
                unit_price=ln.unit_price,
                price_unit=ln.price_unit,
                notes=ln.notes,
            )
        )
    return out


def _dates(body: OrderWrite, default_date: Any) -> tuple[Any, Any]:
    order_date = body.order_date or default_date
    if body.requested_delivery_date and body.requested_delivery_date < order_date:
        raise Unprocessable(
            "Requested delivery cannot be before the order date.", field="requested_delivery_date"
        )
    return order_date, body.requested_delivery_date


# ----------------------------------------------------------------------------- commands


def create(w: WriteContext, body: OrderCreate) -> OrderOut:
    db = w.db
    cust = _check_header(db, w.actor, body)
    order_date, delivery = _dates(body, business_today())
    o = SalesOrder(
        order_number=next_number(db, "SO"),
        customer_id=body.customer_id,
        warehouse_id=body.warehouse_id,
        order_date=order_date,
        requested_delivery_date=delivery,
        delivery_address=body.delivery_address or cust.address,
        notes=body.notes,
        status="DRAFT",
        created_by=w.actor.id,
        updated_by=w.actor.id,
    )
    o.lines = _build_lines(db, body.lines)
    db.add(o)
    db.flush()
    db.refresh(o)
    record(w, o, AuditAction.CREATE, None, snapshot(o))
    if body.submit:
        if not w.actor.has(P.SO_SUBMIT):
            raise Forbidden("You may save the order but not submit it.")
        _submit(w, o)
    return order_out(db, w.actor, o)


def update(w: WriteContext, order_id: uuid.UUID, body: OrderUpdate) -> OrderOut:
    db = w.db
    o = get_order(db, w.actor, order_id, lock=True)
    docs.check_status(o.status, ("DRAFT",), "edit", LABEL)
    crud.check_version(o, body.version)
    cust = _check_header(db, w.actor, body)
    order_date, delivery = _dates(body, o.order_date)
    before = snapshot(o)
    o.customer_id, o.warehouse_id = body.customer_id, body.warehouse_id
    o.order_date, o.requested_delivery_date = order_date, delivery
    o.delivery_address = body.delivery_address or cust.address
    o.notes = body.notes
    o.lines.clear()
    db.flush()  # free (order_id, line_no) before inserting replacements
    o.lines.extend(_build_lines(db, body.lines))
    o.version += 1
    o.updated_by = w.actor.id
    db.flush()
    db.refresh(o)
    b, a = audit.diff(before, snapshot(o))
    if a:
        record(w, o, AuditAction.UPDATE, b, a)
    return order_out(db, w.actor, o)


def _submit(w: WriteContext, o: SalesOrder) -> None:
    docs.check_status(o.status, ("DRAFT",), "submit", LABEL)
    o.status, o.submitted_by, o.submitted_at = "SUBMITTED", w.actor.id, utcnow()
    o.version += 1
    w.db.flush()
    record(w, o, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": o.status})


def submit(w: WriteContext, order_id: uuid.UUID) -> OrderOut:
    o = get_order(w.db, w.actor, order_id, lock=True)
    _submit(w, o)
    return order_out(w.db, w.actor, o)


def reopen(w: WriteContext, order_id: uuid.UUID, reason: str) -> OrderOut:
    o = get_order(w.db, w.actor, order_id, lock=True)
    docs.check_status(o.status, ("SUBMITTED",), "reopen", LABEL)
    docs.require_any(w.actor, P.SO_EDIT, P.SO_CONFIRM)
    o.status = "DRAFT"
    o.version += 1
    w.db.flush()
    record(w, o, AuditAction.REOPEN, {"status": "SUBMITTED"}, {"status": "DRAFT", "reason": reason})
    return order_out(w.db, w.actor, o)


def _validate_for_confirmation(db: Session, o: SalesOrder) -> None:
    if not o.customer.is_active:
        raise Unprocessable("The customer is inactive. Reopen and amend the order.")
    wh = db.get(Warehouse, o.warehouse_id)
    if wh is None or not wh.is_active:
        raise Unprocessable("The fulfilment warehouse is inactive.")
    if not o.lines:
        raise Unprocessable("The order has no lines.")
    for ln in o.lines:
        if not ln.product.is_active:
            raise Unprocessable(f"Line {ln.line_no}: {ln.product.name} is inactive.")
        if ln.grade is not None and not ln.grade.is_active:
            raise Unprocessable(f"Line {ln.line_no}: grade {ln.grade.name} is inactive.")


def confirm(w: WriteContext, order_id: uuid.UUID) -> OrderOut:
    o = get_order(w.db, w.actor, order_id, lock=True)
    docs.check_status(o.status, ("SUBMITTED",), "confirm", LABEL)
    if o.created_by == w.actor.id and not w.actor.is_super_admin:
        raise Forbidden("You cannot confirm a sales order you created. Ask another approver.")
    _validate_for_confirmation(w.db, o)
    o.status, o.confirmed_by, o.confirmed_at = "CONFIRMED", w.actor.id, utcnow()
    o.version += 1
    w.db.flush()
    record(w, o, AuditAction.APPROVE, {"status": "SUBMITTED"}, {"status": o.status})
    return order_out(w.db, w.actor, o)


def _wind_down(w: WriteContext, o: SalesOrder, reason: str, *, cancelled: bool) -> dict[str, Any]:
    """Release every remaining reservation and cancel open picking / dispatch documents."""
    from app.services import allocation  # noqa: PLC0415 - avoid cycle

    db = w.db
    cancelled_tasks = []
    for t in db.scalars(
        select(PickingTask)
        .where(
            PickingTask.order_id == o.id,
            PickingTask.status.in_(("PENDING", "ASSIGNED", "IN_PROGRESS", "EXCEPTION")),
        )
        .with_for_update(of=PickingTask)
    ):
        t.status, t.cancelled_by, t.cancelled_at, t.cancel_reason = (
            "CANCELLED",
            w.actor.id,
            utcnow(),
            reason,
        )
        for pl in t.lines:
            if pl.status != "CANCELLED" and pl.dispatched_crates == 0 and pl.dispatched_kg == ZERO:
                pl.status = "CANCELLED"
        cancelled_tasks.append(t.picking_number)
    cancelled_dispatches = []
    for d in db.scalars(
        select(Dispatch)
        .where(Dispatch.order_id == o.id, Dispatch.status.in_(("DRAFT", "READY")))
        .with_for_update(of=Dispatch)
    ):
        d.status, d.cancelled_by, d.cancelled_at, d.cancel_reason = (
            "CANCELLED",
            w.actor.id,
            utcnow(),
            reason,
        )
        cancelled_dispatches.append(d.dispatch_number)
    released = allocation.release_all(w, o, reason, cancelled=cancelled)
    db.flush()
    return {"released_reservations": released, "cancelled_tasks": cancelled_tasks,
            "cancelled_dispatches": cancelled_dispatches}  # fmt: skip


def cancel(w: WriteContext, order_id: uuid.UUID, reason: str) -> OrderOut:
    o = get_order(w.db, w.actor, order_id, lock=True)
    if o.status in ("PARTIALLY_DISPATCHED", "DISPATCHED"):
        raise Conflict(
            "Part of this order has been dispatched. Short-close it instead of cancelling."
        )
    docs.check_status(o.status, ("DRAFT", "SUBMITTED", *ACTIVE), "cancel", LABEL)
    own = o.created_by == w.actor.id
    if not (
        w.actor.has(P.SO_CONFIRM)
        or (own and w.actor.has(P.SO_EDIT) and o.status in ("DRAFT", "SUBMITTED"))
    ):
        raise Forbidden("You do not have permission to cancel this order.")
    before = o.status
    effects = _wind_down(w, o, reason, cancelled=True)
    o.status, o.cancelled_by, o.cancelled_at, o.cancel_reason = (
        "CANCELLED",
        w.actor.id,
        utcnow(),
        reason,
    )
    o.version += 1
    w.db.flush()
    record(
        w,
        o,
        AuditAction.CANCEL,
        {"status": before},
        {"status": o.status, "reason": reason, **effects},
    )
    return order_out(w.db, w.actor, o)


def short_close(w: WriteContext, order_id: uuid.UUID, reason: str) -> OrderOut:
    o = get_order(w.db, w.actor, order_id, lock=True)
    docs.check_status(o.status, ("PARTIALLY_DISPATCHED",), "short-close", LABEL)
    effects = _wind_down(w, o, reason, cancelled=False)
    o.status = "DISPATCHED"
    o.short_closed_by, o.short_closed_at, o.short_close_reason = w.actor.id, utcnow(), reason
    o.version += 1
    w.db.flush()
    record(w, o, AuditAction.SHORT_CLOSE, {"status": "PARTIALLY_DISPATCHED"},
           {"status": o.status, "reason": reason, **effects})  # fmt: skip
    return order_out(w.db, w.actor, o)


def touch(w: WriteContext, o: SalesOrder) -> None:
    """Re-derive status after an allocation / picking / dispatch change."""
    before = o.status
    after = recompute_status(w.db, o)
    if after != before:
        o.version += 1
        w.db.flush()
        record(w, o, AuditAction.UPDATE, {"status": before}, {"status": after})
