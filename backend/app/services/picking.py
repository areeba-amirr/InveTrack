"""Picking: tasks generated from reservations, scan-verified, with exceptions.

Task:  PENDING → ASSIGNED → IN_PROGRESS → PICKED | PARTIALLY_PICKED (completed with a
       resolved shortfall); EXCEPTION while an exception is open; CANCELLED.
Line:  PENDING → PARTIALLY_PICKED / PICKED; EXCEPTION; SHORT (shortfall released); CANCELLED.

Picking moves no stock (there is no staging location): stock stays in its bin, reserved,
until a dispatch is confirmed. A scan only identifies the batch; picked crates and kg are
entered by the picker. The scanned code must match the line's batch before anything can be
recorded; a mismatch is audited and needs an exception, never a silent substitution.
Reservations change only through an explicit supervisor resolution (RELEASE_SHORTFALL).
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.permissions import P
from app.core.time import utcnow
from app.models.identity import User
from app.models.sales import (
    PickingException,
    PickingTask,
    PickingTaskLine,
    SalesOrder,
    SalesOrderLine,
)
from app.models.warehouse import Warehouse
from app.schemas.common import Ref
from app.schemas.sales import (
    ExceptionIn,
    ExceptionOut,
    PickerOption,
    PickIn,
    PickLineOut,
    ResolveIn,
    ScanResult,
    TaskOut,
)
from app.services import allocation, crud
from app.services import sales_orders as orders
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import user_refs
from app.services.stock import _loc, normalize_code

ENTITY = "picking_task"
LABEL = "picking task"
ZERO = Decimal("0")
OPEN = ("PENDING", "ASSIGNED", "IN_PROGRESS", "EXCEPTION")
WORKING = ("IN_PROGRESS", "EXCEPTION")


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(PickingTask.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))


def get_task(db: Session, actor: Actor, task_id: uuid.UUID, *, lock: bool = False) -> PickingTask:
    stmt = _scope(select(PickingTask).where(PickingTask.id == task_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=PickingTask).execution_options(populate_existing=True)
    t = db.scalar(stmt)
    if t is None:
        raise NotFound("Picking task not found.")
    return t


def _line(t: PickingTask, line_id: uuid.UUID) -> PickingTaskLine:
    for pl in t.lines:
        if pl.id == line_id:
            return pl
    raise NotFound("Picking line not found on this task.")


def _open_exceptions(db: Session, task_id: uuid.UUID) -> dict[uuid.UUID, int]:
    return {
        lid: int(n)
        for lid, n in db.execute(
            select(PickingException.task_line_id, func.count())
            .where(PickingException.task_id == task_id, PickingException.status == "OPEN")
            .group_by(PickingException.task_line_id)
        )
    }


# ----------------------------------------------------------------------------- read models


def _is_picker(actor: Actor, t: PickingTask) -> bool:
    return actor.has(P.PICK_COMPLETE) and (t.assigned_to == actor.id or actor.has(P.PICK_ASSIGN))


def allowed_actions(db: Session, actor: Actor, t: PickingTask) -> list[str]:
    out: list[str] = []
    if t.status in ("PENDING", "ASSIGNED") and actor.has(P.PICK_ASSIGN):
        out.append("assign")
    if t.status == "ASSIGNED" and _is_picker(actor, t):
        out.append("start")
    if t.status in WORKING and _is_picker(actor, t):
        out += ["scan", "pick", "report_exception"]
        if not _open_exceptions(db, t.id):
            out.append("complete")
    picked = any(pl.picked_crates or pl.picked_kg for pl in t.lines)
    if t.status in OPEN and actor.has(P.PICK_ASSIGN) and not picked:
        out.append("cancel")
    return out


def _line_out(
    pl: PickingTaskLine,
    ln_no: dict[uuid.UUID, int],
    users: dict[Any, Any],
    exc: dict[uuid.UUID, int],
) -> PickLineOut:
    return PickLineOut(
        id=pl.id,
        sequence=pl.sequence,
        order_line_id=pl.order_line_id,
        line_no=ln_no[pl.order_line_id],
        reservation_id=pl.reservation_id,
        batch=docs.batch_brief(pl.batch),
        location=_loc(pl.location),
        to_pick_crates=pl.to_pick_crates,
        to_pick_kg=pl.to_pick_kg,
        picked_crates=pl.picked_crates,
        picked_kg=pl.picked_kg,
        dispatched_crates=pl.dispatched_crates,
        dispatched_kg=pl.dispatched_kg,
        status=pl.status,
        scanned=pl.scanned_at is not None,
        scanned_at=pl.scanned_at,
        scanned_by=users.get(pl.scanned_by),
        picked_at=pl.picked_at,
        picked_by=users.get(pl.picked_by),
        open_exceptions=exc.get(pl.id, 0),
    )


def exception_out(db: Session, actor: Actor, e: PickingException) -> ExceptionOut:
    t = db.get(PickingTask, e.task_id)
    pl = db.get(PickingTaskLine, e.task_line_id)
    assert t and pl
    o = db.get(SalesOrder, t.order_id)
    assert o
    users = user_refs(db, {e.reported_by, e.resolved_by})
    return ExceptionOut(
        id=e.id,
        task_id=t.id,
        picking_number=t.picking_number,
        order_number=o.order_number,
        task_line_id=pl.id,
        batch_code=pl.batch.batch_code,
        location=_loc(pl.location),
        exception_type=e.exception_type,
        crates=e.crates,
        kg=e.kg,
        scanned_code=e.scanned_code,
        notes=e.notes,
        status=e.status,
        reported_by=users.get(e.reported_by),
        reported_at=e.reported_at,
        resolution=e.resolution,
        resolution_notes=e.resolution_notes,
        resolved_by=users.get(e.resolved_by) if e.resolved_by else None,
        resolved_at=e.resolved_at,
        actions=["resolve"] if e.status == "OPEN" and actor.has(P.PICK_EXCEPTIONS) else [],
    )


def task_out(db: Session, actor: Actor, t: PickingTask, *, detail: bool = False) -> TaskOut:
    o = db.get(SalesOrder, t.order_id)
    wh = db.get(Warehouse, t.warehouse_id)
    assert o and wh
    exc = _open_exceptions(db, t.id)
    users = user_refs(
        db,
        {t.assigned_to, t.assigned_by, t.completed_by}
        | {pl.scanned_by for pl in t.lines}
        | {pl.picked_by for pl in t.lines},
    )
    ln_no = {ln.id: ln.line_no for ln in o.lines}
    excs = (
        [
            exception_out(db, actor, e)
            for e in db.scalars(
                select(PickingException)
                .where(PickingException.task_id == t.id)
                .order_by(PickingException.reported_at)
            )
        ]
        if detail
        else []
    )
    return TaskOut(
        id=t.id,
        picking_number=t.picking_number,
        status=t.status,
        order_id=o.id,
        order_number=o.order_number,
        customer=orders.customer_ref(o.customer),
        warehouse=Ref.model_validate(wh),
        assigned_to=users.get(t.assigned_to) if t.assigned_to else None,
        assigned_by=users.get(t.assigned_by) if t.assigned_by else None,
        assigned_at=t.assigned_at,
        started_at=t.started_at,
        completed_by=users.get(t.completed_by) if t.completed_by else None,
        completed_at=t.completed_at,
        cancelled_at=t.cancelled_at,
        cancel_reason=t.cancel_reason,
        created_at=t.created_at,
        line_count=len(t.lines),
        lines_done=sum(1 for pl in t.lines if pl.status in ("PICKED", "SHORT", "CANCELLED")),
        open_exceptions=sum(exc.values()),
        version=t.version,
        lines=[_line_out(pl, ln_no, users, exc) for pl in t.lines] if detail else [],
        exceptions=excs,
        actions=allowed_actions(db, actor, t),
    )


def list_tasks(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    warehouse_id: uuid.UUID | None,
    order_id: uuid.UUID | None,
    mine: bool,
    page: int,
    page_size: int,
) -> tuple[list[TaskOut], int]:
    stmt = _scope(
        select(PickingTask).join(SalesOrder, SalesOrder.id == PickingTask.order_id), actor
    ).order_by(PickingTask.created_at.desc(), PickingTask.picking_number.desc())
    cond = crud.search_filter(q, PickingTask.picking_number, SalesOrder.order_number)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(PickingTask.status.in_(status))
    if warehouse_id:
        stmt = stmt.where(PickingTask.warehouse_id == warehouse_id)
    if order_id:
        stmt = stmt.where(PickingTask.order_id == order_id)
    if mine:
        stmt = stmt.where(PickingTask.assigned_to == actor.id)
    rows, total = crud.paginate(db, stmt, page, page_size)
    _keep = crud.prefetch(
        db, SalesOrder, {t.order_id for t in rows}, selectinload(SalesOrder.lines)
    )
    out = [task_out(db, actor, t) for t in rows]
    del _keep
    return out, total


def list_exceptions(
    db: Session,
    actor: Actor,
    *,
    status: str | None,
    warehouse_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[ExceptionOut], int]:
    stmt = _scope(
        select(PickingException).join(PickingTask, PickingTask.id == PickingException.task_id),
        actor,
    ).order_by(PickingException.reported_at.desc())
    if status:
        stmt = stmt.where(PickingException.status == status)
    if warehouse_id:
        stmt = stmt.where(PickingTask.warehouse_id == warehouse_id)
    rows, total = crud.paginate(db, stmt, page, page_size)
    return [exception_out(db, actor, e) for e in rows], total


def pickers(db: Session, actor: Actor, task_id: uuid.UUID) -> list[PickerOption]:
    """Active users who may pick in the task's warehouse."""
    from app.services.auth import build_actor  # noqa: PLC0415

    t = get_task(db, actor, task_id)
    out = []
    for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.full_name)):
        a = build_actor(u, uuid.uuid4())
        if a.has(P.PICK_COMPLETE) and a.can_access_warehouse(t.warehouse_id):
            out.append(PickerOption(id=u.id, full_name=u.full_name, email=u.email))
    return out


