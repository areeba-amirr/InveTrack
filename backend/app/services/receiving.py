"""Goods Receiving Notes: lifecycle, verification and PO quantity updates.

Lifecycle
    DRAFT ──submit──▶ SUBMITTED ──verify──▶ VERIFIED ──reverse (reason)──▶ CANCELLED (reversed)
      ▲                  │ return (reason)
      └──────────────────┘
    DRAFT / SUBMITTED ──cancel (reason)──▶ CANCELLED

Verification is the ONLY place PO received totals increase; reversal is the only place they
decrease. Both run in one transaction that row-locks, in this order: the GRN, the PO, then
the PO lines (by id). Two verifiers working on the same PO are therefore serialized, and
each computes "remaining" from the committed totals at that moment, never from stale
values seen when the GRN was drafted.

Over-receipt: receiving more than the remaining quantity of any ordered unit requires the
`goods_receipts.approve_over_receipt` permission AND a reason; approver and time are stored.

INVENTORY BOUNDARY (Phase 2): nothing here creates batches, stock balances, ledger
movements, barcodes or bin assignments. Verified goods await quality inspection (Phase 3).
"""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import P
from app.core.time import utcnow
from app.models.master import CrateType, Supplier
from app.models.procurement import (
    RECEIVABLE_PO_STATUSES,
    GoodsReceipt,
    GoodsReceiptItem,
    PurchaseOrder,
    PurchaseOrderItem,
)
from app.models.quality import QualityInspection
from app.schemas.common import Ref
from app.schemas.procurement import (
    CrateRef,
    GradeRef,
    GRNCreate,
    GRNLineIn,
    GRNLineOut,
    GRNListItem,
    GRNOut,
    GRNTotals,
    GRNUpdate,
    GRNWrite,
    POBrief,
    ProductRef,
    UserRef,
)
from app.services import audit, crud
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import get_po, lock_items, user_refs

ZERO = Decimal("0")
ENTITY = "goods_receipt"
#: Allowed clock skew for "received in the future" checks.
FUTURE_TOLERANCE = timedelta(minutes=10)

# ----------------------------------------------------------------------------- loading


def _scope(stmt: Select[Any], actor: Actor) -> Select[Any]:
    if actor.all_warehouses:
        return stmt
    return stmt.where(GoodsReceipt.warehouse_id.in_(actor.warehouse_ids or {uuid.UUID(int=0)}))


def get_grn(db: Session, actor: Actor, grn_id: uuid.UUID, *, lock: bool = False) -> GoodsReceipt:
    stmt = select(GoodsReceipt).where(GoodsReceipt.id == grn_id)
    if lock:
        stmt = stmt.with_for_update(of=GoodsReceipt)
    grn = db.scalar(stmt)
    if grn is None or not actor.can_access_warehouse(grn.warehouse_id):
        raise NotFound("Goods receiving note not found.")
    if lock:
        db.refresh(grn)
    return grn


SORTS = {
    "grn_number": GoodsReceipt.grn_number,
    "received_at": GoodsReceipt.received_at,
    "status": GoodsReceipt.status,
    "created_at": GoodsReceipt.created_at,
    "supplier": Supplier.name,
}


def list_grns(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    po_id: uuid.UUID | None,
    supplier_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    date_from: datetime | None,
    date_to: datetime | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[GoodsReceipt], int]:
    desc = sort.startswith("-")
    col = SORTS.get(sort.lstrip("-"), GoodsReceipt.received_at)
    stmt = _scope(
        select(GoodsReceipt)
        .join(Supplier, Supplier.id == GoodsReceipt.supplier_id)
        .join(PurchaseOrder, PurchaseOrder.id == GoodsReceipt.po_id),
        actor,
    ).order_by(col.desc() if desc else col.asc(), GoodsReceipt.grn_number.desc())
    cond = crud.search_filter(
        q,
        GoodsReceipt.grn_number,
        PurchaseOrder.po_number,
        Supplier.name,
        GoodsReceipt.delivery_reference,
    )
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(GoodsReceipt.status.in_(status))
    if po_id:
        stmt = stmt.where(GoodsReceipt.po_id == po_id)
    if supplier_id:
        stmt = stmt.where(GoodsReceipt.supplier_id == supplier_id)
    if warehouse_id:
        stmt = stmt.where(GoodsReceipt.warehouse_id == warehouse_id)
    if date_from:
        stmt = stmt.where(GoodsReceipt.received_at >= date_from)
    if date_to:
        stmt = stmt.where(GoodsReceipt.received_at < date_to)
    return crud.paginate(db, stmt, page, page_size)


