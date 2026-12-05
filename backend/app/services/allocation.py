"""Stock availability, FEFO/FIFO allocation and reservations (Phase 5).

Eligible stock for a sales order line:
  same product · requested grade (exact; any grade when the line has none) · the order's
  fulfilment warehouse · non-quarantine batch · BIN location that is active (with its zone and
  rack) · free quantity (on hand - reserved) > 0 · actual supplier best-before not passed.
Never eligible: quarantine/rejected stock, pending putaway or inspection (not in a balance),
in-transit stock (in no location), stock reserved by other orders, expired stock.

Ranking (FEFO with FIFO fallback), per batch:
  basis BEST_BEFORE      = supplier best-before (ACTUAL)            ┐ earliest first
  basis ESTIMATED_EXPIRY = calculated shelf-life estimate (no actual) ┘ (same ordering)
  basis RECEIVED_DATE    = neither date known → FIFO by received time, after all dated stock
  ties: received time, batch code, location code.
Only an ACTUAL best-before in the past excludes stock; a passed ESTIMATE is allocatable but
flagged (`estimate_passed`). No date is ever invented.

Allocation walks the ranked list once and, per ordered unit independently, takes
min(still wanted, free) from each balance. Reservations are made by InventoryService under
the batch → balance row locks, so two orders can never reserve the same free quantity; what
cannot be covered is reported as a shortage and the line stays partially reserved.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import business_today, utcnow
from app.models.inventory import InventoryBalance
from app.models.master import Product, ProductGrade
from app.models.quality import Batch
from app.models.sales import (
    PickingTask,
    PickingTaskLine,
    SalesOrder,
    SalesOrderLine,
    StockReservation,
)
from app.models.stock_ops import StockTransfer
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.procurement import GradeRef, ProductRef
from app.schemas.sales import (
    AllocationResult,
    Availability,
    AvailabilityRow,
    AvailabilityTotals,
    LineAllocation,
    PlannedPiece,
    ReservationOut,
    UnitQty,
)
from app.services import crud, inventory
from app.services import sales_orders as orders
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.procurement import user_refs
from app.services.stock import _loc

ZERO = Decimal("0")
CAN_ALLOCATE = ("CONFIRMED", "PARTIALLY_RESERVED", "RESERVED", "PICKING", "PARTIALLY_DISPATCHED")


# ----------------------------------------------------------------------------- ranking


def allocation_basis(b: Batch) -> tuple[str, date]:
    if b.supplier_best_before is not None:
        return "BEST_BEFORE", b.supplier_best_before
    if b.estimated_expiry_date is not None:
        return "ESTIMATED_EXPIRY", b.estimated_expiry_date
    return "RECEIVED_DATE", b.received_date


@dataclass
class Candidate:
    balance: InventoryBalance
    batch: Batch
    location: WarehouseLocation
    basis: str
    basis_date: date
    free_c: int
    free_k: Decimal
    eligible: bool
    excluded_reason: str | None
    estimate_passed: bool
    rank: int | None = None


def _location_usable(db: Session, loc: WarehouseLocation, cache: dict[uuid.UUID, bool]) -> bool:
    if loc.id in cache:
        return cache[loc.id]
    ok = loc.is_active and inventory._ancestors_active(db, loc)
    cache[loc.id] = ok
    return ok


def candidates(
    db: Session, *, product_id: uuid.UUID, grade_id: uuid.UUID | None, warehouse_id: uuid.UUID
) -> list[Candidate]:
    """Saleable balances for a product in a warehouse, ranked FEFO/FIFO; ineligible ones kept
    (unranked) with the reason, for the availability view."""
    today = business_today()
    stmt = (
        select(InventoryBalance, Batch, WarehouseLocation)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id)
        .where(
            InventoryBalance.product_id == product_id,
            InventoryBalance.warehouse_id == warehouse_id,
            InventoryBalance.is_quarantine.is_(False),
            InventoryBalance.location_type == "BIN",
            (InventoryBalance.crates > 0) | (InventoryBalance.kg > 0),
        )
    )
    if grade_id is not None:
        stmt = stmt.where(Batch.grade_id == grade_id)
    cache: dict[uuid.UUID, bool] = {}
    out: list[Candidate] = []
    for bal, b, loc in db.execute(stmt).unique():
        basis, d = allocation_basis(b)
        free_c, free_k = bal.crates - bal.reserved_crates, bal.kg - bal.reserved_kg
        reason = None
        if basis == "BEST_BEFORE" and d < today:
            reason = f"Best-before {d.isoformat()} has passed"
        elif not _location_usable(db, loc, cache):
            reason = f"Location {loc.full_code} (or its zone/rack) is inactive"
        elif free_c <= 0 and free_k <= ZERO:
            reason = "Fully reserved by other orders"
        out.append(
            Candidate(
                bal,
                b,
                loc,
                basis,
                d,
                free_c,
                free_k,
                reason is None,
                reason,
                basis == "ESTIMATED_EXPIRY" and d < today,
            )
        )
    out.sort(
        key=lambda c: (
            not c.eligible,
            c.basis == "RECEIVED_DATE",  # dated stock first; FIFO fallback after
            c.basis_date,
            c.batch.received_at,
            c.batch.batch_code,
            c.location.full_code,
        )
    )
    rank = 0
    for c in out:
        if c.eligible:
            rank += 1
            c.rank = rank
    return out


# ----------------------------------------------------------------------------- availability


def _in_transit(
    db: Session, product_id: uuid.UUID, grade_id: uuid.UUID | None, wh: uuid.UUID
) -> tuple[int, Decimal]:
    stmt = (
        select(func.sum(StockTransfer.crates), func.sum(StockTransfer.kg))
        .join(Batch, Batch.id == StockTransfer.batch_id)
        .where(
            StockTransfer.status == "IN_TRANSIT",
            StockTransfer.dest_warehouse_id == wh,
            Batch.product_id == product_id,
            Batch.is_quarantine.is_(False),
        )
    )
    if grade_id:
        stmt = stmt.where(Batch.grade_id == grade_id)
    c, k = db.execute(stmt).one()
    return int(c or 0), Decimal(k or 0)


def availability(
    db: Session,
    actor: Actor,
    *,
    product_id: uuid.UUID,
    grade_id: uuid.UUID | None,
    warehouse_id: uuid.UUID,
) -> Availability:
    if not actor.can_access_warehouse(warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    prod = db.get(Product, product_id)
    wh = db.get(Warehouse, warehouse_id)
    if prod is None:
        raise Unprocessable("Product not found.", field="product_id")
    if wh is None:
        raise Unprocessable("Warehouse not found.", field="warehouse_id")
    grade = db.get(ProductGrade, grade_id) if grade_id else None
    if grade_id and grade is None:
        raise Unprocessable("Grade not found.", field="grade_id")
    cands = candidates(db, product_id=product_id, grade_id=grade_id, warehouse_id=warehouse_id)
    phys_c = sum(c.balance.crates for c in cands)
    phys_k = sum((c.balance.kg for c in cands), ZERO)
    res_c = sum(c.balance.reserved_crates for c in cands)
    res_k = sum((c.balance.reserved_kg for c in cands), ZERO)
    avail = [c for c in cands if c.eligible]
    expired = [
        c for c in cands if c.excluded_reason and c.excluded_reason.startswith("Best-before")
    ]
    q_c, q_k = db.execute(
        select(func.sum(InventoryBalance.crates), func.sum(InventoryBalance.kg)).where(
            InventoryBalance.product_id == product_id,
            InventoryBalance.warehouse_id == warehouse_id,
            InventoryBalance.is_quarantine.is_(True),
        )
    ).one()
    pend = select(func.sum(Batch.unassigned_crates), func.sum(Batch.unassigned_kg)).where(
        Batch.product_id == product_id,
        Batch.warehouse_id == warehouse_id,
        Batch.is_quarantine.is_(False),
    )
    if grade_id:
        pend = pend.where(Batch.grade_id == grade_id)
    p_c, p_k = db.execute(pend).one()
    t_c, t_k = _in_transit(db, product_id, grade_id, warehouse_id)
    return Availability(
        product=ProductRef.model_validate(prod),
        grade=GradeRef.model_validate(grade) if grade else None,
        warehouse=Ref.model_validate(wh),
        business_date=business_today(),
        totals=AvailabilityTotals(
            physical_crates=phys_c,
            physical_kg=phys_k,
            reserved_crates=res_c,
            reserved_kg=res_k,
            available_crates=sum(max(c.free_c, 0) for c in avail),
            available_kg=sum((max(c.free_k, ZERO) for c in avail), ZERO),
            expired_crates=sum(c.balance.crates - c.balance.reserved_crates for c in expired),
            expired_kg=sum((c.balance.kg - c.balance.reserved_kg for c in expired), ZERO),
            quarantine_crates=int(q_c or 0),
            quarantine_kg=Decimal(q_k or 0),
            in_transit_crates=t_c,
            in_transit_kg=t_k,
            pending_putaway_crates=int(p_c or 0),
            pending_putaway_kg=Decimal(p_k or 0),
        ),
        rows=[
            AvailabilityRow(
                balance_id=c.balance.id,
                batch=docs.batch_brief(c.batch),
                warehouse=Ref.model_validate(wh),
                location=_loc(c.location),
                on_hand_crates=c.balance.crates,
                on_hand_kg=c.balance.kg,
                reserved_crates=c.balance.reserved_crates,
                reserved_kg=c.balance.reserved_kg,
                available_crates=max(c.free_c, 0) if c.eligible else 0,
                available_kg=max(c.free_k, ZERO) if c.eligible else ZERO,
                allocation_basis=c.basis,
                allocation_date=c.basis_date,
                rank=c.rank,
                eligible=c.eligible,
                excluded_reason=c.excluded_reason,
                estimate_passed=c.estimate_passed,
                received_date=c.batch.received_date,
                supplier_best_before=c.batch.supplier_best_before,
                estimated_expiry_date=c.batch.estimated_expiry_date,
            )
            for c in cands
        ],
    )


# ----------------------------------------------------------------------------- allocation


def _piece(c: Candidate, crates: int, kg: Decimal, res_id: uuid.UUID | None = None) -> PlannedPiece:
    return PlannedPiece(
        batch=docs.batch_brief(c.batch),
        location=_loc(c.location),
        crates=crates,
        kg=kg,
        allocation_basis=c.basis,
        allocation_date=c.basis_date,
        rank=c.rank or 0,
        estimate_passed=c.estimate_passed,
        reservation_id=res_id,
    )


def _line_result(
    ln: SalesOrderLine,
    want: tuple[int, Decimal],
    got: tuple[int, Decimal],
    pieces: list[PlannedPiece],
    eligible: int,
) -> LineAllocation:
    sc, sk = want[0] - got[0], want[1] - got[1]
    msg = None
    if sc > 0 or sk > ZERO:
        grade = f" grade {ln.grade.name}" if ln.grade else ""
        msg = (
            f"Short by {sc} crates / {sk} kg: no further eligible{grade} stock of {ln.product.name}"
            " in this warehouse."
            if eligible
            else f"No eligible{grade} stock of {ln.product.name} in this warehouse."
        )
    return LineAllocation(
        order_line_id=ln.id,
        line_no=ln.line_no,
        product=ProductRef.model_validate(ln.product),
        grade=GradeRef.model_validate(ln.grade) if ln.grade else None,
        wanted=UnitQty(
            crates=want[0] if ln.ordered_crates else None, kg=want[1] if ln.ordered_kg else None
        ),
        allocated=UnitQty(
            crates=got[0] if ln.ordered_crates else None, kg=got[1] if ln.ordered_kg else None
        ),
        shortage=UnitQty(
            crates=sc if ln.ordered_crates else None, kg=sk if ln.ordered_kg else None
        ),
        pieces=pieces,
        message=msg,
    )


def _check_order(o: SalesOrder, *, preview: bool = False) -> None:
    # A preview (reserves nothing) is also useful while an order awaits confirmation.
    if o.status not in CAN_ALLOCATE and not (preview and o.status == "SUBMITTED"):
        raise Conflict(
            f"Stock can only be allocated to confirmed orders (this one is {docs.human(o.status)})."
        )


def preview(db: Session, actor: Actor, order_id: uuid.UUID) -> AllocationResult:
    """The FEFO/FIFO plan for what is still unreserved, without reserving anything."""
    o = orders.get_order(db, actor, order_id)
    _check_order(o, preview=True)
    totals = orders.line_totals(db, o)
    taken: dict[uuid.UUID, tuple[int, Decimal]] = {}  # within this plan, across lines
    lines = []
    for ln in o.lines:
        want = orders.wanted(ln, totals[ln.id])
        need_c, need_k = want
        pieces: list[PlannedPiece] = []
        cands = [
            c
            for c in candidates(
                db, product_id=ln.product_id, grade_id=ln.grade_id, warehouse_id=o.warehouse_id
            )
            if c.eligible
        ]
        for c in cands:
            if need_c == 0 and need_k == ZERO:
                break
            used_c, used_k = taken.get(c.balance.id, (0, ZERO))
            tc, tk = min(need_c, c.free_c - used_c), min(need_k, c.free_k - used_k)
            tc, tk = max(tc, 0), max(tk, ZERO)
            if tc or tk:
                pieces.append(_piece(c, tc, tk))
                taken[c.balance.id] = (used_c + tc, used_k + tk)
                need_c, need_k = need_c - tc, need_k - tk
        lines.append(
            _line_result(ln, want, (want[0] - need_c, want[1] - need_k), pieces, len(cands))
        )
    return AllocationResult(
        order_id=o.id,
        order_number=o.order_number,
        mode="preview",
        lines=lines,
        fully_allocated=all(not (x.shortage.crates or x.shortage.kg) for x in lines),
        order_status=o.status,
    )


def allocate(w: WriteContext, order_id: uuid.UUID) -> AllocationResult:
    """Reserve stock for every still-unreserved ordered quantity (one transaction)."""
    db = w.db
    o = orders.get_order(db, w.actor, order_id, lock=True)
    _check_order(o)
    totals = orders.line_totals(db, o)
    lines = []
    made: list[dict[str, Any]] = []
    for ln in o.lines:
        want = orders.wanted(ln, totals[ln.id])
        need_c, need_k = want
        pieces: list[PlannedPiece] = []
        cands = [
            c
            for c in candidates(
                db, product_id=ln.product_id, grade_id=ln.grade_id, warehouse_id=o.warehouse_id
            )
            if c.eligible
        ]
        for c in cands:
            if need_c == 0 and need_k == ZERO:
                break
            got = inventory.reserve_up_to(
                db,
                batch_id=c.batch.id,
                location_id=c.location.id,
                want_crates=need_c,
                want_kg=need_k,
            )
            if not (got.crates or got.kg):
                continue  # taken meanwhile by another order
            r = StockReservation(
                order_id=o.id,
                order_line_id=ln.id,
                batch_id=c.batch.id,
                warehouse_id=o.warehouse_id,
                location_id=c.location.id,
                reserved_crates=got.crates,
                reserved_kg=got.kg,
                allocation_basis=c.basis,
                allocation_date=c.basis_date,
                allocation_rank=c.rank or 0,
                created_by=w.actor.id,
            )
            db.add(r)
            db.flush()
            pieces.append(_piece(c, got.crates, got.kg, r.id))
            made.append(
                {
                    "reservation_id": str(r.id),
                    "line_no": ln.line_no,
                    "batch": c.batch.batch_code,
                    "location": c.location.full_code,
                    "crates": got.crates,
                    "kg": str(got.kg),
                    "basis": c.basis,
                    "date": c.basis_date.isoformat(),
                    "rank": c.rank,
                    "balance_reserved_after": [got.reserved_crates, str(got.reserved_kg)],
                }
            )
            need_c, need_k = need_c - got.crates, need_k - got.kg
        lines.append(
            _line_result(ln, want, (want[0] - need_c, want[1] - need_k), pieces, len(cands))
        )
    before = o.status
    orders.recompute_status(db, o)
    o.version += 1
    db.flush()
    orders.record(
        w,
        o,
        AuditAction.ALLOCATE,
        {"status": before},
        {
            "status": o.status,
            "reservations": made,
            "shortages": [
                {"line_no": x.line_no, "crates": x.shortage.crates, "kg": str(x.shortage.kg)}
                for x in lines
                if x.shortage.crates or x.shortage.kg
            ],
        },
    )
    return AllocationResult(
        order_id=o.id,
        order_number=o.order_number,
        mode="allocate",
        lines=lines,
        fully_allocated=all(not (x.shortage.crates or x.shortage.kg) for x in lines),
        order_status=o.status,
    )


# ----------------------------------------------------------------------------- reservations


def remaining(r: StockReservation) -> tuple[int, Decimal]:
    return (
        r.reserved_crates - r.consumed_crates - r.released_crates,
        r.reserved_kg - r.consumed_kg - r.released_kg,
    )


def refresh_status(r: StockReservation, *, closed_as: str = "RELEASED") -> None:
    rc, rk = remaining(r)
    consumed = r.consumed_crates > 0 or r.consumed_kg > ZERO
    if rc == 0 and rk == ZERO:
        r.status = "CONSUMED" if consumed else closed_as
    else:
        r.status = "PARTIALLY_CONSUMED" if consumed else "ACTIVE"


def release_part(
    w: WriteContext,
    r: StockReservation,
    crates: int,
    kg: Decimal,
    reason: str,
    *,
    closed_as: str = "RELEASED",
) -> None:
    """Give back part (or all) of a reservation's remainder via InventoryService."""
    rc, rk = remaining(r)
    crates, kg = min(crates, rc), min(kg, rk)
    if crates or kg:
        inventory.release(
            w.db, batch_id=r.batch_id, location_id=r.location_id, crates=crates, kg=kg
        )
        r.released_crates += crates
        r.released_kg += kg
    r.released_at, r.released_by, r.release_reason = utcnow(), w.actor.id, reason
    refresh_status(r, closed_as=closed_as)
    r.version += 1
    w.db.flush()