# ----------------------------------------------------------------------------- commands


def _record(w: WriteContext, t: PickingTask, action: AuditAction, before: Any, after: Any) -> None:
    docs.record(w, ENTITY, t.id, action, before, after)


def generate(w: WriteContext, order_id: uuid.UUID) -> TaskOut:
    """One task with a line per reservation not yet on a task, in location order."""
    db = w.db
    o = orders.get_order(db, w.actor, order_id, lock=True)
    if o.status not in ("PARTIALLY_RESERVED", "RESERVED", "PICKING", "PARTIALLY_DISPATCHED"):
        raise Conflict(f"Nothing to pick: the order is {docs.human(o.status)}.")
    todo = orders._unpicked_reservations(db, o)
    if not todo:
        raise Conflict("Every reservation of this order is already on a picking task.")
    lines_by_id = {ln.id: ln for ln in o.lines}
    t = PickingTask(
        picking_number=next_number(db, "PK"),
        order_id=o.id,
        warehouse_id=o.warehouse_id,
        status="PENDING",
        created_by=w.actor.id,
    )
    db.add(t)
    db.flush()
    for n, r in enumerate(
        sorted(todo, key=lambda r: (r.location.full_code, r.batch.batch_code)), start=1
    ):
        ln: SalesOrderLine = lines_by_id[r.order_line_id]
        rc, rk = allocation.remaining(r)
        db.add(
            PickingTaskLine(
                task_id=t.id,
                reservation_id=r.id,
                order_line_id=r.order_line_id,
                batch_id=r.batch_id,
                location_id=r.location_id,
                sequence=n,
                # NULL = this unit is not reserved by the order (measured at picking only).
                to_pick_crates=rc if ln.ordered_crates is not None else None,
                to_pick_kg=rk if ln.ordered_kg is not None else None,
            )
        )
    db.flush()
    db.refresh(t)
    _record(
        w,
        t,
        AuditAction.CREATE,
        None,
        {
            "picking_number": t.picking_number,
            "order": o.order_number,
            "lines": [
                {
                    "batch": pl.batch.batch_code,
                    "location": pl.location.full_code,
                    "crates": pl.to_pick_crates,
                    "kg": None if pl.to_pick_kg is None else str(pl.to_pick_kg),
                }
                for pl in t.lines
            ],
        },
    )
    orders.touch(w, o)
    return task_out(db, w.actor, t, detail=True)


