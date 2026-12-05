"""Offline synchronization (Phase 7).

A device sends queued operations. Each one is replayed through the EXISTING service that the
online endpoint uses (receiving, quality, InventoryService putaway, picking, dispatch), inside
a normal `WriteContext` whose Idempotency-Key is the client's transaction UUID. So:

- permissions and warehouse scope are checked again, with the user's permissions *now*;
- the business change, its audit entries, the idempotency record and the `sync_operations`
  row are committed in ONE transaction (or none of them is);
- a transaction can never be executed twice: a known id returns the stored outcome;
- nothing here reads or writes stock directly. The server state always wins: when it no
  longer allows an operation, the operation is recorded as REJECTED or CONFLICT (supervisor
  review) and nothing is changed. A failed dispatch is always a CONFLICT (ADR-003).
"""

import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import business_today, utcnow
from app.models.idempotency import IdempotencyRecord
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder
from app.models.quality import Batch
from app.models.sales import PickingTask, SalesOrder
from app.models.sync import Device, SyncOperation
from app.schemas.common import Page
from app.schemas.sales import PickIn
from app.schemas.sync import (
    DeviceOut,
    DeviceRef,
    DeviceRegister,
    DeviceUpdate,
    DispatchRecordIn,
    GrnRecordIn,
    InspectionRecordIn,
    OperationIn,
    OperationOut,
    OperationResult,
    PickingExceptionIn,
    PickingPickIn,
    PickingScanIn,
    PushIn,
    PushOut,
    PutawayRecordIn,
    ReviewIn,
    SyncStatusOut,
)
from app.services import audit, crud, dispatch, inventory, picking, quality, receiving, stock
from app.services.audit import AuditAction
from app.services.context import Actor, RequestMeta
from app.services.errors import (
    Conflict,
    DomainError,
    Forbidden,
    NotFound,
    Unauthorized,
    Unprocessable,
)
from app.services.idempotency import WriteContext, request_fingerprint
from app.services.numbering import next_value
from app.services.procurement import user_refs

log = logging.getLogger("invtrack.sync")

# ============================================================================ devices


def device_out(db: Session, d: Device) -> DeviceOut:
    users = user_refs(db, {d.registered_by})
    return DeviceOut(
        id=d.id,
        code=d.code,
        name=d.name,
        is_active=d.is_active,
        registered_by=users.get(d.registered_by),
        registered_at=d.created_at,
        last_seen_at=d.last_seen_at,
        last_sync_at=d.last_sync_at,
        last_batch_seq=d.last_batch_seq,
        deactivated_at=d.deactivated_at,
        version=d.version,
    )


def register_device(w: WriteContext, body: DeviceRegister, user_agent: str | None) -> DeviceOut:
    """Issue the next device code (D001, D002, …). Codes are never reused."""
    n = next_value(w.db, "DEVICE")
    d = Device(
        code=f"D{n:03d}",
        name=body.name.strip(),
        registered_by=w.actor.id,
        user_agent=(user_agent or "")[:400] or None,
        last_seen_at=utcnow(),
    )
    w.db.add(d)
    w.db.flush()
    audit.record(
        w.db,
        action=AuditAction.CREATE,
        entity_type="device",
        entity_id=d.id,
        actor_id=w.actor.id,
        meta=w.meta,
        after={"code": d.code, "name": d.name},
    )
    w.db.refresh(d)
    return device_out(w.db, d)


def get_device(db: Session, device_id: uuid.UUID, *, lock: bool = False) -> Device:
    d = db.get(Device, device_id, with_for_update={"of": Device} if lock else None)
    if d is None:
        raise NotFound("Device not registered.")
    return d


def list_devices(db: Session, page: int, page_size: int) -> tuple[list[DeviceOut], int]:
    rows, total = crud.paginate(db, select(Device).order_by(Device.code), page, page_size)
    return [device_out(db, d) for d in rows], total


def update_device(w: WriteContext, device_id: uuid.UUID, body: DeviceUpdate) -> DeviceOut:
    d = get_device(w.db, device_id, lock=True)
    crud.check_version(d, body.version)
    before = {"name": d.name, "is_active": d.is_active}
    if body.name is not None:
        d.name = body.name.strip()
    if body.is_active is not None and body.is_active != d.is_active:
        d.is_active = body.is_active
        d.deactivated_at = None if body.is_active else utcnow()
        d.deactivated_by = None if body.is_active else w.actor.id
    d.version += 1
    w.db.flush()
    after = {"name": d.name, "is_active": d.is_active}
    action = AuditAction.UPDATE
    if before["is_active"] != after["is_active"]:
        action = AuditAction.ACTIVATE if d.is_active else AuditAction.DEACTIVATE
    audit.record(
        w.db,
        action=action,
        entity_type="device",
        entity_id=d.id,
        actor_id=w.actor.id,
        meta=w.meta,
        before=before,
        after=after,
    )
    w.db.refresh(d)
    return device_out(w.db, d)


