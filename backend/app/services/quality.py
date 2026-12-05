"""Quality inspection of verified GRN lines, and batch creation.

Lifecycle:  DRAFT ──complete──▶ COMPLETED (creates batches)      DRAFT ──cancel──▶ CANCELLED

Quantity rules for a GRN line (crates and kg independently):
    Σ classified by COMPLETED inspections (accepted + rejected)  ≤  received
    remaining (pending inspection) = received − Σ classified        → never stock
A FINAL inspection closes the line; any remaining difference is recorded on it as
`unaccounted_*` with a mandatory `variance_reason` (sorting loss, scale variance, …).

Completing an inspection creates ONE batch per result (grade) in the same transaction:
rejection grades create QUARANTINE batches. `batches.inspection_result_id` is UNIQUE, so a
repeated submission can never create duplicate batches. Batches are not stock until they are
put away through InventoryService.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, and_, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import P
from app.core.time import business_day_bounds_utc, business_today, utcnow
from app.models.master import ProductGrade, ShelfLifeRule
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrderItem
from app.models.quality import Batch, InspectionResult, QualityInspection
from app.schemas.common import Ref
from app.schemas.procurement import GradeRef, ProductRef
from app.schemas.quality import (
    GRNLineRef,
    InspectionCreate,
    InspectionListItem,
    InspectionOut,
    InspectionTotals,
    InspectionUpdate,
    InspectionWrite,
    LineQty,
    PendingLine,
    QualitySummary,
    ResultOut,
)
from app.services import audit, crud
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number, next_value
from app.services.procurement import user_refs

ZERO = Decimal("0")
ENTITY = "quality_inspection"
FUTURE_TOLERANCE = timedelta(minutes=10)

# ----------------------------------------------------------------------------- line quantities


def classified_totals(
    db: Session, grn_item_id: uuid.UUID, exclude: uuid.UUID | None = None
) -> dict[str, Any]:
    """Σ crates/kg of COMPLETED inspections on a GRN line, split accepted / rejected."""
    stmt = (
        select(
            InspectionResult.is_rejection,
            func.coalesce(func.sum(InspectionResult.crates), 0),
            func.coalesce(func.sum(InspectionResult.kg), 0),
        )
        .join(QualityInspection, QualityInspection.id == InspectionResult.inspection_id)
        .where(
            QualityInspection.grn_item_id == grn_item_id, QualityInspection.status == "COMPLETED"
        )
        .group_by(InspectionResult.is_rejection)
    )
    if exclude is not None:
        stmt = stmt.where(QualityInspection.id != exclude)
    out: dict[str, Any] = {"acc_c": 0, "acc_k": ZERO, "rej_c": 0, "rej_k": ZERO}
    for is_rej, c, k in db.execute(stmt):
        key = "rej" if is_rej else "acc"
        out[f"{key}_c"] += int(c or 0)
        out[f"{key}_k"] += Decimal(k or 0)
    return out


def _line_qty(item: GoodsReceiptItem, t: dict[str, Any]) -> LineQty:
    p = item.product
    rc = item.received_crates if p.track_crates else None
    rk = item.net_kg if p.track_weight else None
    cc = t["acc_c"] + t["rej_c"]
    ck = t["acc_k"] + t["rej_k"]
    return LineQty(
        received_crates=rc,
        received_kg=rk,
        classified_crates=cc if rc is not None else None,
        classified_kg=ck if rk is not None else None,
        accepted_crates=t["acc_c"] if rc is not None else None,
        accepted_kg=t["acc_k"] if rk is not None else None,
        rejected_crates=t["rej_c"] if rc is not None else None,
        rejected_kg=t["rej_k"] if rk is not None else None,
        remaining_crates=max((rc or 0) - cc, 0) if rc is not None else None,
        remaining_kg=max((rk or ZERO) - ck, ZERO) if rk is not None else None,
    )


def _is_closed(db: Session, grn_item_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(
            select(func.count())
            .select_from(QualityInspection)
            .where(
                QualityInspection.grn_item_id == grn_item_id,
                QualityInspection.status == "COMPLETED",
                QualityInspection.is_final.is_(True),
            )
        )
    )


# ----------------------------------------------------------------------------- loading & reads


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor, col: Any) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(col.in_(actor.warehouse_ids or {uuid.UUID(int=0)}))


def get_inspection(
    db: Session, actor: Actor, inspection_id: uuid.UUID, *, lock: bool = False
) -> QualityInspection:
    stmt = select(QualityInspection).where(QualityInspection.id == inspection_id)
    if lock:
        stmt = stmt.with_for_update(of=QualityInspection).execution_options(populate_existing=True)
    insp = db.scalar(stmt)
    if insp is None or not actor.can_access_warehouse(insp.warehouse_id):
        raise NotFound("Inspection not found.")
    return insp


def _lock_grn_item(db: Session, actor: Actor, grn_item_id: uuid.UUID) -> GoodsReceiptItem:
    item = db.scalar(
        select(GoodsReceiptItem)
        .where(GoodsReceiptItem.id == grn_item_id)
        .with_for_update(of=GoodsReceiptItem)
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise NotFound("Receiving note line not found.")
    grn = db.get(GoodsReceipt, item.grn_id)
    if grn is None or not actor.can_access_warehouse(grn.warehouse_id):
        raise NotFound("Receiving note line not found.")
    return item


def _grn_ref(item: GoodsReceiptItem) -> GRNLineRef:
    grn = item.receipt
    return GRNLineRef(
        grn_id=grn.id,
        grn_number=grn.grn_number,
        grn_item_id=item.id,
        line_no=item.line_no,
        po_id=grn.po_id,
        po_number=grn.purchase_order.po_number,
        received_at=grn.received_at,
    )


def _totals(insp: QualityInspection) -> InspectionTotals:
    acc = [r for r in insp.results if not r.is_rejection]
    rej = [r for r in insp.results if r.is_rejection]
    return InspectionTotals(
        accepted_crates=sum(r.crates or 0 for r in acc),
        accepted_kg=sum((r.kg or ZERO for r in acc), ZERO),
        rejected_crates=sum(r.crates or 0 for r in rej),
        rejected_kg=sum((r.kg or ZERO for r in rej), ZERO),
    )


def allowed_actions(actor: Actor, insp: QualityInspection) -> list[str]:
    if insp.status == "DRAFT" and actor.has(P.QC_INSPECT):
        return ["edit", "complete", "cancel"]
    return []


def inspection_out(db: Session, actor: Actor, insp: QualityInspection) -> InspectionOut:
    users = user_refs(db, {insp.inspector_id, insp.completed_by})
    batches = {
        b.inspection_result_id: b
        for b in db.scalars(select(Batch).where(Batch.inspection_id == insp.id))
    }
    item = insp.grn_item
    return InspectionOut(
        id=insp.id,
        inspection_number=insp.inspection_number,
        status=insp.status,
        grn=_grn_ref(item),
        product=ProductRef.model_validate(insp.product),
        supplier=Ref.model_validate(insp.supplier),
        warehouse=Ref.model_validate(insp.warehouse),
        inspected_at=insp.inspected_at,
        inspector=users.get(insp.inspector_id),
        observations=insp.observations,
        notes=insp.notes,
        harvest_date=insp.harvest_date,
        supplier_best_before=insp.supplier_best_before,
        is_final=insp.is_final,
        unaccounted_crates=insp.unaccounted_crates,
        unaccounted_kg=insp.unaccounted_kg,
        variance_reason=insp.variance_reason,
        results=[
            ResultOut(
                id=r.id,
                line_no=r.line_no,
                grade=GradeRef.model_validate(r.grade),
                is_rejection=r.is_rejection,
                crates=r.crates,
                kg=r.kg,
                rejection_reason=r.rejection_reason,
                batch_id=batches[r.id].id if r.id in batches else None,
                batch_code=batches[r.id].batch_code if r.id in batches else None,
            )
            for r in insp.results
        ],
        totals=_totals(insp),
        line=_line_qty(item, classified_totals(db, item.id)),
        completed_at=insp.completed_at,
        completed_by=users.get(insp.completed_by) if insp.completed_by else None,
        cancelled_at=insp.cancelled_at,
        cancel_reason=insp.cancel_reason,
        created_at=insp.created_at,
        version=insp.version,
        actions=allowed_actions(actor, insp),
    )


def inspection_list_item(
    insp: QualityInspection, users: dict[uuid.UUID, Any]
) -> InspectionListItem:
    return InspectionListItem(
        id=insp.id,
        inspection_number=insp.inspection_number,
        status=insp.status,
        grn=_grn_ref(insp.grn_item),
        product=ProductRef.model_validate(insp.product),
        supplier=Ref.model_validate(insp.supplier),
        warehouse=Ref.model_validate(insp.warehouse),
        inspected_at=insp.inspected_at,
        inspector=users.get(insp.inspector_id),
        is_final=insp.is_final,
        totals=_totals(insp),
    )


SORTS = {
    "inspection_number": QualityInspection.inspection_number,
    "inspected_at": QualityInspection.inspected_at,
    "status": QualityInspection.status,
}


def list_inspections(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    grn_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[QualityInspection], int]:
    col = SORTS.get(sort.lstrip("-"), QualityInspection.inspected_at)
    stmt = _scope(
        select(QualityInspection).join(GoodsReceipt, GoodsReceipt.id == QualityInspection.grn_id),
        actor,
        QualityInspection.warehouse_id,
    )
    stmt = stmt.order_by(
        col.desc() if sort.startswith("-") else col.asc(),
        QualityInspection.inspection_number.desc(),
    )
    cond = crud.search_filter(q, QualityInspection.inspection_number, GoodsReceipt.grn_number)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(QualityInspection.status.in_(status))
    if grn_id:
        stmt = stmt.where(QualityInspection.grn_id == grn_id)
    if warehouse_id:
        stmt = stmt.where(QualityInspection.warehouse_id == warehouse_id)
    return crud.paginate(db, stmt, page, page_size)


def pending_lines(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    warehouse_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[PendingLine], int]:
    """Lines of VERIFIED GRNs that are not yet closed by a final inspection."""
    closed = (
        select(QualityInspection.grn_item_id)
        .where(QualityInspection.status == "COMPLETED", QualityInspection.is_final.is_(True))
        .scalar_subquery()
    )
    stmt = (
        select(GoodsReceiptItem)
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptItem.grn_id)
        .where(GoodsReceipt.status == "VERIFIED", GoodsReceiptItem.id.not_in(closed))
        .order_by(GoodsReceipt.received_at, GoodsReceipt.grn_number, GoodsReceiptItem.line_no)
    )
    stmt = _scope(stmt, actor, GoodsReceipt.warehouse_id)
    cond = crud.search_filter(q, GoodsReceipt.grn_number)
    if cond is not None:
        stmt = stmt.where(cond)
    if warehouse_id:
        stmt = stmt.where(GoodsReceipt.warehouse_id == warehouse_id)
    rows, total = crud.paginate(db, stmt, page, page_size)
    # One query per kind for the whole page (was 3-4 queries per row).
    _keep = (
        crud.prefetch(db, GoodsReceipt, {i.grn_id for i in rows}),
        crud.prefetch(db, PurchaseOrderItem, {i.po_item_id for i in rows}),
    )
    by_item: dict[uuid.UUID, list[tuple[str, uuid.UUID]]] = {}
    for item_id, st, insp_id in db.execute(
        select(QualityInspection.grn_item_id, QualityInspection.status, QualityInspection.id)
        .where(QualityInspection.grn_item_id.in_([i.id for i in rows]))
    ):  # fmt: skip
        by_item.setdefault(item_id, []).append((st, insp_id))
    out: list[PendingLine] = []
    for item in rows:
        counts = by_item.get(item.id, [])
        draft = next((i for s, i in counts if s == "DRAFT"), None)
        grn = item.receipt
        out.append(
            PendingLine(
                grn=_grn_ref(item),
                product=ProductRef.model_validate(item.product),
                grade_ordered=GradeRef.model_validate(item.po_item.grade)
                if item.po_item.grade
                else None,
                supplier=Ref.model_validate(grn.supplier),
                warehouse=Ref.model_validate(grn.warehouse),
                qty=_line_qty(item, classified_totals(db, item.id)),
                inspections=sum(1 for s, _ in counts if s == "COMPLETED"),
                draft_inspection_id=draft,
            )
        )
    del _keep
    return out, total


def line_detail(db: Session, actor: Actor, grn_item_id: uuid.UUID) -> PendingLine:
    """One GRN line with its inspection progress (for the inspection form)."""
    item = db.get(GoodsReceiptItem, grn_item_id)
    if item is None:
        raise NotFound("Receiving note line not found.")
    grn = item.receipt
    if not actor.can_access_warehouse(grn.warehouse_id):
        raise NotFound("Receiving note line not found.")
    statuses = db.execute(
        select(QualityInspection.status, QualityInspection.id).where(
            QualityInspection.grn_item_id == item.id
        )
    ).all()
    return PendingLine(
        grn=_grn_ref(item),
        product=ProductRef.model_validate(item.product),
        grade_ordered=GradeRef.model_validate(item.po_item.grade) if item.po_item.grade else None,
        supplier=Ref.model_validate(grn.supplier),
        warehouse=Ref.model_validate(grn.warehouse),
        qty=_line_qty(item, classified_totals(db, item.id)),
        inspections=sum(1 for st, _ in statuses if st == "COMPLETED"),
        draft_inspection_id=next((i for st, i in statuses if st == "DRAFT"), None),
    )


def summary(db: Session, actor: Actor) -> QualitySummary:
    _, pending = pending_lines(db, actor, q=None, warehouse_id=None, page=1, page_size=1)
    drafts = (
        db.scalar(
            _scope(
                select(func.count())
                .select_from(QualityInspection)
                .where(QualityInspection.status == "DRAFT"),
                actor,
                QualityInspection.warehouse_id,
            )
        )
        or 0
    )
    start, end = business_day_bounds_utc(business_today())
    today = and_(
        QualityInspection.status == "COMPLETED",
        QualityInspection.completed_at >= start,
        QualityInspection.completed_at < end,
    )
    done = (
        db.scalar(
            _scope(
                select(func.count()).select_from(QualityInspection).where(today),
                actor,
                QualityInspection.warehouse_id,
            )
        )
        or 0
    )
    kg: dict[bool, Any] = dict(
        db.execute(
            _scope(
                select(
                    InspectionResult.is_rejection, func.coalesce(func.sum(InspectionResult.kg), 0)
                )
                .join(QualityInspection, QualityInspection.id == InspectionResult.inspection_id)
                .where(today)
                .group_by(InspectionResult.is_rejection),
                actor,
                QualityInspection.warehouse_id,
            )
        ).all()
    )
    return QualitySummary(
        pending_lines=pending,
        draft_inspections=int(drafts),
        completed_today=int(done),
        accepted_kg_today=Decimal(kg.get(False, 0)),
        rejected_kg_today=Decimal(kg.get(True, 0)),
    )


# ----------------------------------------------------------------------------- validation


def _check_inspectable(db: Session, item: GoodsReceiptItem) -> GoodsReceipt:
    grn = db.get(GoodsReceipt, item.grn_id)
    assert grn is not None
    if grn.status != "VERIFIED":
        raise Conflict("Only verified receiving notes can be inspected.")
    if _is_closed(db, item.id):
        raise Conflict(
            "This receiving line has already been fully inspected (final inspection completed)."
        )
    return grn


def _build_results(
    db: Session, item: GoodsReceiptItem, body: InspectionWrite
) -> list[InspectionResult]:
    p = item.product
    seen: set[uuid.UUID] = set()
    out: list[InspectionResult] = []
    for n, r in enumerate(body.results, start=1):
        f = f"results.{n - 1}"
        grade = db.get(ProductGrade, r.grade_id)
        if grade is None or not grade.is_active:
            raise Unprocessable(f"Line {n}: choose an active grade.", field=f"{f}.grade_id")
        if r.grade_id in seen:
            raise Unprocessable(
                f"Line {n}: {grade.name} appears twice. Combine the quantities.",
                field=f"{f}.grade_id",
            )
        seen.add(r.grade_id)
        if r.crates is not None and not p.track_crates:
            raise Unprocessable(
                f"Line {n}: {p.name} is not tracked in crates.", field=f"{f}.crates"
            )
        if r.kg is not None and not p.track_weight:
            raise Unprocessable(f"Line {n}: {p.name} is not tracked by weight.", field=f"{f}.kg")
        if p.track_crates and r.crates is None:
            raise Unprocessable(
                f"Line {n}: enter the crate count (0 if none).", field=f"{f}.crates"
            )
        if p.track_weight and r.kg is None:
            raise Unprocessable(f"Line {n}: enter the weight in kg (0 if none).", field=f"{f}.kg")
        if grade.is_rejection and not r.rejection_reason:
            raise Unprocessable(
                f"Line {n}: give a rejection reason.", field=f"{f}.rejection_reason"
            )
        out.append(
            InspectionResult(
                line_no=n,
                grade_id=grade.id,
                is_rejection=grade.is_rejection,
                crates=r.crates,
                kg=r.kg,
                rejection_reason=r.rejection_reason if grade.is_rejection else None,
            )
        )
    return out


def _check_quantities(
    db: Session, item: GoodsReceiptItem, results: list[InspectionResult], exclude: uuid.UUID | None
) -> tuple[int | None, Decimal | None]:
    """Validate against what remains; return (remaining_crates, remaining_kg) after it."""
    t = classified_totals(db, item.id, exclude=exclude)
    p = item.product
    this_c = sum(r.crates or 0 for r in results)
    this_k = sum((r.kg or ZERO for r in results), ZERO)
    rem_c: int | None = None
    rem_k: Decimal | None = None
    if p.track_crates:
        received = item.received_crates or 0
        already = t["acc_c"] + t["rej_c"]
        if already + this_c > received:
            raise Unprocessable(
                f"Accepted + rejected crates ({already + this_c}) would exceed the "
                f"{received} received "
                f"({already} already classified).",
                field="results",
            )
        rem_c = received - already - this_c
    if p.track_weight:
        received_k = item.net_kg or ZERO
        already_k = t["acc_k"] + t["rej_k"]
        if already_k + this_k > received_k:
            raise Unprocessable(
                f"Accepted + rejected kg ({already_k + this_k}) would exceed the "
                f"{received_k} kg received "
                f"({already_k} kg already classified).",
                field="results",
            )
        rem_k = received_k - already_k - this_k
    return rem_c, rem_k


def _check_inspected_at(at: datetime, grn: GoodsReceipt) -> datetime:
    if at.tzinfo is None:
        raise Unprocessable("Inspection time must include a timezone.", field="inspected_at")
    if at > utcnow() + FUTURE_TOLERANCE:
        raise Unprocessable("Inspection time cannot be in the future.", field="inspected_at")
    if at < grn.received_at:
        raise Unprocessable(
            "Goods cannot be inspected before they were received.", field="inspected_at"
        )
    return at


def _apply(insp: QualityInspection, body: InspectionWrite, grn: GoodsReceipt) -> None:
    insp.inspected_at = _check_inspected_at(body.inspected_at or utcnow(), grn)
    insp.observations = body.observations
    insp.notes = body.notes
    insp.harvest_date = body.harvest_date
    insp.supplier_best_before = body.supplier_best_before
    insp.is_final = body.is_final
    insp.variance_reason = body.variance_reason
    if body.harvest_date and body.harvest_date > business_today():
        raise Unprocessable("Harvest date cannot be in the future.", field="harvest_date")


def _snapshot(insp: QualityInspection) -> dict[str, Any]:
    head = audit.snapshot(insp)
    head["results"] = [
        {
            "grade_id": str(r.grade_id),
            "is_rejection": r.is_rejection,
            "crates": r.crates,
            "kg": audit.to_jsonable(r.kg),
            "rejection_reason": r.rejection_reason,
        }
        for r in insp.results
    ]
    return head


def _record(
    w: WriteContext,
    insp: QualityInspection,
    action: AuditAction,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    audit.record(
        w.db,
        action=action,
        entity_type=ENTITY,
        entity_id=insp.id,
        actor_id=w.actor.id,
        meta=w.meta,
        before=before,
        after=after,
    )


# ----------------------------------------------------------------------------- commands


def create_inspection(w: WriteContext, body: InspectionCreate) -> InspectionOut:
    db = w.db
    item = _lock_grn_item(db, w.actor, body.grn_item_id)
    grn = _check_inspectable(db, item)
    results = _build_results(db, item, body)
    _check_quantities(db, item, results, exclude=None)
    insp = QualityInspection(
        inspection_number=next_number(db, "QC"),
        grn_id=grn.id,
        grn_item_id=item.id,
        product_id=item.product_id,
        supplier_id=grn.supplier_id,
        warehouse_id=grn.warehouse_id,
        inspector_id=w.actor.id,
        created_by=w.actor.id,
        updated_by=w.actor.id,
        status="DRAFT",
    )
    _apply(insp, body, grn)
    insp.results = results
    db.add(insp)
    db.flush()
    db.refresh(insp)
    _record(w, insp, AuditAction.CREATE, None, _snapshot(insp))
    return inspection_out(db, w.actor, insp)


def update_inspection(
    w: WriteContext, inspection_id: uuid.UUID, body: InspectionUpdate
) -> InspectionOut:
    db = w.db
    insp = get_inspection(db, w.actor, inspection_id, lock=True)
    if insp.status != "DRAFT":
        raise Conflict(f"A {insp.status.lower()} inspection cannot be edited.")
    crud.check_version(insp, body.version)
    item = _lock_grn_item(db, w.actor, insp.grn_item_id)
    grn = _check_inspectable(db, item)
    before = _snapshot(insp)
    results = _build_results(db, item, body)
    _check_quantities(db, item, results, exclude=insp.id)
    _apply(insp, body, grn)
    insp.results.clear()
    db.flush()
    insp.results.extend(results)
    insp.version += 1
    insp.updated_by = w.actor.id
    db.flush()
    db.refresh(insp)
    b, a = audit.diff(before, _snapshot(insp))
    if a:
        _record(w, insp, AuditAction.UPDATE, b, a)
    return inspection_out(db, w.actor, insp)


def cancel_inspection(w: WriteContext, inspection_id: uuid.UUID, reason: str) -> InspectionOut:
    insp = get_inspection(w.db, w.actor, inspection_id, lock=True)
    if insp.status != "DRAFT":
        raise Conflict("Only draft inspections can be cancelled.")
    insp.status = "CANCELLED"
    insp.cancelled_at, insp.cancelled_by, insp.cancel_reason = utcnow(), w.actor.id, reason
    insp.version += 1
    w.db.flush()
    _record(
        w, insp, AuditAction.CANCEL, {"status": "DRAFT"}, {"status": "CANCELLED", "reason": reason}
    )
    return inspection_out(w.db, w.actor, insp)


@dataclass(frozen=True)
class OfflineBatchCodes:
    """Batch codes issued on an offline device (ADR-002), one per result line in line order.
    The sync service validates the device prefix before passing them in."""

    device_id: uuid.UUID
    codes: list[str]


def complete_inspection(
    w: WriteContext, inspection_id: uuid.UUID, *, offline: OfflineBatchCodes | None = None
) -> InspectionOut:
    """Finalize an inspection and create its batches, atomically.

    Lock order: inspection → GRN line. Concurrent completions on the same GRN line serialize
    on the line lock and each re-validates against the committed classified totals.
    """
    db = w.db
    insp = get_inspection(db, w.actor, inspection_id, lock=True)
    if insp.status == "COMPLETED":
        raise Conflict("This inspection has already been completed.")
    if insp.status != "DRAFT":
        raise Conflict("Only draft inspections can be completed.")
    item = _lock_grn_item(db, w.actor, insp.grn_item_id)
    grn = _check_inspectable(db, item)
    rem_c, rem_k = _check_quantities(db, item, list(insp.results), exclude=insp.id)
    for r in insp.results:  # grades may have been deactivated since the draft was saved
        if not r.grade.is_active:
            raise Unprocessable(
                f"Grade {r.grade.name} is inactive. Edit the inspection first.", field="results"
            )

    if insp.is_final:
        insp.unaccounted_crates = rem_c
        insp.unaccounted_kg = rem_k
        if ((rem_c or 0) > 0 or (rem_k or ZERO) > 0) and not insp.variance_reason:
            raise Unprocessable(
                f"Closing this line leaves {rem_c or 0} crates / {rem_k or ZERO} kg unclassified. "
                "Record a variance reason (e.g. sorting loss, scale difference) or classify them.",
                field="variance_reason",
            )
    else:
        insp.unaccounted_crates = None
        insp.unaccounted_kg = None

    now = utcnow()
    insp.status = "COMPLETED"
    insp.completed_at, insp.completed_by = now, w.actor.id
    insp.version += 1
    db.flush()

    results = list(insp.results)
    if offline is not None and len(offline.codes) != len(results):
        raise Unprocessable(
            f"Expected {len(results)} offline batch code(s), got {len(offline.codes)}.",
            field="batch_codes",
        )
    batches = [
        _create_batch(w, insp, r, item, grn, offline=offline, n=n) for n, r in enumerate(results)
    ]
    _record(
        w,
        insp,
        AuditAction.COMPLETE,
        {"status": "DRAFT"},
        {
            "status": "COMPLETED",
            "is_final": insp.is_final,
            "unaccounted_crates": insp.unaccounted_crates,
            "unaccounted_kg": audit.to_jsonable(insp.unaccounted_kg),
            "batches": [b.batch_code for b in batches],
        },
    )
    db.refresh(insp)
    return inspection_out(db, w.actor, insp)


# ----------------------------------------------------------------------------- batches


def resolve_shelf_life(
    db: Session, product_id: uuid.UUID, category_id: uuid.UUID | None, grade_id: uuid.UUID
) -> ShelfLifeRule | None:
    """Most specific ACTIVE rule: product+grade > product > category+grade > category."""
    candidates: list[tuple[Any, Any]] = [
        (ShelfLifeRule.product_id == product_id, ShelfLifeRule.grade_id == grade_id),
        (ShelfLifeRule.product_id == product_id, ShelfLifeRule.grade_id.is_(None)),
    ]
    if category_id is not None:
        candidates += [
            (ShelfLifeRule.category_id == category_id, ShelfLifeRule.grade_id == grade_id),
            (ShelfLifeRule.category_id == category_id, ShelfLifeRule.grade_id.is_(None)),
        ]
    for target, grade in candidates:
        rule = db.scalar(
            select(ShelfLifeRule).where(target, grade, ShelfLifeRule.is_active.is_(True)).limit(1)
        )
        if rule is not None:
            return rule
    return None


def estimated_expiry(received_at: datetime, rule: ShelfLifeRule) -> date:
    delta = {
        "HOURS": timedelta(hours=rule.duration_value),
        "DAYS": timedelta(days=rule.duration_value),
        "WEEKS": timedelta(weeks=rule.duration_value),
    }[rule.duration_unit]
    return (received_at + delta).astimezone(get_settings().tz).date()


def _create_batch(
    w: WriteContext,
    insp: QualityInspection,
    r: InspectionResult,
    item: GoodsReceiptItem,
    grn: GoodsReceipt,
    *,
    offline: OfflineBatchCodes | None = None,
    n: int = 0,
) -> Batch:
    db = w.db
    wh = grn.warehouse
    received_date = grn.received_at.astimezone(get_settings().tz).date()
    if offline is not None:
        code = offline.codes[n]
    else:
        day = business_today().strftime("%y%m%d")
        # Counter per warehouse and day; keyed by id so long warehouse codes fit the 40-char scope.
        seq = next_value(db, f"B-{wh.id.hex[:16]}-{day}")
        code = f"{wh.code}-SRV-{day}-{seq:04d}"
    rule = resolve_shelf_life(db, item.product_id, item.product.category_id, r.grade_id)
    p = item.product
    crates = r.crates if p.track_crates else None
    kg = r.kg if p.track_weight else None
    batch = Batch(
        batch_code=code,
        origin_device_id=offline.device_id if offline else None,
        created_offline=offline is not None,
        product_id=item.product_id,
        grade_id=r.grade_id,
        supplier_id=grn.supplier_id,
        warehouse_id=grn.warehouse_id,
        po_id=grn.po_id,
        po_item_id=item.po_item_id,
        grn_id=grn.id,
        grn_item_id=item.id,
        inspection_id=insp.id,
        inspection_result_id=r.id,
        is_quarantine=r.is_rejection,
        initial_crates=crates,
        initial_kg=kg,
        unassigned_crates=crates or 0,
        unassigned_kg=kg or ZERO,
        received_at=grn.received_at,
        received_date=received_date,
        harvest_date=insp.harvest_date,
        supplier_best_before=insp.supplier_best_before,
        estimated_expiry_date=estimated_expiry(grn.received_at, rule) if rule else None,
        shelf_life_rule_id=rule.id if rule else None,
        shelf_life_value=rule.duration_value if rule else None,
        shelf_life_unit=rule.duration_unit if rule else None,
        created_by=w.actor.id,
    )
    db.add(batch)
    db.flush()
    audit.record(
        db,
        action=AuditAction.CREATE,
        entity_type="batch",
        entity_id=batch.id,
        actor_id=w.actor.id,
        meta=w.meta,
        after=audit.snapshot(batch) | {"inspection_number": insp.inspection_number},
    )
    return batch