def assign(w: WriteContext, task_id: uuid.UUID, user_id: uuid.UUID) -> TaskOut:
    from app.services.auth import build_actor  # noqa: PLC0415

    t = get_task(w.db, w.actor, task_id, lock=True)
    docs.check_status(t.status, ("PENDING", "ASSIGNED"), "assign", LABEL)
    u = w.db.get(User, user_id)
    if u is None or not u.is_active:
        raise Unprocessable("User not found or inactive.", field="user_id")
    a = build_actor(u, uuid.uuid4())
    if not a.has(P.PICK_COMPLETE) or not a.can_access_warehouse(t.warehouse_id):
        raise Unprocessable(f"{u.full_name} cannot pick in this warehouse.", field="user_id")
    before = {"status": t.status, "assigned_to": t.assigned_to}
    t.assigned_to, t.assigned_by, t.assigned_at, t.status = u.id, w.actor.id, utcnow(), "ASSIGNED"
    t.version += 1
    w.db.flush()
    _record(
        w,
        t,
        AuditAction.ASSIGN,
        before,
        {"status": t.status, "assigned_to": u.id, "picker": u.full_name},
    )
    return task_out(w.db, w.actor, t, detail=True)


def _require_picker(w: WriteContext, t: PickingTask) -> None:
    if not _is_picker(w.actor, t):
        raise Forbidden("Only the assigned picker (or a supervisor) can work on this task.")