# ============================================================================ handlers


@dataclass(frozen=True)
class Done:
    result: BaseModel
    entity_type: str
    entity_id: uuid.UUID


@dataclass(frozen=True)
class Handler:
    schema: type[BaseModel]
    permissions: tuple[P, ...]
    run: Callable[[WriteContext, Any, Device], Done]
    warehouse: Callable[[Session, Any], uuid.UUID | None]


_CODE_RE = re.compile(
    r"^(?P<wh>[A-Z0-9_]+)-(?P<dev>D[0-9]{3,5})-(?P<day>[0-9]{6})-(?P<seq>[0-9]{4})$"
)


def check_offline_codes(device: Device, warehouse_code: str, codes: list[str]) -> list[int]:
    """Validate device-issued batch codes (ADR-002): `{WAREHOUSE}-{DEVICE}-{YYMMDD}-{SEQ4}`.
    Returns the sequence numbers. A code from another device or warehouse is refused."""
    if len(set(codes)) != len(codes):
        raise Unprocessable("The same batch code is used twice.", field="batch_codes")
    seqs = []
    for code in codes:
        m = _CODE_RE.match(code)
        if not m or m["wh"] != warehouse_code or m["dev"] != device.code:
            raise Unprocessable(
                f"Batch code {code} does not match this device and warehouse "
                f"(expected {warehouse_code}-{device.code}-YYMMDD-NNNN).",
                field="batch_codes",
            )
        try:
            day = datetime.strptime(m["day"], "%y%m%d").date()
        except ValueError as exc:
            raise Unprocessable(
                f"Batch code {code} has an invalid date.", field="batch_codes"
            ) from exc
        if day > business_today() + timedelta(days=1):
            raise Unprocessable(f"Batch code {code} is dated in the future.", field="batch_codes")
        if int(m["seq"]) == 0:
            raise Unprocessable(f"Batch code {code} has sequence 0.", field="batch_codes")
        seqs.append(int(m["seq"]))
    return seqs


def _grn(w: WriteContext, body: GrnRecordIn, device: Device) -> Done:
    out = receiving.create_grn(w, body.grn)
    if body.submit:
        out = receiving.submit_grn(w, out.id)
    return Done(out, "goods_receipt", out.id)


def _inspection(w: WriteContext, body: InspectionRecordIn, device: Device) -> Done:
    db = w.db
    item = db.get(GoodsReceiptItem, body.inspection.grn_item_id)
    grn = db.get(GoodsReceipt, item.grn_id) if item else None
    if grn is None or not w.actor.can_access_warehouse(grn.warehouse_id):
        raise NotFound("GRN line not found.")
    seqs = check_offline_codes(device, grn.warehouse.code, body.batch_codes)
    taken = db.scalars(select(Batch.batch_code).where(Batch.batch_code.in_(body.batch_codes))).all()
    if taken:
        raise Conflict(
            f"Batch code {', '.join(taken)} is already in use. The device's batch counter "
            "must be corrected; the code is never silently replaced.",
            field="batch_code",
        )
    insp = quality.create_inspection(w, body.inspection)
    out = quality.complete_inspection(
        w, insp.id, offline=quality.OfflineBatchCodes(device.id, list(body.batch_codes))
    )
    dev = get_device(db, device.id, lock=True)
    dev.last_batch_seq = max(dev.last_batch_seq, *seqs)
    db.flush()
    return Done(out, "quality_inspection", out.id)


def _batch_id(db: Session, body: PutawayRecordIn) -> uuid.UUID:
    if body.batch_id is not None:
        return body.batch_id
    if body.batch_code:
        bid = db.scalar(select(Batch.id).where(Batch.batch_code == body.batch_code.upper()))
        if bid is not None:
            return bid
        raise NotFound(f"Batch {body.batch_code} not found.")
    raise Unprocessable("Give the batch id or batch code.", field="batch_id")


