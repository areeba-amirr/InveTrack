"""Inventory views and stock control (Phase 4): balances, ledger, dashboard, location stock,
transfers, adjustments, stock counts and wastage.

Every write takes an `Idempotency-Key`. None of these endpoints writes stock directly: the
services call InventoryService, the only writer of the ledger and balances.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.inventory import BalanceRow, MovementRow, MovementType
from app.schemas.stock_ops import (
    AdjustmentCreate,
    AdjustmentOut,
    AdjustmentType,
    AdjustmentUpdate,
    CountApproveIn,
    CountCreate,
    CountLinesIn,
    CountOut,
    CountStatus,
    Dashboard,
    DocStatus,
    LocationStock,
    ReasonIn,
    TransferCreate,
    TransferOut,
    TransferStatus,
    TransferUpdate,
    WastageCreate,
    WastageOut,
    WastageReason,
    WastageUpdate,
)
from app.services import (
    adjustments,
    inventory_views,
    stock,
    stock_counts,
    transfers,
    wastage,
)
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter()

StockReader = Annotated[Actor, Depends(require(P.INVENTORY_READ))]
AnyWriter = Annotated[WriteContext, Depends(writer())]
PageN = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Q = Annotated[str | None, Query(max_length=100)]
Sort = Annotated[str, Query(max_length=40)]


TrRequest = Annotated[WriteContext, Depends(writer(P.TR_REQUEST))]
TrApprove = Annotated[WriteContext, Depends(writer(P.TR_APPROVE))]
TrComplete = Annotated[WriteContext, Depends(writer(P.TR_COMPLETE))]
AdjRequest = Annotated[WriteContext, Depends(writer(P.ADJ_REQUEST))]
AdjApprove = Annotated[WriteContext, Depends(writer(P.ADJ_APPROVE))]
AdjApply = Annotated[WriteContext, Depends(writer(P.ADJ_APPLY))]
CountCreator = Annotated[WriteContext, Depends(writer(P.COUNT_CREATE))]
CountReviewer = Annotated[WriteContext, Depends(writer(P.COUNT_REVIEW))]
WasteRecord = Annotated[WriteContext, Depends(writer(P.WASTE_RECORD))]
WasteApprove = Annotated[WriteContext, Depends(writer(P.WASTE_APPROVE))]
WasteApply = Annotated[WriteContext, Depends(writer(P.WASTE_APPLY))]

# ============================================================================ inventory views


@router.get("/inventory/dashboard", response_model=Dashboard, tags=["inventory"])
def inventory_dashboard(
    db: DbSession,
    actor: StockReader,
    warehouse_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
) -> Dashboard:
    """Stock buckets (never summed into one figure), groupings and workflow queues."""
    return inventory_views.dashboard(db, actor, warehouse_id=warehouse_id, product_id=product_id)


@router.get("/inventory/balances", response_model=Page[BalanceRow], tags=["inventory"])
def inventory_balances(
    db: DbSession,
    actor: StockReader,
    q: Q = None,
    warehouse_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    grade_id: uuid.UUID | None = None,
    location_id: Annotated[
        uuid.UUID | None, Query(description="A zone or rack includes everything below it.")
    ] = None,
    batch_id: uuid.UUID | None = None,
    quarantine: bool | None = None,
    expiry_before: date | None = None,
    sort: Sort = "location",
    page: PageN = 1,
    page_size: PageSize = 50,
) -> Page[BalanceRow]:
    rows, total = stock.list_balances(
        db,
        actor,
        q=q,
        warehouse_id=warehouse_id,
        product_id=product_id,
        grade_id=grade_id,
        location_id=location_id,
        batch_id=batch_id,
        quarantine=quarantine,
        expiry_before=expiry_before,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return Page[BalanceRow](items=rows, total=total, page=page, page_size=page_size)


@router.get("/inventory/movements", response_model=Page[MovementRow], tags=["inventory"])
def inventory_movements(
    db: DbSession,
    actor: StockReader,
    q: Q = None,
    batch_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    movement_type: Annotated[list[MovementType] | None, Query()] = None,
    reference_type: Annotated[str | None, Query(max_length=30)] = None,
    reference_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> Page[MovementRow]:
    """The append-only stock ledger (read-only; there are no write endpoints for it)."""
    rows, total = stock.list_movements(
        db,
        actor,
        q=q,
        batch_id=batch_id,
        warehouse_id=warehouse_id,
        product_id=product_id,
        location_id=location_id,
        movement_type=list(movement_type) if movement_type else None,
        reference_type=reference_type,
        reference_id=reference_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return Page[MovementRow](items=rows, total=total, page=page, page_size=page_size)


@router.get("/inventory/locations", response_model=list[LocationStock], tags=["inventory"])
def inventory_locations(
    db: DbSession,
    actor: StockReader,
    warehouse_id: uuid.UUID,
    product_id: uuid.UUID | None = None,
    grade_id: uuid.UUID | None = None,
    include_empty: bool = False,
) -> list[LocationStock]:
    """Stock per location of one warehouse; zones and racks include their children."""
    return inventory_views.location_stock(
        db,
        actor,
        warehouse_id=warehouse_id,
        product_id=product_id,
        grade_id=grade_id,
        include_empty=include_empty,
    )


# ============================================================================ transfers

T = "transfers"


@router.get("/transfers", response_model=Page[TransferOut], tags=[T])
def list_transfers(
    db: DbSession,
    actor: StockReader,
    q: Q = None,
    status_: Annotated[list[TransferStatus] | None, Query(alias="status")] = None,
    warehouse_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    kind: Literal["SAME_WAREHOUSE", "INTER_WAREHOUSE"] | None = None,
    sort: Sort = "-created_at",
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[TransferOut]:
    rows, total = transfers.list_transfers(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        warehouse_id=warehouse_id,
        batch_id=batch_id,
        product_id=product_id,
        kind=kind,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return Page[TransferOut](items=rows, total=total, page=page, page_size=page_size)


@router.get("/transfers/{transfer_id}", response_model=TransferOut, tags=[T])
def get_transfer(transfer_id: uuid.UUID, db: DbSession, actor: StockReader) -> TransferOut:
    return transfers.transfer_out(
        db, actor, transfers.get_transfer(db, actor, transfer_id), detail=True
    )


@router.post("/transfers", response_model=TransferOut, status_code=201, tags=[T])
def create_transfer(body: TransferCreate, w: TrRequest) -> Response:
    return w.run(status.HTTP_201_CREATED, lambda: transfers.create(w, body))


@router.put("/transfers/{transfer_id}", response_model=TransferOut, tags=[T])
def update_transfer(transfer_id: uuid.UUID, body: TransferUpdate, w: TrRequest) -> Response:
    return w.run(200, lambda: transfers.update(w, transfer_id, body))


@router.post("/transfers/{transfer_id}/submit", response_model=TransferOut, tags=[T])
def submit_transfer(transfer_id: uuid.UUID, w: TrRequest) -> Response:
    return w.run(200, lambda: transfers.submit(w, transfer_id))


@router.post("/transfers/{transfer_id}/approve", response_model=TransferOut, tags=[T])
def approve_transfer(transfer_id: uuid.UUID, w: TrApprove) -> Response:
    return w.run(200, lambda: transfers.approve(w, transfer_id))


@router.post("/transfers/{transfer_id}/reject", response_model=TransferOut, tags=[T])
def reject_transfer(transfer_id: uuid.UUID, body: ReasonIn, w: TrApprove) -> Response:
    return w.run(200, lambda: transfers.reject(w, transfer_id, body.reason))


@router.post("/transfers/{transfer_id}/cancel", response_model=TransferOut, tags=[T])
def cancel_transfer(transfer_id: uuid.UUID, body: ReasonIn, w: AnyWriter) -> Response:
    """Requester (transfers.request) or an approver (transfers.approve)."""
    return w.run(200, lambda: transfers.cancel(w, transfer_id, body.reason))


@router.post("/transfers/{transfer_id}/complete", response_model=TransferOut, tags=[T])
def complete_transfer(transfer_id: uuid.UUID, w: TrComplete) -> Response:
    """Same-warehouse transfer: move the stock (OUT + IN in one transaction)."""
    return w.run(200, lambda: transfers.complete(w, transfer_id))


@router.post("/transfers/{transfer_id}/dispatch", response_model=TransferOut, tags=[T])
def dispatch_transfer(transfer_id: uuid.UUID, w: TrComplete) -> Response:
    """Inter-warehouse: stock leaves the source and is in transit."""
    return w.run(200, lambda: transfers.dispatch(w, transfer_id))


@router.post("/transfers/{transfer_id}/receive", response_model=TransferOut, tags=[T])
def receive_transfer(transfer_id: uuid.UUID, w: TrComplete) -> Response:
    """Inter-warehouse: stock arrives at the destination location."""
    return w.run(200, lambda: transfers.receive(w, transfer_id))


# ============================================================================ adjustments

A = "adjustments"


@router.get("/adjustments", response_model=Page[AdjustmentOut], tags=[A])
def list_adjustments(
    db: DbSession,
    actor: StockReader,
    q: Q = None,
    status_: Annotated[list[DocStatus] | None, Query(alias="status")] = None,
    warehouse_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    adjustment_type: AdjustmentType | None = None,
    from_count: bool | None = None,
    sort: Sort = "-created_at",
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[AdjustmentOut]:
    rows, total = adjustments.list_adjustments(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        warehouse_id=warehouse_id,
        batch_id=batch_id,
        adjustment_type=adjustment_type,
        from_count=from_count,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return Page[AdjustmentOut](items=rows, total=total, page=page, page_size=page_size)


@router.get("/adjustments/{adjustment_id}", response_model=AdjustmentOut, tags=[A])
def get_adjustment(adjustment_id: uuid.UUID, db: DbSession, actor: StockReader) -> AdjustmentOut:
    return adjustments.adjustment_out(
        db, actor, adjustments.get_adjustment(db, actor, adjustment_id), detail=True
    )


@router.post("/adjustments", response_model=AdjustmentOut, status_code=201, tags=[A])
def create_adjustment(body: AdjustmentCreate, w: AdjRequest) -> Response:
    return w.run(status.HTTP_201_CREATED, lambda: adjustments.create(w, body))


@router.put("/adjustments/{adjustment_id}", response_model=AdjustmentOut, tags=[A])
def update_adjustment(adjustment_id: uuid.UUID, body: AdjustmentUpdate, w: AdjRequest) -> Response:
    return w.run(200, lambda: adjustments.update(w, adjustment_id, body))


@router.post("/adjustments/{adjustment_id}/submit", response_model=AdjustmentOut, tags=[A])
def submit_adjustment(adjustment_id: uuid.UUID, w: AdjRequest) -> Response:
    return w.run(200, lambda: adjustments.submit(w, adjustment_id))


@router.post("/adjustments/{adjustment_id}/approve", response_model=AdjustmentOut, tags=[A])
def approve_adjustment(adjustment_id: uuid.UUID, w: AdjApprove) -> Response:
    return w.run(200, lambda: adjustments.approve(w, adjustment_id))


@router.post("/adjustments/{adjustment_id}/reject", response_model=AdjustmentOut, tags=[A])
def reject_adjustment(adjustment_id: uuid.UUID, body: ReasonIn, w: AdjApprove) -> Response:
    return w.run(200, lambda: adjustments.reject(w, adjustment_id, body.reason))


@router.post("/adjustments/{adjustment_id}/cancel", response_model=AdjustmentOut, tags=[A])
def cancel_adjustment(adjustment_id: uuid.UUID, body: ReasonIn, w: AnyWriter) -> Response:
    return w.run(200, lambda: adjustments.cancel(w, adjustment_id, body.reason))


@router.post("/adjustments/{adjustment_id}/apply", response_model=AdjustmentOut, tags=[A])
def apply_adjustment(adjustment_id: uuid.UUID, w: AdjApply) -> Response:
    """Post an approved adjustment to the stock ledger (once)."""
    return w.run(200, lambda: adjustments.apply(w, adjustment_id))


# ============================================================================ stock counts

C = "stock-counts"


@router.get("/stock-counts", response_model=Page[CountOut], tags=[C])
def list_counts(
    db: DbSession,
    actor: StockReader,
    q: Q = None,
    status_: Annotated[list[CountStatus] | None, Query(alias="status")] = None,
    warehouse_id: uuid.UUID | None = None,
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[CountOut]:
    rows, total = stock_counts.list_counts(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        warehouse_id=warehouse_id,
        page=page,
        page_size=page_size,
    )
    return Page[CountOut](items=rows, total=total, page=page, page_size=page_size)


@router.get("/stock-counts/{count_id}", response_model=CountOut, tags=[C])
def get_count(count_id: uuid.UUID, db: DbSession, actor: StockReader) -> CountOut:
    return stock_counts.count_out(
        db, actor, stock_counts.get_count(db, actor, count_id), detail=True
    )


@router.post("/stock-counts", response_model=CountOut, status_code=201, tags=[C])
def create_count(body: CountCreate, w: CountCreator) -> Response:
    """Open a count session and snapshot system quantities in scope."""
    return w.run(status.HTTP_201_CREATED, lambda: stock_counts.create(w, body))


@router.put("/stock-counts/{count_id}/lines", response_model=CountOut, tags=[C])
def record_count_lines(count_id: uuid.UUID, body: CountLinesIn, w: CountCreator) -> Response:
    """Enter physical quantities. Never changes stock."""
    return w.run(200, lambda: stock_counts.record_lines(w, count_id, body))


@router.post("/stock-counts/{count_id}/refresh", response_model=CountOut, tags=[C])
def refresh_count(count_id: uuid.UUID, w: CountCreator) -> Response:
    return w.run(200, lambda: stock_counts.refresh(w, count_id))


@router.post("/stock-counts/{count_id}/submit", response_model=CountOut, tags=[C])
def submit_count(count_id: uuid.UUID, w: CountCreator) -> Response:
    return w.run(200, lambda: stock_counts.submit(w, count_id))


@router.post("/stock-counts/{count_id}/return", response_model=CountOut, tags=[C])
def return_count(count_id: uuid.UUID, body: ReasonIn, w: CountReviewer) -> Response:
    return w.run(200, lambda: stock_counts.return_count(w, count_id, body.reason))


@router.post("/stock-counts/{count_id}/approve", response_model=CountOut, tags=[C])
def approve_count(count_id: uuid.UUID, body: CountApproveIn, w: CountReviewer) -> Response:
    """Generate (and, with apply=true, apply) one adjustment per variance line."""
    return w.run(200, lambda: stock_counts.approve(w, count_id, body))


@router.post("/stock-counts/{count_id}/cancel", response_model=CountOut, tags=[C])
def cancel_count(count_id: uuid.UUID, body: ReasonIn, w: AnyWriter) -> Response:
    return w.run(200, lambda: stock_counts.cancel(w, count_id, body.reason))


# ============================================================================ wastage

WS = "wastage"


@router.get("/wastage", response_model=Page[WastageOut], tags=[WS])
def list_wastage(
    db: DbSession,
    actor: StockReader,
    q: Q = None,
    status_: Annotated[list[DocStatus] | None, Query(alias="status")] = None,
    reason: WastageReason | None = None,
    warehouse_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: Sort = "-created_at",
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[WastageOut]:
    rows, total = wastage.list_wastage(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        reason=reason,
        warehouse_id=warehouse_id,
        batch_id=batch_id,
        product_id=product_id,
        date_from=date_from,
        date_to=date_to,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return Page[WastageOut](items=rows, total=total, page=page, page_size=page_size)


@router.get("/wastage/{wastage_id}", response_model=WastageOut, tags=[WS])
def get_wastage(wastage_id: uuid.UUID, db: DbSession, actor: StockReader) -> WastageOut:
    return wastage.wastage_out(db, actor, wastage.get_wastage(db, actor, wastage_id), detail=True)


@router.post("/wastage", response_model=WastageOut, status_code=201, tags=[WS])
def create_wastage(body: WastageCreate, w: WasteRecord) -> Response:
    return w.run(status.HTTP_201_CREATED, lambda: wastage.create(w, body))


@router.put("/wastage/{wastage_id}", response_model=WastageOut, tags=[WS])
def update_wastage(wastage_id: uuid.UUID, body: WastageUpdate, w: WasteRecord) -> Response:
    return w.run(200, lambda: wastage.update(w, wastage_id, body))


@router.post("/wastage/{wastage_id}/submit", response_model=WastageOut, tags=[WS])
def submit_wastage(wastage_id: uuid.UUID, w: WasteRecord) -> Response:
    return w.run(200, lambda: wastage.submit(w, wastage_id))


@router.post("/wastage/{wastage_id}/approve", response_model=WastageOut, tags=[WS])
def approve_wastage(wastage_id: uuid.UUID, w: WasteApprove) -> Response:
    return w.run(200, lambda: wastage.approve(w, wastage_id))


@router.post("/wastage/{wastage_id}/reject", response_model=WastageOut, tags=[WS])
def reject_wastage(wastage_id: uuid.UUID, body: ReasonIn, w: WasteApprove) -> Response:
    return w.run(200, lambda: wastage.reject(w, wastage_id, body.reason))


@router.post("/wastage/{wastage_id}/cancel", response_model=WastageOut, tags=[WS])
def cancel_wastage(wastage_id: uuid.UUID, body: ReasonIn, w: AnyWriter) -> Response:
    return w.run(200, lambda: wastage.cancel(w, wastage_id, body.reason))


@router.post("/wastage/{wastage_id}/apply", response_model=WastageOut, tags=[WS])
def apply_wastage(wastage_id: uuid.UUID, w: WasteApply) -> Response:
    """Post approved wastage to the stock ledger (once)."""
    return w.run(200, lambda: wastage.apply(w, wastage_id))