# ----------------------------------------------------------------------------- comparison


def compare(ordered: Any, prev: Any, received: Any) -> tuple[Any, Any, Any]:
    """(remaining_before, variance, over) for one unit. None when the unit was not ordered.

    remaining_before = max(ordered - previously_received, 0)
    variance         = received - remaining_before   (negative = short, positive = over)
    over             = max(variance, 0)
    """
    if ordered is None:
        return None, None, None
    zero = 0 * ordered
    remaining = max(ordered - prev, zero)
    if received is None:
        return remaining, None, None
    variance = received - remaining
    return remaining, variance, max(variance, zero)


def _line_view(item: GoodsReceiptItem, grn: GoodsReceipt) -> GRNLineOut:
    # Values are frozen once the GRN has been verified (also for later-reversed GRNs).
    frozen = grn.verified_at is not None
    poi = item.po_item
    if frozen:
        oc, ok = item.ordered_crates_at_verify, item.ordered_kg_at_verify
        pc, pk = item.prev_received_crates_at_verify or 0, item.prev_received_kg_at_verify or ZERO
    else:
        oc, ok = poi.ordered_crates, poi.ordered_kg
        pc, pk = poi.received_crates, poi.received_kg
    rc, vc, overc = compare(oc, pc, item.received_crates)
    rk, vk, overk = compare(ok, pk, item.net_kg)
    return GRNLineOut(
        id=item.id,
        line_no=item.line_no,
        po_item_id=item.po_item_id,
        product=ProductRef.model_validate(item.product),
        grade=GradeRef.model_validate(poi.grade) if poi.grade else None,
        crate_type=CrateRef.model_validate(item.crate_type) if item.crate_type else None,
        received_crates=item.received_crates,
        weight_method=item.weight_method,
        gross_kg=item.gross_kg,
        tare_kg=item.tare_kg,
        net_kg=item.net_kg,
        damaged_crates=item.damaged_crates,
        damaged_kg=item.damaged_kg,
        notes=item.notes,
        ordered_crates=oc,
        ordered_kg=ok,
        previously_received_crates=pc,
        previously_received_kg=pk,
        remaining_before_crates=rc,
        remaining_before_kg=rk,
        variance_crates=vc,
        variance_kg=vk,
        over_crates=item.over_crates if frozen else overc,
        over_kg=item.over_kg if frozen else overk,
        values_frozen=frozen,
    )


def _totals(grn: GoodsReceipt) -> GRNTotals:
    return GRNTotals(
        received_crates=sum(i.received_crates or 0 for i in grn.items),
        net_kg=sum((i.net_kg or ZERO for i in grn.items), ZERO),
        damaged_crates=sum(i.damaged_crates or 0 for i in grn.items),
        damaged_kg=sum((i.damaged_kg or ZERO for i in grn.items), ZERO),
    )


def _has_over(lines: list[GRNLineOut]) -> bool:
    return any((ln.over_crates or 0) > 0 or (ln.over_kg or ZERO) > 0 for ln in lines)


def allowed_actions(actor: Actor, grn: GoodsReceipt) -> list[str]:
    s = grn.status
    acts: list[str] = []
    if actor.has(P.GRN_MANAGE) and s == "DRAFT":
        acts += ["edit", "submit"]
    if actor.has(P.GRN_VERIFY) and s == "SUBMITTED":
        acts += ["verify", "return"]
    if s in ("DRAFT", "SUBMITTED") and (actor.has(P.GRN_MANAGE) or actor.has(P.GRN_VERIFY)):
        acts.append("cancel")
    if actor.has(P.GRN_VERIFY) and s == "VERIFIED":
        acts.append("reverse")
    if actor.has(P.GRN_APPROVE_OVER):
        acts.append("approve_over_receipt")
    return acts


def _po_brief(po: PurchaseOrder) -> POBrief:
    return POBrief(id=po.id, po_number=po.po_number, status=po.status, order_date=po.order_date)


