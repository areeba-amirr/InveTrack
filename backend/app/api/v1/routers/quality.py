"""Quality inspections, batches, labels, putaway and inventory (read) endpoints."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.inventory import (
    BatchDetail,
    BatchListItem,
    BatchLookup,
    BatchStatus,
    PutawayIn,
    PutawayOut,
    StockSummaryRow,
)
from app.schemas.quality import (
    CancelIn,
    InspectionCreate,
    InspectionListItem,
    InspectionOut,
    InspectionUpdate,
    PendingLine,
    QualitySummary,
)
from app.services import inventory, labels, quality, stock
from app.services.context import Actor
from app.services.errors import Unprocessable
from app.services.idempotency import WriteContext
from app.services.procurement import user_refs

router = APIRouter()

QCReader = Annotated[Actor, Depends(require(P.QC_READ))]
QCWriter = Annotated[WriteContext, Depends(writer(P.QC_INSPECT))]
BatchReader = Annotated[Actor, Depends(require(P.BATCHES_READ))]
PutawayWriter = Annotated[WriteContext, Depends(writer(P.PUTAWAY))]
StockReader = Annotated[Actor, Depends(require(P.INVENTORY_READ))]
PageN = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Q = Annotated[str | None, Query(max_length=100)]

# =============================================================================== quality


@router.get("/quality/summary", response_model=QualitySummary, tags=["quality"])
def quality_summary(db: DbSession, actor: QCReader) -> QualitySummary:
    return quality.summary(db, actor)


@router.get("/quality/pending", response_model=Page[PendingLine], tags=["quality"])
def pending_inspection(
    db: DbSession,
    actor: QCReader,
    q: Q = None,
    warehouse_id: uuid.UUID | None = None,
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[PendingLine]:
    """Lines of verified receiving notes awaiting (further) inspection."""
    rows, total = quality.pending_lines(
        db, actor, q=q, warehouse_id=warehouse_id, page=page, page_size=page_size
    )
    return Page[PendingLine](items=rows, total=total, page=page, page_size=page_size)


@router.get("/quality/lines/{grn_item_id}", response_model=PendingLine, tags=["quality"])
def inspection_line(grn_item_id: uuid.UUID, db: DbSession, actor: QCReader) -> PendingLine:
    """A GRN line's received / classified / remaining quantities."""
    return quality.line_detail(db, actor, grn_item_id)