def start(w: WriteContext, task_id: uuid.UUID) -> TaskOut:
    t = get_task(w.db, w.actor, task_id, lock=True)
    docs.check_status(t.status, ("ASSIGNED",), "start", LABEL)
    _require_picker(w, t)
    t.status, t.started_at = "IN_PROGRESS", utcnow()
    t.version += 1
    w.db.flush()
    _record(w, t, AuditAction.UPDATE, {"status": "ASSIGNED"}, {"status": t.status})
    return task_out(w.db, w.actor, t, detail=True)


def _working_line(
    w: WriteContext, task_id: uuid.UUID, line_id: uuid.UUID
) -> tuple[PickingTask, PickingTaskLine]:
    t = get_task(w.db, w.actor, task_id, lock=True)
    if t.status not in WORKING:
        raise Conflict(f"Start the task first (it is {docs.human(t.status)}).")
    _require_picker(w, t)
    pl = w.db.scalar(
        select(PickingTaskLine)
        .where(PickingTaskLine.id == line_id, PickingTaskLine.task_id == t.id)
        .with_for_update(of=PickingTaskLine)
        .execution_options(populate_existing=True)
    )
    if pl is None:
        raise NotFound("Picking line not found on this task.")
    if pl.status in ("SHORT", "CANCELLED"):
        raise Conflict(f"This line is {docs.human(pl.status)}.")
    return t, pl


def scan(w: WriteContext, task_id: uuid.UUID, line_id: uuid.UUID, code: str) -> ScanResult:
    """Verify a scanned label against the line. A mismatch is recorded, nothing else."""
    t, pl = _working_line(w, task_id, line_id)
    scanned = normalize_code(code)
    expected = pl.batch.batch_code
    matched = scanned == expected
    if matched:
        pl.scanned_code, pl.scanned_at, pl.scanned_by = scanned, utcnow(), w.actor.id
        w.db.flush()
        msg = f"Batch {expected} confirmed at {pl.location.full_code}. Enter the picked quantity."
    else:
        msg = (
            f"Wrong batch: scanned {scanned or '(empty)'}, this line needs {expected} from "
            f"{pl.location.full_code}. Pick the right batch or report an exception."
        )
    _record(
        w,
        t,
        AuditAction.SCAN,
        None,
        {
            "line": pl.sequence,
            "expected": expected,
            "scanned": scanned,
            "matched": matched,
        },
    )
    o = w.db.get(SalesOrder, t.order_id)
    assert o
    users = user_refs(w.db, {pl.scanned_by, pl.picked_by})
    return ScanResult(
        matched=matched,
        scanned_code=scanned,
        expected_code=expected,
        message=msg,
        line=_line_out(
            pl, {ln.id: ln.line_no for ln in o.lines}, users, _open_exceptions(w.db, t.id)
        ),
    )


def _line_status(pl: PickingTaskLine) -> str:
    full = (pl.to_pick_crates is None or pl.picked_crates >= pl.to_pick_crates) and (
        pl.to_pick_kg is None or pl.picked_kg >= pl.to_pick_kg
    )
    if full:
        return "PICKED"
    return "PARTIALLY_PICKED" if pl.picked_crates or pl.picked_kg else "PENDING"


