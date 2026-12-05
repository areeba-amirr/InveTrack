"""Dispatch: DRAFT → READY → DISPATCHED;  DRAFT / READY → CANCELLED.

Only quantities that were actually picked (on completed picking tasks) and not yet
dispatched can be put on a dispatch. Confirming posts one DISPATCH ledger row per line
through InventoryService: crates and kg are deducted independently, the order's own
reservation is consumed by the reserved part, and everything happens in one transaction,
so a failure leaves no partial deduction. A line can be dispatched only once (UNIQUE
`movement_id`, dedupe key `dispatch_line:<id>`), and an order may have several dispatches.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.permissions import P
from app.core.time import business_day_bounds_utc, utcnow
from app.models.inventory import InventoryMovement
from app.models.sales import (
    Dispatch,
    DispatchLine,
    PickingTask,
    PickingTaskLine,
    SalesOrder,
    StockReservation,
)
from app.models.warehouse import Warehouse
from app.schemas.common import Ref
from app.schemas.sales import Dispatchable, DispatchCreate, DispatchLineOut, DispatchOut
from app.services import allocation, crud, inventory
from app.services import sales_orders as orders
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import user_refs
from app.services.stock import _loc, movement_rows

ENTITY = "dispatch"
LABEL = "dispatch"
ZERO = Decimal("0")


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(Dispatch.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))


def get_dispatch(
    db: Session, actor: Actor, dispatch_id: uuid.UUID, *, lock: bool = False
) -> Dispatch:
    stmt = _scope(select(Dispatch).where(Dispatch.id == dispatch_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=Dispatch).execution_options(populate_existing=True)
    d = db.scalar(stmt)
    if d is None:
        raise NotFound("Dispatch not found.")
    return d


# ----------------------------------------------------------------------------- what can ship


@dataclass
class _Open:
    pl: PickingTaskLine
    picking_number: str
    pending_c: int
    pending_k: Decimal

    @property
    def remaining(self) -> tuple[int, Decimal]:
        return (
            self.pl.picked_crates - self.pl.dispatched_crates - self.pending_c,
            self.pl.picked_kg - self.pl.dispatched_kg - self.pending_k,
        )


def _open_lines(
    db: Session, order_id: uuid.UUID, *, exclude_dispatch: uuid.UUID | None = None
) -> dict[uuid.UUID, _Open]:
    """Picked lines of completed tasks, with what other open (draft/ready) dispatches hold."""
    rows = db.execute(
        select(PickingTaskLine, PickingTask.picking_number)
        .join(PickingTask, PickingTask.id == PickingTaskLine.task_id)
        .where(
            PickingTask.order_id == order_id,
            PickingTask.status.in_(("PICKED", "PARTIALLY_PICKED")),
            PickingTaskLine.status.in_(("PICKED", "SHORT", "PARTIALLY_PICKED")),
        )
        .order_by(PickingTask.picking_number, PickingTaskLine.sequence)
    ).all()
    out = {pl.id: _Open(pl, num, 0, ZERO) for pl, num in rows}
    pending = (
        select(
            DispatchLine.picking_line_id, func.sum(DispatchLine.crates), func.sum(DispatchLine.kg)
        )
        .join(Dispatch, Dispatch.id == DispatchLine.dispatch_id)
        .where(Dispatch.order_id == order_id, Dispatch.status.in_(("DRAFT", "READY")))
    )
    if exclude_dispatch:
        pending = pending.where(Dispatch.id != exclude_dispatch)
    for plid, c, k in db.execute(pending.group_by(DispatchLine.picking_line_id)):
        if plid in out:
            out[plid].pending_c, out[plid].pending_k = int(c or 0), Decimal(k or 0)
    return out


def dispatchable(db: Session, actor: Actor, order_id: uuid.UUID) -> list[Dispatchable]:
    o = orders.get_order(db, actor, order_id)
    ln_no = {ln.id: ln.line_no for ln in o.lines}
    out = []
    for x in _open_lines(db, o.id).values():
        rc, rk = x.remaining
        if rc <= 0 and rk <= ZERO:
            continue
        pl = x.pl
        out.append(
            Dispatchable(
                picking_line_id=pl.id,
                picking_number=x.picking_number,
                order_line_id=pl.order_line_id,
                order_line_no=ln_no[pl.order_line_id],
                batch=docs.batch_brief(pl.batch),
                location=_loc(pl.location),
                picked_crates=pl.picked_crates,
                picked_kg=pl.picked_kg,
                dispatched_crates=pl.dispatched_crates,
                dispatched_kg=pl.dispatched_kg,
                in_open_dispatch_crates=x.pending_c,
                in_open_dispatch_kg=x.pending_k,
                remaining_crates=max(rc, 0),
                remaining_kg=max(rk, ZERO),
            )
        )
    return out


# ----------------------------------------------------------------------------- read models


def allowed_actions(actor: Actor, d: Dispatch) -> list[str]:
    out: list[str] = []
    if d.status == "DRAFT" and actor.has(P.DISPATCH_CREATE):
        out.append("ready")
    if d.status == "READY" and actor.has(P.DISPATCH_CONFIRM):
        out.append("confirm")
    if d.status in ("DRAFT", "READY") and (
        actor.has(P.DISPATCH_CREATE) or actor.has(P.DISPATCH_CONFIRM)
    ):
        out.append("cancel")
    return out


def dispatch_out(db: Session, actor: Actor, d: Dispatch, *, detail: bool = False) -> DispatchOut:
    o = db.get(SalesOrder, d.order_id)
    wh = db.get(Warehouse, d.warehouse_id)
    assert o and wh
    users = user_refs(db, {d.created_by, d.ready_by, d.dispatched_by, d.cancelled_by})
    ln_no = {ln.id: ln.line_no for ln in o.lines}
    lines = []
    if detail:
        for dl in d.lines:
            pl = db.get(PickingTaskLine, dl.picking_line_id)
            assert pl
            lines.append(
                DispatchLineOut(
                    id=dl.id,
                    line_no=dl.line_no,
                    order_line_id=dl.order_line_id,
                    order_line_no=ln_no[dl.order_line_id],
                    picking_line_id=dl.picking_line_id,
                    reservation_id=dl.reservation_id,
                    batch=docs.batch_brief(dl.batch),
                    location=_loc(dl.location),
                    picked_crates=pl.picked_crates,
                    picked_kg=pl.picked_kg,
                    crates=dl.crates,
                    kg=dl.kg,
                    movement_id=dl.movement_id,
                )
            )
    movements = (
        movement_rows(
            db,
            list(
                db.scalars(
                    select(InventoryMovement).where(
                        InventoryMovement.reference_type == "dispatch",
                        InventoryMovement.reference_id == d.id,
                    )
                )
            ),
        )
        if detail
        else []
    )
    return DispatchOut(
        id=d.id,
        dispatch_number=d.dispatch_number,
        status=d.status,
        order_id=o.id,
        order_number=o.order_number,
        customer=orders.customer_ref(d.customer),
        warehouse=Ref.model_validate(wh),
        vehicle_no=d.vehicle_no,
        driver_name=d.driver_name,
        driver_phone=d.driver_phone,
        reference=d.reference,
        notes=d.notes,
        created_by=users.get(d.created_by),
        created_at=d.created_at,
        ready_by=users.get(d.ready_by) if d.ready_by else None,
        ready_at=d.ready_at,
        dispatched_by=users.get(d.dispatched_by) if d.dispatched_by else None,
        dispatched_at=d.dispatched_at,
        cancelled_by=users.get(d.cancelled_by) if d.cancelled_by else None,
        cancelled_at=d.cancelled_at,
        cancel_reason=d.cancel_reason,
        total_crates=sum(x.crates for x in d.lines),
        total_kg=sum((x.kg for x in d.lines), ZERO),
        version=d.version,
        lines=lines,
        movements=movements,
        actions=allowed_actions(actor, d),
    )


def list_dispatches(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    warehouse_id: uuid.UUID | None,
    customer_id: uuid.UUID | None,
    order_id: uuid.UUID | None,
    date_from: date | None,
    date_to: date | None,
    page: int,
    page_size: int,
) -> tuple[list[DispatchOut], int]:
    from app.models.master import Customer  # noqa: PLC0415

    stmt = _scope(
        select(Dispatch)
        .join(SalesOrder, SalesOrder.id == Dispatch.order_id)
        .join(Customer, Customer.id == Dispatch.customer_id),
        actor,
    ).order_by(Dispatch.created_at.desc(), Dispatch.dispatch_number.desc())
    cond = crud.search_filter(
        q, Dispatch.dispatch_number, SalesOrder.order_number, Customer.name, Dispatch.vehicle_no
    )
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(Dispatch.status.in_(status))
    for col, val in {
        Dispatch.warehouse_id: warehouse_id,
        Dispatch.customer_id: customer_id,
        Dispatch.order_id: order_id,
    }.items():
        if val is not None:
            stmt = stmt.where(col == val)
    if date_from:
        stmt = stmt.where(Dispatch.dispatched_at >= business_day_bounds_utc(date_from)[0])
    if date_to:
        stmt = stmt.where(Dispatch.dispatched_at < business_day_bounds_utc(date_to)[1])
    rows, total = crud.paginate(db, stmt, page, page_size)
    _keep = crud.prefetch(
        db, SalesOrder, {d.order_id for d in rows}, selectinload(SalesOrder.lines)
    )
    out = [dispatch_out(db, actor, d) for d in rows]
    del _keep
    return out, total


# ----------------------------------------------------------------------------- commands


def _record(w: WriteContext, d: Dispatch, action: AuditAction, before: Any, after: Any) -> None:
    docs.record(w, ENTITY, d.id, action, before, after)


def create(w: WriteContext, body: DispatchCreate) -> DispatchOut:
    db = w.db
    o = orders.get_order(db, w.actor, body.order_id, lock=True)
    if o.status not in ("PICKING", "PARTIALLY_DISPATCHED"):
        raise Conflict(f"Nothing has been picked for this order (it is {docs.human(o.status)}).")
    open_lines = _open_lines(db, o.id)
    if body.lines is None:
        wanted = [
            (x.pl.id, *x.remaining)
            for x in open_lines.values()
            if x.remaining[0] > 0 or x.remaining[1] > ZERO
        ]
    else:
        wanted = [(ln.picking_line_id, ln.crates, ln.kg) for ln in body.lines]
    if not wanted:
        raise Unprocessable("There is no picked stock left to dispatch for this order.")
    seen: set[uuid.UUID] = set()
    lines = []
    for n, (plid, c, k) in enumerate(wanted, start=1):
        f = f"lines.{n - 1}"
        x = open_lines.get(plid)
        if x is None:
            raise Unprocessable(
                f"Line {n}: not a completed pick of this order.", field=f"{f}.picking_line_id"
            )
        if plid in seen:
            raise Unprocessable(
                f"Line {n}: each picked line may appear once.", field=f"{f}.picking_line_id"
            )
        seen.add(plid)
        rc, rk = x.remaining
        if c == 0 and k == ZERO:
            raise Unprocessable(
                f"Line {n}: enter crates and/or kg to dispatch.", field=f"{f}.crates"
            )
        if c > rc:
            raise Unprocessable(
                f"Line {n}: only {max(rc, 0)} picked crates are left to dispatch.",
                field=f"{f}.crates",
            )
        if k > rk:
            raise Unprocessable(
                f"Line {n}: only {max(rk, ZERO)} picked kg are left to dispatch.", field=f"{f}.kg"
            )
        pl = x.pl
        lines.append(
            DispatchLine(
                line_no=n,
                order_line_id=pl.order_line_id,
                reservation_id=pl.reservation_id,
                picking_line_id=pl.id,
                batch_id=pl.batch_id,
                location_id=pl.location_id,
                crates=c,
                kg=k,
            )
        )
    d = Dispatch(
        dispatch_number=next_number(db, "DS"),
        order_id=o.id,
        customer_id=o.customer_id,
        warehouse_id=o.warehouse_id,
        status="DRAFT",
        vehicle_no=body.vehicle_no,
        driver_name=body.driver_name,
        driver_phone=body.driver_phone,
        reference=body.reference,
        notes=body.notes,
        created_by=w.actor.id,
    )
    d.lines = lines
    db.add(d)
    db.flush()
    db.refresh(d)
    _record(
        w,
        d,
        AuditAction.CREATE,
        None,
        {
            "dispatch_number": d.dispatch_number,
            "order": o.order_number,
            "lines": [
                {"batch": x.batch.batch_code, "crates": x.crates, "kg": x.kg} for x in d.lines
            ],
        },
    )
    return dispatch_out(db, w.actor, d, detail=True)


def ready(w: WriteContext, dispatch_id: uuid.UUID) -> DispatchOut:
    d = get_dispatch(w.db, w.actor, dispatch_id, lock=True)
    docs.check_status(d.status, ("DRAFT",), "mark ready", LABEL)
    d.status, d.ready_at, d.ready_by = "READY", utcnow(), w.actor.id
    d.version += 1
    w.db.flush()
    _record(w, d, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": d.status})
    return dispatch_out(w.db, w.actor, d, detail=True)


def cancel(w: WriteContext, dispatch_id: uuid.UUID, reason: str) -> DispatchOut:
    d = get_dispatch(w.db, w.actor, dispatch_id, lock=True)
    if d.status == "DISPATCHED":
        raise Conflict(
            "A confirmed dispatch cannot be cancelled: the goods have left the warehouse."
        )
    docs.check_status(d.status, ("DRAFT", "READY"), "cancel", LABEL)
    docs.require_any(w.actor, P.DISPATCH_CREATE, P.DISPATCH_CONFIRM)
    before = d.status
    d.status, d.cancelled_at, d.cancelled_by, d.cancel_reason = (
        "CANCELLED",
        utcnow(),
        w.actor.id,
        reason,
    )
    d.version += 1
    w.db.flush()
    _record(w, d, AuditAction.CANCEL, {"status": before}, {"status": d.status, "reason": reason})
    return dispatch_out(w.db, w.actor, d, detail=True)


def confirm(w: WriteContext, dispatch_id: uuid.UUID) -> DispatchOut:
    """Goods leave: post DISPATCH movements, consume reservations, update the order."""
    db = w.db
    o = orders.get_order(db, w.actor, get_dispatch(db, w.actor, dispatch_id).order_id, lock=True)
    d = get_dispatch(db, w.actor, dispatch_id, lock=True)
    if d.status == "DISPATCHED":
        raise Conflict("This dispatch has already been confirmed.")
    docs.check_status(d.status, ("READY",), "confirm", LABEL)
    if o.status not in ("PICKING", "PARTIALLY_DISPATCHED"):
        raise Conflict(f"The order is {docs.human(o.status)}.")
    posted = []
    for dl in sorted(d.lines, key=lambda x: (str(x.batch_id), str(x.location_id))):
        pl = db.scalar(
            select(PickingTaskLine)
            .where(PickingTaskLine.id == dl.picking_line_id)
            .with_for_update(of=PickingTaskLine)
            .execution_options(populate_existing=True)
        )
        r = db.scalar(
            select(StockReservation)
            .where(StockReservation.id == dl.reservation_id)
            .with_for_update(of=StockReservation)
            .execution_options(populate_existing=True)
        )
        assert pl is not None and r is not None
        if r.order_id != o.id or pl.reservation_id != r.id:
            raise Conflict(f"Line {dl.line_no}: the reservation does not belong to this order.")
        if (
            dl.crates > pl.picked_crates - pl.dispatched_crates
            or dl.kg > pl.picked_kg - pl.dispatched_kg
        ):
            raise Conflict(f"Line {dl.line_no}: more than the picked quantity left to dispatch.")
        rc, rk = allocation.remaining(r)
        # The reserved part (units the order ordered) consumes the order's own reservation.
        from_c = dl.crates if pl.to_pick_crates is not None else 0
        from_k = dl.kg if pl.to_pick_kg is not None else ZERO
        if from_c > rc or from_k > rk:
            raise Conflict(f"Line {dl.line_no}: the reservation no longer covers this quantity.")
        mv = inventory.dispatch(
            w,
            dispatch_id=d.id,
            dispatch_line_id=dl.id,
            sales_order_id=o.id,
            batch_id=dl.batch_id,
            location_id=dl.location_id,
            crates=dl.crates,
            kg=dl.kg,
            from_reserved=(from_c, from_k),
            notes=f"{d.dispatch_number} / {o.order_number} → {o.customer.name}",
        )
        dl.movement_id = mv.movement.id
        pl.dispatched_crates += dl.crates
        pl.dispatched_kg += dl.kg
        r.consumed_crates += from_c
        r.consumed_kg += from_k
        allocation.refresh_status(r)
        r.version += 1
        posted.append(
            {
                "line": dl.line_no,
                "batch": dl.batch.batch_code,
                "location": dl.location.full_code,
                "crates": dl.crates,
                "kg": dl.kg,
                "movement_id": str(mv.movement.id),
                "balance_before": [mv.before_crates, mv.before_kg],
                "balance_after": [mv.after_crates, mv.after_kg],
            }
        )
    d.status, d.dispatched_at, d.dispatched_by = "DISPATCHED", utcnow(), w.actor.id
    d.version += 1
    db.flush()
    _record(w, d, AuditAction.DISPATCH, {"status": "READY"}, {"status": d.status, "lines": posted})
    orders.touch(w, o)
    return dispatch_out(db, w.actor, d, detail=True)