@router.get("/quality/inspections", response_model=Page[InspectionListItem], tags=["quality"])
def list_inspections(
    db: DbSession,
    actor: QCReader,
    q: Q = None,
    status_: Annotated[
        list[Literal["DRAFT", "COMPLETED", "CANCELLED"]] | None, Query(alias="status")
    ] = None,
    grn_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    sort: Annotated[
        str, Query(pattern=r"^-?(inspection_number|inspected_at|status)$")
    ] = "-inspected_at",
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[InspectionListItem]:
    rows, total = quality.list_inspections(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        grn_id=grn_id,
        warehouse_id=warehouse_id,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    users = user_refs(db, {r.inspector_id for r in rows})
    return Page[InspectionListItem](
        items=[quality.inspection_list_item(r, users) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/quality/inspections/{inspection_id}", response_model=InspectionOut, tags=["quality"])
def get_inspection(inspection_id: uuid.UUID, db: DbSession, actor: QCReader) -> InspectionOut:
    return quality.inspection_out(db, actor, quality.get_inspection(db, actor, inspection_id))


@router.post(
    "/quality/inspections",
    response_model=InspectionOut,
    status_code=status.HTTP_201_CREATED,
    tags=["quality"],
)
def create_inspection(body: InspectionCreate, w: QCWriter) -> Response:
    """Record a DRAFT inspection of a verified GRN line."""
    return w.run(201, lambda: quality.create_inspection(w, body))


@router.put("/quality/inspections/{inspection_id}", response_model=InspectionOut, tags=["quality"])
def update_inspection(inspection_id: uuid.UUID, body: InspectionUpdate, w: QCWriter) -> Response:
    return w.run(200, lambda: quality.update_inspection(w, inspection_id, body))


@router.post(
    "/quality/inspections/{inspection_id}/complete", response_model=InspectionOut, tags=["quality"]
)
def complete_inspection(inspection_id: uuid.UUID, w: QCWriter) -> Response:
    """Complete the inspection and create one batch per grade result (atomically)."""
    return w.run(200, lambda: quality.complete_inspection(w, inspection_id))


@router.post(
    "/quality/inspections/{inspection_id}/cancel", response_model=InspectionOut, tags=["quality"]
)
def cancel_inspection(inspection_id: uuid.UUID, body: CancelIn, w: QCWriter) -> Response:
    return w.run(200, lambda: quality.cancel_inspection(w, inspection_id, body.reason))


# =============================================================================== batches


@router.get("/batches", response_model=Page[BatchListItem], tags=["batches"])
def list_batches(
    db: DbSession,
    actor: BatchReader,
    q: Q = None,
    status_: Annotated[list[BatchStatus] | None, Query(alias="status")] = None,
    quarantine: bool | None = None,
    pending_putaway: bool | None = None,
    product_id: uuid.UUID | None = None,
    grade_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    grn_id: uuid.UUID | None = None,
    sort: Annotated[
        str,
        Query(pattern=r"^-?(batch_code|created_at|received_date|estimated_expiry_date|status)$"),
    ] = "-created_at",
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[BatchListItem]:
    rows, total = stock.list_batches(
        db,
        actor,
        q=q,
        status=list(status_) if status_ else None,
        quarantine=quarantine,
        pending_putaway=pending_putaway,
        product_id=product_id,
        grade_id=grade_id,
        supplier_id=supplier_id,
        warehouse_id=warehouse_id,
        grn_id=grn_id,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return Page[BatchListItem](items=rows, total=total, page=page, page_size=page_size)


@router.get("/batches/lookup", response_model=BatchLookup, tags=["batches"])
def lookup_batch(
    db: DbSession, actor: BatchReader, code: Annotated[str, Query(min_length=1, max_length=200)]
) -> BatchLookup:
    """Resolve a scanned or typed batch code (case-insensitive, whitespace-tolerant)."""
    return stock.lookup(db, actor, code)


@router.get("/batches/labels.pdf", tags=["batches"], response_class=Response)
def batch_labels(
    db: DbSession,
    actor: BatchReader,
    ids: Annotated[str, Query(description="Comma-separated batch ids", max_length=4000)],
    copies: Annotated[int, Query(ge=1, le=20)] = 1,
) -> Response:
    """Printable PDF labels (100 x 60 mm), one page per label copy."""
    try:
        batch_ids = list(dict.fromkeys(uuid.UUID(x.strip()) for x in ids.split(",") if x.strip()))
    except ValueError as exc:
        raise Unprocessable("ids must be comma-separated batch ids.", field="ids") from exc
    if not batch_ids or len(batch_ids) * copies > 200:
        raise Unprocessable("Select between 1 and 200 labels in total.", field="ids")
    batches = [stock.get_batch(db, actor, i) for i in batch_ids]
    pdf = labels.labels_pdf([labels.label_data(b) for b in batches], copies=copies)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="batch-labels.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/batches/{batch_id}", response_model=BatchDetail, tags=["batches"])
def get_batch(batch_id: uuid.UUID, db: DbSession, actor: BatchReader) -> BatchDetail:
    """Batch with full traceability: inspection → GRN → PO → supplier, locations, ledger."""
    return stock.batch_detail(db, actor, stock.get_batch(db, actor, batch_id))


@router.get("/batches/{batch_id}/barcode.svg", tags=["batches"], response_class=Response)
def batch_barcode(
    batch_id: uuid.UUID,
    db: DbSession,
    actor: BatchReader,
    symbology: Annotated[Literal["qr", "code128"], Query()] = "qr",
) -> Response:
    b = stock.get_batch(db, actor, batch_id)
    return Response(
        labels.barcode_svg(b.batch_code, symbology),
        media_type="image/svg+xml",
        headers={"Cache-Control": "private, max-age=3600"},
    )


# =============================================================================== putaway


@router.post(
    "/putaways", response_model=PutawayOut, status_code=status.HTTP_201_CREATED, tags=["putaway"]
)
def create_putaway(body: PutawayIn, w: PutawayWriter) -> Response:
    """Put away (part of) a batch, optionally split across several bins. Accepted batches go to
    BINs (saleable stock); rejected batches go to QUARANTINE locations (non-saleable)."""
    return w.run(
        201,
        lambda: stock.putaway_out(
            w.db, inventory.putaway(w, body.batch_id, body.lines, body.notes)
        ),
    )


# =============================================================================== inventory


@router.get("/inventory/summary", response_model=list[StockSummaryRow], tags=["inventory"])
def inventory_summary(
    db: DbSession,
    actor: StockReader,
    warehouse_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
) -> list[StockSummaryRow]:
    """Saleable, quarantine and pending quantities per warehouse and product."""
    return stock.stock_summary(db, actor, warehouse_id=warehouse_id, product_id=product_id)