def _on_open_picking(db: Session, r: StockReservation) -> bool:
    return bool(
        db.scalar(
            select(func.count())
            .select_from(PickingTaskLine)
            .join(PickingTask, PickingTask.id == PickingTaskLine.task_id)
            .where(
                PickingTaskLine.reservation_id == r.id,
                PickingTask.status.in_(("PENDING", "ASSIGNED", "IN_PROGRESS", "EXCEPTION")),
                PickingTaskLine.status != "CANCELLED",
            )
        )
    )


def release_all(w: WriteContext, o: SalesOrder, reason: str, *, cancelled: bool) -> list[str]:
    out = []
    for r in w.db.scalars(
        select(StockReservation)
        .where(
            StockReservation.order_id == o.id,
            StockReservation.status.in_(("ACTIVE", "PARTIALLY_CONSUMED")),
        )
        .order_by(StockReservation.batch_id, StockReservation.location_id)
        .with_for_update(of=StockReservation)
    ):
        rc, rk = remaining(r)
        release_part(w, r, rc, rk, reason, closed_as="CANCELLED" if cancelled else "RELEASED")
        out.append(str(r.id))
    return out


def release(w: WriteContext, reservation_id: uuid.UUID, reason: str) -> ReservationOut:
    db = w.db
    r = db.get(StockReservation, reservation_id)
    if r is None or not w.actor.can_access_warehouse(r.warehouse_id):
        raise NotFound("Reservation not found.")
    o = orders.get_order(db, w.actor, r.order_id, lock=True)
    r = db.scalar(
        select(StockReservation)
        .where(StockReservation.id == reservation_id)
        .with_for_update(of=StockReservation)
        .execution_options(populate_existing=True)
    )
    assert r is not None
    if r.status not in ("ACTIVE", "PARTIALLY_CONSUMED"):
        raise Conflict(f"This reservation is already {docs.human(r.status)}.")
    if _on_open_picking(db, r):
        raise Conflict(
            "This reservation is on an open picking task. Cancel the task or resolve it first."
        )
    rc, rk = remaining(r)
    release_part(w, r, rc, rk, reason)
    before = o.status
    orders.recompute_status(db, o)
    o.version += 1
    db.flush()
    orders.record(
        w,
        o,
        AuditAction.RELEASE,
        {"status": before},
        {
            "status": o.status,
            "reservation_id": str(r.id),
            "batch": r.batch.batch_code,
            "location": r.location.full_code,
            "crates": rc,
            "kg": str(rk),
            "reason": reason,
        },
    )
    return reservation_out(db, w.actor, r)