def grn_out(db: Session, actor: Actor, grn: GoodsReceipt) -> GRNOut:
    users = user_refs(
        db,
        {
            grn.received_by,
            grn.created_by,
            grn.submitted_by,
            grn.verified_by,
            grn.cancelled_by,
            grn.over_receipt_approved_by,
        },
    )

    def get(user_id: uuid.UUID | None) -> UserRef | None:
        return users.get(user_id) if user_id else None

    lines = [_line_view(i, grn) for i in grn.items]
    return GRNOut(
        id=grn.id,
        grn_number=grn.grn_number,
        status=grn.status,
        purchase_order=_po_brief(grn.purchase_order),
        supplier=Ref.model_validate(grn.supplier),
        warehouse=Ref.model_validate(grn.warehouse),
        received_at=grn.received_at,
        received_by=get(grn.received_by),
        delivery_reference=grn.delivery_reference,
        vehicle_no=grn.vehicle_no,
        driver_name=grn.driver_name,
        notes=grn.notes,
        created_by=get(grn.created_by),
        created_at=grn.created_at,
        updated_at=grn.updated_at,
        submitted_at=grn.submitted_at,
        submitted_by=get(grn.submitted_by),
        returned_at=grn.returned_at,
        return_reason=grn.return_reason,
        verified_at=grn.verified_at,
        verified_by=get(grn.verified_by),
        over_receipt_reason=grn.over_receipt_reason,
        over_receipt_approved_by=get(grn.over_receipt_approved_by),
        over_receipt_approved_at=grn.over_receipt_approved_at,
        cancelled_at=grn.cancelled_at,
        cancelled_by=get(grn.cancelled_by),
        cancel_reason=grn.cancel_reason,
        reversed_at=grn.reversed_at,
        corrects_grn_id=grn.corrects_grn_id,
        version=grn.version,
        lines=lines,
        totals=_totals(grn),
        has_over_receipt=_has_over(lines),
        actions=allowed_actions(actor, grn),
    )


def grn_list_item(grn: GoodsReceipt, users: dict[uuid.UUID, UserRef]) -> GRNListItem:
    lines = [_line_view(i, grn) for i in grn.items]
    return GRNListItem(
        id=grn.id,
        grn_number=grn.grn_number,
        status=grn.status,
        purchase_order=_po_brief(grn.purchase_order),
        supplier=Ref.model_validate(grn.supplier),
        warehouse=Ref.model_validate(grn.warehouse),
        received_at=grn.received_at,
        delivery_reference=grn.delivery_reference,
        received_by=users.get(grn.received_by),
        totals=_totals(grn),
        has_over_receipt=grn.status in ("DRAFT", "SUBMITTED", "VERIFIED") and _has_over(lines),
        reversed=grn.reversed_at is not None,
        version=grn.version,
    )


def snapshot(grn: GoodsReceipt) -> dict[str, Any]:
    head = audit.snapshot(grn)
    head["lines"] = [
        {
            "line_no": i.line_no,
            "po_item_id": str(i.po_item_id),
            "received_crates": i.received_crates,
            "weight_method": i.weight_method,
            "gross_kg": audit.to_jsonable(i.gross_kg),
            "tare_kg": audit.to_jsonable(i.tare_kg),
            "net_kg": audit.to_jsonable(i.net_kg),
            "damaged_crates": i.damaged_crates,
            "damaged_kg": audit.to_jsonable(i.damaged_kg),
            "crate_type_id": str(i.crate_type_id) if i.crate_type_id else None,
        }
        for i in grn.items
    ]
    return head