def _putaway(w: WriteContext, body: PutawayRecordIn, device: Device) -> Done:
    op = inventory.putaway(w, _batch_id(w.db, body), body.lines, body.notes)
    out = stock.putaway_out(w.db, op)
    return Done(out, "putaway", op.id)


def _scan(w: WriteContext, body: PickingScanIn, device: Device) -> Done:
    return Done(
        picking.scan(w, body.task_id, body.line_id, body.code), "picking_task", body.task_id
    )


def _pick(w: WriteContext, body: PickingPickIn, device: Device) -> Done:
    qty = PickIn(picked_crates=body.picked_crates, picked_kg=body.picked_kg)
    return Done(picking.pick(w, body.task_id, body.line_id, qty), "picking_task", body.task_id)


def _exception(w: WriteContext, body: PickingExceptionIn, device: Device) -> Done:
    out = picking.report_exception(w, body.task_id, body.line_id, body.exception)
    return Done(out, "picking_task", body.task_id)


def _dispatch(w: WriteContext, body: DispatchRecordIn, device: Device) -> Done:
    """Create, mark ready and confirm in ONE transaction: either the dispatch is confirmed
    against current server stock and reservations, or nothing at all is recorded."""
    d = dispatch.create(w, body.dispatch)
    dispatch.ready(w, d.id)
    out = dispatch.confirm(w, d.id)
    return Done(out, "dispatch", out.id)


def _wh_grn(db: Session, b: GrnRecordIn) -> uuid.UUID | None:
    return db.scalar(select(PurchaseOrder.warehouse_id).where(PurchaseOrder.id == b.grn.po_id))


def _wh_inspection(db: Session, b: InspectionRecordIn) -> uuid.UUID | None:
    return db.scalar(
        select(GoodsReceipt.warehouse_id)
        .join(GoodsReceiptItem, GoodsReceiptItem.grn_id == GoodsReceipt.id)
        .where(GoodsReceiptItem.id == b.inspection.grn_item_id)
    )


def _wh_putaway(db: Session, b: PutawayRecordIn) -> uuid.UUID | None:
    if b.batch_id:
        return db.scalar(select(Batch.warehouse_id).where(Batch.id == b.batch_id))
    if b.batch_code:
        return db.scalar(select(Batch.warehouse_id).where(Batch.batch_code == b.batch_code.upper()))
    return None


def _wh_task(db: Session, b: Any) -> uuid.UUID | None:
    return db.scalar(select(PickingTask.warehouse_id).where(PickingTask.id == b.task_id))


def _wh_dispatch(db: Session, b: DispatchRecordIn) -> uuid.UUID | None:
    return db.scalar(select(SalesOrder.warehouse_id).where(SalesOrder.id == b.dispatch.order_id))


HANDLERS: dict[str, Handler] = {
    "grn.record": Handler(GrnRecordIn, (P.GRN_MANAGE,), _grn, _wh_grn),
    "inspection.record": Handler(InspectionRecordIn, (P.QC_INSPECT,), _inspection, _wh_inspection),
    "putaway.record": Handler(PutawayRecordIn, (P.PUTAWAY,), _putaway, _wh_putaway),
    "picking.scan": Handler(PickingScanIn, (P.PICK_COMPLETE,), _scan, _wh_task),
    "picking.pick": Handler(PickingPickIn, (P.PICK_COMPLETE,), _pick, _wh_task),
    "picking.exception": Handler(PickingExceptionIn, (P.PICK_COMPLETE,), _exception, _wh_task),
    "dispatch.record": Handler(
        DispatchRecordIn, (P.DISPATCH_CREATE, P.DISPATCH_CONFIRM), _dispatch, _wh_dispatch
    ),
}


# ============================================================================ classification


@dataclass(frozen=True)
class Outcome:
    status: str
    http_status: int
    error_code: str
    message: str
    conflict_type: str | None = None