def pick(w: WriteContext, task_id: uuid.UUID, line_id: uuid.UUID, body: PickIn) -> TaskOut:
    t, pl = _working_line(w, task_id, line_id)
    if pl.scanned_at is None:
        raise Conflict("Scan the batch label before recording the pick.")
    if pl.status == "EXCEPTION":
        raise Conflict("This line has an open exception awaiting a supervisor.")
    b = pl.batch
    if body.picked_crates and b.initial_crates is None:
        raise Unprocessable("This product is not tracked in crates.", field="picked_crates")
    if body.picked_kg and b.initial_kg is None:
        raise Unprocessable("This product is not tracked by weight.", field="picked_kg")
    if pl.to_pick_crates is not None and body.picked_crates > pl.to_pick_crates:
        raise Unprocessable(
            f"Cannot pick {body.picked_crates} crates: only {pl.to_pick_crates} are reserved"
            " for this line.",
            field="picked_crates",
        )
    if pl.to_pick_kg is not None and body.picked_kg > pl.to_pick_kg:
        raise Unprocessable(
            f"Cannot pick {body.picked_kg} kg: only {pl.to_pick_kg} kg are reserved for this line.",
            field="picked_kg",
        )
    if body.picked_crates == 0 and body.picked_kg == ZERO:
        raise Unprocessable(
            "Enter the crates and/or kg picked (or report a shortage).", field="picked_crates"
        )
    if body.picked_crates < pl.dispatched_crates or body.picked_kg < pl.dispatched_kg:
        raise Conflict("Part of this pick has already been dispatched.")
    before = {"crates": pl.picked_crates, "kg": pl.picked_kg, "status": pl.status}
    pl.picked_crates, pl.picked_kg = body.picked_crates, body.picked_kg
    pl.picked_at, pl.picked_by = utcnow(), w.actor.id
    pl.status = _line_status(pl)
    t.version += 1
    w.db.flush()
    _record(
        w,
        t,
        AuditAction.PICK,
        before,
        {
            "line": pl.sequence,
            "batch": b.batch_code,
            "location": pl.location.full_code,
            "crates": pl.picked_crates,
            "kg": pl.picked_kg,
            "status": pl.status,
        },
    )
    return task_out(w.db, w.actor, t, detail=True)


def report_exception(
    w: WriteContext, task_id: uuid.UUID, line_id: uuid.UUID, body: ExceptionIn
) -> TaskOut:
    t, pl = _working_line(w, task_id, line_id)
    e = PickingException(
        task_line_id=pl.id,
        task_id=t.id,
        exception_type=body.exception_type,
        crates=body.crates,
        kg=body.kg,
        scanned_code=normalize_code(body.scanned_code) if body.scanned_code else None,
        notes=body.notes,
        reported_by=w.actor.id,
    )
    w.db.add(e)
    pl.status = "EXCEPTION"
    before = t.status
    t.status = "EXCEPTION"
    t.version += 1
    w.db.flush()
    _record(
        w,
        t,
        AuditAction.EXCEPTION,
        {"status": before},
        {
            "status": t.status,
            "exception_id": str(e.id),
            "type": e.exception_type,
            "line": pl.sequence,
            "batch": pl.batch.batch_code,
            "crates": e.crates,
            "kg": e.kg,
            "notes": e.notes,
        },
    )
    return task_out(w.db, w.actor, t, detail=True)


