"""Internal stock transfers (bin↔bin, rack↔rack, zone↔zone, warehouse↔warehouse).

Lifecycle:
    DRAFT → PENDING_APPROVAL → APPROVED → COMPLETED                  same warehouse
    DRAFT → PENDING_APPROVAL → APPROVED → IN_TRANSIT → COMPLETED     between warehouses
    PENDING_APPROVAL → REJECTED;  DRAFT / PENDING_APPROVAL / APPROVED → CANCELLED

The batch (and therefore grade, product and dates) never changes; no new batch is created.
Stock moves only when the transfer is executed: InventoryService posts TRANSFER_OUT at the
source and TRANSFER_IN at the destination (linked). Company-wide stock is unchanged:
on-hand + in-transit is the same before and after. In-transit stock is in no location and
is never saleable. An IN_TRANSIT transfer cannot be cancelled (it must be received).
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import utcnow
from app.models.inventory import InventoryMovement
from app.models.quality import Batch
from app.models.stock_ops import StockTransfer
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.stock_ops import TransferCreate, TransferOut, TransferUpdate, TransferWrite
from app.services import audit, crud, inventory
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import user_refs
from app.services.stock import _loc, movement_rows

ENTITY = "stock_transfer"
LABEL = "transfer"


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    ids = set(actor.warehouse_ids) or {uuid.UUID(int=0)}
    return stmt.where(
        or_(StockTransfer.source_warehouse_id.in_(ids), StockTransfer.dest_warehouse_id.in_(ids))
    )


def get_transfer(
    db: Session, actor: Actor, transfer_id: uuid.UUID, *, lock: bool = False
) -> StockTransfer:
    stmt = _scope(select(StockTransfer).where(StockTransfer.id == transfer_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=StockTransfer).execution_options(populate_existing=True)
    t = db.scalar(stmt)
    if t is None:
        raise docs.not_found("Transfer")
    return t


def is_local(t: StockTransfer) -> bool:
    return t.source_warehouse_id == t.dest_warehouse_id


def allowed_actions(actor: Actor, t: StockTransfer) -> list[str]:
    src = actor.can_access_warehouse(t.source_warehouse_id)
    dst = actor.can_access_warehouse(t.dest_warehouse_id)
    own = t.requested_by == actor.id
    may_approve = actor.has(P.TR_APPROVE) and src and dst and (not own or actor.is_super_admin)
    out: list[str] = []
    if t.status == "DRAFT" and actor.has(P.TR_REQUEST) and src and dst:
        out += ["edit", "submit"]
    if t.status == "PENDING_APPROVAL" and may_approve:
        out += ["approve", "reject"]
    if t.status == "APPROVED" and actor.has(P.TR_COMPLETE):
        if is_local(t) and src:
            out.append("complete")
        elif not is_local(t) and src:
            out.append("dispatch")
    if t.status == "IN_TRANSIT" and actor.has(P.TR_COMPLETE) and dst:
        out.append("receive")
    may_cancel = (own and actor.has(P.TR_REQUEST)) or actor.has(P.TR_APPROVE)
    if t.status in ("DRAFT", "PENDING_APPROVAL", "APPROVED") and src and dst and may_cancel:
        out.append("cancel")
    return out


def transfer_out(
    db: Session, actor: Actor, t: StockTransfer, *, detail: bool = False
) -> TransferOut:
    users = user_refs(
        db,
        {
            t.requested_by,
            t.approved_by,
            t.rejected_by,
            t.dispatched_by,
            t.completed_by,
            t.cancelled_by,
        },
    )
    whs = {
        w.id: w
        for w in db.scalars(
            select(Warehouse).where(Warehouse.id.in_({t.source_warehouse_id, t.dest_warehouse_id}))
        )
    }
    movements = []
    if detail:
        rows = list(
            db.scalars(
                select(InventoryMovement)
                .where(
                    InventoryMovement.reference_type == "transfer",
                    InventoryMovement.reference_id == t.id,
                )
                .order_by(InventoryMovement.occurred_at, InventoryMovement.movement_type.desc())
            )
        )
        movements = movement_rows(db, rows)
    return TransferOut(
        id=t.id,
        transfer_number=t.transfer_number,
        status=t.status,
        kind="SAME_WAREHOUSE" if is_local(t) else "INTER_WAREHOUSE",
        batch=docs.batch_brief(t.batch),
        source_warehouse=Ref.model_validate(whs[t.source_warehouse_id]),
        source_location=_loc(t.source_location),
        dest_warehouse=Ref.model_validate(whs[t.dest_warehouse_id]),
        dest_location=_loc(t.dest_location),
        crates=t.crates,
        kg=t.kg,
        reason=t.reason,
        notes=t.notes,
        requested_by=docs.user(users, t.requested_by),
        created_at=t.created_at,
        submitted_at=t.submitted_at,
        approved_by=docs.user(users, t.approved_by),
        approved_at=t.approved_at,
        rejected_by=docs.user(users, t.rejected_by),
        rejected_at=t.rejected_at,
        rejection_reason=t.rejection_reason,
        dispatched_by=docs.user(users, t.dispatched_by),
        dispatched_at=t.dispatched_at,
        completed_by=docs.user(users, t.completed_by),
        completed_at=t.completed_at,
        cancelled_by=docs.user(users, t.cancelled_by),
        cancelled_at=t.cancelled_at,
        cancel_reason=t.cancel_reason,
        out_movement_id=t.out_movement_id,
        in_movement_id=t.in_movement_id,
        version=t.version,
        movements=movements,
        actions=allowed_actions(actor, t),
    )


SORTS = {
    "transfer_number": StockTransfer.transfer_number,
    "created_at": StockTransfer.created_at,
    "status": StockTransfer.status,
    "completed_at": StockTransfer.completed_at,
}


def list_transfers(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    warehouse_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    kind: str | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[TransferOut], int]:
    col = SORTS.get(sort.lstrip("-"), StockTransfer.created_at)
    stmt = _scope(
        select(StockTransfer).join(Batch, Batch.id == StockTransfer.batch_id), actor
    ).order_by(
        col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last(),
        StockTransfer.transfer_number.desc(),
    )
    cond = crud.search_filter(q, StockTransfer.transfer_number, Batch.batch_code)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(StockTransfer.status.in_(status))
    if warehouse_id:
        stmt = stmt.where(
            or_(
                StockTransfer.source_warehouse_id == warehouse_id,
                StockTransfer.dest_warehouse_id == warehouse_id,
            )
        )
    if batch_id:
        stmt = stmt.where(StockTransfer.batch_id == batch_id)
    if product_id:
        stmt = stmt.where(Batch.product_id == product_id)
    if kind == "SAME_WAREHOUSE":
        stmt = stmt.where(StockTransfer.source_warehouse_id == StockTransfer.dest_warehouse_id)
    elif kind == "INTER_WAREHOUSE":
        stmt = stmt.where(StockTransfer.source_warehouse_id != StockTransfer.dest_warehouse_id)
    rows, total = crud.paginate(db, stmt, page, page_size)
    return [transfer_out(db, actor, t) for t in rows], total


def snapshot(t: StockTransfer) -> dict[str, Any]:
    return {
        "transfer_number": t.transfer_number,
        "status": t.status,
        "batch_id": t.batch_id,
        "source_location_id": t.source_location_id,
        "dest_location_id": t.dest_location_id,
        "crates": t.crates,
        "kg": t.kg,
        "reason": t.reason,
        "notes": t.notes,
    }


# ----------------------------------------------------------------------------- validation


def _validate(
    db: Session,
    actor: Actor,
    batch_id: uuid.UUID,
    source_id: uuid.UUID,
    dest_id: uuid.UUID,
    crates: int,
    kg: Decimal,
) -> tuple[Batch, WarehouseLocation, WarehouseLocation]:
    batch = docs.get_batch(db, batch_id)
    src = docs.location_in_scope(db, actor, source_id, "source_location_id", "source")
    dest = docs.location_in_scope(db, actor, dest_id, "dest_location_id", "destination")
    if src.id == dest.id:
        raise Unprocessable(
            "Source and destination must be different locations.", field="dest_location_id"
        )
    docs.check_quantity(crates, kg)
    inventory.check_dimensions(batch, crates, kg)
    try:
        docs.check_available(db, batch, src, crates, kg)
    except Unprocessable as exc:
        exc.field = "source_location_id" if exc.field == "location_id" else exc.field
        raise
    inventory.validate_destination(db, batch, dest)
    return batch, src, dest


def _validate_body(
    db: Session, actor: Actor, body: TransferWrite
) -> tuple[Batch, WarehouseLocation, WarehouseLocation]:
    return _validate(
        db,
        actor,
        body.batch_id,
        body.source_location_id,
        body.dest_location_id,
        body.crates,
        body.kg,
    )


def _revalidate(db: Session, actor: Actor, t: StockTransfer) -> None:
    _validate(db, actor, t.batch_id, t.source_location_id, t.dest_location_id, t.crates, t.kg)


def _bump(t: StockTransfer) -> None:
    t.version += 1


# ----------------------------------------------------------------------------- commands


def create(w: WriteContext, body: TransferCreate) -> TransferOut:
    db = w.db
    _batch, src, dest = _validate_body(db, w.actor, body)
    t = StockTransfer(
        transfer_number=next_number(db, "TR"),
        batch_id=body.batch_id,
        source_warehouse_id=src.warehouse_id,
        source_location_id=src.id,
        dest_warehouse_id=dest.warehouse_id,
        dest_location_id=dest.id,
        crates=body.crates,
        kg=body.kg,
        reason=body.reason,
        notes=body.notes,
        status="PENDING_APPROVAL" if body.submit else "DRAFT",
        requested_by=w.actor.id,
        submitted_at=utcnow() if body.submit else None,
    )
    db.add(t)
    db.flush()
    db.refresh(t)
    docs.record(w, ENTITY, t.id, AuditAction.CREATE, None, snapshot(t))
    if body.submit:
        docs.record(w, ENTITY, t.id, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": t.status})
    return transfer_out(db, w.actor, t, detail=True)


def update(w: WriteContext, transfer_id: uuid.UUID, body: TransferUpdate) -> TransferOut:
    db = w.db
    t = get_transfer(db, w.actor, transfer_id, lock=True)
    docs.check_status(t.status, ("DRAFT",), "edit", LABEL)
    crud.check_version(t, body.version)
    if t.requested_by != w.actor.id and not w.actor.is_super_admin:
        raise Forbidden("Only the requester can edit a draft transfer.")
    _batch, src, dest = _validate_body(db, w.actor, body)
    before = snapshot(t)
    t.batch_id = body.batch_id
    t.source_warehouse_id, t.source_location_id = src.warehouse_id, src.id
    t.dest_warehouse_id, t.dest_location_id = dest.warehouse_id, dest.id
    t.crates, t.kg, t.reason, t.notes = body.crates, body.kg, body.reason, body.notes
    _bump(t)
    db.flush()
    db.refresh(t)
    b, a = audit.diff(before, snapshot(t))
    if a:
        docs.record(w, ENTITY, t.id, AuditAction.UPDATE, b, a)
    return transfer_out(db, w.actor, t, detail=True)


def submit(w: WriteContext, transfer_id: uuid.UUID) -> TransferOut:
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    docs.check_status(t.status, ("DRAFT",), "submit", LABEL)
    _revalidate(w.db, w.actor, t)
    t.status, t.submitted_at = "PENDING_APPROVAL", utcnow()
    _bump(t)
    w.db.flush()
    docs.record(w, ENTITY, t.id, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": t.status})
    return transfer_out(w.db, w.actor, t, detail=True)


def _require_both(actor: Actor, t: StockTransfer) -> None:
    if not (
        actor.can_access_warehouse(t.source_warehouse_id)
        and actor.can_access_warehouse(t.dest_warehouse_id)
    ):
        raise Forbidden("You need access to both the source and destination warehouses.")


def approve(w: WriteContext, transfer_id: uuid.UUID) -> TransferOut:
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    docs.check_status(t.status, ("PENDING_APPROVAL",), "approve", LABEL)
    _require_both(w.actor, t)
    docs.check_not_own(w.actor, t.requested_by, LABEL)
    _revalidate(w.db, w.actor, t)
    t.status, t.approved_by, t.approved_at = "APPROVED", w.actor.id, utcnow()
    _bump(t)
    w.db.flush()
    docs.record(
        w, ENTITY, t.id, AuditAction.APPROVE, {"status": "PENDING_APPROVAL"}, {"status": t.status}
    )
    return transfer_out(w.db, w.actor, t, detail=True)


def reject(w: WriteContext, transfer_id: uuid.UUID, reason: str) -> TransferOut:
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    docs.check_status(t.status, ("PENDING_APPROVAL",), "reject", LABEL)
    _require_both(w.actor, t)
    docs.check_not_own(w.actor, t.requested_by, LABEL)
    t.status, t.rejected_by, t.rejected_at, t.rejection_reason = (
        "REJECTED",
        w.actor.id,
        utcnow(),
        reason,
    )
    _bump(t)
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        t.id,
        AuditAction.REJECT,
        {"status": "PENDING_APPROVAL"},
        {"status": t.status, "reason": reason},
    )
    return transfer_out(w.db, w.actor, t, detail=True)


def cancel(w: WriteContext, transfer_id: uuid.UUID, reason: str) -> TransferOut:
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    if t.status == "IN_TRANSIT":
        raise Conflict(
            "This transfer is in transit and cannot be cancelled. Receive it at the destination"
            " (then transfer it back if needed)."
        )
    docs.check_status(t.status, ("DRAFT", "PENDING_APPROVAL", "APPROVED"), "cancel", LABEL)
    _require_both(w.actor, t)
    own = t.requested_by == w.actor.id
    if not ((own and w.actor.has(P.TR_REQUEST)) or w.actor.has(P.TR_APPROVE)):
        raise Forbidden("Only the requester or an approver can cancel this transfer.")
    before = t.status
    t.status, t.cancelled_by, t.cancelled_at, t.cancel_reason = (
        "CANCELLED",
        w.actor.id,
        utcnow(),
        reason,
    )
    _bump(t)
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        t.id,
        AuditAction.CANCEL,
        {"status": before},
        {"status": t.status, "reason": reason},
    )
    return transfer_out(w.db, w.actor, t, detail=True)


def complete(w: WriteContext, transfer_id: uuid.UUID) -> TransferOut:
    """Same-warehouse transfer: post OUT + IN in one transaction."""
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    if not is_local(t):
        raise Conflict("This transfer is between warehouses: dispatch it, then receive it.")
    docs.check_status(t.status, ("APPROVED",), "complete", LABEL)
    if not w.actor.can_access_warehouse(t.source_warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    out, inn = inventory.transfer_local(
        w,
        transfer_id=t.id,
        batch_id=t.batch_id,
        source_location_id=t.source_location_id,
        dest_location_id=t.dest_location_id,
        crates=t.crates,
        kg=t.kg,
        notes=f"{t.transfer_number}: {t.reason}",
    )
    now = utcnow()
    t.out_movement_id, t.in_movement_id = out.movement.id, inn.movement.id
    t.dispatched_by = t.completed_by = w.actor.id
    t.dispatched_at = t.completed_at = now
    t.status = "COMPLETED"
    _bump(t)
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        t.id,
        AuditAction.COMPLETE,
        {
            "status": "APPROVED",
            "source": {
                "location": out.location.full_code,
                "crates": out.before_crates,
                "kg": out.before_kg,
            },
            "dest": {
                "location": inn.location.full_code,
                "crates": inn.before_crates,
                "kg": inn.before_kg,
            },
        },
        {
            "status": t.status,
            "source": {
                "location": out.location.full_code,
                "crates": out.after_crates,
                "kg": out.after_kg,
            },
            "dest": {
                "location": inn.location.full_code,
                "crates": inn.after_crates,
                "kg": inn.after_kg,
            },
            "movements": [str(out.movement.id), str(inn.movement.id)],
        },
    )
    return transfer_out(w.db, w.actor, t, detail=True)


def dispatch(w: WriteContext, transfer_id: uuid.UUID) -> TransferOut:
    """Inter-warehouse: stock leaves the source and is in transit (not saleable)."""
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    if is_local(t):
        raise Conflict("This transfer is within one warehouse: complete it directly.")
    docs.check_status(t.status, ("APPROVED",), "dispatch", LABEL)
    if not w.actor.can_access_warehouse(t.source_warehouse_id):
        raise Forbidden("Only staff of the source warehouse can dispatch this transfer.")
    out = inventory.transfer_out(
        w,
        transfer_id=t.id,
        batch_id=t.batch_id,
        source_location_id=t.source_location_id,
        dest_location_id=t.dest_location_id,
        crates=t.crates,
        kg=t.kg,
        notes=f"{t.transfer_number}: {t.reason}",
    )
    t.out_movement_id, t.dispatched_by, t.dispatched_at = out.movement.id, w.actor.id, utcnow()
    t.status = "IN_TRANSIT"
    _bump(t)
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        t.id,
        AuditAction.DISPATCH,
        {"status": "APPROVED", "crates": out.before_crates, "kg": out.before_kg},
        {
            "status": t.status,
            "location": out.location.full_code,
            "crates": out.after_crates,
            "kg": out.after_kg,
            "movement_id": str(out.movement.id),
        },
    )
    return transfer_out(w.db, w.actor, t, detail=True)


def receive(w: WriteContext, transfer_id: uuid.UUID) -> TransferOut:
    t = get_transfer(w.db, w.actor, transfer_id, lock=True)
    docs.check_status(t.status, ("IN_TRANSIT",), "receive", LABEL)
    if not w.actor.can_access_warehouse(t.dest_warehouse_id):
        raise Forbidden("Only staff of the destination warehouse can receive this transfer.")
    assert t.out_movement_id is not None
    inn = inventory.transfer_in(
        w,
        transfer_id=t.id,
        batch_id=t.batch_id,
        source_location_id=t.source_location_id,
        dest_location_id=t.dest_location_id,
        crates=t.crates,
        kg=t.kg,
        out_movement_id=t.out_movement_id,
        notes=f"{t.transfer_number}: {t.reason}",
    )
    t.in_movement_id, t.completed_by, t.completed_at = inn.movement.id, w.actor.id, utcnow()
    t.status = "COMPLETED"
    _bump(t)
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        t.id,
        AuditAction.RECEIVE,
        {"status": "IN_TRANSIT", "crates": inn.before_crates, "kg": inn.before_kg},
        {
            "status": t.status,
            "location": inn.location.full_code,
            "crates": inn.after_crates,
            "kg": inn.after_kg,
            "movement_id": str(inn.movement.id),
        },
    )
    return transfer_out(w.db, w.actor, t, detail=True)