def classify(op_type: str, exc: DomainError) -> Outcome:
    """Map a service error to a sync outcome. Server state that changed underneath the device
    is a CONFLICT (supervisor review); a request the server can never accept is REJECTED."""
    field = (exc.field or "").lower()
    msg = exc.message
    lower = msg.lower()

    def conflict(kind: str) -> Outcome:
        return Outcome("CONFLICT", exc.status_code, exc.code, msg, kind)

    def rejected(code: str | None = None) -> Outcome:
        return Outcome("REJECTED", exc.status_code, code or exc.code, msg)

    if op_type == "dispatch.record":  # ADR-003: every failed dispatch goes to review
        return conflict("DISPATCH_REJECTED")
    if isinstance(exc, (Forbidden, Unauthorized)):
        return rejected("permission_denied")
    if field == "batch_code":
        return conflict("BATCH_CODE_COLLISION")
    if field == "batch_codes":
        return rejected("invalid_batch_code")
    if isinstance(exc, NotFound):
        return conflict("STALE_REFERENCE")
    if "location" in field:
        return conflict("LOCATION_INVALID")
    if "reserv" in lower:
        return conflict("RESERVATION_CHANGED")
    if field.startswith("batch") or "expired" in lower or "quarantine" in lower:
        return conflict("BATCH_UNAVAILABLE")
    if op_type in ("putaway.record", "picking.pick") and isinstance(exc, Unprocessable):
        # quantity checks against the server's current unassigned / reserved quantities
        return conflict("INSUFFICIENT_STOCK")
    if isinstance(exc, Conflict):
        return conflict("INVALID_STATE")
    return rejected()


# ============================================================================ push


