"""Wastage / spoilage records.

Lifecycle: DRAFT → PENDING_APPROVAL → APPROVED → APPLIED;  PENDING_APPROVAL → REJECTED;
DRAFT / PENDING_APPROVAL / APPROVED → CANCELLED.

Applying calls InventoryService, which posts one WASTAGE ledger row (dedupe key
"wastage:<id>", so a record can never be applied twice) and lowers the balance; it can never
go below zero. Wastage may be recorded against saleable or quarantine stock.
"""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import business_day_bounds_utc, utcnow
from app.models.inventory import InventoryMovement
from app.models.quality import Batch
from app.models.stock_ops import WastageRecord
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.stock_ops import WastageCreate, WastageOut, WastageUpdate, WastageWrite
from app.services import audit, crud, inventory
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Forbidden, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import user_refs
from app.services.stock import _loc, movement_rows

ENTITY = "wastage_record"
LABEL = "wastage record"
ZERO = Decimal("0")
#: Tolerated clock difference between client and server for `occurred_at`.
CLOCK_SKEW = timedelta(minutes=5)


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(
        WastageRecord.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)})
    )


def get_wastage(
    db: Session, actor: Actor, wastage_id: uuid.UUID, *, lock: bool = False
) -> WastageRecord:
    stmt = _scope(select(WastageRecord).where(WastageRecord.id == wastage_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=WastageRecord).execution_options(populate_existing=True)
    r = db.scalar(stmt)
    if r is None:
        raise docs.not_found("Wastage record")
    return r


def allowed_actions(actor: Actor, r: WastageRecord) -> list[str]:
    own = r.reported_by == actor.id
    may_approve = actor.has(P.WASTE_APPROVE) and (not own or actor.is_super_admin)
    out: list[str] = []
    if r.status == "DRAFT" and actor.has(P.WASTE_RECORD):
        out += ["edit", "submit"]
    if r.status == "PENDING_APPROVAL" and may_approve:
        out += ["approve", "reject"]
    if r.status == "APPROVED" and actor.has(P.WASTE_APPLY):
        out.append("apply")
    if r.status in ("DRAFT", "PENDING_APPROVAL", "APPROVED") and (
        (own and actor.has(P.WASTE_RECORD)) or actor.has(P.WASTE_APPROVE)
    ):
        out.append("cancel")
    return out


def wastage_out(db: Session, actor: Actor, r: WastageRecord, *, detail: bool = False) -> WastageOut:
    users = user_refs(
        db, {r.reported_by, r.approved_by, r.rejected_by, r.applied_by, r.cancelled_by}
    )
    cur_c, cur_k = inventory.balance_of(db, r.batch_id, r.location_id)
    movements = []
    if detail:
        movements = movement_rows(
            db,
            list(
                db.scalars(
                    select(InventoryMovement).where(
                        InventoryMovement.reference_type == "wastage",
                        InventoryMovement.reference_id == r.id,
                    )
                )
            ),
        )
    return WastageOut(
        id=r.id,
        wastage_number=r.wastage_number,
        status=r.status,
        batch=docs.batch_brief(r.batch),
        warehouse=Ref.model_validate(db.get(Warehouse, r.warehouse_id)),
        location=_loc(r.location),
        crates=r.crates,
        kg=r.kg,
        reason=r.reason,
        description=r.description,
        occurred_at=r.occurred_at,
        current_crates=cur_c,
        current_kg=cur_k,
        balance_before=docs.snapshot(r.balance_before_crates, r.balance_before_kg),
        balance_after=docs.snapshot(r.balance_after_crates, r.balance_after_kg),
        reported_by=docs.user(users, r.reported_by),
        created_at=r.created_at,
        submitted_at=r.submitted_at,
        approved_by=docs.user(users, r.approved_by),
        approved_at=r.approved_at,
        rejected_by=docs.user(users, r.rejected_by),
        rejected_at=r.rejected_at,
        rejection_reason=r.rejection_reason,
        applied_by=docs.user(users, r.applied_by),
        applied_at=r.applied_at,
        cancelled_by=docs.user(users, r.cancelled_by),
        cancelled_at=r.cancelled_at,
        cancel_reason=r.cancel_reason,
        movement_id=r.movement_id,
        version=r.version,
        movements=movements,
        actions=allowed_actions(actor, r),
    )


SORTS = {
    "wastage_number": WastageRecord.wastage_number,
    "created_at": WastageRecord.created_at,
    "occurred_at": WastageRecord.occurred_at,
    "status": WastageRecord.status,
    "kg": WastageRecord.kg,
}


def list_wastage(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    reason: str | None,
    warehouse_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    date_from: date | None,
    date_to: date | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[WastageOut], int]:
    col = SORTS.get(sort.lstrip("-"), WastageRecord.created_at)
    stmt = _scope(
        select(WastageRecord).join(Batch, Batch.id == WastageRecord.batch_id), actor
    ).order_by(
        col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last(),
        WastageRecord.wastage_number.desc(),
    )
    cond = crud.search_filter(q, WastageRecord.wastage_number, Batch.batch_code)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(WastageRecord.status.in_(status))
    for column, value in {
        WastageRecord.reason: reason,
        WastageRecord.warehouse_id: warehouse_id,
        WastageRecord.batch_id: batch_id,
        Batch.product_id: product_id,
    }.items():
        if value is not None:
            stmt = stmt.where(column == value)
    if date_from:
        stmt = stmt.where(WastageRecord.occurred_at >= business_day_bounds_utc(date_from)[0])
    if date_to:
        stmt = stmt.where(WastageRecord.occurred_at < business_day_bounds_utc(date_to)[1])
    rows, total = crud.paginate(db, stmt, page, page_size)
    return [wastage_out(db, actor, r) for r in rows], total


def snapshot(r: WastageRecord) -> dict[str, Any]:
    return {
        "wastage_number": r.wastage_number,
        "status": r.status,
        "batch_id": r.batch_id,
        "location_id": r.location_id,
        "crates": r.crates,
        "kg": r.kg,
        "reason": r.reason,
        "description": r.description,
        "occurred_at": r.occurred_at,
    }


def _occurred(value: datetime | None) -> datetime:
    if value is None:
        return utcnow()
    if value.tzinfo is None:
        raise Unprocessable("Include a timezone in the date and time.", field="occurred_at")
    if value > utcnow() + CLOCK_SKEW:
        raise Unprocessable("The loss cannot be in the future.", field="occurred_at")
    return value


def _validate(db: Session, actor: Actor, body: WastageWrite) -> WarehouseLocation:
    batch = docs.get_batch(db, body.batch_id)
    loc = docs.location_in_scope(db, actor, body.location_id, "location_id")
    docs.check_quantity(body.crates, body.kg)
    inventory.check_dimensions(batch, body.crates, body.kg)
    docs.check_available(db, batch, loc, body.crates, body.kg)
    return loc


def _revalidate(db: Session, actor: Actor, r: WastageRecord) -> None:
    batch = docs.get_batch(db, r.batch_id)
    loc = docs.location_in_scope(db, actor, r.location_id, "location_id")
    docs.check_available(db, batch, loc, r.crates, r.kg)


def create(w: WriteContext, body: WastageCreate) -> WastageOut:
    db = w.db
    loc = _validate(db, w.actor, body)
    r = WastageRecord(
        wastage_number=next_number(db, "WS"),
        batch_id=body.batch_id,
        warehouse_id=loc.warehouse_id,
        location_id=loc.id,
        crates=body.crates,
        kg=body.kg,
        reason=body.reason,
        description=body.description,
        occurred_at=_occurred(body.occurred_at),
        status="PENDING_APPROVAL" if body.submit else "DRAFT",
        reported_by=w.actor.id,
        submitted_at=utcnow() if body.submit else None,
    )
    db.add(r)
    db.flush()
    db.refresh(r)
    docs.record(w, ENTITY, r.id, AuditAction.CREATE, None, snapshot(r))
    if body.submit:
        docs.record(w, ENTITY, r.id, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": r.status})
    return wastage_out(db, w.actor, r, detail=True)


def update(w: WriteContext, wastage_id: uuid.UUID, body: WastageUpdate) -> WastageOut:
    db = w.db
    r = get_wastage(db, w.actor, wastage_id, lock=True)
    docs.check_status(r.status, ("DRAFT",), "edit", LABEL)
    crud.check_version(r, body.version)
    if r.reported_by != w.actor.id and not w.actor.is_super_admin:
        raise Forbidden("Only the person who recorded it can edit a draft wastage record.")
    loc = _validate(db, w.actor, body)
    before = snapshot(r)
    r.batch_id, r.warehouse_id, r.location_id = body.batch_id, loc.warehouse_id, loc.id
    r.crates, r.kg, r.reason, r.description = body.crates, body.kg, body.reason, body.description
    r.occurred_at = _occurred(body.occurred_at) if body.occurred_at else r.occurred_at
    r.version += 1
    db.flush()
    db.refresh(r)
    b, a = audit.diff(before, snapshot(r))
    if a:
        docs.record(w, ENTITY, r.id, AuditAction.UPDATE, b, a)
    return wastage_out(db, w.actor, r, detail=True)


def submit(w: WriteContext, wastage_id: uuid.UUID) -> WastageOut:
    r = get_wastage(w.db, w.actor, wastage_id, lock=True)
    docs.check_status(r.status, ("DRAFT",), "submit", LABEL)
    _revalidate(w.db, w.actor, r)
    r.status, r.submitted_at = "PENDING_APPROVAL", utcnow()
    r.version += 1
    w.db.flush()
    docs.record(w, ENTITY, r.id, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": r.status})
    return wastage_out(w.db, w.actor, r, detail=True)


def approve(w: WriteContext, wastage_id: uuid.UUID) -> WastageOut:
    r = get_wastage(w.db, w.actor, wastage_id, lock=True)
    docs.check_status(r.status, ("PENDING_APPROVAL",), "approve", LABEL)
    docs.check_not_own(w.actor, r.reported_by, LABEL)
    _revalidate(w.db, w.actor, r)
    r.status, r.approved_by, r.approved_at = "APPROVED", w.actor.id, utcnow()
    r.version += 1
    w.db.flush()
    docs.record(
        w, ENTITY, r.id, AuditAction.APPROVE, {"status": "PENDING_APPROVAL"}, {"status": r.status}
    )
    return wastage_out(w.db, w.actor, r, detail=True)


def reject(w: WriteContext, wastage_id: uuid.UUID, reason: str) -> WastageOut:
    r = get_wastage(w.db, w.actor, wastage_id, lock=True)
    docs.check_status(r.status, ("PENDING_APPROVAL",), "reject", LABEL)
    docs.check_not_own(w.actor, r.reported_by, LABEL)
    r.status, r.rejected_by, r.rejected_at, r.rejection_reason = (
        "REJECTED",
        w.actor.id,
        utcnow(),
        reason,
    )
    r.version += 1
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        r.id,
        AuditAction.REJECT,
        {"status": "PENDING_APPROVAL"},
        {"status": r.status, "reason": reason},
    )
    return wastage_out(w.db, w.actor, r, detail=True)


def cancel(w: WriteContext, wastage_id: uuid.UUID, reason: str) -> WastageOut:
    r = get_wastage(w.db, w.actor, wastage_id, lock=True)
    docs.check_status(r.status, ("DRAFT", "PENDING_APPROVAL", "APPROVED"), "cancel", LABEL)
    own = r.reported_by == w.actor.id
    if not ((own and w.actor.has(P.WASTE_RECORD)) or w.actor.has(P.WASTE_APPROVE)):
        raise Forbidden("Only the reporter or an approver can cancel this wastage record.")
    before = r.status
    r.status, r.cancelled_by, r.cancelled_at, r.cancel_reason = (
        "CANCELLED",
        w.actor.id,
        utcnow(),
        reason,
    )
    r.version += 1
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        r.id,
        AuditAction.CANCEL,
        {"status": before},
        {"status": r.status, "reason": reason},
    )
    return wastage_out(w.db, w.actor, r, detail=True)


def apply(w: WriteContext, wastage_id: uuid.UUID) -> WastageOut:
    r = get_wastage(w.db, w.actor, wastage_id, lock=True)
    docs.check_status(r.status, ("APPROVED",), "apply", LABEL)
    posted = inventory.apply_wastage(
        w,
        wastage_id=r.id,
        batch_id=r.batch_id,
        location_id=r.location_id,
        crates=r.crates,
        kg=r.kg,
        notes=f"{r.wastage_number} ({r.reason.replace('_', ' ').lower()}): {r.description}",
    )
    r.balance_before_crates, r.balance_before_kg = posted.before_crates, posted.before_kg
    r.balance_after_crates, r.balance_after_kg = posted.after_crates, posted.after_kg
    r.movement_id = posted.movement.id
    r.status, r.applied_by, r.applied_at = "APPLIED", w.actor.id, utcnow()
    r.version += 1
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        r.id,
        AuditAction.APPLY,
        {
            "status": "APPROVED",
            "location": posted.location.full_code,
            "crates": posted.before_crates,
            "kg": posted.before_kg,
        },
        {
            "status": r.status,
            "location": posted.location.full_code,
            "crates": posted.after_crates,
            "kg": posted.after_kg,
            "movement_id": str(posted.movement.id),
        },
    )
    return wastage_out(w.db, w.actor, r, detail=True)
