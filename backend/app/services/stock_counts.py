"""Physical stock counts (cycle counts) and reconciliation.

Lifecycle: OPEN → SUBMITTED → APPROVED;  SUBMITTED → OPEN (returned);  OPEN/SUBMITTED → CANCELLED.

- Creating a count snapshots the system quantity of every non-zero balance in scope (a
  warehouse, or a zone / rack / bin / quarantine area including everything below it).
- Counters enter physical crates / kg per line; the variance is physical − system.
- Counting NEVER changes stock. Approval (by someone other than the counter) generates one
  APPROVED stock adjustment per line with a variance, linked UNIQUELY to that line, and —
  when the reviewer may apply adjustments — applies them through InventoryService as
  RECONCILIATION_* movements in the same transaction.
- Each generated adjustment remembers the counted system quantity; applying it is refused
  if the balance has changed since (stock moved during the count). Refresh the snapshot
  (`refresh`, while OPEN) and recount instead.
- A count can be approved once, and each line can produce at most one adjustment, so a
  reconciliation can never be applied twice.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import utcnow
from app.models.inventory import InventoryBalance
from app.models.stock_ops import StockAdjustment, StockCount, StockCountLine
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.stock_ops import (
    CountApproveIn,
    CountCreate,
    CountLineOut,
    CountLinesIn,
    CountOut,
    CountTotals,
)
from app.services import adjustments, crud
from app.services import stock_docs as docs
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Forbidden, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number
from app.services.procurement import user_refs
from app.services.stock import _loc, location_subtree

ENTITY = "stock_count"
LABEL = "stock count"
ZERO = Decimal("0")


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(StockCount.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))


def get_count(db: Session, actor: Actor, count_id: uuid.UUID, *, lock: bool = False) -> StockCount:
    stmt = _scope(select(StockCount).where(StockCount.id == count_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=StockCount).execution_options(populate_existing=True)
    c = db.scalar(stmt)
    if c is None:
        raise docs.not_found("Stock count")
    return c


def _tracks(line: StockCountLine) -> tuple[bool, bool]:
    return line.batch.initial_crates is not None, line.batch.initial_kg is not None


def is_counted(line: StockCountLine) -> bool:
    tc, tk = _tracks(line)
    return (not tc or line.physical_crates is not None) and (not tk or line.physical_kg is not None)


def variance(line: StockCountLine) -> tuple[int | None, Decimal | None]:
    vc = None if line.physical_crates is None else line.physical_crates - line.system_crates
    vk = None if line.physical_kg is None else line.physical_kg - line.system_kg
    return vc, vk


def has_variance(line: StockCountLine) -> bool:
    vc, vk = variance(line)
    return bool(vc) or bool(vk)


def _may_review(actor: Actor, c: StockCount) -> bool:
    involved = {c.created_by, c.submitted_by}
    return actor.has(P.COUNT_REVIEW) and (actor.id not in involved or actor.is_super_admin)


def allowed_actions(actor: Actor, c: StockCount) -> list[str]:
    out: list[str] = []
    if c.status == "OPEN" and actor.has(P.COUNT_CREATE):
        out += ["count", "refresh", "submit"]
    if c.status == "SUBMITTED" and _may_review(actor, c):
        out += ["approve", "return"]
    if c.status in ("OPEN", "SUBMITTED") and (
        actor.has(P.COUNT_CREATE) or actor.has(P.COUNT_REVIEW)
    ):
        out.append("cancel")
    return out


def count_out(db: Session, actor: Actor, c: StockCount, *, detail: bool = False) -> CountOut:
    users = user_refs(
        db,
        {c.created_by, c.submitted_by, c.reviewed_by, c.cancelled_by}
        | ({ln.counted_by for ln in c.lines} if detail else set()),
    )
    adj: dict[uuid.UUID | None, tuple[uuid.UUID, str, str]] = {}
    if detail and c.lines:
        for line_id, aid, num, st in db.execute(
            select(
                StockAdjustment.stock_count_line_id,
                StockAdjustment.id,
                StockAdjustment.adjustment_number,
                StockAdjustment.status,
            ).where(StockAdjustment.stock_count_line_id.in_([ln.id for ln in c.lines]))
        ):
            adj[line_id] = (aid, num, st)
    lines: list[CountLineOut] = []
    for ln in c.lines if detail else []:
        vc, vk = variance(ln)
        a = adj.get(ln.id)
        lines.append(
            CountLineOut(
                id=ln.id,
                line_no=ln.line_no,
                batch=docs.batch_brief(ln.batch),
                location=_loc(ln.location),
                system_crates=ln.system_crates,
                system_kg=ln.system_kg,
                physical_crates=ln.physical_crates,
                physical_kg=ln.physical_kg,
                variance_crates=vc,
                variance_kg=vk,
                counted=is_counted(ln),
                counted_by=docs.user(users, ln.counted_by),
                counted_at=ln.counted_at,
                notes=ln.notes,
                adjustment_id=a[0] if a else None,
                adjustment_number=a[1] if a else None,
                adjustment_status=a[2] if a else None,
            )
        )
    totals = CountTotals(
        lines=len(c.lines),
        counted=sum(1 for ln in c.lines if is_counted(ln)),
        with_variance=sum(1 for ln in c.lines if has_variance(ln)),
        system_crates=sum(ln.system_crates for ln in c.lines),
        system_kg=sum((ln.system_kg for ln in c.lines), ZERO),
        physical_crates=sum(ln.physical_crates or 0 for ln in c.lines),
        physical_kg=sum((ln.physical_kg or ZERO for ln in c.lines), ZERO),
    )
    return CountOut(
        id=c.id,
        count_number=c.count_number,
        status=c.status,
        warehouse=Ref.model_validate(db.get(Warehouse, c.warehouse_id)),
        scope=_loc(c.location) if c.location else None,
        notes=c.notes,
        created_by=docs.user(users, c.created_by),
        created_at=c.created_at,
        submitted_by=docs.user(users, c.submitted_by),
        submitted_at=c.submitted_at,
        reviewed_by=docs.user(users, c.reviewed_by),
        reviewed_at=c.reviewed_at,
        review_notes=c.review_notes,
        returned_at=c.returned_at,
        return_reason=c.return_reason,
        cancelled_by=docs.user(users, c.cancelled_by),
        cancelled_at=c.cancelled_at,
        cancel_reason=c.cancel_reason,
        totals=totals,
        version=c.version,
        lines=lines,
        actions=allowed_actions(actor, c),
    )


def list_counts(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    warehouse_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[CountOut], int]:
    stmt = _scope(select(StockCount), actor).order_by(
        StockCount.created_at.desc(), StockCount.count_number.desc()
    )
    cond = crud.search_filter(q, StockCount.count_number)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(StockCount.status.in_(status))
    if warehouse_id:
        stmt = stmt.where(StockCount.warehouse_id == warehouse_id)
    rows, total = crud.paginate(db, stmt, page, page_size)
    return [count_out(db, actor, c) for c in rows], total


# ----------------------------------------------------------------------------- commands


def _balances_in_scope(db: Session, c: StockCount) -> list[InventoryBalance]:
    stmt = (
        select(InventoryBalance)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id)
        .where(
            InventoryBalance.warehouse_id == c.warehouse_id,
            (InventoryBalance.crates > 0) | (InventoryBalance.kg > 0),
        )
        .order_by(WarehouseLocation.full_code, InventoryBalance.batch_id)
    )
    if c.location_id:
        stmt = stmt.where(location_subtree(db, c.location_id))
    return list(db.scalars(stmt))


def create(w: WriteContext, body: CountCreate) -> CountOut:
    db = w.db
    if not w.actor.can_access_warehouse(body.warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    wh = db.get(Warehouse, body.warehouse_id)
    if wh is None or not wh.is_active:
        raise Unprocessable("Warehouse not found or inactive.", field="warehouse_id")
    if body.location_id is not None:
        loc = db.get(WarehouseLocation, body.location_id)
        if loc is None or loc.warehouse_id != body.warehouse_id:
            raise Unprocessable("Location not found in this warehouse.", field="location_id")
    c = StockCount(
        count_number=next_number(db, "SC"),
        warehouse_id=body.warehouse_id,
        location_id=body.location_id,
        notes=body.notes,
        status="OPEN",
        created_by=w.actor.id,
    )
    db.add(c)
    db.flush()
    balances = _balances_in_scope(db, c)
    if not balances:
        raise Unprocessable("There is no stock to count in this scope.", field="location_id")
    for n, bal in enumerate(balances, start=1):
        c.lines.append(
            StockCountLine(
                line_no=n,
                batch_id=bal.batch_id,
                location_id=bal.location_id,
                system_crates=bal.crates,
                system_kg=bal.kg,
            )
        )
    db.flush()
    db.refresh(c)
    docs.record(
        w,
        ENTITY,
        c.id,
        AuditAction.CREATE,
        None,
        {
            "count_number": c.count_number,
            "warehouse_id": c.warehouse_id,
            "location_id": c.location_id,
            "lines": len(c.lines),
        },
    )
    return count_out(db, w.actor, c, detail=True)


def refresh(w: WriteContext, count_id: uuid.UUID) -> CountOut:
    """Re-snapshot system quantities (stock moved since the count started). Keeps entries."""
    db = w.db
    c = get_count(db, w.actor, count_id, lock=True)
    docs.check_status(c.status, ("OPEN",), "refresh", LABEL)
    current = {(b.batch_id, b.location_id): b for b in _balances_in_scope(db, c)}
    changed = 0
    for ln in c.lines:
        bal = current.pop((ln.batch_id, ln.location_id), None)
        new = (bal.crates, bal.kg) if bal else (0, ZERO)
        if (ln.system_crates, ln.system_kg) != new:
            ln.system_crates, ln.system_kg = new
            changed += 1
    next_no = max((ln.line_no for ln in c.lines), default=0)
    for bal in current.values():
        next_no += 1
        c.lines.append(
            StockCountLine(
                line_no=next_no,
                batch_id=bal.batch_id,
                location_id=bal.location_id,
                system_crates=bal.crates,
                system_kg=bal.kg,
            )
        )
    c.version += 1
    db.flush()
    db.refresh(c)
    docs.record(
        w, ENTITY, c.id, AuditAction.UPDATE, None,
        {"refreshed": True, "lines_changed": changed, "lines_added": len(current)},
    )  # fmt: skip
    return count_out(db, w.actor, c, detail=True)


def record_lines(w: WriteContext, count_id: uuid.UUID, body: CountLinesIn) -> CountOut:
    db = w.db
    c = get_count(db, w.actor, count_id, lock=True)
    docs.check_status(c.status, ("OPEN",), "record counts on", LABEL)
    by_id = {ln.id: ln for ln in c.lines}
    now = utcnow()
    for n, item in enumerate(body.lines):
        ln = by_id.get(item.line_id)
        if ln is None:
            raise Unprocessable("Line does not belong to this count.", field=f"lines.{n}.line_id")
        tc, tk = _tracks(ln)
        if item.physical_crates is not None and not tc:
            raise Unprocessable(
                f"Line {ln.line_no}: this product is not tracked in crates.",
                field=f"lines.{n}.physical_crates",
            )
        if item.physical_kg is not None and not tk:
            raise Unprocessable(
                f"Line {ln.line_no}: this product is not tracked by weight.",
                field=f"lines.{n}.physical_kg",
            )
        ln.physical_crates, ln.physical_kg, ln.notes = (
            item.physical_crates,
            item.physical_kg,
            item.notes,
        )
        ln.counted_by, ln.counted_at = w.actor.id, now
    c.version += 1
    db.flush()
    db.refresh(c)
    return count_out(db, w.actor, c, detail=True)


def submit(w: WriteContext, count_id: uuid.UUID) -> CountOut:
    c = get_count(w.db, w.actor, count_id, lock=True)
    docs.check_status(c.status, ("OPEN",), "submit", LABEL)
    missing = [ln.line_no for ln in c.lines if not is_counted(ln)]
    if missing:
        shown = ", ".join(str(n) for n in missing[:10]) + ("…" if len(missing) > 10 else "")
        raise Unprocessable(f"Count every line before submitting (missing: {shown}).")
    c.status, c.submitted_by, c.submitted_at = "SUBMITTED", w.actor.id, utcnow()
    c.version += 1
    w.db.flush()
    docs.record(
        w,
        ENTITY,
        c.id,
        AuditAction.SUBMIT,
        {"status": "OPEN"},
        {"status": c.status, "with_variance": sum(1 for ln in c.lines if has_variance(ln))},
    )
    return count_out(w.db, w.actor, c, detail=True)


def _check_reviewer(actor: Actor, c: StockCount) -> None:
    if not _may_review(actor, c):
        raise Forbidden("You cannot review a count you created or submitted. Ask another reviewer.")


def return_count(w: WriteContext, count_id: uuid.UUID, reason: str) -> CountOut:
    c = get_count(w.db, w.actor, count_id, lock=True)
    docs.check_status(c.status, ("SUBMITTED",), "return", LABEL)
    _check_reviewer(w.actor, c)
    c.status, c.returned_at, c.return_reason = "OPEN", utcnow(), reason
    c.version += 1
    w.db.flush()
    docs.record(
        w, ENTITY, c.id, AuditAction.RETURN, {"status": "SUBMITTED"},
        {"status": c.status, "reason": reason},
    )  # fmt: skip
    return count_out(w.db, w.actor, c, detail=True)


def cancel(w: WriteContext, count_id: uuid.UUID, reason: str) -> CountOut:
    c = get_count(w.db, w.actor, count_id, lock=True)
    docs.check_status(c.status, ("OPEN", "SUBMITTED"), "cancel", LABEL)
    docs.require_any(w.actor, P.COUNT_CREATE, P.COUNT_REVIEW)
    before = c.status
    c.status, c.cancelled_by, c.cancelled_at, c.cancel_reason = (
        "CANCELLED",
        w.actor.id,
        utcnow(),
        reason,
    )
    c.version += 1
    w.db.flush()
    docs.record(
        w, ENTITY, c.id, AuditAction.CANCEL, {"status": before},
        {"status": c.status, "reason": reason},
    )  # fmt: skip
    return count_out(w.db, w.actor, c, detail=True)


def approve(w: WriteContext, count_id: uuid.UUID, body: CountApproveIn) -> CountOut:
    """Approve variances: generate (and optionally apply) one adjustment per variance line.

    All or nothing: if any balance changed since it was counted, nothing is applied.
    """
    db = w.db
    c = get_count(db, w.actor, count_id, lock=True)
    docs.check_status(c.status, ("SUBMITTED",), "approve", LABEL)
    _check_reviewer(w.actor, c)
    if body.apply and not w.actor.has(P.ADJ_APPLY):
        raise Forbidden(
            "You may approve the count but not apply adjustments. Untick 'apply now' and ask"
            " someone with adjustments.apply to apply the generated adjustments."
        )
    now = utcnow()
    c.status, c.reviewed_by, c.reviewed_at, c.review_notes = (
        "APPROVED",
        w.actor.id,
        now,
        body.review_notes,
    )
    c.version += 1
    db.flush()
    # Stable order (batch, location) for the stock locks taken while applying.
    variance_lines = sorted(
        (ln for ln in c.lines if has_variance(ln)),
        key=lambda x: (str(x.batch_id), str(x.location_id)),
    )
    generated = [adjustments.create_from_count(w, c, ln, now) for ln in variance_lines]
    if body.apply:
        for a in generated:
            adjustments.apply_locked(w, a)
    db.refresh(c)
    docs.record(
        w,
        ENTITY,
        c.id,
        AuditAction.APPROVE,
        {"status": "SUBMITTED"},
        {
            "status": c.status,
            "adjustments": [a.adjustment_number for a in generated],
            "applied": body.apply,
        },
    )
    return count_out(db, w.actor, c, detail=True)