def _hash(op: OperationIn) -> str:
    body = json.dumps(
        {"payload": op.payload, "depends_on": sorted(str(d) for d in op.depends_on)},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode()
    return request_fingerprint("SYNC", f"/sync/{op.op_type}", body)


def _result(row: SyncOperation, *, replayed: bool) -> OperationResult:
    return OperationResult(
        id=row.id,
        op_type=row.op_type,
        status=row.status,
        replayed=replayed,
        http_status=row.http_status,
        error_code=row.error_code,
        message=row.error_message,
        conflict_type=row.conflict_type,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        result=row.result,
        processed_at=row.processed_at,
    )


def _transient(op: OperationIn, outcome: Outcome) -> OperationResult:
    """A refusal that is NOT recorded (e.g. the id belongs to someone else)."""
    return OperationResult(
        id=op.id,
        op_type=op.op_type,
        status=outcome.status,
        replayed=False,
        http_status=outcome.http_status,
        error_code=outcome.error_code,
        message=outcome.message,
        conflict_type=outcome.conflict_type,
        entity_type=None,
        entity_id=None,
        result=None,
        processed_at=utcnow(),
    )


def _store(
    db: Session,
    actor: Actor,
    device: Device,
    op: OperationIn,
    req_hash: str,
    warehouse_id: uuid.UUID | None,
    outcome: Outcome | None,
    done: Done | None = None,
) -> SyncOperation:
    """Insert or update the operation's row (only a BLOCKED row is ever updated)."""
    row = db.get(SyncOperation, op.id, with_for_update={"of": SyncOperation})
    if row is None:
        row = SyncOperation(
            id=op.id,
            device_id=device.id,
            user_id=actor.id,
            op_type=op.op_type,
            payload=jsonable_encoder(op.payload),
            depends_on=list(op.depends_on),
            request_hash=req_hash,
            client_created_at=op.client_created_at,
            attempts=1,
        )
        db.add(row)
    else:
        row.attempts += 1
        row.version += 1
    row.warehouse_id = warehouse_id
    row.processed_at = utcnow()
    if done is not None:
        row.status, row.http_status = "ACCEPTED", 200
        row.error_code = row.error_message = row.conflict_type = None
        row.result = jsonable_encoder(done.result)
        row.entity_type, row.entity_id = done.entity_type, done.entity_id
        row.review_status = None
    else:
        assert outcome is not None
        row.status, row.http_status = outcome.status, outcome.http_status
        row.error_code, row.error_message = outcome.error_code, outcome.message
        row.conflict_type = outcome.conflict_type
        row.review_status = "OPEN" if outcome.status == "CONFLICT" else None
        row.result = None
    db.flush()
    return row


def _process(
    db: Session, actor: Actor, meta: RequestMeta, device: Device, op: OperationIn
) -> OperationResult:
    req_hash = _hash(op)
    existing = db.get(SyncOperation, op.id)
    if existing is not None:
        if existing.user_id != actor.id:
            return _transient(
                op,
                Outcome(
                    "REJECTED", 409, "duplicate_id",
                    "This transaction id was already used by another user.",
                ),
            )  # fmt: skip
        if existing.request_hash != req_hash:
            return _transient(
                op,
                Outcome(
                    "REJECTED", 422, "duplicate_id",
                    "This transaction id was already used for different data.",
                ),
            )  # fmt: skip
        if existing.status != "BLOCKED":
            return _result(existing, replayed=True)  # final: never executed twice
    elif db.scalar(select(IdempotencyRecord.id).where(IdempotencyRecord.idempotency_key == op.id)):
        return _transient(
            op,
            Outcome(
                "REJECTED", 409, "duplicate_id",
                "This transaction id was already used for another request.",
            ),
        )  # fmt: skip

    handler = HANDLERS[op.op_type]
    try:
        body = handler.schema.model_validate(op.payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        outcome = Outcome("REJECTED", 422, "invalid", f"{loc}: {first.get('msg')}".strip(": "))
        row = _store(db, actor, device, op, req_hash, None, outcome)
        db.commit()
        return _result(row, replayed=False)
    warehouse_id = handler.warehouse(db, body)

    # Dependencies must have been ACCEPTED by the server first.
    for dep_id in op.depends_on:
        dep = db.get(SyncOperation, dep_id)
        if dep is None or dep.status != "ACCEPTED":
            state = "has not been synchronized yet" if dep is None else f"is {dep.status}"
            outcome = Outcome(
                "BLOCKED", 424, "dependency", f"Waits for transaction {dep_id}, which {state}."
            )
            row = _store(db, actor, device, op, req_hash, warehouse_id, outcome)
            db.commit()
            return _result(row, replayed=False)

    w = WriteContext(
        db=db,
        actor=actor,
        meta=RequestMeta(request_id=f"sync:{op.id}", ip=meta.ip, user_agent=meta.user_agent),
        idempotency_key=op.id,
        method="SYNC",
        path=f"/sync/{op.op_type}",
        request_hash=req_hash,
    )

    def execute() -> BaseModel:
        missing = [p for p in handler.permissions if not actor.has(p)]
        if missing:
            raise Forbidden(
                f"You no longer have permission for this operation ({', '.join(sorted(missing))})."
            )
        done = handler.run(w, body, device)
        row = _store(db, actor, device, op, req_hash, warehouse_id, None, done)
        return _result(row, replayed=False)

    try:
        response = w.run(200, execute)  # one transaction: change + audit + records
    except DomainError as exc:
        outcome = classify(op.op_type, exc)
        # Operational log for administrators: ids and codes only, never the payload.
        log.warning(
            "sync_%s op=%s type=%s device=%s user=%s code=%s conflict=%s",
            outcome.status.lower(), op.id, op.op_type, device.code, actor.id,
            outcome.error_code, outcome.conflict_type,
        )  # fmt: skip
    else:
        res = OperationResult.model_validate_json(bytes(response.body))
        if response.headers.get("Idempotent-Replay"):  # a concurrent push of the same id won
            res.replayed = True
        return res
    # The same transaction may have been accepted by a concurrent push meanwhile: its final
    # outcome is kept, never overwritten by this losing attempt.
    winner = db.get(SyncOperation, op.id, populate_existing=True)
    if winner is not None and winner.status != "BLOCKED":
        return _result(winner, replayed=True)
    row = _store(db, actor, device, op, req_hash, warehouse_id, outcome)
    db.commit()
    return _result(row, replayed=False)


def push(db: Session, actor: Actor, meta: RequestMeta, body: PushIn) -> PushOut:
    if not actor.has(P.OFFLINE_USE):
        raise Forbidden("You do not have permission to synchronize offline work.")
    device = get_device(db, body.device_id)
    if not device.is_active:
        raise Forbidden(f"Device {device.code} has been deactivated. Contact an administrator.")
    results = [_process(db, actor, meta, device, op) for op in body.operations]
    device = get_device(db, body.device_id, lock=True)
    device.last_seen_at = device.last_sync_at = utcnow()
    db.commit()
    db.refresh(device)
    return PushOut(device=device_out(db, device), results=results, server_time=utcnow())


# ============================================================================ history & review


def _visible(stmt: Any, actor: Actor, mine: bool) -> Any:
    """Reviewers see operations in their warehouses; everyone else only their own."""
    if mine or not actor.has(P.SYNC_REVIEW):
        return stmt.where(SyncOperation.user_id == actor.id)
    if actor.all_warehouses:
        return stmt
    ids = actor.warehouse_ids or {uuid.UUID(int=0)}
    return stmt.where((SyncOperation.warehouse_id.in_(ids)) | (SyncOperation.user_id == actor.id))


def operation_out(db: Session, actor: Actor, row: SyncOperation) -> OperationOut:
    users = user_refs(db, {row.user_id, row.reviewed_by})
    dev = db.get(Device, row.device_id)
    assert dev is not None
    actions = []
    if row.review_status == "OPEN" and actor.has(P.SYNC_REVIEW):
        actions = ["resolve", "dismiss"]
    return OperationOut(
        id=row.id,
        op_type=row.op_type,
        status=row.status,
        device=DeviceRef(id=dev.id, code=dev.code, name=dev.name),
        user=users.get(row.user_id),
        warehouse_id=row.warehouse_id,
        payload=row.payload,
        depends_on=list(row.depends_on),
        client_created_at=row.client_created_at,
        received_at=row.received_at,
        processed_at=row.processed_at,
        attempts=row.attempts,
        http_status=row.http_status,
        error_code=row.error_code,
        message=row.error_message,
        conflict_type=row.conflict_type,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        result=row.result,
        review_status=row.review_status,
        reviewed_by=users.get(row.reviewed_by) if row.reviewed_by else None,
        reviewed_at=row.reviewed_at,
        review_notes=row.review_notes,
        version=row.version,
        actions=actions,
    )


def list_operations(
    db: Session,
    actor: Actor,
    *,
    status: list[str] | None,
    review_status: list[str] | None,
    device_id: uuid.UUID | None,
    op_type: str | None,
    mine: bool,
    page: int,
    page_size: int,
) -> Page[OperationOut]:
    stmt = _visible(select(SyncOperation), actor, mine).order_by(
        SyncOperation.received_at.desc(), SyncOperation.id
    )
    if status:
        stmt = stmt.where(SyncOperation.status.in_(status))
    if review_status:
        stmt = stmt.where(SyncOperation.review_status.in_(review_status))
    if device_id:
        stmt = stmt.where(SyncOperation.device_id == device_id)
    if op_type:
        stmt = stmt.where(SyncOperation.op_type == op_type)
    rows, total = crud.paginate(db, stmt, page, page_size)
    _keep = crud.prefetch(db, Device, {r.device_id for r in rows})
    return Page(
        items=[operation_out(db, actor, r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_operation(
    db: Session, actor: Actor, op_id: uuid.UUID, *, lock: bool = False
) -> SyncOperation:
    stmt = _visible(select(SyncOperation).where(SyncOperation.id == op_id), actor, False)
    if lock:
        stmt = stmt.with_for_update(of=SyncOperation)
    row: SyncOperation | None = db.scalar(stmt)
    if row is None:
        raise NotFound("Sync transaction not found.")
    return row


def review(w: WriteContext, op_id: uuid.UUID, body: ReviewIn) -> OperationOut:
    """Record a supervisor's decision on a conflict. This NEVER replays the operation: the
    supervisor fixes the situation through the normal online screens if needed."""
    row = get_operation(w.db, w.actor, op_id, lock=True)
    if row.review_status != "OPEN":
        raise Conflict("This conflict has already been reviewed.")
    crud.check_version(row, body.version)
    row.review_status = body.decision
    row.reviewed_by, row.reviewed_at, row.review_notes = w.actor.id, utcnow(), body.notes
    row.version += 1
    w.db.flush()
    audit.record(
        w.db,
        action=AuditAction.RESOLVE if body.decision == "RESOLVED" else AuditAction.DISMISS,
        entity_type="sync_operation",
        entity_id=row.id,
        actor_id=w.actor.id,
        meta=w.meta,
        before={"review_status": "OPEN"},
        after={"review_status": body.decision, "notes": body.notes},
    )
    return operation_out(w.db, w.actor, row)


def status(db: Session, actor: Actor, device_id: uuid.UUID | None) -> SyncStatusOut:
    device = db.get(Device, device_id) if device_id else None
    mine = select(SyncOperation.status, func.count()).where(SyncOperation.user_id == actor.id)
    if device is not None:
        mine = mine.where(SyncOperation.device_id == device.id)
    counts = {s: int(n) for s, n in db.execute(mine.group_by(SyncOperation.status)).all()}
    open_q = _visible(
        select(func.count())
        .select_from(SyncOperation)
        .where(SyncOperation.review_status == "OPEN"),
        actor,
        False,
    )
    last = db.scalar(
        select(func.max(SyncOperation.processed_at)).where(
            SyncOperation.user_id == actor.id, SyncOperation.status == "ACCEPTED"
        )
    )
    return SyncStatusOut(
        server_time=utcnow(),
        device=device_out(db, device) if device else None,
        counts=counts,
        open_conflicts=int(db.scalar(open_q) or 0),
        last_accepted_at=last,
    )