def _record(
    w: WriteContext,
    grn: GoodsReceipt,
    action: AuditAction,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    audit.record(
        w.db, action=action, entity_type=ENTITY, entity_id=grn.id, actor_id=w.actor.id,
        meta=w.meta, before=before, after=after,
    )  # fmt: skip


# ----------------------------------------------------------------------------- validation


def _check_received_at(received_at: datetime, po: PurchaseOrder) -> datetime:
    if received_at.tzinfo is None:
        raise Unprocessable("Receiving time must include a timezone.", field="received_at")
    if received_at > utcnow() + FUTURE_TOLERANCE:
        raise Unprocessable("Receiving time cannot be in the future.", field="received_at")
    business_day: date = received_at.astimezone(get_settings().tz).date()
    if business_day < po.order_date:
        raise Unprocessable("Goods cannot be received before the order date.", field="received_at")
    return received_at


def _build_lines(db: Session, po: PurchaseOrder, lines: list[GRNLineIn]) -> list[GoodsReceiptItem]:
    po_items = {i.id: i for i in po.items}
    seen: set[uuid.UUID] = set()
    out: list[GoodsReceiptItem] = []
    for n, ln in enumerate(lines, start=1):
        f = f"lines.{n - 1}"
        poi = po_items.get(ln.po_item_id)
        if poi is None:
            raise Unprocessable(
                f"Line {n}: this line does not belong to the purchase order.",
                field=f"{f}.po_item_id",
            )
        if ln.po_item_id in seen:
            raise Unprocessable(
                f"Line {n}: PO line {poi.line_no} appears twice. Combine the quantities.",
                field=f"{f}.po_item_id",
            )
        seen.add(ln.po_item_id)
        product = poi.product
        if ln.received_crates is not None and not product.track_crates:
            raise Unprocessable(
                f"Line {n}: {product.name} is not tracked in crates.", field=f"{f}.received_crates"
            )
        if product.track_crates and ln.received_crates is None:
            raise Unprocessable(
                f"Line {n}: enter the number of crates received (0 if none).",
                field=f"{f}.received_crates",
            )
        if ln.weight_method is not None and not product.track_weight:
            raise Unprocessable(
                f"Line {n}: {product.name} is not tracked by weight.", field=f"{f}.net_kg"
            )
        if product.track_weight and ln.weight_method is None:
            raise Unprocessable(
                f"Line {n}: record the received weight.", field=f"{f}.weight_method"
            )
        if ln.crate_type_id is not None:
            crate = db.get(CrateType, ln.crate_type_id)
            if crate is None or not crate.is_active:
                raise Unprocessable(
                    f"Line {n}: choose an active crate type.", field=f"{f}.crate_type_id"
                )
        out.append(
            GoodsReceiptItem(
                line_no=n,
                po_id=po.id,
                po_item_id=poi.id,
                product_id=poi.product_id,
                crate_type_id=ln.crate_type_id,
                received_crates=ln.received_crates,
                weight_method=ln.weight_method,
                gross_kg=ln.gross_kg,
                tare_kg=ln.tare_kg,
                net_kg=ln.net_kg,
                damaged_crates=ln.damaged_crates,
                damaged_kg=ln.damaged_kg,
                notes=ln.notes,
            )
        )
    return out


def _apply_header(grn: GoodsReceipt, body: GRNWrite, po: PurchaseOrder) -> None:
    grn.received_at = _check_received_at(body.received_at or utcnow(), po)
    grn.delivery_reference = body.delivery_reference
    grn.vehicle_no = body.vehicle_no
    grn.driver_name = body.driver_name
    grn.notes = body.notes


def _require_receivable(actor: Actor, po: PurchaseOrder) -> None:
    if po.status not in RECEIVABLE_PO_STATUSES:
        state = po.status.replace("_", " ").lower()
        raise Conflict(
            f"Goods can only be received against an approved purchase order (this one is {state})."
        )
    if po.status == "FULLY_RECEIVED" and not actor.has(P.GRN_APPROVE_OVER):
        raise Forbidden(
            "This purchase order is fully received. "
            "Receiving more requires over-receipt authorization."
        )


def _status(grn: GoodsReceipt, allowed: tuple[str, ...], action: str) -> None:
    if grn.status not in allowed:
        raise Conflict(f"Cannot {action} a receiving note that is {grn.status.lower()}.")


def _bump(w: WriteContext, grn: GoodsReceipt) -> None:
    grn.version += 1
    grn.updated_by = w.actor.id


# ----------------------------------------------------------------------------- commands


def create_grn(w: WriteContext, body: GRNCreate) -> GRNOut:
    db = w.db
    po = get_po(db, w.actor, body.po_id, lock=True)  # serializes with PO cancel/verify
    _require_receivable(w.actor, po)
    if body.corrects_grn_id is not None:
        original = db.get(GoodsReceipt, body.corrects_grn_id)
        if original is None or original.po_id != po.id or original.reversed_at is None:
            raise Unprocessable(
                "A correction must reference a reversed receiving note of the same purchase order.",
                field="corrects_grn_id",
            )
    grn = GoodsReceipt(
        grn_number=next_number(db, "GRN"),
        po_id=po.id,
        supplier_id=po.supplier_id,
        warehouse_id=po.warehouse_id,
        received_by=w.actor.id,
        status="DRAFT",
        created_by=w.actor.id,
        updated_by=w.actor.id,
        corrects_grn_id=body.corrects_grn_id,
    )
    _apply_header(grn, body, po)
    grn.items = _build_lines(db, po, body.lines)
    db.add(grn)
    db.flush()
    db.refresh(grn)
    _record(w, grn, AuditAction.CREATE, None, snapshot(grn))
    return grn_out(db, w.actor, grn)


def update_grn(w: WriteContext, grn_id: uuid.UUID, body: GRNUpdate) -> GRNOut:
    db = w.db
    grn = get_grn(db, w.actor, grn_id, lock=True)
    _status(grn, ("DRAFT",), "edit")
    crud.check_version(grn, body.version)
    po = grn.purchase_order
    before = snapshot(grn)
    _apply_header(grn, body, po)
    grn.items.clear()
    db.flush()
    grn.items.extend(_build_lines(db, po, body.lines))
    _bump(w, grn)
    db.flush()
    db.refresh(grn)
    b, a = audit.diff(before, snapshot(grn))
    if a:
        _record(w, grn, AuditAction.UPDATE, b, a)
    return grn_out(db, w.actor, grn)


def submit_grn(w: WriteContext, grn_id: uuid.UUID) -> GRNOut:
    db = w.db
    grn = get_grn(db, w.actor, grn_id, lock=True)
    _status(grn, ("DRAFT",), "submit")
    _require_receivable(w.actor, grn.purchase_order)
    grn.status = "SUBMITTED"
    grn.submitted_at, grn.submitted_by = utcnow(), w.actor.id
    _bump(w, grn)
    db.flush()
    _record(w, grn, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": "SUBMITTED"})
    return grn_out(db, w.actor, grn)


def return_grn(w: WriteContext, grn_id: uuid.UUID, reason: str) -> GRNOut:
    db = w.db
    grn = get_grn(db, w.actor, grn_id, lock=True)
    _status(grn, ("SUBMITTED",), "return")
    grn.status = "DRAFT"
    grn.returned_at, grn.return_reason = utcnow(), reason
    _bump(w, grn)
    db.flush()
    _record(
        w, grn, AuditAction.RETURN, {"status": "SUBMITTED"}, {"status": "DRAFT", "reason": reason}
    )
    return grn_out(db, w.actor, grn)


def cancel_grn(w: WriteContext, grn_id: uuid.UUID, reason: str) -> GRNOut:
    db = w.db
    grn = get_grn(db, w.actor, grn_id, lock=True)
    if grn.status == "VERIFIED":
        raise Conflict("A verified receiving note cannot be cancelled. Reverse it instead.")
    _status(grn, ("DRAFT", "SUBMITTED"), "cancel")
    before = grn.status
    grn.status = "CANCELLED"
    grn.cancelled_at, grn.cancelled_by, grn.cancel_reason = utcnow(), w.actor.id, reason
    _bump(w, grn)
    db.flush()
    _record(
        w, grn, AuditAction.CANCEL, {"status": before}, {"status": "CANCELLED", "reason": reason}
    )
    return grn_out(db, w.actor, grn)


def _recompute_po_status(po: PurchaseOrder, items: list[PurchaseOrderItem]) -> None:
    if po.status not in RECEIVABLE_PO_STATUSES:
        return  # e.g. CANCELLED stays cancelled
    complete = all(
        (i.ordered_crates is None or i.received_crates >= i.ordered_crates)
        and (i.ordered_kg is None or i.received_kg >= i.ordered_kg)
        for i in items
    )
    anything = any(i.received_crates > 0 or i.received_kg > 0 for i in items)
    po.status = "FULLY_RECEIVED" if complete else ("PARTIALLY_RECEIVED" if anything else "APPROVED")


def verify_grn(w: WriteContext, grn_id: uuid.UUID, over_receipt_reason: str | None) -> GRNOut:
    db, actor = w.db, w.actor
    # Lock order: GRN -> PO -> PO lines (by id). Every writer that touches received totals
    # uses the same order, so concurrent verifications serialize instead of deadlocking.
    grn = get_grn(db, actor, grn_id, lock=True)
    if grn.status == "VERIFIED":
        raise Conflict("This receiving note has already been verified.")
    _status(grn, ("SUBMITTED",), "verify")
    po = get_po(db, actor, grn.po_id, lock=True)
    if po.status not in RECEIVABLE_PO_STATUSES:
        raise Conflict(
            f"The purchase order is {po.status.replace('_', ' ').lower()}; "
            "goods can no longer be received against it."
        )
    items = {i.id: i for i in lock_items(db, po)}

    over_lines: list[dict[str, Any]] = []
    for line in grn.items:
        poi = items[line.po_item_id]
        _, _, over_c = compare(poi.ordered_crates, poi.received_crates, line.received_crates)
        _, _, over_k = compare(poi.ordered_kg, poi.received_kg, line.net_kg)
        # Freeze the comparison as it stands at verification time.
        line.ordered_crates_at_verify = poi.ordered_crates
        line.ordered_kg_at_verify = poi.ordered_kg
        line.prev_received_crates_at_verify = poi.received_crates
        line.prev_received_kg_at_verify = poi.received_kg
        line.over_crates = over_c
        line.over_kg = over_k
        if (over_c or 0) > 0 or (over_k or ZERO) > 0:
            over_lines.append(
                {
                    "line_no": line.line_no,
                    "over_crates": over_c,
                    "over_kg": audit.to_jsonable(over_k),
                }
            )

    if over_lines:
        if not actor.has(P.GRN_APPROVE_OVER):
            raise Forbidden(
                f"{len(over_lines)} line(s) exceed the remaining ordered quantity. "
                "A user with over-receipt authorization must verify this receiving note."
            )
        if not over_receipt_reason:
            raise Unprocessable(
                "Enter a reason for accepting more than the remaining ordered quantity.",
                field="over_receipt_reason",
            )

    now = utcnow()
    for line in grn.items:
        poi = items[line.po_item_id]
        poi.received_crates += line.received_crates or 0
        poi.received_kg += line.net_kg or ZERO
    before_po_status = po.status
    _recompute_po_status(po, list(items.values()))
    po.version += 1

    grn.status = "VERIFIED"
    grn.verified_at, grn.verified_by = now, actor.id
    if over_lines:
        grn.over_receipt_reason = over_receipt_reason
        grn.over_receipt_approved_by, grn.over_receipt_approved_at = actor.id, now
    _bump(w, grn)
    db.flush()

    _record(
        w,
        grn,
        AuditAction.VERIFY,
        {"status": "SUBMITTED"},
        {"status": "VERIFIED", "po_status": po.status},
    )
    if over_lines:
        _record(
            w,
            grn,
            AuditAction.OVER_RECEIPT_APPROVED,
            None,
            {"reason": over_receipt_reason, "lines": over_lines},
        )
    if po.status != before_po_status:
        audit.record(
            db, action=AuditAction.UPDATE, entity_type="purchase_order", entity_id=po.id,
            actor_id=actor.id, meta=w.meta, before={"status": before_po_status},
            after={"status": po.status, "via_grn": grn.grn_number},
        )  # fmt: skip
    db.refresh(grn)
    return grn_out(db, actor, grn)


def reverse_grn(w: WriteContext, grn_id: uuid.UUID, reason: str) -> GRNOut:
    """Auditable correction of a VERIFIED GRN: its quantities are taken back off the PO and it
    becomes CANCELLED (reversed). Record the correct delivery as a new GRN that references it
    via `corrects_grn_id`. Nothing is edited in place."""
    db, actor = w.db, w.actor
    grn = get_grn(db, actor, grn_id, lock=True)
    _status(grn, ("VERIFIED",), "reverse")
    started = db.scalar(
        select(func.count())
        .select_from(QualityInspection)
        .where(QualityInspection.grn_id == grn.id, QualityInspection.status != "CANCELLED")
    )
    if started:
        raise Conflict(
            "Quality inspection has started on this receiving note, so it can no longer be "
            "reversed. Cancel the draft inspections first; completed inspections are final."
        )
    po = get_po(db, actor, grn.po_id, lock=True)
    items = {i.id: i for i in lock_items(db, po)}
    for line in grn.items:
        poi = items[line.po_item_id]
        poi.received_crates -= line.received_crates or 0
        poi.received_kg -= line.net_kg or ZERO
        if (
            poi.received_crates < 0 or poi.received_kg < 0
        ):  # defensive; the DB CHECK also enforces this
            raise Conflict(
                "Reversal would make received totals negative. Contact an administrator."
            )
    before_po_status = po.status
    _recompute_po_status(po, list(items.values()))
    po.version += 1
    now = utcnow()
    grn.status = "CANCELLED"
    grn.reversed_at = now
    grn.cancelled_at, grn.cancelled_by, grn.cancel_reason = now, actor.id, reason
    _bump(w, grn)
    db.flush()
    _record(
        w,
        grn,
        AuditAction.REVERSE,
        {"status": "VERIFIED"},
        {"status": "CANCELLED", "reason": reason, "po_status": po.status},
    )
    if po.status != before_po_status:
        audit.record(
            db, action=AuditAction.UPDATE, entity_type="purchase_order", entity_id=po.id,
            actor_id=actor.id, meta=w.meta, before={"status": before_po_status},
            after={"status": po.status, "via_reversal_of": grn.grn_number},
        )  # fmt: skip
    db.refresh(grn)
    return grn_out(db, actor, grn)