def reservation_out(db: Session, actor: Actor, r: StockReservation) -> ReservationOut:
    o = db.get(SalesOrder, r.order_id)
    ln = db.get(SalesOrderLine, r.order_line_id)
    wh = db.get(Warehouse, r.warehouse_id)
    assert o and ln and wh
    users = user_refs(db, {r.created_by, r.released_by})
    rc, rk = remaining(r)
    actions = []
    if (
        actor.has(P.RES_RELEASE)
        and r.status in ("ACTIVE", "PARTIALLY_CONSUMED")
        and not _on_open_picking(db, r)
    ):
        actions.append("release")
    return ReservationOut(
        id=r.id,
        order_id=o.id,
        order_number=o.order_number,
        order_line_id=ln.id,
        line_no=ln.line_no,
        batch=docs.batch_brief(r.batch),
        warehouse=Ref.model_validate(wh),
        location=_loc(r.location),
        reserved_crates=r.reserved_crates,
        reserved_kg=r.reserved_kg,
        consumed_crates=r.consumed_crates,
        consumed_kg=r.consumed_kg,
        released_crates=r.released_crates,
        released_kg=r.released_kg,
        remaining_crates=rc,
        remaining_kg=rk,
        status=r.status,
        allocation_basis=r.allocation_basis,
        allocation_date=r.allocation_date,
        allocation_rank=r.allocation_rank,
        estimate_passed=r.allocation_basis == "ESTIMATED_EXPIRY"
        and r.allocation_date < business_today(),
        created_by=users.get(r.created_by),
        created_at=r.created_at,
        released_at=r.released_at,
        released_by=users.get(r.released_by) if r.released_by else None,
        release_reason=r.release_reason,
        actions=actions,
    )


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(
        StockReservation.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)})
    )


def list_reservations(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    warehouse_id: uuid.UUID | None,
    order_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[ReservationOut], int]:
    stmt = _scope(
        select(StockReservation)
        .join(SalesOrder, SalesOrder.id == StockReservation.order_id)
        .join(Batch, Batch.id == StockReservation.batch_id),
        actor,
    ).order_by(StockReservation.created_at.desc(), StockReservation.allocation_rank)
    cond = crud.search_filter(q, SalesOrder.order_number, Batch.batch_code)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(StockReservation.status.in_(status))
    for col, val in {
        StockReservation.warehouse_id: warehouse_id,
        StockReservation.order_id: order_id,
        StockReservation.batch_id: batch_id,
    }.items():
        if val is not None:
            stmt = stmt.where(col == val)
    rows, total = crud.paginate(db, stmt, page, page_size)
    _keep = (
        crud.prefetch(db, SalesOrder, {r.order_id for r in rows}),
        crud.prefetch(db, SalesOrderLine, {r.order_line_id for r in rows}),
    )
    out = [reservation_out(db, actor, r) for r in rows]
    del _keep
    return out, total