def resolve(w: WriteContext, exception_id: uuid.UUID, body: ResolveIn) -> ExceptionOut:
    db = w.db
    e = db.get(PickingException, exception_id)
    if e is None:
        raise NotFound("Exception not found.")
    # Lock order: sales order → task → exception (same as generation and dispatch).
    o = orders.get_order(db, w.actor, get_task(db, w.actor, e.task_id).order_id, lock=True)
    t = get_task(db, w.actor, e.task_id, lock=True)
    e = db.scalar(
        select(PickingException)
        .where(PickingException.id == exception_id)
        .with_for_update(of=PickingException)
        .execution_options(populate_existing=True)
    )
    assert e is not None
    if e.status != "OPEN":
        raise Conflict("This exception has already been resolved.")
    pl = _line(t, e.task_line_id)
    effect: dict[str, Any] = {}
    if body.resolution == "RELEASE_SHORTFALL":
        from app.models.sales import StockReservation  # noqa: PLC0415

        r = db.scalar(
            select(StockReservation)
            .where(StockReservation.id == pl.reservation_id)
            .with_for_update(of=StockReservation)
            .execution_options(populate_existing=True)
        )
        assert r is not None
        rc, rk = allocation.remaining(r)
        # Keep what was picked (and not yet dispatched) reserved; give back the rest.
        keep_c = pl.picked_crates - pl.dispatched_crates
        keep_k = pl.picked_kg - pl.dispatched_kg
        rel_c = max(rc - keep_c, 0) if pl.to_pick_crates is not None else 0
        rel_k = max(rk - keep_k, ZERO) if pl.to_pick_kg is not None else ZERO
        allocation.release_part(w, r, rel_c, rel_k, f"Picking shortfall: {body.notes}")
        if pl.to_pick_crates is not None:
            pl.to_pick_crates = pl.picked_crates
        if pl.to_pick_kg is not None:
            pl.to_pick_kg = pl.picked_kg
        pl.status = "SHORT"
        effect = {"released_crates": rel_c, "released_kg": rel_k, "reservation_id": str(r.id)}
    elif body.resolution == "REPICK":
        pl.scanned_code = pl.scanned_at = pl.scanned_by = None
        pl.status = _line_status(pl)
    else:  # ACCEPT_AS_IS: the line is done as picked; any unpicked reservation stays until
        # the order is dispatched or short-closed.
        pl.status = "PICKED" if pl.picked_crates or pl.picked_kg else _line_status(pl)
    e.status, e.resolution, e.resolution_notes = "RESOLVED", body.resolution, body.notes
    e.resolved_by, e.resolved_at = w.actor.id, utcnow()
    db.flush()
    before = t.status
    if t.status == "EXCEPTION" and not _open_exceptions(db, t.id):
        t.status = "IN_PROGRESS"
    t.version += 1
    db.flush()
    _record(
        w,
        t,
        AuditAction.RESOLVE,
        {"status": before},
        {
            "status": t.status,
            "exception_id": str(e.id),
            "resolution": body.resolution,
            "notes": body.notes,
            **effect,
        },
    )
    orders.touch(w, o)
    return exception_out(db, w.actor, e)


def complete(w: WriteContext, task_id: uuid.UUID) -> TaskOut:
    t = get_task(w.db, w.actor, task_id, lock=True)
    docs.check_status(t.status, ("IN_PROGRESS",), "complete", LABEL)
    _require_picker(w, t)
    if _open_exceptions(w.db, t.id):
        raise Conflict("Resolve the open exceptions first.")
    unfinished = [pl.sequence for pl in t.lines if pl.status in ("PENDING", "PARTIALLY_PICKED")]
    if unfinished:
        raise Unprocessable(
            f"Lines {', '.join(map(str, unfinished))} are not fully picked."
            " Pick them or report an exception."
        )
    short = any(pl.status == "SHORT" for pl in t.lines)
    t.status = "PARTIALLY_PICKED" if short else "PICKED"
    t.completed_by, t.completed_at = w.actor.id, utcnow()
    t.version += 1
    w.db.flush()
    _record(
        w,
        t,
        AuditAction.COMPLETE,
        {"status": "IN_PROGRESS"},
        {
            "status": t.status,
            "lines": [
                {
                    "line": pl.sequence,
                    "batch": pl.batch.batch_code,
                    "crates": pl.picked_crates,
                    "kg": pl.picked_kg,
                    "status": pl.status,
                }
                for pl in t.lines
            ],
        },
    )
    return task_out(w.db, w.actor, t, detail=True)


def cancel(w: WriteContext, task_id: uuid.UUID, reason: str) -> TaskOut:
    o = orders.get_order(w.db, w.actor, get_task(w.db, w.actor, task_id).order_id, lock=True)
    t = get_task(w.db, w.actor, task_id, lock=True)
    docs.check_status(t.status, OPEN, "cancel", LABEL)
    if any(pl.picked_crates or pl.picked_kg for pl in t.lines):
        raise Conflict(
            "Stock has been picked on this task. Report exceptions instead of cancelling."
        )
    before = t.status
    t.status, t.cancelled_by, t.cancelled_at, t.cancel_reason = (
        "CANCELLED",
        w.actor.id,
        utcnow(),
        reason,
    )
    for pl in t.lines:
        pl.status = "CANCELLED"
    t.version += 1
    w.db.flush()
    _record(w, t, AuditAction.CANCEL, {"status": before}, {"status": t.status, "reason": reason})
    orders.touch(w, o)
    return task_out(w.db, w.actor, t, detail=True)
